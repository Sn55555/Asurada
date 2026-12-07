from dataclasses import replace
from types import SimpleNamespace

import pytest

from asurada.attack_tactics import AttackTactics, Sample, braking_through_release, established_side, select_method, sustained_exit_gain
from asurada.track_model import load_track_profile


def release_samples():
    first = Sample(1., 22., .2, (1., 0.), "braking_entry", 0., .86, False, 220.)
    return [first, replace(first, time=1.1, lead=20., speed_kph=207.),
            replace(first, time=1.2, lead=18., brake=.04, speed_kph=200.)]


@pytest.mark.parametrize("change", [
    dict(throttle=.75), dict(speed_kph=210.), dict(time=1.5), dict(zone="exit_traction"),
    dict(brake=None), dict(speed_kph=None),
])
def test_brake_release_requires_current_deceleration_and_uninterrupted_inputs(change):
    samples = release_samples()
    assert braking_through_release(samples)
    assert not braking_through_release([*samples[:-1], replace(samples[-1], **change)])


def test_session_never_carries_a_previous_braking_call_into_overlap():
    samples = release_samples()
    assert select_method(samples, "braking_entry", 4., 12., False, False, True)[0] == "late_braking_lunge"
    samples[-1] = replace(samples[-1], lead=3.)
    assert select_method(samples, "braking_entry", 4., 12., False, False, True)[0] is None


def test_current_lane_requires_unbroken_separation_without_an_old_sample_veto():
    first = Sample(1., 16., -2., (1., 0.), "corner", .8, 0.)
    samples = [first, replace(first, time=1.7, lateral=1.7), replace(first, time=1.8, lateral=1.9),
               replace(first, time=1.9, lateral=2.), replace(first, time=2., lateral=2.2)]
    assert established_side(samples)
    assert not established_side([*samples[:3], replace(samples[3], lateral=-2.), samples[4]])
    assert not established_side([*samples[:-1], replace(samples[-1], lateral=1.)])


def test_same_gear_coast_on_straight_ends_previous_corner_exit():
    first = Sample(2., 20., .2, (1., 0.), "corner", 1., 0., False, 155., 4)
    run = [first, replace(first, time=2.3, lead=18., speed_kph=162.),
           replace(first, time=2.6, zone="straight", lead=16., speed_kph=170.)]
    assert sustained_exit_gain(run)
    coast = [replace(run[-1], time=2.7, throttle=0.),
             replace(run[-1], time=2.8, throttle=0., speed_kph=167.),
             replace(run[-1], time=2.9, speed_kph=168.)]
    assert not sustained_exit_gain(run + coast)
    assert sustained_exit_gain(run + [coast[0], replace(coast[1], gear=5), replace(coast[2], gear=5)])


def in_braking_zone():
    gate = load_track_profile("Catalunya").braking_zones[0]
    player = SimpleNamespace(car_index=9, position=2, lap=2, lap_distance_m=gate.start_m+4, speed_kph=220.,
                             gap_ahead_s=.3, gap_confidence_ahead="high", world_position_x=0., world_position_z=0.)
    rival = SimpleNamespace(car_index=4, name="Max", position=1, lap=2, pit_status="NONE", status_tags=[],
                            lap_distance_m=player.lap_distance_m+18, speed_kph=200., world_position_x=18., world_position_z=0.)
    return SimpleNamespace(player=player, rivals=[rival], raw=dict(session_time_s=0., result_status=2, pit_status_code=0,
                         marshal_zone_flag=0, throttle=0., brake=.9, world_forward_dir={"x":1., "z":0.}),
                         session_uid="test", session_epoch=0, track="Catalunya", safety_car="NONE")


@pytest.mark.parametrize("interruption", ["yellow", "unstable", "different_front", "gap", "pit"])
def test_modulated_brake_wording_and_pair_history_do_not_cross_interruptions(interruption):
    state = in_braking_zone()
    policy = AttackTactics()
    origin = state.player.lap_distance_m
    def frame(i, brake, *, unstable=False):
        state.raw.update(session_time_s=i / 10, brake=brake)
        player, rival = state.player, state.rivals[0]
        player.lap_distance_m, player.world_position_x, player.speed_kph = origin+4*i, 40.+4*i, 220.-3*i
        gap = 22.-i/2
        rival.lap_distance_m, rival.world_position_x, rival.speed_kph = player.lap_distance_m+gap, player.world_position_x+gap, player.speed_kph-10.
        return policy.observe(state, True, None, unstable=unstable)

    for i in range(7):
        pick = frame(i, .9)
    assert pick["text"] == "守住线路，用制动缩短车距。"
    for i, pedal in enumerate((.04, .28, .06, .42), start=7):
        pick = frame(i, pedal)
        assert pick["method"] == "late_braking_lunge"
        assert pick["text"] == "守住线路，跟车入弯。"
    if interruption == "yellow":
        state.raw["marshal_zone_flag"] = 3
    elif interruption == "different_front":
        state.rivals[0].car_index = 6
    elif interruption == "pit":
        state.raw["pit_status_code"] = 1
    i = 21 if interruption == "gap" else 11
    assert frame(i, 0., unstable=interruption=="unstable")["method"] is None
    state.raw.update(marshal_zone_flag=0, pit_status_code=0)
    assert frame(i+1, .2)["method"] is None
