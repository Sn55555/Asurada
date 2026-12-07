"""Confirm a specific balance or traction loss before using the race radio."""
from math import isfinite


WHEELSPIN = "后轮空转。"
REAR_SLIDE = "车尾在滑。"
DYNAMICS_LINES = frozenset((WHEELSPIN, REAR_SLIDE))


def _finite(value):
    return type(value) in (float, int) and isfinite(value)


def _wheels(values):
    return isinstance(values, (tuple, list)) and len(values) == 4 and all(map(_finite, values))


def motion_detail(state):
    raw = state.raw
    evidence = []
    ratios = raw.get("wheel_slip_ratio")
    if _wheels(ratios):
        evidence.append(f"后轮滑移率 {ratios[0]:.2f}/{ratios[1]:.2f}")
    angles = raw.get("wheel_slip_angle")
    if _wheels(angles):
        evidence.append(f"侧滑角峰值 {max(map(abs, angles)):.3f} rad")
    for field, label, unit in (("angular_velocity", "偏航角速度", "rad/s"),
                               ("angular_acceleration", "偏航角加速度", "rad/s²")):
        axes = raw.get(field)
        if isinstance(axes, dict):
            value = axes.get("y", axes.get("yaw"))
            if _finite(value):
                evidence.append(f"{label} {value:.3f} {unit}")
    return "，".join(evidence)


def dynamics_line(state):
    raw = state.raw
    pit = raw.get("pit_status_code")
    on_track = pit == 0 if pit is not None else (raw.get("pit_status") or state.player.pit_status) == "NONE"
    if not on_track or raw.get("session_paused") or raw.get("pit_lane_timer_active") or raw.get("result_status", 2) != 2:
        return None
    speed = state.player.speed_kph
    angles = raw.get("wheel_slip_angle")
    if _finite(speed) and speed >= 60 and _wheels(angles):
        # F1 MotionEx order is rear left, rear right, front left, front right.
        rl, rr, fl, fr = angles
        rear = min(abs(rl), abs(rr))
        if rl * rr > 0 and rear >= .25 and rear - max(abs(fl), abs(fr)) >= .10:
            return REAR_SLIDE
    ratios = raw.get("wheel_slip_ratio")
    throttle = raw.get("throttle")
    if _finite(throttle) and throttle > .82 and _wheels(ratios):
        rl, rr, fl, fr = ratios
        if max(rl, rr) > .22 and max(abs(fl), abs(fr)) < .22:
            return WHEELSPIN
    return None


def confirmed_dynamics_line(state, history):
    line = dynamics_line(state)
    if not line:
        return None
    # Source time and game frames prevent duplicate snapshots confirming a cue.
    latest = previous = state.source_timestamp_ms
    def frame(item):
        return item.raw.get("overall_frame_identifier", item.raw.get("frame_identifier", item.raw.get("session_time_s")))
    previous_frame = frame(state)
    samples = 1
    for item in reversed(history):
        ts = item.source_timestamp_ms
        if ts == latest:
            continue
        if (ts >= previous or previous - ts > 350 or item.session_uid != state.session_uid
                or item.session_epoch != state.session_epoch or dynamics_line(item) != line):
            break
        fid = frame(item)
        if fid is not None and previous_frame is not None:
            if fid > previous_frame:
                break
            if fid == previous_frame:
                continue
        previous, previous_frame = ts, fid
        samples += 1
        if samples >= 3 and latest - ts >= 150:
            return line
    return None
