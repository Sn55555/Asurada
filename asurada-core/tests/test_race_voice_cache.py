import json
import wave
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from asurada import personality_dialogue as dialogue
from asurada.personality_setback import SETBACK_LINES
from asurada.race_voice import RaceVoice
from asurada.race_voice_catalog import key, phrases


def test_catalog_includes_every_fixed_personality_variant():
    entries = {zh: ja for kind, zh, ja in phrases()}
    words = list(SETBACK_LINES.values()) + list(dialogue.PIT_WINDOW_LINES)
    for group in (dialogue.HUMOR_LINES, dialogue.PIT_FOLLOW_UP_LINES):
        for lines in group.values():
            words.extend(lines)
    for levels in dialogue.EVENT_LINES.values():
        for variants in levels:
            words.extend(variants)
    assert all(entries[word] != word for word in words)
    assert "右前这条胎，磨损百分之一百。" in entries
    assert "轮胎受损。左后轮，百分之三十六。" in entries


def test_reviewed_reply_uses_original_reading_even_with_an_older_pack(tmp_path, monkeypatch):
    from asurada.tv_conversation import conversation_line_ids, conversation_phrases
    from asurada.tv_driving_cards import driving_phrases
    from asurada.tv_vehicle_cards import vehicle_phrases
    from asurada.race_voice_catalog import tv_reply_phrases
    from asurada.tv_dialogue import tv_dialogue_line
    from asurada.tv_race_queries import query_phrases
    from asurada.tv_race_radio import race_radio_phrases

    line = tv_dialogue_line("tv01-087485")
    entries = [(zh, ja) for category, zh, ja in phrases() if category == "tv_dialogue"]
    sources = [tv_dialogue_line(source) for source in conversation_line_ids()]
    variants = [*query_phrases(), *race_radio_phrases(), *conversation_phrases(), *driving_phrases(), *vehicle_phrases()]
    all_pairs = (
        {(row.chinese, row.japanese) for row in sources}
        | {(zh, ja) for _, zh, ja in variants}
        | set(dialogue.H3_RACE_GOAL_LINES.values())
    )
    assert {(zh, ja) for _, zh, ja in tv_reply_phrases()} == all_pairs
    assert {zh for zh, _ in entries} == {zh for zh, _ in all_pairs}
    assert set(entries) <= all_pairs
    assert all(not tv_dialogue_line(source).needs_review for source, _, _ in variants)
    old_reading = "昔の訳。"
    (tmp_path / "catalog.json").write_text(json.dumps({
        key(line.chinese): {"zh": line.chinese, "ja": old_reading},
    }))
    (tmp_path / "voice.json").write_text('{"python":"python"}')
    (tmp_path / "ja").mkdir()
    voice = RaceVoice(tmp_path, "ja", player="/usr/bin/true")
    job = SimpleNamespace(speak_text=line.chinese, source_kind="query_response",
                          action_code="QUERY_TV_DIALOGUE", metadata={"tv_dialogue_id": line.line_id})
    (tmp_path / "ja" / (key("dialogue-v1:" + line.chinese) + ".txt")).write_text(old_reading)

    def write_wav(path):
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(bytes(24000))

    for asset in (key(old_reading), key("dialogue-v1:" + line.chinese)):
        write_wav(tmp_path / "ja" / (asset + ".wav"))
    expected = tmp_path / "ja" / (key(line.japanese) + ".wav")
    assert voice.resolve(job) == ("generate", expected, line.japanese)
    proc = Mock(stdin=MagicMock())
    launch = Mock(return_value=proc)
    monkeypatch.setattr("asurada.race_voice.subprocess.Popen", launch)
    voice.start(job)
    assert "--dialogue" not in launch.call_args.args[0]
    assert json.loads(proc.stdin.write.call_args.args[0]) == [[expected.stem, line.japanese]]
    assert job.metadata["race_voice_spoken"] == line.japanese
    write_wav(expected)
    assert voice.resolve(job) == ("exact", expected, line.japanese)
    assert voice.clip_duration(line.chinese) == .5


def test_race_voice_uses_live_gap_in_japanese_on_cold_cache_and_repeats(tmp_path):
    (tmp_path / "catalog.json").write_text("{}")
    voice = RaceVoice(tmp_path, "ja", player="/usr/bin/true")
    job = SimpleNamespace(speak_text="0.83 秒。", source_kind="query_response", action_code="QUERY_FRONT_GAP",
                          metadata={"tv_dialogue_id": "tv36-080295", "tv_dialogue_use": "telemetry",
                                    "tv_dialogue_zh": "0.83 秒。", "tv_dialogue_ja": "0.83秒だ。"})
    path = tmp_path / "ja" / (key("0.83秒だ。") + ".wav")
    assert voice.resolve(job) == ("generate", path, "0.83秒だ。")
    path.parent.mkdir()
    with wave.open(str(path), "wb") as clip:
        clip.setparams((1, 2, 24000, 0, "NONE", ""))
        clip.writeframes(bytes(16000))
    assert voice.resolve(job) == ("exact", path, "0.83秒だ。")


def test_unprepared_proactive_line_plays_existing_fallback_without_generation(tmp_path, monkeypatch):
    fallback = "最快圈已更新。"
    (tmp_path / "catalog.json").write_text(json.dumps({key(fallback): {"zh": fallback, "ja": "最速ラップ更新。"}}))
    (tmp_path / "zh").mkdir()
    path = tmp_path / "zh" / (key(fallback) + ".wav")
    with wave.open(str(path), "wb") as clip:
        clip.setparams((1, 2, 24000, 0, "NONE", ""))
        clip.writeframes(bytes(16000))
    voice = RaceVoice(tmp_path, "zh", player="/usr/bin/true")
    job = SimpleNamespace(speak_text="这是你目前最快的一圈。", source_kind="personality_optional",
                          action_code="PERSONALITY_FASTEST_LAP",
                          metadata={"tv_dialogue_id": "tv03-104033", "tv_fallback_text": fallback})
    assert voice.resolve(job) == ("tv_radio_fallback", path, fallback)
    launch = Mock()
    monkeypatch.setattr("asurada.race_voice.subprocess.Popen", launch)
    voice.start(job)
    assert launch.call_args.args[0] == [voice.player, str(path)]
    assert job.metadata["tv_fallback_caption"] == fallback


def test_bilingual_cache_hit_short_fallback_and_dialogue_miss(tmp_path):
    entries = list(phrases())
    (tmp_path / "catalog.json").write_text(
        json.dumps({key(zh): dict(zh=zh, ja=ja) for _, zh, ja in entries})
    )
    for lang in ["zh", "ja"]:
        voice = RaceVoice(tmp_path, lang, player="/usr/bin/true")
        (tmp_path / lang).mkdir()
        for original in ["动态不稳定", "我是你的搭档。"]:
            localized = voice.catalog[key(original)][lang]
            with wave.open(
                str(tmp_path / lang / (key(localized) + ".wav")), "wb"
            ) as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", ""))
                wav.writeframes(bytes(24000))

        def job(text, source, code, **meta):
            return SimpleNamespace(
                speak_text=text, source_kind=source, action_code=code, metadata=meta
            )

        urgent = job("新版紧急台词", "strategy_broadcast", "DYNAMICS_UNSTABLE")
        assert voice.resolve(urgent)[0] == "emergency_short"
        handle = voice.start(urgent)
        assert (
            handle.wait(timeout=2) == 0
            and urgent.metadata["race_voice_route"] == "emergency_short"
        )
        banter = "我是你的搭档。"
        assert (
            voice.resolve(job(banter, "personality_optional", "PERSONALITY_BANTER"))[0]
            == "exact"
        )
        assert (
            voice.resolve(
                job(
                    "今天。 " + banter,
                    "personality_optional",
                    "PERSONALITY_BANTER",
                    cached_personality_base=banter,
                )
            )[0]
            == "personality_base"
        )
        assert (
            voice.resolve(job("未知", "strategy_broadcast", "ATTACK_WINDOW"))[0]
            == "miss"
        )
        assert (
            voice.resolve(job("未知", "query_response", "RADIO_REPLY"))[0] == "generate"
        )


def test_missing_wing_sentence_preserves_corner_and_action(tmp_path):
    corner = {"label": "十七号弯", "direction": "左"}
    action = "十七号弯，再慢一点入弯。减速再向左打方向。"
    generic = "右前翼受损，可能影响转向。"
    entries = {zh: ja for _, zh, ja in phrases()}
    (tmp_path / "catalog.json").write_text(json.dumps(
        {key(zh): {"zh": zh, "ja": entries[zh]} for zh in (generic, action)}))
    folder = tmp_path / "zh"
    folder.mkdir()
    voice = RaceVoice(tmp_path, "zh", player="/usr/bin/true")

    def write(zh):
        path = folder / (key(zh) + ".wav")
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(bytes(24000))
        return path

    write(generic)
    job = SimpleNamespace(speak_text="右前翼受损，损伤程度百分之七十。" + action,
                          source_kind="strategy_broadcast", action_code="FRONT_WING_DAMAGE",
                          metadata={"wing_corner": corner, "wing_sides": ("front_right",),
                                    "wing_levels": {"front_right": 70}, "wing_report_sides": ("front_right",)})
    assert voice.resolve(job)[0] == "miss"
    clip = write(action)
    assert voice.resolve(job) == ("wing_corner_action", clip.resolve(), action)
    assert voice.start(job).wait(timeout=2) == 0
    assert job.metadata["race_voice_spoken"] == action and not job.metadata["wing_report_sides"]
    job.metadata.pop("wing_corner")
    assert voice.resolve(job)[0] == "wing_short"


def test_fresh_dialogue_uses_shared_player_once_and_can_be_interrupted(tmp_path, monkeypatch):
    (tmp_path / "catalog.json").write_text("{}")
    (tmp_path / "voice.json").write_text('{"python":"python"}')
    voice = RaceVoice(tmp_path, "zh", player="/usr/bin/true")
    job = SimpleNamespace(speak_text="现在轮胎状态正常。", source_kind="query_response",
                          action_code="RADIO_REPLY", metadata={})
    process = Mock(stdin=StringIO())
    launch = Mock(return_value=process)
    monkeypatch.setattr("asurada.race_voice.subprocess.Popen", launch)
    from threading import Event
    from time import monotonic, sleep

    voice.native = Mock()
    clip = voice.native.play.return_value
    clip.poll.return_value = None
    release = Event()
    path = tmp_path / "dynamic.wav"

    def render(*args):
        assert release.wait(2)
        return path

    voice.query_renderer.render = Mock(side_effect=render)
    handle = voice.start(job)
    assert voice.is_active(handle)
    voice.native.play.assert_not_called()
    release.set()
    deadline = monotonic() + 2
    while not voice.native.play.called and monotonic() < deadline:
        assert voice.is_active(handle)
        sleep(.005)
    voice.native.play.assert_called_once_with(path, caption_zh=job.speak_text)
    voice.stop(handle)
    voice.native.stop.assert_called_once_with(clip)
    assert voice.completion_error(handle) is None

    handle = voice.start(job)
    voice.stop(handle)
    assert not voice.is_active(handle)
    assert voice.native.play.call_count == 1

    voice.query_renderer.render.side_effect = RuntimeError("failed to render")
    handle = voice.start(job)
    deadline = monotonic() + 2
    while voice.is_active(handle) and monotonic() < deadline:
        sleep(.005)
    assert voice.completion_error(handle)
    assert voice.native.play.call_count == 1

    voice.native = None
    process.stdin = StringIO()
    assert voice.start(job) is process
    assert launch.call_args.args[0][-2:] == ["--play", voice.player]
