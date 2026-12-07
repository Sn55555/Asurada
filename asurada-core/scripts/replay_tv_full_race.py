"""Play a complete archived strategy timeline through today's radio scheduler with measured WAV clocks."""

import argparse
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import wave

from asurada.decode import decode_snapshot
from asurada.models import StrategyDecision
from asurada.output import ConsoleVoiceOutput
from asurada.output_contracts import _SpeechEnvelope
from asurada.personality_runtime import PersonalityRuntime
from asurada.race_voice import RaceVoice
from asurada.state import UnifiedStateStore
from asurada.tts_backends import SpeechBackend


class TimedRadio(SpeechBackend):
    """No physical audio device; advance by the duration of the selected, valid pack file."""

    def __init__(self, pack, language):
        self.pack = RaceVoice(pack, language)
        self.clip_duration = self.pack.clip_duration
        self.tv_clip_duration = self.pack.tv_clip_duration
        self.starts = []
        self.misses = []
        self.now = 0
        self.frame = {}
        self.active = None

    def start(self, job):
        route, path, spoken, caption = self.pack._resolve_line(job)
        meta = job.metadata
        record = dict(**self.frame, code=job.action_code, source=job.source_kind, text=job.speak_text,
                      card=meta.get("tv_dialogue_id"), route=route, spoken=spoken, caption=caption)
        if route == "generate" or not path or not path.is_file():
            self.misses.append(record)
            raise FileNotFoundError(job.action_code)
        with wave.open(str(path)) as source:
            seconds = source.getnframes() / source.getframerate()
        record.update(seconds=round(seconds, 3), due=self.now + seconds, end=None)
        self.starts.append(record)
        self.active = record
        meta.update(race_voice_route=route, race_voice_language=self.pack.language, race_voice_spoken=spoken, race_voice_caption=caption)
        if record["card"] and caption != job.speak_text:
            meta["tv_fallback_caption"] = caption
        return record

    def is_active(self, handle):
        if handle["end"]:
            return False
        if self.now < handle["due"]:
            return True
        handle.update(end="complete", end_frame=self.frame)
        return False

    def stop(self, handle):
        if self.is_active(handle):
            handle.update(end="interrupted", end_frame=self.frame)


def race_frames(directory, uid):
    # A chunk can contain both the tail of the target race and the next session.
    cue = ('"session_uid": "' + uid + '"').encode()
    for path in sorted(directory.glob("session_log.*.jsonl")) + [directory / "session_log.jsonl"]:
        if not path.is_file():
            continue
        with path.open("rb") as src:
            for number, data in enumerate(src, 1):
                if cue in data[:180]:
                    row = json.loads(data)
                    if str(row["session_uid"]) == uid:
                        yield path.name, number, data, row


def replay(directory, uid, pack, *, questions=None):
    radios = {language: TimedRadio(pack, language) for language in ("zh", "ja")}
    digests, coverage, discarded, probes = {}, Counter(), Counter(), {}
    replay_clock = SimpleNamespace(monotonic=lambda: radios["zh"].now, time=lambda: radios["zh"].now)
    def envelope(**kwargs):
        return _SpeechEnvelope(**kwargs, created_monotonic=radios["zh"].now)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "ASURADA_PERSONALITY_ENABLED":"1", "ASURADA_PERSONALITY_LLM_MODE":"disabled",
            "ASURADA_TRAINING_MEMORY_DB":tmp + "/training.db", "ASURADA_RELATIONSHIP_DB":tmp + "/growth.db",
            "ASURADA_ATTACK_MODE_STATE_PATH":tmp + "/mode.json", "ASURADA_PIT_EVIDENCE_DB":tmp + "/pit.db",
        }))
        for module in ("output", "output_events", "runtime_context"):
            stack.enter_context(patch("asurada." + module + ".time", replay_clock))
        for module in ("output", "output_envelopes"):
            stack.enter_context(patch("asurada." + module + "._SpeechEnvelope", envelope))
        voices = {lang: ConsoleVoiceOutput(backend=radio) for lang, radio in radios.items()}
        for voice in voices.values():
            voice._personality_dialogue.clock = replay_clock.monotonic
        store, personality = UnifiedStateStore(), PersonalityRuntime()
        last_probe = None
        tried = set()
        grouped_questions = {}
        for line_id, text in (questions or {}).items():
            grouped_questions.setdefault(text,set()).add(line_id)
        for filename, line, data, row in race_frames(directory, uid):
            digests.setdefault(filename, hashlib.sha256()).update(data)
            state = decode_snapshot(row)
            if not store.update(state):
                discarded[store.last_transition.reason] += 1
                continue
            record = state.decision_record
            decision = StrategyDecision(list(record.actions), debug=row["debug"], record=record)
            if state.personality is None:
                state.personality = personality.observe_snapshot(state, decision, replay=True)
            if state.lap_number not in coverage:
                print(f"lap {state.lap_number}/{state.total_laps}",flush=True)
                tried.clear()
            coverage[state.lap_number] += 1
            for lang, radio in radios.items():
                radio.now = state.source_timestamp_ms / 1000
                radio.frame = {"file":filename, "line":line, "lap":state.lap_number,
                               "t":round(state.raw["session_time_s"],3), "epoch":state.session_epoch}
                voices[lang].emit(replace(decision, debug=dict(decision.debug)), state=state, render=False)
            if questions and (last_probe is None or radio.now - last_probe >= 1.0):
                last_probe = radio.now
                probe_questions(grouped_questions, probes, tried, state, decision, dict(radio.frame))
        if not coverage or min(coverage) != 1 or set(coverage) != set(range(1, state.total_laps + 1)):
            raise ValueError(f"incomplete race laps: {coverage}")
        for voice in voices.values():
            voice.shutdown()
        personality.close()
    return dict(uid=uid, track=state.track, laps=dict(sorted(coverage.items())),
                frames=sum(coverage.values()), discarded=dict(discarded),
                sha256={name:digest.hexdigest() for name,digest in digests.items()}, probes=probes,
                languages={lang:dict(starts=r.starts, misses=r.misses) for lang,r in radios.items()})


def probe_questions(questions, probes, tried, state, decision, frame):
    """Inject the driver's question in an isolated copy of the voice session at a matching real frame."""
    from asurada.output_contracts import strategy_speech_band
    from asurada.tv_race_queries import race_query_words
    from asurada.voice_input import VoiceInputCoordinator
    from asurada.wake_word import WakeWordGate
    from phase3_voice_input_regression import _make_turn
    from phase3_voice_regression import FakeSpeechBackend

    primary = decision.messages[0] if decision.messages else None
    if primary and strategy_speech_band(primary.code) >= 3:
        return
    for question, source_ids in questions.items():
        if all(i in probes or i in tried for i in source_ids):
            continue
        bound = race_query_words(state, "tv_race_information", question)
        if not bound or bound["tv_dialogue_id"] not in source_ids:
            continue
        line_id = bound["tv_dialogue_id"]
        if line_id in tried or line_id in probes:
            continue
        tried.add(line_id)
        output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
        try:
            voice = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=False), enable_llm_sidecar=False)
            simulated_turn = replace(_make_turn(question), started_at_ms=state.source_timestamp_ms - 360,
                                     ended_at_ms=state.source_timestamp_ms)
            voice.process_completed_turn(state=state, turn=simulated_turn,
                                         primary_message=primary, voice_output=output, render=False)
            handles = output.backend._handles
            if handles and handles[-1]["job"]["metadata"].get("tv_dialogue_id") == line_id:
                job = handles[-1]["job"]
                probes[line_id] = dict(**frame, question=question, spoken=job["speak_text"],
                                       japanese=job["metadata"].get("tv_dialogue_ja"))
        finally:
            output.backend.complete_all()
            output.shutdown()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("logs", type=Path)
    p.add_argument("uid")
    p.add_argument("output", type=Path)
    p.add_argument("--pack", type=Path, default=Path.home() / ".asurada/voice/race-current")
    p.add_argument("--questions", type=Path, help="Optional JSON mapping of source IDs to driver turns")
    args = p.parse_args()
    result = replay(args.logs, args.uid, args.pack,
                    questions=json.loads(args.questions.read_text()) if args.questions else None)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(result["frames"], {k:(len(v["starts"]), len(v["misses"])) for k,v in result["languages"].items()})
