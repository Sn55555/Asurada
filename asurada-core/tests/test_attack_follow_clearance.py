from dataclasses import replace
from types import SimpleNamespace

import pytest

from asurada.attack_tactics import AttackTactics, BrakeSample, DriverBrakingHistory, Sample, select_method
from asurada.track_model import load_track_profile


@pytest.mark.parametrize("zone,forecast", [("apex_rotation", False), ("straight", True)])
@pytest.mark.parametrize("lead,expected", [
    (4.04, "pressure_build"), (4.0, None), (0.45, None),
])
def test_following_advice_ends_at_first_possible_overlap(zone, forecast, lead, expected):
    first = Sample(0., lead + 2, None, None, zone, .4, 0.)
    samples = [first, replace(first, time=1., lead=lead)]
    method, reason = select_method(samples, zone, 2., 8., forecast, False, False)
    assert method == expected
    if method is None:
        assert reason == "too_close_for_following"


def test_measured_inside_line_remains_available_at_short_longitudinal_distance():
    first = Sample(0., 7., -2., (1., 0.), "braking_entry", 0., .45)
    last = replace(first, time=1., lead=3., heading=(.97, .24))
    assert select_method([first, last], last.zone, 4., 13., False, False, True) == (
        "inside_outbrake", "inside_and_gaining_under_braking",
    )


def brake_approach(history, profile, lap, start, *, gap=0.):
    for i in range(12):
        pedal = .8 if i else 0.
        now = lap * 80. + .1 * i + (gap if i else 0.)
        history.observe(profile, BrakeSample(lap, now, start + 8 * i, 300. - 3 * i, pedal, round(now * 1000)))


def test_braking_reference_uses_only_two_recent_consistent_visits_to_this_corner():
    profile = load_track_profile("Catalunya")
    first, second = profile.braking_zones[:2]
    history = DriverBrakingHistory()
    brake_approach(history, profile, 1, 699.)
    assert history.reference(first, 2) is None
    brake_approach(history, profile, 2, 701.)
    assert history.reference(first, 3) == (699., [1, 2])
    assert history.reference(second, 3) is None
    assert history.reference(first, 2) is None
    assert history.reference(first, 4) is None
    brake_approach(history, profile, 3, 670.)
    assert history.reference(first, 4) is None


@pytest.mark.parametrize("start,gap", [(700., .7), (620., 0.)])
def test_incomplete_or_unmapped_brake_application_cannot_supply_a_reference(start, gap):
    profile = load_track_profile("Catalunya")
    history = DriverBrakingHistory()
    brake_approach(history, profile, 1, 699.)
    brake_approach(history, profile, 2, start, gap=gap)
    assert history.reference(profile.braking_zones[0], 3) is None


def test_brake_tap_that_ends_before_the_corner_is_not_learned():
    profile = load_track_profile("Catalunya")
    history = DriverBrakingHistory()
    for lap in (1, 2):
        for i, pedal in enumerate((0., .7, .7, 0., 0., 0.)):
            now = lap * 80 + i * .1
            history.observe(profile, BrakeSample(lap, now, 699. + i * 8, 300. - 3 * i, pedal, round(now * 1000)))
    assert history.reference(profile.braking_zones[0], 3) is None


def test_single_braked_sample_on_the_gate_is_not_a_sustained_application():
    profile = load_track_profile("Catalunya")
    history = DriverBrakingHistory()
    for lap in (1, 2):
        for elapsed, station, speed, pedal in [(0., 720., 300., 0.), (.2, 735., 285., .9), (.3, 743., 276., 0.)]:
            now = lap * 80 + elapsed
            history.observe(profile, BrakeSample(lap, now, station, speed, pedal, round(now * 1000)))
    assert history.reference(profile.braking_zones[0], 3) is None


@pytest.mark.parametrize("update", ["yellow", "invalid_lap", "pit", "paused", "rewind", "session", "weather"])
def test_context_changes_discard_previous_brake_references(update):
    profile = load_track_profile("Catalunya")
    tactics = AttackTactics()
    raw = dict(session_time_s=162., brake=0., result_status=2, pit_status_code=0, marshal_zone_flag=0)
    state = SimpleNamespace(player=SimpleNamespace(lap=2, lap_distance_m=900., speed_kph=280.),
                            raw=raw, rivals=[], track="Catalunya", weather="Clear", session_uid="race",
                            session_epoch=0, safety_car="NONE")
    tactics.observe(state, True, None)
    for lap in (1, 2):
        brake_approach(tactics.braking_history, profile, lap, 699.)
    assert tactics.braking_history.reference(profile.braking_zones[0], 3)
    raw.update(session_time_s=162.1)
    if update == "rewind":
        raw["session_time_s"] = 140.
    elif update == "session":
        state.session_uid = "new"
    elif update == "weather":
        state.weather = "Rain"
    else:
        key, value = {"yellow": ("marshal_zone_flag", 3), "invalid_lap": ("current_lap_invalid", True),
                      "pit": ("pit_status_code", 1), "paused": ("session_paused", True)}[update]
        raw[key] = value
    tactics.observe(state, True, None)
    assert tactics.braking_history.reference(profile.braking_zones[0], 3) is None


def test_brake_learning_requires_comparable_conditions_and_observed_inputs():
    quality = {"source": "CarTelemetry", "quality": "observed", "observed_at_ms": 1003}
    raw = {"brake": .6, "input_quality": {"brake": quality}}
    state = SimpleNamespace(raw=raw, source_timestamp_ms=1000,
                            player=SimpleNamespace(lap=1, lap_distance_m=710., speed_kph=302.))
    def sample(weather="Clear", tyre="C3"):
        return BrakeSample.from_state(state, 10., 4657., (weather, tyre))

    assert sample().source_ms == 1003
    assert sample("Unknown") is None and sample(tyre="Compound(None)") is None
    for packet in ("Session", "LapData", "CarStatus", "CarTelemetry"):
        raw["cache_quality"] = {packet: {"quality": "unavailable"}}
        assert sample() is None
    raw["cache_quality"] = {}
    for bad in ({}, dict(quality, observed_at_ms=400), dict(quality, source="estimated"),
                dict(quality, quality="stale"), dict(quality, observed_at_ms=float("nan"))):
        raw["input_quality"]["brake"] = bad
        assert sample() is None


def test_repeated_brake_packet_cannot_confirm_an_onset():
    profile = load_track_profile("Catalunya")
    history = DriverBrakingHistory()
    for lap in (1, 2):
        for i, (station, pedal, stamp) in enumerate([(715., 0., 0), (723., .8, 100), (732., .8, 100)]):
            history.observe(profile, BrakeSample(lap, 80. * lap + .1 * i, station, 300. - 5.*i,
                                                 pedal, 80000. * lap + stamp))
    assert history.reference(profile.braking_zones[0], 3) is None
