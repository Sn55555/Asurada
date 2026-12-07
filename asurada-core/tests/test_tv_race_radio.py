from dataclasses import replace

import pytest

from asurada.models import StrategyDecision
from asurada.output import ConsoleVoiceOutput
from asurada.tv_dialogue import tv_dialogue_line
from asurada.tv_race_radio import GRID_START_CONTACT
from asurada.wheel_telemetry import tyre_alert
from personality_acceptance_regression import low_load_state
import personality_pit_advice_regression as pit_replay
from phase3_voice_regression import FakeSpeechBackend, make_state, make_strategy_decision


@pytest.mark.parametrize("opportunity,line_id", [
    ("fastest_lap", "tv03-104033"),
    ("minor_offtrack", "tv28-031734"),
])
def test_player_event_reads_telemetry_matched_tv_line(monkeypatch, opportunity, line_id):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    state = low_load_state(kind=opportunity)
    event = output.emit(StrategyDecision([]), state=state, render=False)["event"]
    assert event["event_type"] == "start"
    assert event["metadata"]["tv_dialogue_id"] == line_id
    source = tv_dialogue_line(line_id)
    if opportunity == "fastest_lap":
        assert event["speak_text"] == source.chinese.split("。", 1)[1]
    else:
        assert event["speak_text"] == "刚才跑宽了。" + source.chinese

    busy = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    event = busy.emit(StrategyDecision([]), state=low_load_state(kind=opportunity, safe=False), render=False)["event"]
    assert event["event_type"] == "idle"


def test_pit_followup_uses_tv_instruction_only_inside_the_first_stop_window(monkeypatch):
    make_frame = pit_replay.make_frame

    def first_stop_window(row):
        state = make_frame(row)
        state.raw["shadow_session"] = {"ideal": state.lap_number, "latest": state.lap_number + 1}
        return state

    ordinary, _, _ = pit_replay.run_case(0)
    monkeypatch.setattr(pit_replay, "make_frame", first_stop_window)
    matched, _, _ = pit_replay.run_case(0)
    code = "PERSONALITY_PIT_INSIST"
    assert [e["text"] for e in matched if e["code"] == code] == [
        "轮胎磨损还是偏高。" + tv_dialogue_line("tv23-069262").chinese,
    ]
    assert [e["text"] for e in ordinary if e["code"] == code] == ["轮胎磨损偏高。还是建议进站。"]


def test_grid_caution_plays_once_at_first_light_and_stops_before_launch(monkeypatch):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = make_state()
    state.lap_number = 1
    state.player = replace(state.player, speed_kph=0, lap=1)
    state.rivals = [replace(state.player, car_index=10, position=state.player.position + 1, pit_status="NONE")]
    state.raw.update(event_code="STLG", event_detail={"num_lights": 1}, pit_status_code=0,
                     result_status=2, session_type="Race")
    decision = make_strategy_decision(state=state, code="NONE", title="无策略变化", detail="", priority=0)
    decision.debug["arbiter_v2"]["output"]["final_voice_action"]["code"] = "NONE"
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    event = output.emit(decision, state=state, render=False)["event"]
    assert event["action_code"] == GRID_START_CONTACT
    assert event["speak_text"] == tv_dialogue_line("tv18-059462").chinese
    output.emit(decision, state=state, render=False)
    state.raw["event_detail"]["num_lights"] = 5
    output.emit(decision, state=state, render=False)
    assert len(output.backend._handles) == 1
    assert output.backend._handles[0]["active"]
    late = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    assert late.emit(decision, state=state, render=False)["event"]["event_type"] == "idle"
    state.raw["event_code"] = "LGOT"
    output.emit(decision, state=state, render=False)
    assert not output.backend._handles[0]["active"]


def test_completed_wear_report_releases_radio_while_wear_stays_on_hud():
    state = make_state()
    state.raw.update(tyres_wear_pct=[42, 22, 19, 20], tyres_damage_pct=[42, 22, 19, 20])
    code, title = tyre_alert(state.raw["tyres_damage_pct"], state.raw["tyres_wear_pct"])
    wear = make_strategy_decision(state=state, code=code, priority=40, title=title, detail="")
    action = wear.debug["arbiter_v2"]["output"]["final_voice_action"]
    action.update(code=code, speak_text=title)
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    try:
        assert output.emit(wear, state=state, render=False)["event"]["action_code"] == code
        assert not output._radio_slot_available(wear, action)
        output.backend.complete_all()
        output.tick()
        assert output._radio_slot_available(wear, action)
        assert not output._radio_slot_available(wear, dict(action, interrupt=True))
        wear.messages.append(replace(wear.messages[0], code="LOCAL_YELLOW"))
        assert not output._radio_slot_available(wear, action)
    finally:
        output.shutdown()
