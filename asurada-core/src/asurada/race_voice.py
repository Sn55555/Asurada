"""Whole-sentence playback. The race process has no MLX or model dependency."""

import json
import os
import shutil
import subprocess
import wave
from pathlib import Path

from .personality_voice import AsuradaPersonalityVoice
from .personality_voice_worker import valid_voice_file
from .race_voice_catalog import corner_assist_phrases, key, race_query_phrases, tv_reply_phrases
from .tv_dialogue import tv_dialogue_lines
from .drs_open_radio import START as DRS_START, CAPTION as DRS_CAPTION, READING as DRS_READING
from .dynamics_radio import DYNAMICS_LINES
from .query_voice_player import QueryPlayback, QueryRenderer
from .race_translation import dialogue_cache_text, gap_translation_error
from .query_voice_segments import segments
from .race_voice_player import PlayingClip, RaceWavPlayer
from .wing_damage import FRONT_WING_DAMAGE, FRONT_WING_ENTRY_COMPENSATION, SIDES, wing_radio_text

# Every fallback must be implied by the event that selected it.
CAUTIONS = {
    "LOCAL_YELLOW": "本区黄旗，减速，禁止超车。",
    "SAFETY_CAR": "赛道管制",
    "RED_FLAG": "红旗。",
    "DYNAMICS_UNSTABLE": "动态不稳定",
}


class RaceVoice:
    audible = True
    drs_start_voice = True

    def __init__(self, root, language="zh", *, player=None):
        self.root = Path(root).expanduser().resolve()
        if language not in ("zh", "ja"):
            raise ValueError("race voice language must be zh or ja")
        self.language = language
        self.catalog = json.loads((self.root / "catalog.json").read_text())
        # An older pack can already contain the exact Japanese take under an older Chinese caption.
        tv_catalog = {}
        for category, zh, ja in tv_reply_phrases():
            tv_catalog.setdefault(key(zh), dict(category=category, zh=zh, ja=ja))
        self.catalog.update(tv_catalog)
        for category, zh, ja in race_query_phrases():
            self.catalog[key(zh)] = dict(category=category, zh=zh, ja=ja)
        for category, zh, ja in corner_assist_phrases():
            self.catalog[key(zh)] = dict(category=category, zh=zh, ja=ja)
        self._clip_durations = {}
        self.player = shutil.which(
            player or os.getenv("ASURADA_RACE_WAV_PLAYER") or "afplay"
        )
        if (
            not self.player
            and player is None
            and not os.getenv("ASURADA_RACE_WAV_PLAYER")
        ):
            self.player = shutil.which("aplay")
        if not self.player:
            raise FileNotFoundError("race voice WAV player is unavailable")

        native_override = os.getenv("ASURADA_RACE_NATIVE_PLAYER")
        binary = Path(native_override).expanduser() if native_override else self.root / "race-player"
        self.native = (
            RaceWavPlayer(binary)
            if binary.is_file()
            and player is None
            and not os.getenv("ASURADA_RACE_WAV_PLAYER")
            else None
        )

        self.query_renderer = QueryRenderer(self.root, self.language)

    def prepare(self):
        if self.native:
            self.native.prepare()
            if (self.root / "voice.json").is_file():
                self.query_renderer.prepare()

    def close(self):
        self.query_renderer.cancel()
        if self.native:
            self.native.close()

    def lookup(self, text):
        row = self.catalog.get(key(text))
        if row:
            spoken = row[self.language]
            path = self.root / self.language / (key(spoken) + ".wav")
            if valid_voice_file(path, spoken):
                return path, spoken
        return None

    def _lookup_line(self, chinese):
        localized = self.lookup(chinese)
        return (*localized, chinese) if localized else None

    def clip_duration(self, text):
        """Length of the exact prepared line in the active language, including its pauses."""
        if text not in self._clip_durations:
            found = self.lookup(text)
            if not found:
                return None
            try:
                with wave.open(str(found[0])) as clip:
                    self._clip_durations[text] = clip.getnframes() / clip.getframerate()
            except (OSError, wave.Error, EOFError):
                return None
        return self._clip_durations[text]

    def tv_clip_duration(self, words):
        reading = words["tv_dialogue_ja" if self.language == "ja" else "tv_dialogue_zh"]
        cache_key = ("tv", reading)
        if cache_key not in self._clip_durations:
            path = self.root / self.language / (key(reading) + ".wav")
            if not valid_voice_file(path, reading):
                return None
            with wave.open(str(path)) as clip:
                self._clip_durations[cache_key] = clip.getnframes() / clip.getframerate()
        return self._clip_durations[cache_key]

    def resolve(self, job):
        return self._resolve_line(job)[:3]

    def _known_reading(self, job):
        """Retain the exact bilingual reading on both a cache hit and a cold query."""
        meta = job.metadata or {}
        fuel = meta.get("fuel_reading")
        if fuel and fuel.get("zh") == job.speak_text:
            return fuel.get(self.language)
        if meta.get("tv_dialogue_id"):
            card = tv_dialogue_lines().get(meta["tv_dialogue_id"])
            if card is None or card.needs_review:
                return None
            if (meta.get("tv_dialogue_use") in {"telemetry", "excerpt", "adapted", "exact", "context"}
                    and meta.get("tv_dialogue_zh") == job.speak_text and meta.get("tv_dialogue_ja")):
                return meta["tv_dialogue_ja"] if self.language == "ja" else job.speak_text
            if job.speak_text == card.chinese:
                return card.japanese if self.language == "ja" else card.chinese
        row = self.catalog.get(key(job.speak_text))
        if row:
            return row[self.language]
        return None

    def _resolve_line(self, job):
        if job.action_code == DRS_START:
            path = Path(__file__).with_name("voice_assets") / "drs-start-ja.wav"
            return "drs_synthesized", path, DRS_READING, DRS_CAPTION
        meta = job.metadata or {}
        reading = self._known_reading(job) if meta.get("tv_dialogue_id") or meta.get("fuel_reading") else None
        if reading is not None:
            known_path = self.root / self.language / (key(reading) + ".wav")
            if valid_voice_file(known_path, reading):
                return "exact", known_path, reading, job.speak_text
        else:
            result = self._lookup_line(job.speak_text)
            if result:
                return "exact", *result
        code = meta.get("repeated_action_code", job.action_code)
        if (
            getattr(job, "source_kind", None) == "query_response"
            and not meta.get("interrupt")
            and meta.get("repeated_source_kind", "query_response") == "query_response"
            and not code.startswith("CONTROL_")
            and code not in CAUTIONS
        ):
            reading = reading or self._known_reading(job)
            if reading is not None:
                return "generate", self.root / self.language / (key(reading) + ".wav"), reading, job.speak_text
            asset = key(dialogue_cache_text(job.speak_text, self.language))
            path = self.root / self.language / (asset + ".wav")
            spoken = job.speak_text
            if self.language == "ja":
                try:
                    spoken = path.with_suffix(".txt").read_text()
                    if gap_translation_error(job.speak_text, spoken):
                        return "generate", path, job.speak_text, job.speak_text
                except FileNotFoundError:
                    return "generate", path, spoken, job.speak_text
            if valid_voice_file(path, spoken):
                return "dialogue_cache", path, spoken, job.speak_text
            return "generate", path, job.speak_text, job.speak_text
        if meta.get("tv_dialogue_id") and meta.get("cached_personality_base"):
            original = self._lookup_line(meta["cached_personality_base"])
            if original:
                return "personality_base", *original
        if meta.get("tv_dialogue_id") and meta.get("tv_fallback_text"):
            fallback = self._lookup_line(meta["tv_fallback_text"])
            if fallback:
                return "tv_radio_fallback", *fallback
        corner = meta.get("wing_corner")
        if corner and code in {FRONT_WING_DAMAGE, FRONT_WING_ENTRY_COMPENSATION}:
            levels = meta.get("wing_levels") or {}
            if levels:
                action = wing_radio_text(tuple(levels), corner, levels=levels, corner_only=True)
                result = self._lookup_line(action)
                if result:
                    return "wing_corner_action", *result
            return "miss", None, None, None
        original = meta.get("cached_personality_base")
        if original:
            result = self._lookup_line(original)
            if result:
                return "personality_base", *result
        # A cautious tone may prefix an otherwise identical factual sentence.
        for prefix in ("注意。 ", "稳住。 "):
            if job.speak_text.startswith(prefix):
                result = self._lookup_line(job.speak_text[len(prefix) :])
                if result:
                    return "tone_base", *result
        if code in CAUTIONS:
            if code == "DYNAMICS_UNSTABLE" and job.speak_text in DYNAMICS_LINES:
                return "miss", None, None, None
            result = self._lookup_line(CAUTIONS[code])
            if result:
                return "emergency_short", *result
        # The key phrase comes from the already scheduled tactical decision.
        for field in ("defence_window", "attack_opportunity", "personality"):
            phrase = (meta.get(field) or {}).get("key_phrase")
            if phrase:
                result = self._lookup_line(phrase.rstrip("。") + "。")
                if result:
                    return "tactical_short", *result
        defence = meta.get("defence_window") or {}
        if defence.get("contact_s") is not None:
            result = self._lookup_line("守" + str(defence.get("place", "")) + "。") or self._lookup_line("后车逼近。")
            if result:
                return "tactical_short", *result
        if code == "CONTROL_BRAKE_POINT_ASSIST_STATUS" and "，当前补偿 " in job.speak_text:
            target = job.speak_text.split("，当前补偿 ", 1)[0] + "。"
            result = self._lookup_line(target)
            if result:
                return "control_short", *result
        if job.action_code == FRONT_WING_DAMAGE:
            sides = [SIDES[s] for s in meta.get("wing_sides", ()) if s in SIDES]
            if sides and not meta.get("wing_compensation"):
                result = self._lookup_line("、".join(sides) + "受损，可能影响转向。")
                if result:
                    return "wing_short", *result
        return "miss", None, None, None

    def start(self, job):
        route, path, text, caption_zh = self._resolve_line(job)
        job.metadata.update(
            race_voice_route=route, race_voice_caption=caption_zh,
            race_voice_language="ja" if route == "drs_synthesized" else self.language,
            race_voice_pack=self.root.name,
        )
        if path is None:
            raise FileNotFoundError("uncached race radio: " + job.action_code)
        if job.metadata.get("tv_dialogue_id") and caption_zh != job.speak_text:
            if route == "personality_base":
                job.metadata["tv_source_caption"] = caption_zh
            else:
                job.metadata["tv_fallback_caption"] = caption_zh
        if route == "wing_corner_action":
            job.metadata["wing_report_sides"] = ()
        if route == "generate" and self.native:
            readings = segments(job.speak_text, self.language, self.catalog, self._known_reading(job))
            return QueryPlayback(self.query_renderer, self.native, readings)
        if route == "generate":
            cfg = json.loads((self.root / "voice.json").read_text())
            worker = Path(__file__).with_name("race_voice_render.py")
            command = [
                cfg["python"],
                str(worker),
                str(self.root),
                self.language,
            ]
            if self._known_reading(job) is not None:
                job.metadata["race_voice_spoken"] = text
            else:
                command.append("--dialogue")
            command.extend(("--play", self.player))
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                text=True,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
            )
            try:
                with process.stdin:
                    process.stdin.write(
                        json.dumps([[path.stem, text]], ensure_ascii=False)
                    )
            except BaseException:
                AsuradaPersonalityVoice._stop_process(process)
                raise
            return process
        job.metadata["race_voice_spoken"] = text
        if self.native:
            return self.native.play(path, caption_zh=caption_zh)
        return subprocess.Popen(
            [self.player, str(path)], start_new_session=True, stdout=subprocess.DEVNULL
        )

    def is_active(self, handle):
        return handle.poll() is None

    def completion_error(self, handle):
        return None if handle.poll() == 0 else "race_voice_playback_failed"

    def stop(self, handle):
        if isinstance(handle, QueryPlayback):
            handle.stop()
        elif isinstance(handle, PlayingClip):
            self.native.stop(handle)
        else:
            AsuradaPersonalityVoice._stop_process(handle)
