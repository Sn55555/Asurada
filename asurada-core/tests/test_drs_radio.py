from copy import deepcopy
from dataclasses import replace

import pytest

from asurada.decode import decode_snapshot
from asurada.drs_radio import drs_position_phrases
from asurada.packet_snapshot import CaptureSnapshotAssembler
from asurada.pdu_decoder import F125PacketDecoder
from asurada.speech_applicability import validate_query_applicability
from personality_acceptance_regression import capture_rows, low_load_state
from tv_replay_driving import _ask


@pytest.mark.parametrize("question, kind, answer", [
    ("DRS打开了吗", "DRS_POSITION", "本车 DRS 已关闭。"),
    ("本车尾翼收起来了吗", "DRS_POSITION", "本车 DRS 已关闭。"),
    ("现在能开DRS吗", "DRS_STATUS", "本车获准使用 DRS。"),
    ("DRS是不是坏了", "DRS_FAULT_STATUS", "本车未报告 DRS 故障。"),
    ("前车DRS关了吗", "DRS_POSITION", "前车 DRS 已打开。"),
    ("前车能开DRS吗", "FRONT_RIVAL_DRS_STATUS", "前车目前未获准使用 DRS。"),
    ("后车DRS打开了吗", "DRS_POSITION", "后车 DRS 翼片位置未知。"),
    ("后车DRS是不是坏了", "DRS_FAULT_STATUS", "后车 DRS 故障状态未知。"),
    ("对手的尾翼收起来了吗", "DRS_POSITION", "你指前车还是后车？"),
])
def test_driver_turn_answers_the_specific_drs_reading(question, kind, answer):
    state = low_load_state(kind=None)
    front = replace(state.player, position=state.player.position - 1, car_index=11, name="Front")
    rear = replace(state.player, position=state.player.position + 1, car_index=12, name="Rear")
    state.rivals = [front, rear]
    state.raw.update(drs_open=False, forecast_drs_allowed=True, drs_fault=False,
                     forecast_rival_resources={"11":{"drs_allowed":False}},
                     rival_drs_open={"11":True}, rival_drs_fault={"11":False})
    job = _ask(state, question, "instrument")
    assert job["action_code"] == "QUERY_" + kind
    assert job["speak_text"] == answer
    assert not job["metadata"].get("tv_dialogue_id")
    assert any(zh == answer and ja for _, zh, ja in drs_position_phrases())


def test_drs_fault_does_not_establish_wing_position():
    state = low_load_state(kind=None)
    state.player.drs_available = True
    state.raw.update(forecast_drs_allowed=True, drs_fault=True)
    assert _ask(state, "DRS打开了吗", "missing")["speak_text"] == "本车 DRS 翼片位置未知。"
    assert "故障" in _ask(state, "现在能开DRS吗", "fault")["speak_text"]
    state.raw["drs_open"] = True
    assert _ask(state, "DRS打开了吗", "stuck")["speak_text"] == "本车 DRS 已打开。"


def test_drs_position_uses_only_explicit_boolean_packet_readings():
    state = low_load_state(kind=None)
    state.player.drs_available = True
    state.raw.update(forecast_drs_allowed=None, drs_fault=None, drs_open="false")
    for question in ("现在能开DRS吗", "DRS打开了吗", "DRS是不是坏了"):
        assert "未知" in _ask(state, question, "unknown")["speak_text"]


def test_queued_drs_answer_expires_when_the_flap_closes():
    state = low_load_state(kind=None)
    state.raw.update(drs_open=True, forecast_drs_allowed=True)
    current = deepcopy(state)
    current.raw["drs_open"] = False
    params = {"bundle":{"structured_query":{"query_kind":"drs_position","metadata":{"query_text":"DRS打开了吗"}}}}
    with pytest.raises(ValueError, match="speech_answer_facts_changed"):
        validate_query_applicability("emit_voice_query_bundle", params, state, current,
                                     wall_clock=lambda: state.source_timestamp_ms / 1000)


def test_packet_assembler_preserves_distinct_player_and_observed_rival_readings():
    decoder, assembler = F125PacketDecoder(), CaptureSnapshotAssembler()
    emitted = []
    for packet in capture_rows():
        env = decoder.decode_raw(packet)
        data = env.payload["body"]
        if env.kind == "CarTelemetry":
            data["drs"] = False
            for car in data["all_cars"]:
                car["drs"] = car["car_index"] % 2 == 0
        if env.kind == "CarStatus":
            data["drs_allowed"] = True
        if env.kind == "CarDamage":
            data["drs_fault"] = False
            for car in data["all_cars"]:
                car["drs_fault"] = car["car_index"] % 2 != 0
        snapshot = assembler.push(env)
        if snapshot:
            emitted.append(decode_snapshot(snapshot))
    assert emitted
    for state in emitted:
        assert state.raw["drs_open"] is False and state.raw["forecast_drs_allowed"] is True
        assert state.raw["drs_fault"] is False
        for rival in state.rivals:
            assert state.raw["rival_drs_open"][str(rival.car_index)] is (rival.car_index % 2 == 0)
            assert state.raw["rival_drs_fault"][str(rival.car_index)] is (rival.car_index % 2 != 0)


def test_omitted_subject_in_followup_requires_recent_local_drs_question():
    from tv_replay_social import RadioFixture

    radio = RadioFixture()
    try:
        radio.state.raw["source_timestamp_ms"] = radio.state.source_timestamp_ms
        radio.state.raw["drs_open"] = True
        assert radio.say("本车DRS打开了吗")["speak_text"] == "本车 DRS 已打开。"
        radio.finish()
        radio.state.raw["drs_open"] = False
        assert radio.say("那收起来了吗")["speak_text"] == "本车 DRS 已关闭。"
        radio.finish()
        radio.state.source_timestamp_ms += 18000
        radio.state.raw["source_timestamp_ms"] = radio.state.source_timestamp_ms
        assert radio.say("收起来了吗").get("action_code") != "QUERY_DRS_POSITION"
    finally:
        radio.output.shutdown()
