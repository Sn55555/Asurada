from types import SimpleNamespace as NS

import pytest

from asurada.dynamics_radio import (
    REAR_SLIDE, WHEELSPIN, confirmed_dynamics_line, dynamics_line, motion_detail,
)


def frame(timestamp, *, rear_slide=False, epoch=0, **raw):
    data = dict(throttle=1., pit_status_code=0, overall_frame_identifier=timestamp,
                wheel_slip_ratio=[.35, .30, .01, -.02],
                wheel_slip_angle=[-.42, -.40, -.10, -.12] if rear_slide else [0.] * 4)
    data.update(raw)
    return NS(raw=data, player=NS(speed_kph=85., pit_status="NONE"),
              source_timestamp_ms=timestamp, session_uid="race", session_epoch=epoch)


@pytest.mark.parametrize("rear_slide,line", [(False, WHEELSPIN), (True, REAR_SLIDE)])
def test_confirmation_requires_distinct_consecutive_physics_frames(rear_slide, line):
    samples = [frame(t, rear_slide=rear_slide) for t in (100, 180, 270)]
    last = samples[-1]
    assert confirmed_dynamics_line(last, samples) == line
    assert confirmed_dynamics_line(last, [samples[0], last]) is None
    assert confirmed_dynamics_line(last, [last, last, last]) is None
    assert confirmed_dynamics_line(last, [frame(100, epoch=1), *samples[1:]]) is None
    assert confirmed_dynamics_line(last, [frame(100, overall_frame_identifier=180), *samples[1:]]) is None
    assert confirmed_dynamics_line(last, [samples[0], frame(180, session_paused=True), last]) is None


def test_cue_requires_current_wheel_evidence_on_track():
    assert dynamics_line(frame(0, rear_slide=True, pit_lane_timer_active=True)) is None
    assert dynamics_line(frame(0, pit_status_code=1)) is None
    assert dynamics_line(frame(0, throttle=0., wheel_slip_ratio=[-.8, -.7, 0., 0.])) is None
    assert dynamics_line(frame(0, wheel_slip_ratio=[.4, float("nan"), 0., 0.])) is None
    assert dynamics_line(frame(0, wheel_slip_ratio=[], wheel_slip_angle=[.4, -.4, .05, .05])) is None
    assert dynamics_line(frame(0, wheel_slip_ratio=[], wheel_slip_angle=[.4, .4, .39, .4])) is None


def test_yaw_uses_signed_motionex_y_and_accepts_legacy_named_axis():
    s = frame(0, angular_velocity={"x": 4., "y": -.91, "z": 3.}, angular_acceleration={"yaw": 2.7})
    detail = motion_detail(s)
    assert "偏航角速度 -0.910 rad/s" in detail
    assert "偏航角加速度 2.700 rad/s²" in detail
    assert "偏航角速度" not in motion_detail(frame(0, angular_velocity={"z": 1.}))


def test_old_pack_cannot_substitute_generic_audio_for_confirmed_cause():
    from asurada.race_voice import RaceVoice

    voice = object.__new__(RaceVoice)
    voice.lookup = lambda text: ("generic.wav", text) if text == "动态不稳定" else None
    for line in (WHEELSPIN, REAR_SLIDE):
        job = NS(speak_text=line, action_code="DYNAMICS_UNSTABLE", metadata={})
        assert voice.resolve(job) == ("miss", None, None)


def test_confirmed_slide_interrupts_attack_and_blocks_repeat_until_recovery(monkeypatch, tmp_path):
    from asurada.assessment import assess_domain
    from phase3_attack_mode_regression import _state
    from test_race_radio_episodes import decision, finish, make_radio

    radio = make_radio(monkeypatch, tmp_path)
    state = _state(gap_ahead=.3, drs_available=True)
    attack = decision("ATTACK_WINDOW", "攻击窗口")
    slide = decision("DYNAMICS_UNSTABLE", REAR_SLIDE)
    quiet = decision("NONE", "无策略变化")
    def emit(t, selected, angles):
        state.source_timestamp_ms = int(t * 1000)
        state.raw.update(session_time_s=t, pit_status_code=0, wheel_slip_angle=angles)
        state.assessment = assess_domain(state)
        return radio.emit(selected, state=state, render=False)

    emit(1, attack, [0.] * 4)
    old = radio.backend._handles[-1]
    emit(1.6, slide, [.4, .41, .1, .1])
    assert not old["active"] and radio.backend._handles[-1]["job"]["speak_text"] == REAR_SLIDE
    finish(radio)
    emit(2., attack, [.4, .41, .1, .1])
    assert len(radio.backend._handles) == 2
    emit(3., quiet, [0.] * 4)
    emit(6.1, quiet, [0.] * 4)
    assert not radio.attack_deferred(state)
