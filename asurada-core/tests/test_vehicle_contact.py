"""Realtime contact evidence, including road-surface and rewind controls."""

from types import SimpleNamespace

import pytest

from asurada.arbiter import ArbiterInput, RuleCandidate, StrategyArbiterV2
from asurada.vehicle_contact import (
    CAR_CONTACT,
    WALL_CONTACT,
    VehicleContactDetector,
    collision_pair,
    closest_racing_car,
)


def frame(step, *, surface=None, lat=0.0, force=3000.0, wing=0, epoch=0, lap=3):
    raw = dict(
        session_time_s=step * 0.1,
        result_status=2,
        pit_status_code=0,
        world_right_dir=dict(x=1.0, z=0.0),
        world_forward_dir=dict(x=0.0, z=1.0),
        local_velocity=dict(x=lat, z=80.0),
        g_force_lateral=0.0,
        g_force_vertical=0.05,
        angular_velocity=dict(y=0.1),
        wheel_vert_force=[4000.0] * 4,
        wheel_lat_force=[force] * 4,
        brake=0.0,
        throttle=1.0,
        closest_other_car_m=200.0,
        wing_damage_pct=dict(front_left=0, front_right=wing, rear=0),
        tyres_damage_pct=[3] * 4,
        floor_damage_pct=0,
        diffuser_damage_pct=0,
        sidepod_damage_pct=0,
    )
    if surface is not None:
        raw["wheel_surface_type"] = surface
    p = SimpleNamespace(
        car_index=9,
        world_position_x=2.0,
        world_position_z=step * 8.0,
        lap_distance_m=step * 8.0,
        speed_kph=288.0,
    )
    return SimpleNamespace(
        raw=raw,
        player=p,
        session_uid="race",
        session_epoch=epoch,
        track="test",
        lap_number=lap,
        source_timestamp_ms=10000 + 100 * step,
    )


@pytest.mark.parametrize(
    "veto", [None, "kerb_before", "kerb_after", "unloaded", "damage", "near_car", "gap", "rewind"]
)
def test_lateral_shock_requires_clean_continuous_window(veto):
    detector = VehicleContactDetector()
    emitted = []
    for step in range(14):
        if veto == "gap" and step in (7, 8, 9):
            continue
        state = frame(
            step,
            surface=[0] * 4,
            lat=6.0 if step >= 6 else 0.0,
            force=-3000.0 if step >= 6 else 3000.0,
            wing=86 if veto == "damage" and step >= 7 else 0,
            epoch=int(veto == "rewind" and step >= 7),
        )
        if (veto == "kerb_before" and step == 5) or (veto == "kerb_after" and step == 8):
            state.raw["wheel_surface_type"][3] = 1
        if veto == "unloaded" and step == 8:
            state.raw["wheel_vert_force"][0] = 50
        if veto == "near_car" and step == 6:
            state.raw["closest_other_car_m"] = 3
        out = detector.observe(state)
        if out and out["status"] == "recognized":
            emitted.append(out)
    if veto is None:
        assert {v["code"] for v in emitted} == {WALL_CONTACT}
        assert len({v["id"] for v in emitted}) == 1 and emitted[0]["recognized_s"] >= 1.0
    else:
        assert not emitted


def test_both_car_slots_and_repeated_notifications():
    det = VehicleContactDetector()
    for step, detail, obs, expected in [
        (0, dict(vehicle_1_idx=1, vehicle_2_idx=2), 10000, None),
        (1, dict(vehicle_1_idx=2, vehicle_2_idx=9), 10100, "recognized"),
        (2, dict(vehicle_1_idx=2, vehicle_2_idx=9), 10100, "recognized"),
        (45, dict(vehicle_1_idx=9, vehicle_2_idx=2), 14500, "same_opponent_contact"),
        (46, dict(vehicle_1_idx=9, vehicle_2_idx=7), 14600, "recognized"),
    ]:
        st = frame(step)
        st.raw.update(
            event_code="COLL", event_detail=detail, cache_quality={"Event": {"observed_at_ms": obs}}
        )
        evidence = det.observe(st)
        if expected is None:
            assert evidence is None
        else:
            assert evidence["code"] == CAR_CONTACT and evidence["status"] == expected
            assert evidence["observed_ms"] == obs
    assert collision_pair(dict(vehicle_1_idx=9, vehicle_2_idx=255), 9) is None


def test_latest_noncontact_packet_does_not_erase_player_collision():
    d = VehicleContactDetector()
    st = frame(1)
    st.raw.update(
        event_code="SPTP", recent_player_collisions=[dict(rival=4, received_ms=10000, event_id="COLL:99:4")]
    )
    assert d.observe(st)["id"] == "COLL:99:4"
    st = frame(25)
    st.raw["recent_player_collisions"] = [dict(rival=4, received_ms=10000, event_id="COLL:99:4")]
    assert d.observe(st) is None


def test_proximity_includes_lapped_cars_and_excludes_garage_slots():
    motion = dict(
        world_position=dict(x=0.0, z=0.0),
        all_cars=[
            dict(car_index=i, world_position=dict(x=x, z=0.0)) for i, x in [(9, 0.0), (3, 2.0), (5, 0.1)]
        ],
    )
    lap = dict(all_cars=[dict(car_index=3, result_status=2), dict(car_index=5, result_status=1)])
    assert closest_racing_car(motion, lap, 9) == 2.0


@pytest.mark.parametrize(
    "competing,expected",
    [
        ("ATTACK_WINDOW", CAR_CONTACT),
        ("DEFEND_WINDOW", CAR_CONTACT),
        ("LOCAL_YELLOW", "LOCAL_YELLOW"),
    ],
)
def test_confirmed_contact_precedes_routine_tactics(competing, expected):
    candidates = [
        RuleCandidate(competing, 99, competing, competing),
        RuleCandidate(CAR_CONTACT, 77, CAR_CONTACT, CAR_CONTACT),
    ]
    decision = StrategyArbiterV2().arbitrate(ArbiterInput(rule_candidates=candidates))
    assert decision.final_voice_action.code == expected
