from dataclasses import replace

import pytest

from asurada.assessment import assess_domain
from asurada.models import StrategyDecision
from asurada.personality_runtime import PersonalityRuntime
from asurada.output import ConsoleVoiceOutput
from asurada.personality_dialogue import tv_reply_id
from asurada.speech_clock import speech_time
from asurada.tv_dialogue import tv_dialogue_line
from asurada.voice_input import VoiceInputCoordinator
from asurada.wake_word import WakeWordGate
from personality_acceptance_regression import low_load_state
from phase3_voice_input_regression import _make_turn
from phase3_voice_regression import FakeSpeechBackend


def test_ordinary_voice_turn_uses_reviewed_replies_with_humor_off(monkeypatch):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    monkeypatch.setenv("ASURADA_HUMOR_ENABLED", "0")
    state = low_load_state(stage=0)
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    # The GUI microphone is a separate process from the personality-enabled core.
    monkeypatch.delenv("ASURADA_PERSONALITY_ENABLED")
    coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=True))
    for text, expected_id in [
        ("阿斯拉达，你是谁？", "tv01-087485"),
        ("谢谢你，阿斯拉达。", "tv03-115374"),
    ]:
        turn = replace(_make_turn(text), turn_id=expected_id)
        result = coordinator.process_completed_turn(state=state, turn=turn, voice_output=output, render=False)
        job = output.backend._handles[-1]["job"]
        event = result.output_debug["output_lifecycle"]["event"]
        assert event["event_type"] == "start"
        assert event["metadata"]["tv_dialogue_id"] == expected_id
        assert job["action_code"] == "QUERY_TV_DIALOGUE"
        assert job["metadata"]["tv_dialogue_id"] == expected_id
        assert job["speak_text"] == tv_dialogue_line(expected_id).chinese
        assert not job["metadata"]["humor"]
        output.backend.complete_all()
        output.tick()


def test_social_tv_reply_keeps_relationship_context(monkeypatch):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    query = "干得漂亮。"
    for stage in (0, 2):
        result = output.emit_personality_reply(state=low_load_state(stage=stage), text=query,
                                               request_id=f"praise:{stage}")
        event = result["output_lifecycle"]["event"]
        assert event["event_type"] == ("suppress" if stage == 0 else "start")
    assert output.backend._handles[-1]["job"]["speak_text"] == tv_dialogue_line("tv16-091186").chinese


@pytest.mark.parametrize("quiet,safe", [(True, True), (False, False)])
def test_tv_reply_respects_quiet_and_driving_load(monkeypatch, quiet, safe):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    output.configure_personality({"quiet": quiet})
    result = output.emit_personality_reply(state=low_load_state(safe=safe), text="你是谁", request_id="identity")
    assert result["output_lifecycle"]["event"]["event_type"] == "suppress"
    assert not output.backend._handles


@pytest.mark.parametrize("position,session,ahead,behind,brake,wear,expected", [
    (1, "Race", None, 3, 0, 10, "start"),
    (1, "SprintRaceLike(15)", None, 3, 0, 10, "start"),
    (2, "Race", None, 3, 0, 10, "suppress"),
    (1, "QualifyingLike(13)", None, 3, 0, 10, "suppress"),
    (1, "Race", .5, 3, 0, 10, "suppress"),
    (1, "Race", None, .5, 0, 10, "suppress"),
    (1, "Race", None, None, 0, 10, "suppress"),
    (1, "Race", None, 3, .61, 10, "suppress"),
    (1, "Race", None, 3, 0, 38, "suppress"),
])
def test_identity_reply_with_live_gap_rules(monkeypatch, position, session, ahead, behind, brake, wear, expected):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = low_load_state()
    state.player.position = position
    state.player.gap_ahead_s = ahead
    state.player.gap_behind_s = behind
    state.raw.update(session_type=session, brake=brake, tyres_wear_pct=[10, 10, wear, 10])
    assess_domain(state)
    state.personality = PersonalityRuntime().observe_snapshot(state, StrategyDecision([]))
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    result = output.emit_personality_reply(state=state, text="你是谁", request_id="identity")
    event = result["output_lifecycle"]["event"]
    assert event["event_type"] == expected
    if expected == "start":
        assert event["metadata"]["tv_dialogue_id"] == "tv01-087485"


def test_compound_question_is_not_answered_with_an_isolated_tv_line():
    assert tv_reply_id("你是谁，还有我的前翼怎么样？") is None


@pytest.mark.parametrize("said, expected", [
    ("你叫什么名字呀", "tv01-087485"),
    ("阿斯拉达，你叫什么名字？", "tv01-087485"),
    ("谢谢你，阿斯拉达。", "tv03-115374"),
    ("阿斯拉达，刚才多谢啦。", "tv03-115374"),
    ("除了车的事，你也能理解吗？", None),
    ("你能理解我的梦想吗？", None),
    ("我想送她一首生日歌。", None),
    ("我拿不准要不要争冠。", None),
    ("你有什么想问我的？", None),
    ("帮我试一下话筒。", None),
    ("把你移到对手的车上去。", None),
    ("刚才换挡晚了，是你在替我换挡吗？", None),
    ("除了车以外你有什么任务？", None),
    ("我们一起去拿冠军吧！", "tv36-130957"),
    ("你可真了不起啊。", "tv16-091186"),
    ("我没说你真厉害。", None),
    ("谢谢你，前翼怎么样了？", None),
    ("我们要不要去拿冠军？", None),
])
def test_driver_cue_and_phrasings_keep_the_whole_utterance(said, expected):
    assert tv_reply_id(said) == expected


def test_voice_window_returns_table_lines_and_only_answers_its_finished_question(monkeypatch):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = low_load_state(stage=2)
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=False))

    def say(text, tag):
        turn = replace(_make_turn(text), turn_id=tag)
        return coordinator.process_completed_turn(state=state, turn=turn, voice_output=output, render=False)

    thank = say("多谢啦，阿斯拉达。", "thanks")
    assert thank.output_debug["output_lifecycle"]["event"]["speak_text"] == "我只是尽了自己的职责。"
    output.backend.complete_all()
    ask = say("我该怎么选？", "invite")
    assert ask.output_debug["output_lifecycle"]["event"]["speak_text"] == "我无法回答抽象的问题。请给出选择的标准。"
    assert output._personality_dialogue.pending_prompt() is None
    output.backend.complete_all()
    answer = say("先保住现在的位置。", "goal")
    assert answer.output_debug["output_lifecycle"]["event"]["speak_text"] == tv_dialogue_line("tv21-097213").chinese
    job = output.backend._handles[-1]["job"]
    assert job["metadata"]["tv_dialogue_prompt_id"] == "tv02-061053"
    assert job["metadata"]["tv_dialogue_use"] == "exact"
    assert output.emit_personality_reply(state=state, text="先保住现在的位置。", request_id="unprompted") == {
        "tv_follow_up": "no_pending_question",
    }


@pytest.mark.parametrize("close", ["interrupted", "expired", "new_session"])
def test_unfinished_expired_or_previous_session_question_cannot_take_an_answer(monkeypatch, close):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = low_load_state(stage=2)
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    elapsed = [100.0]
    output._personality_dialogue.clock = lambda: elapsed[0]
    output.emit_personality_reply(state=state, text="我该怎么选？", request_id="ask")
    if close == "interrupted":
        output.reserve_query_turn("driver-talks", speech_time() + 10)
    output.backend.complete_all()
    output.tick()
    if close == "expired":
        elapsed[0] += 31
    if close == "new_session":
        state = replace(state, session_uid="another-race")
    result = output.emit_personality_reply(state=state, text="先保住现在的位置。", request_id="driver-answer")
    assert result == {"tv_follow_up": "no_pending_question"}


@pytest.mark.parametrize("finished, pos, expected", [(False, 1, "suppress"), (True, 2, "suppress"), (True, 1, "start")])
def test_victory_reply_requires_an_actual_race_win(monkeypatch, finished, pos, expected):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = low_load_state(stage=2)
    state.raw["result_status"] = 3 if finished else 2
    state.player.position = pos
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    result = output.emit_personality_reply(state=state, text="这是我们一起赢的。", request_id="ours")
    event = result["output_lifecycle"]["event"]
    assert event["event_type"] == expected
    if finished and pos == 1:
        assert event["speak_text"] == tv_dialogue_line("tv37-101115").chinese
