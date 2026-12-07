from math import cos, radians, sin, tanh

import pytest

from asurada.attack_apex import ApexReview, Frame, assess_pair
from test_attack_tactics import race


def corner(ahead, lateral):
    frames = []
    for d in range(10, 91, 2):
        angle = radians((d-50)*.4)
        rival = (float(-ahead), lateral, True, d, 0., "A")
        frames.append(Frame(d/20, d, (cos(angle), sin(angle)), {5: rival}))
    return frames


@pytest.mark.parametrize("ahead,lateral,side,estimate", [
    (8., -2.5, "inside", "supported"), (-12., -2.5, "inside", "not_supported"),
    (0., -2.5, "inside", "uncertain"), (6., 2.5, "outside", "supported"),
    (-6., 2.5, "outside", "not_supported"), (1.0, 2.5, "outside", "uncertain")])
def test_geometry_is_separate_for_inside_and_outside(ahead, lateral, side, estimate):
    frames = corner(ahead, lateral)
    result = assess_pair(frames, [f.distance for f in frames], 50, 10, 5)
    assert result[:2] == (side, estimate) and len(result[2]) == 3


def test_missing_target_does_not_turn_a_measurement_for_another_car_into_entitlement():
    frames = corner(9., -2.)
    frames[len(frames)//2].rivals.clear()
    side, estimate, points = assess_pair(frames, [f.distance for f in frames], 50, 10, 5)
    assert estimate == "line_or_turn_ambiguous" and points[1]["side"] == "unknown"


def test_telemetry_review_resets_on_rewind_and_ignores_penalty_fields():
    state = race()
    state.raw.update(tyre_rule_settings={"formula": 0, "session_type": 16}, session_time_s=5.)
    detector = ApexReview()
    assert detector.observe(state) == [] and len(detector.frames) == 1
    state.raw.update(session_time_s=5.12, event_code="PENA", event_detail={"vehicle_idx": 9})
    state.player.lap_distance_m += 5
    assert detector.observe(state) == [] and len(detector.frames) == 2
    state.session_epoch += 1
    state.raw["session_time_s"] = 4.5
    assert detector.observe(state) == [] and len(detector.frames) == 1
    state.raw["marshal_zone_flag"] = 3
    assert detector.observe(state) == [] and not detector.frames


@pytest.mark.parametrize("line_changes,expected", [(False, "not_supported"), (True, "uncertain")])
def test_conclusion_depends_on_the_apex_location_uncertainty(monkeypatch, line_changes, expected):
    monkeypatch.setattr("asurada.attack_apex.corner_windows", lambda track: (("test", 80., 22.),))
    detector, state = ApexReview(), race()
    state.raw.update(tyre_rule_settings={"formula": 0, "session_type": 16})
    x, z, reviews = 100., 100., []
    for d in range(6, 120, 2):
        angle = radians(23. * tanh((d-80.)/20.))
        hx, hz = cos(angle), sin(angle)
        x, z = x + 2*hx, z + 2*hz
        lateral = 2.8 if line_changes and d >= 94 else -2.8
        state.raw.update(world_forward_dir={"x": hx, "z": hz}, session_time_s=d/25.)
        state.player.world_position_x, state.player.world_position_z = x, z
        rival = state.rivals[0]
        rival.world_position_x, rival.world_position_z = x+14*hx-lateral*hz, z+14*hz+lateral*hx
        state.player.lap_distance_m, rival.lap_distance_m = d, d+14
        reviews.extend(detector.observe(state))
    assert len(reviews) == 1
    assert reviews[0]["two_proxy_estimate"] == "not_supported"
    assert reviews[0]["position_conclusion"] == expected
