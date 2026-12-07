import csv
from copy import deepcopy
from pathlib import Path

import pytest

from asurada.packet_snapshot import CaptureSnapshotAssembler, _next_rain_sample, _prior_sector_one_mean
from asurada.raw_projection import project_raw
from asurada.tv_vehicle_cards import vehicle_alert_words, vehicle_phrases, vehicle_query_words, vehicle_question
from tv_replay_vehicle import _frame, _traffic, replay_cases


def test_each_new_vehicle_card_and_declared_channel_reaches_a_voice_job():
    results = replay_cases()
    tsv = Path(__file__).resolve().parents[1] / "src/asurada/dialogue_assets/review_vehicle.tsv"
    with tsv.open() as src:
        expected = {r["line_id"]: set(r["channels"].split("/")) for r in csv.DictReader(src, delimiter="\t") if r["status"] == "used"}
    assert set(results) == set(expected)
    phrases = set(vehicle_phrases())
    for card, case in results.items():
        assert case["positive"] and case["negative"], (card, case)
        assert {c["channel"] for c in case["checks"]} == expected[card]
        for c in case["checks"]:
            if c["channel"] == "主动播报":
                assert (card, c["spoken"], c["japanese"]) in phrases
                assert c["action_code"] in {"TV_RACE_REPORT", "CAR_CONTACT"}


def test_lightweight_projection_uses_player_valid_historical_sectors_and_session_forecast():
    samples = [
        dict(session_type=10,time_offset_minutes=15,rain_percentage=10,weather=0),
        dict(session_type=10,time_offset_minutes=5,rain_percentage=75,weather=3),
        dict(session_type=5,time_offset_minutes=1,rain_percentage=95,weather=4),
        dict(session_type=10,time_offset_minutes=0,rain_percentage=0,weather=0),
    ]
    rain = _next_rain_sample(dict(weather_forecast_samples=samples), 10)
    rows = [dict(lap=i, lap_valid_bit_flags=bits, sector1_time_minutes=0, sector1_time_ms_part=ms)
            for i, bits, ms in ((1,15,90000),(2,15,32000),(3,2,34000),(4,1,26000),(5,15,31000))]
    hist = dict(car_index=1,lap_history_data=rows)
    assert _prior_sector_one_mean(hist, 0, 5) is None
    assert _prior_sector_one_mean(hist, 1, 3) is None
    sector = _prior_sector_one_mean(hist, 1, 5)
    assert sector == 33000 and rain == (5,75,3)
    assert project_raw(dict(tv_sector1_mean_ms=sector, tv_rain_next_10m=rain, speed_trap_fastest_speed_kph=328),
                       full_blocks=False)["tv_sector1_mean_ms"] == sector


def test_radio_edges_require_a_continuous_observed_change_and_expire():
    assembler = CaptureSnapshotAssembler()
    def observe(t, on, uid="first"):
        return assembler._tv_vehicle_edges(uid, t, engine=on, body=False, terminal=False, rain=False)
    assert observe(1, True) == {}
    assert observe(1.5, False) == {}
    assert observe(2, True) == {}
    assert observe(2.4, True) == {"engine":2}
    assert observe(2.4, True, uid="other") == {}
    assert observe(2.5, None) == {}
    assert observe(2.9, True) == {}
    assert observe(1.2, True) == {}
    assert observe(1.5, False) == {}
    assert observe(2, True) == {}
    for i in range(1, 13):
        assert "engine" in observe(2+i, True)
    assert observe(15,True) == {}
    assert observe(18,False) == {}
    assert observe(22,True) == {}


@pytest.mark.parametrize("change", ["garage", "low_speed", "corner", "equal", "near_braking", "different_lap"])
def test_pursuit_report_never_confuses_other_operating_conditions(change):
    state = _traffic(rear=True)
    assert vehicle_alert_words(state, "NONE", "")["tv_dialogue_id"] == "tv18-114467"
    assert not vehicle_alert_words(state, "SAFETY_CAR", "安全车")
    if change == "garage":
        state.rivals[0].pit_status = "IN_PIT_AREA"
    elif change == "low_speed":
        state.player.speed_kph = 12
    elif change == "corner":
        state.raw["steer"] = -.55
    elif change == "equal":
        state.rivals[0].speed_kph = state.player.speed_kph
    elif change == "near_braking":
        state.player.lap_distance_m = 2970
        state.rivals[0].lap_distance_m = 2930
    else:
        state.rivals[0].lap -= 1
    assert vehicle_alert_words(state, "NONE", "") is None


@pytest.mark.parametrize("question", [
    "超车模式开了吗", "替我打开超车模式", "DRS收起来了吗", "前翼受损了吗",
    "二三挡坏了吗", "齿轮磨损怎么样", "储能电池充满了吗", "赛道调校赛车是为了什么",
    "当前的遥测数据读取完了吗", "两车走不同路线出弯合流有什么风险",
    "撞车以后先查什么", "底板损伤率多少", "车身哪些部位损坏了", "提前收油有什么用",
    "为什么坚持保护这台车", "你为什么不肯换到新车上", "轮胎和油箱各剩百分之多少", "离第一名差多远",
])
def test_f1_readings_do_not_substitute_for_unrelated_anime_scenes(question):
    state = _frame(ers_deploy_mode=3, ers_store_energy=4_000_000, gearbox_damage_pct=52,
                   floor_damage_pct=43, wing_damage_pct=dict(front_left=22, front_right=0, rear=0))
    assert not vehicle_question(question)
    assert vehicle_query_words(state, question) is None


def test_risk_of_contesting_a_corner_requires_a_rival_at_the_same_corner():
    state = _traffic()
    state.rivals[0].lap_distance_m = state.player.lap_distance_m + 20
    query = "跟前车并排进弯会碰到吗"
    assert vehicle_query_words(state, query) is None
    state.player.lap_distance_m, state.rivals[0].lap_distance_m = 350, 370
    assert vehicle_query_words(state, query)["tv_dialogue_id"] == "tv33-113539"
    state.rivals[0].lap += 1
    assert vehicle_query_words(state, query) is None


def test_current_contact_damage_reply_reports_part_or_clear():
    question = "刚才碰了一下，车有事吗？"
    state = _frame(wing_damage_pct=dict(front_left=0, front_right=30, rear=0))
    assert vehicle_query_words(state, question)["tv_dialogue_zh"] == "检查各部位的损伤。右前翼损伤 30%。"
    state.raw["wing_damage_pct"]["front_right"] = 0
    assert vehicle_query_words(state, question)["tv_dialogue_zh"] == "损伤检查结束。未发现受损。"
    state.raw.pop("brakes_damage_pct")
    assert vehicle_query_words(state, question) is None


def test_decoded_race_packets_project_new_observations_across_complete_frames():
    from asurada.pdu_decoder import F125PacketDecoder
    from personality_acceptance_regression import capture_rows

    decoder, assembler = F125PacketDecoder(), CaptureSnapshotAssembler()
    snapshots = []
    for packet in capture_rows():
        envelope = decoder.decode_raw(packet)
        data = envelope.payload["body"]
        tick = envelope.payload["header"]["session_time_s"]
        if envelope.kind == "Session":
            data["weather_forecast_samples"] = [
                dict(session_type=10, time_offset_minutes=5, weather=3, rain_percentage=80),
            ]
        if envelope.kind == "CarDamage":
            data["engine_damage_pct"] = 72 if tick >= 11 else 0
        if envelope.kind == "CarStatus":
            data["anti_lock_brakes"] = True
        if envelope.kind == "LapData":
            data["speed_trap_fastest_speed_kph"] = 322.25
        snapshot = assembler.push(envelope)
        if snapshot:
            snapshots.append(snapshot["raw"])
    assert snapshots
    assert all(tuple(raw["tv_rain_next_10m"]) == (5,80,3) for raw in snapshots)
    assert all(raw["speed_trap_fastest_speed_kph"] == 322.25 and raw["anti_lock_brakes"] is True for raw in snapshots)
    assert any("engine" in raw["tv_vehicle_edges"] for raw in snapshots)


def test_one_frame_can_offer_all_independently_supported_alerts():
    from asurada.tv_vehicle_cards import vehicle_idle_reports

    state = _traffic(rear=True)
    state.raw.update(engine_damage_pct=70, tv_rain_next_10m=[5,80,3],
                     tv_vehicle_edges={"rain":100, "engine":100})
    reports = [words["tv_dialogue_id"] for words in vehicle_idle_reports(state)]
    assert reports == ["tv03-092973", "tv18-114467"]


@pytest.mark.parametrize("changed", (False, True))
def test_shared_microphone_reply_rechecks_value_before_it_starts(monkeypatch, changed):
    import time
    from dataclasses import replace
    from tempfile import TemporaryDirectory

    from asurada.live_dashboard_feed import LatestSnapshotWriter
    from asurada.models import StrategyDecision
    from asurada.output import ConsoleVoiceOutput
    from asurada.speech_client import SharedSpeechClient
    from asurada.speech_service import SpeechService
    from asurada.voice_input import VoiceInputCoordinator
    from asurada.wake_word import WakeWordGate
    from phase3_voice_input_regression import _make_turn
    from phase3_voice_regression import FakeSpeechBackend

    monkeypatch.setenv("ASURADA_PERSONALITY_ENABLED", "1")
    question = "离第一名差多少"
    state = _frame(official_delta_to_race_leader_s=31.2)
    backend = FakeSpeechBackend()
    coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=True), enable_llm_sidecar=False)
    with TemporaryDirectory(dir="/tmp", prefix="tv-vehicle-") as directory:
        writer = LatestSnapshotWriter(Path(directory))
        writer.append(state, StrategyDecision([]))
        service = SpeechService(Path(directory) / "radio.sock", output=ConsoleVoiceOutput(backend=backend),
                                session_source=writer.path).start()
        try:
            client = SharedSpeechClient(service.path)
            # A real unrelated shared-service utterance owns the output device
            # while the voice turn is composed, bound, transported and queued.
            first = client.emit_query_response(state=state, query_kind="fuel_status")
            assert first["output_lifecycle"]["event"]["event_type"] == "start"
            turn = replace(_make_turn("阿斯拉达，" + question + "？"), turn_id="mic-leader-gap",
                           started_at_ms=state.source_timestamp_ms-350, ended_at_ms=state.source_timestamp_ms)
            completed = coordinator.process_completed_turn(state=state, turn=turn, voice_output=client, render=False)
            queued = completed.output_debug["output_lifecycle"]["event"]
            assert queued["event_type"] == "enqueue"
            assert queued["metadata"]["tv_dialogue_id"] == "tv11-062745"
            assert queued["speak_text"] == "目前差31.2秒。"

            latest = deepcopy(state)
            latest.source_timestamp_ms = int(time.time()*1000)
            if changed:
                latest.raw["official_delta_to_race_leader_s"] = 32.6
            writer.append(latest, StrategyDecision([]))
            # The alternative is still the same TV card, so checking its ID
            # alone would have allowed an obsolete 31.2-second reading to play.
            supported = vehicle_query_words(latest, question)
            assert supported["tv_dialogue_id"] == "tv11-062745"
            assert supported["tv_dialogue_zh"] == ("目前差32.6秒。" if changed else "目前差31.2秒。")
            backend.complete_all()
            deadline = time.monotonic() + 1.
            while time.monotonic() < deadline:
                suppressed = any(evt["event"].get("metadata", {}).get("reason") == "delivery_no_longer_applicable"
                                 for evt in service.driver.events)
                if len(backend._handles) == 2 or suppressed:
                    break
                time.sleep(.005)
            if changed:
                assert suppressed and len(backend._handles) == 1
            else:
                actual = backend._handles[1]["job"]
                assert actual["metadata"]["tv_dialogue_id"] == "tv11-062745"
                assert actual["speak_text"] == "目前差31.2秒。"
                assert actual["metadata"]["tv_dialogue_ja"] == "現在、31.2秒の差。"
            assert service.driver.last_error is None
        finally:
            assert service.close()
