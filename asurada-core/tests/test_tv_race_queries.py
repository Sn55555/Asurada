from dataclasses import replace
from copy import deepcopy
from types import SimpleNamespace

import pytest

from asurada.capabilities.resources import _handle_tyre_status
from asurada.output import ConsoleVoiceOutput
from asurada.tv_dialogue import tv_dialogue_line
from asurada.tv_race_queries import race_query_words
from asurada.speech_applicability import validate_query_applicability
from asurada.voice_input import VoiceInputCoordinator
from asurada.wake_word import WakeWordGate
from personality_acceptance_regression import low_load_state
from phase3_voice_input_regression import _make_turn
from phase3_voice_regression import FakeSpeechBackend


def race_state():
    state = low_load_state()
    state.raw.update(
        fuel_in_tank=2.75, fuel_capacity=50, fuel_laps_remaining_source="unknown",
        tyres_wear_pct=[1.5] * 4, tyres_damage_pct=[0] * 4, tyre_blisters_pct=[0] * 4,
        brakes_damage_pct=[0] * 4, floor_damage_pct=0, diffuser_damage_pct=0,
        sidepod_damage_pct=0, gearbox_damage_pct=0, engine_damage_pct=0,
        wing_damage_pct=dict(front_left=0, front_right=0, rear=0),
        engine_components_damage_pct=dict(mguh=0, energy_store=0, control_electronics=0, ice=0, mguk=0, turbo_charger=0),
        engine_blown=False, engine_seized=False, drs_fault=False, ers_fault=False,
    )
    state.player.tyre.wear_pct = 1.5
    state.player.position = 4
    state.player.gap_ahead_s = 1.276
    state.player.gap_confidence_ahead = "high"
    state.player.gap_source_ahead = "official_lapdata_adjacent"
    return state


def test_tyre_status_reports_silverstone_worst_wheel_before_average():
    state = race_state()
    state.raw["tyres_wear_pct"] = [19, 15, 31, 17]
    state.player.tyre.compound = "C4"
    state.player.tyre.age_laps = 8
    state.player.tyre.wear_pct = 20.5
    answer, _ = _handle_tyre_status(state=state, query_kind="tyre_status")
    assert answer == "左前轮磨损最高，31.0%。四轮平均磨损 20.5%，这套 C4 已跑 8 圈。"
    words = race_query_words(state, "tyre_status", "现在轮胎怎么样")
    assert words["tv_dialogue_zh"].startswith(answer)
    assert words["tv_dialogue_ja"].startswith("左フロントの摩耗が最大で31.0%。4輪の平均摩耗率は20.5%")
    state.raw["tyres_wear_pct"] = [19, None, 31, 17]
    partial, _ = _handle_tyre_status(state=state, query_kind="tyre_status")
    assert "分轮磨损读数不全" in partial and "最高" not in partial


def test_racing_questions_reach_table_via_ordinary_voice_turns(monkeypatch):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = race_state()
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=True))
    cases = [
        ("燃油够跑吗", "tv28-068915", "凭现有数据还无法判断。", "excerpt"),
        ("我现在排第几", "tv07-091524", "第4名。", "telemetry"),
        ("前车差多少秒", "tv36-080295", "1.276 秒。", "telemetry"),
        ("现在轮胎怎么样", "tv07-108257", "四轮磨损相同。四轮平均磨损 1.5%，这套 Medium 已跑 5 圈。轮胎没有损伤。", "telemetry"),
        ("车有受损吗", "tv02-123043", tv_dialogue_line("tv02-123043").chinese, "exact"),
    ]
    for index, (question, line_id, text, usage) in enumerate(cases):
        turn = replace(_make_turn("阿斯拉达，" + question + "？"), turn_id=f"turn:race:{index}")
        result = coordinator.process_completed_turn(state=state, turn=turn, voice_output=output, render=False)
        job = output.backend._handles[-1]["job"]
        assert result.output_debug["output_lifecycle"]["event"]["event_type"] == "start"
        assert job["speak_text"] == job["metadata"]["tv_dialogue_zh"] == text
        assert job["metadata"]["tv_dialogue_id"] == line_id
        turns = result.output_debug["output_lifecycle"]["event"]["metadata"]["tv_source_turns"]
        assert [(t["speaker"], t["ja"], t["zh"]) for t in turns] == [
            (t.speaker, t.japanese, t.chinese) for t in tv_dialogue_line(line_id).turns]
        assert sum(t["anchor"] for t in turns) == 1
        assert job["metadata"]["tv_dialogue_use"] == usage
        output.backend.complete_all()
        output.tick()
    output.shutdown()


@pytest.mark.parametrize("field,value", [
    ("drs_fault", True), ("ers_fault", None), ("brakes_damage_pct", [0, 0, 0]),
    ("engine_components_damage_pct", {}), ("gearbox_damage_pct", 1),
    ("tyre_blisters_pct", [0, 0, 1, 0]), ("tyres_damage_pct", [None, 0, 0, 0]),
])
def test_partial_readings_or_fault_cannot_give_a_whole_car_all_clear(field, value):
    state = race_state()
    state.raw[field] = value
    assert race_query_words(state, "damage_status", "车损怎么样") is None


def test_source_line_never_overrides_other_facts_or_requests():
    state = race_state()
    state.raw["fuel_in_tank"] = 0
    assert race_query_words(state, "fuel_status", "燃油够跑吗") is None
    assert race_query_words(state, "fuel_status", "还剩多少油") is None
    assert race_query_words(state, "damage_status", "为什么总是撞坏前翼") is None
    assert race_query_words(state, "tyre_status", "轮胎受损以后该怎么开") is None
    assert race_query_words(state, "front_gap", "前车差几秒才该进站") is None
    state.raw["tyres_damage_pct"] = [0, 4, 0, 0]
    assert race_query_words(state, "tyre_status", "现在轮胎怎么样") is None
    state.player.gap_confidence_ahead = "medium"
    assert race_query_words(state, "front_gap", "前车差多少秒") is None
    state.player.gap_confidence_ahead = "high"
    assert race_query_words(state, "front_gap", "与前车差多少才有DRS") is None
    state.raw["timing_mode"] = "time_trial"
    assert race_query_words(state, "race_position", "我第几") is None


@pytest.mark.parametrize("question,limit,expected", [
    ("维修区通道为什么要减速", None, "维修区里有人作业，赛车经过时必须限速。"),
    ("为什么进维修区要减速", 80, "为了保护维修人员。本场维修区限速每小时 80 公里。"),
    ("维修区限速多少", 60, "本场维修区限速每小时 60 公里。"),
    ("维修区限速多少", 0, "还没有收到本场的维修区限速。"),
])
def test_pit_speed_rule_answers_the_question_without_a_tv_card(monkeypatch, question, limit, expected):
    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    state = race_state()
    state.raw.update(pit_status_code=1, pit_lane_timer_active=True, pit_speed_limit_kph=limit)
    coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=False), enable_llm_sidecar=False)
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    try:
        coordinator.process_completed_turn(state=state, turn=_make_turn(question), voice_output=output, render=False)
        job = output.backend._handles[-1]["job"]
        assert job["speak_text"] == expected
        assert "tv_dialogue_id" not in job["metadata"]
    finally:
        output.shutdown()


def test_shared_player_rechecks_table_answer_when_a_damage_reading_disappears():
    before = race_state()
    after = deepcopy(before)
    question = "车有受损吗？"
    bound = race_query_words(before, "damage_status", question)
    assert bound["tv_dialogue_id"] == "tv02-123043"
    job = SimpleNamespace(metadata=bound)
    params = {"bundle": {"structured_query": {"query_kind": "damage_status"},
                         "input_event": {"query_text": question}}}
    after.raw.pop("drs_fault")
    with pytest.raises(ValueError, match="speech_tv_answer_no_longer_supported"):
        validate_query_applicability("emit_voice_query_bundle", params, before, after,
                                     wall_clock=lambda: before.source_timestamp_ms / 1000, job=job)


@pytest.mark.parametrize("question,code,phrase", [
    ("什么时候进站呢", "QUERY_PIT_TIMING", "建议第11圈进站。进站窗口是第11到第13圈。"),
    ("候车", "QUERY_REAR_GAP", "秒"),
    ("进站状态怎么样", "QUERY_PIT_STATUS", "进站流程"),
])
def test_race_transcripts_for_stop_timing_and_rear_gap(monkeypatch, tmp_path, question, code, phrase):
    import json
    from asurada.capabilities import pit
    monkeypatch.setattr(pit, "RUNTIME_ROOT", tmp_path)
    state = race_state()
    state.lap_number, state.total_laps = 9, 52
    state.player.gap_behind_s = 4.011
    row = dict(session_uid=state.session_uid, session_epoch=state.session_epoch, track=state.track,
               source_timestamp_ms=state.source_timestamp_ms, lap_number=9, raw=state.raw,
               debug={"long_horizon_strategy": dict(enabled=True, recommended_pit_lap=11,
                      pit_window_start_lap=11, pit_window_end_lap=13)})
    (tmp_path / "session_log.jsonl").write_text(json.dumps(row) + "\n")
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    result = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=False)).process_completed_turn(
        state=state, turn=_make_turn(question), voice_output=output, render=False)
    event = result.output_debug["output_lifecycle"]["event"]
    assert event["event_type"] == "start"
    job = output.backend._handles[-1]["job"]
    assert job["action_code"] == code and phrase in job["speak_text"]
    state.session_epoch += 1
    assert pit._recent_pit_plan(state) == {}
