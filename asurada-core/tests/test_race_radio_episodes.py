"""Regression cases for concurrent tyre/wing alerts and generic attack windows."""
from dataclasses import replace

from asurada.assessment import assess_domain
from asurada.models import StrategyMessage
from asurada.output import ConsoleVoiceOutput
from asurada.race_control import SC_DEPLOYED, SC_LEAVING, SC_RETURNED, SC_RETURNING
from phase3_attack_mode_regression import _decision, _state
from phase3_voice_regression import FakeSpeechBackend


def decision(code, text):
    value = _decision(code=code, detail=text, setup_method="none", commit_method="none")
    value.messages[0].title = text
    value.debug["arbiter_v2"]["output"]["final_voice_action"]["code"] = code
    return value


def make_radio(monkeypatch, tmp_path):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "0")
    monkeypatch.setenv("ASURADA_ATTACK_MODE_STATE_PATH", str(tmp_path / "mode.json"))
    return ConsoleVoiceOutput(backend=FakeSpeechBackend())


def finish(radio):
    radio.backend.complete_all()
    radio.tick()


def test_ers_low_only_repeats_after_sustained_recovery(monkeypatch, tmp_path):
    radio = make_radio(monkeypatch, tmp_path)
    state = _state(gap_ahead=2, drs_available=False)
    low = decision("ERS_LOW", "ERS 余量偏低")
    quiet = decision("NONE", "")

    def emit(seconds, charge, message=quiet):
        state.source_timestamp_ms += 100
        state.raw["session_time_s"] = seconds
        state.player.ers_pct = charge
        state.assessment = assess_domain(state)
        radio.emit(message, state=state, render=False)

    emit(1, 17, low)
    radio.backend.complete_all()
    emit(3, 12, low)  # This submission arrives on the same frame as playback completion.
    emit(5, 9, low)
    emit(6, 19)
    emit(10, 20)
    emit(11, 16, low)
    emit(12, 25)
    emit(13, None)
    emit(16, 25)
    emit(17, 16, low)
    assert len(radio.backend._handles) == 1
    emit(18, 25)
    emit(21.1, 24)
    emit(22, 17, low)
    finish(radio)
    assert [h["job"]["action_code"] for h in radio.backend._handles] == ["ERS_LOW", "ERS_LOW"]


def test_safety_car_announces_each_intervention_and_departure_once(monkeypatch, tmp_path):
    radio = make_radio(monkeypatch, tmp_path)
    state = _state(gap_ahead=2, drs_available=False)
    state.raw["result_status"] = 2

    def emit(mode, event=None, *, step_ms=100, epoch=0):
        state.source_timestamp_ms += step_ms
        state.session_epoch = epoch
        state.safety_car = mode
        state.raw.update(event_code="SCAR" if event is not None else None,
                         event_detail={"safety_car_type": 1, "event_type": event})
        state.assessment = assess_domain(state)
        controlled = mode in ("FULL", "FORMATION", "VSC")
        radio.emit(decision("SAFETY_CAR" if controlled else "NONE", "赛道管制"), state=state, render=False)
        finish(radio)

    for mode in ["NONE", "FULL", "FULL", None, "FULL"]:
        emit(mode)
    emit("FULL", epoch=1)  # Flashback into the same safety car.
    for event in (1, 1, None, 1, 2, 3):
        emit("FULL", event, epoch=1)
    emit("NONE", 3, epoch=1)
    emit("NONE", epoch=1)
    emit("FULL", epoch=1)
    emit("NONE", epoch=1)  # Missing the event packet: fall back to the status edge.
    emit("NONE", epoch=1)
    assert [(h["job"]["action_code"], h["job"]["speak_text"]) for h in radio.backend._handles] == [
        ("SAFETY_CAR", SC_DEPLOYED), (SC_LEAVING, SC_RETURNING),
        ("SAFETY_CAR", SC_DEPLOYED), (SC_LEAVING, SC_RETURNED),
    ]
    for mode in ("VSC", "VSC", "NONE", "FORMATION", "FORMATION", "NONE"):
        emit(mode, epoch=1)
    assert [h["job"]["speak_text"] for h in radio.backend._handles[4:]] == ["赛道管制", "赛道管制"]
    emit("FULL", epoch=1)
    emit("NONE", step_ms=12000, epoch=1)
    assert radio.backend._handles[-1]["job"]["speak_text"] == SC_DEPLOYED
    emit("FULL", epoch=1)
    emit("NONE", 2, step_ms=12000, epoch=1)
    assert radio.backend._handles[-1]["job"]["speak_text"] == SC_RETURNED


def test_wing_uses_wear_slot_and_new_tyre_alert_remains_available(monkeypatch, tmp_path):
    radio = make_radio(monkeypatch, tmp_path)
    state = _state(gap_ahead=2, drs_available=False)
    state.raw.update(wing_damage_pct={"front_right": 86}, session_time_s=1)
    state.assessment = assess_domain(state)
    wear = decision("TYRE_WEAR_ALERT", "轮胎磨损")
    wear.messages.append(StrategyMessage("FRONT_WING_DAMAGE", 71, "右前翼受损，可能影响转向。", ""))
    hud_only = decision("TYRE_WEAR_ALERT", "轮胎磨损")
    hud_only.messages = list(wear.messages)
    hud_only.debug["arbiter_v2"]["output"]["final_voice_action"] = None
    radio.emit(hud_only, state=state, render=False)
    assert not radio.backend._handles
    for _ in range(3):
        radio.emit(wear, state=state, render=False)
        finish(radio)
    assert [h["job"]["action_code"] for h in radio.backend._handles] == ["FRONT_WING_DAMAGE", "TYRE_WEAR_ALERT"]
    assert wear.messages[0].code == "TYRE_WEAR_ALERT"
    state.raw["wing_damage_pct"]["front_right"] = 90
    radio.emit(wear, state=state, render=False)
    assert radio.backend._handles[-1]["job"]["metadata"]["wing_levels"] == {"front_right": 90}


def test_attack_rearms_after_confirmed_closure_or_a_new_target(monkeypatch, tmp_path):
    radio = make_radio(monkeypatch, tmp_path)
    state = _state(gap_ahead=.3, drs_available=True)
    rival = replace(state.player, position=1, car_index=7)
    attack = decision("ATTACK_WINDOW", "攻击窗口")
    quiet = decision("NONE", "无策略变化")

    def emit(t, opened, target):
        state.raw["session_time_s"] = t
        state.player.drs_available = opened
        state.rivals = [replace(rival, car_index=target)] if target is not None else []
        state.assessment = assess_domain(state)
        radio.emit(attack if opened else quiet, state=state, render=False)
        finish(radio)

    emit(1, True, 7)
    emit(2.8, True, 7)
    emit(3, False, None)
    emit(4.6, True, 7)
    assert len(radio.backend._handles) == 1
    emit(5, True, 8)
    assert len(radio.backend._handles) == 2
    emit(6, False, 8)
    emit(9.1, False, 8)
    emit(10, True, 8)
    assert [h["job"]["metadata"]["front_car_index"] for h in radio.backend._handles] == [7, 8, 8]
