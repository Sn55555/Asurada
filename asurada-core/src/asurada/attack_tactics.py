"""Choose a manoeuvre from the two cars' recent motion, before strategy arbitration."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from math import atan2, degrees, hypot

from .attack_forecast import number
from .attack_outcome import relative_position
from .attack_taxonomy import attack_method_label
from .input_quality import valid_input
from .long_horizon_shared import ACTUAL_COMPOUNDS
from .packet_snapshot import WEATHER_NAMES
from .radio_turns import zone_number
from .track_model import load_track_profile

BRAKING_PREVIEW_MAX_LEAD_M = 40.
FIRST_OVERLAP_LEAD_M = 4.

LINES = {
    "drs_tow": "跟住尾流。",
    "pressure_build": "先跟车，等他出弯留空位。",
    "inside_outbrake": "沿内线入弯，给外车留位。",
    "late_braking_lunge": "守住线路，用制动缩短车距。",
    "outside_carry": "沿外线过弯，出弯争取并排。",
    "switchback": "交叉线已切好，沿内线加速出弯。",
    "traction_pass": "保持加速。直线上追到并排。",
}

# When the rear is unknown, only coach the driver to maintain the measured
# line behind the same car. A new line or brake point requires more evidence.
FOLLOW_LINES = {
    ("drs_tow", "aligned_in_tow"): "留在尾流里。",
    ("late_braking_lunge", "closing_toward_braking"): "跟车入弯，别抢内线。",
    ("late_braking_lunge", "gaining_under_braking"): "守住线路，跟车入弯。",
    ("traction_pass", "closing_under_exit_power"): "跟车加速。",
}

MONACO_PRESSURE_LINES = {
    "Corner 01 Braking": ("先跟车。一号弯，内线空了再攻。", "一号弯，内线空了再攻。"),
    "Corner 02 Braking": ("先跟车，上坡尽头有空位再攻。", "跟车，有空位再抽头。"),
    "Corner 07 Braking": ("先跟车。隧道出口，内线空了再攻。", "隧道出口，内线空再超。"),
}


def drs_call_location(state, *, starting=True):
    """Use the player's explicit permission and wing state, never predicted eligibility."""
    opened = state.raw.get("drs_open")
    if type(opened) is not bool or (starting and opened):
        return None
    if state.raw.get("forecast_drs_allowed") is not True and (starting or not opened):
        return None
    profile = load_track_profile(state.track)
    distance = number(state.player.lap_distance_m)
    if profile is None or distance is None or not 0 <= distance < profile.lap_length_m:
        return None
    zone = profile.classify(distance)
    if zone.zone_type != "deployment_straight":
        return None
    return "主直道" if zone.zone_name == "Main Straight" else "这条直道"


def selection_summary(state):
    record = state.decision_record
    if not record or "attack_selection" not in record.arbitration:
        return None
    selection = record.arbitration["attack_selection"]
    if selection.get("method"):
        return f"对{selection['name']}，{selection['text']}两车相距{selection['lead_m']:.0f}米。"
    return {
        "race_or_telemetry_unavailable": "当前赛况或遥测条件不支持进攻判断。",
        "no_front_target": "还没有确认可争位置的前车。",
        "awaiting_pair_evidence": "正在核对两车的位置和速度。",
        "insufficient_advantage": "这段还没有足够的速度或线路优势。",
        "too_close_for_following": "两车前后贴得很近，还看不清哪边有空位。",
    }.get(selection.get("reason"), "当前还没有确认可执行的进攻。")


def attack_instruction(state, method, reason, speak_by_s, *, forecast=None):
    if method is None:
        return None
    phase = "prepare" if method in {"drs_tow", "pressure_build"} else "commit"
    action = method
    condition = compact = location = None
    text = LINES[method]
    if reason == "reachable_braking_point":
        phase, action, condition = "prepare", "pressure_to_braking_zone", "reachable_braking_point"
        text, compact = "先跟车，刹车区有空位再攻。", "跟车，有空位再抽头。"
        if state.track == "Monaco" and forecast:
            corner = forecast.get("corner")
            if corner != "Corner 01 Braking" or zone_number(load_track_profile("Monaco"), corner) == 1:
                text, compact = MONACO_PRESSURE_LINES.get(corner, (text, compact))
    elif reason == "closing_toward_braking":
        phase, action, condition = "prepare", "look_for_entry_space", "closing_on_approach"
        text, compact = "准备抢入弯，留出空位再进。", "有空位再抢入弯。"
    elif reason == "gaining_under_braking":
        condition = "gaining_under_braking"
        compact = "守住线路，跟车入弯。"
    elif method == "inside_outbrake":
        compact = "守住内线。"
    elif method == "outside_carry":
        compact = "外侧争并排。"
        if reason == "outside_setup_for_corner":
            phase, action, condition = "prepare", "hold_outside_on_approach", "outside_and_closing_on_entry"
            text, compact = "保持外线。看出口能否并排。", "保持外线。"
    elif method == "switchback":
        compact = "沿内线加速出弯。"
    elif method == "traction_pass":
        profile = load_track_profile(state.track)
        distance = number(state.player.lap_distance_m)
        if (profile is None or distance is None or
                not any(z.zone_type in {"straight", "deployment_straight"} for z in
                        (profile.classify(distance), profile.next_segment(distance)))):
            text = "出弯加速，追上前车。"
        compact = "保持加速，争并排。"
    elif method == "drs_tow":
        location = drs_call_location(state)
        if location:
            action, text = "open_drs", f"{location}，开尾翼。"
    return dict(radio_version=4, phase=phase, action=action, condition=condition, speak_by_s=speak_by_s,
                text=text, compact_text=compact, drs_location=location)


@dataclass(frozen=True)
class Sample:
    time: float
    lead: float
    lateral: float | None
    heading: tuple | None
    zone: str
    throttle: float | None
    brake: float | None
    wing_open: bool | None = None
    speed_kph: float | None = None
    gear: int | None = None


def braking_through_release(samples):
    """A short pedal release can still be part of the same measured deceleration."""
    last = samples[-1]
    if (len(samples) < 2 or last.speed_kph is None or samples[-2].speed_kph is None
            or last.speed_kph > samples[-2].speed_kph or last.brake is None):
        return False
    later = last
    for sample in reversed(samples):
        if (last.time - sample.time > .5 or later.time - sample.time > .25 or sample.zone != last.zone
                or sample.throttle is None or sample.throttle > .12 or sample.brake is None
                or sample.speed_kph is None):
            break
        if sample.brake >= .18 and sample.speed_kph - last.speed_kph >= 2:
            return True
        later = sample
    return False


def contenders(state, length):
    """Resolve cars on the same piece of road. A different ranked target needs spatial corroboration."""
    player = state.player
    distance = number(player.lap_distance_m)
    if distance is None or not 0 <= distance < length:
        return []
    nearby = []
    ranks = set()
    for car in state.rivals:
        rank = player.position - car.position
        if rank not in (1, 2) or car.pit_status != "NONE" or "not_racing" in car.status_tags:
            continue
        if rank in ranks:
            return []
        ranks.add(rank)
        pos = number(car.lap_distance_m)
        if pos is None or not 0 <= pos < length:
            continue
        lead = (car.lap - player.lap) * length + pos - distance
        if not 0 < lead <= 125:
            continue
        geo = relative_position(player, car, state.raw.get("world_forward_dir") or {})
        if geo is not None and geo[0] <= 0:
            continue
        if rank == 2 and geo is None:
            continue
        nearby.append((lead, car, geo))
    return sorted(nearby, key=lambda entry: entry[0])


def turn_angle(first, last):
    if not first or not last:
        return 0.0
    ax, az = first
    bx, bz = last
    return degrees(atan2(ax * bz - az * bx, ax * bx + az * bz))


def sustained_exit_gain(history):
    """Trace the current powered run back into the turn, stopping at any interruption."""
    last = later = history[-1]
    off_power = 0.
    in_corner = False
    for index in range(len(history) - 1, -1, -1):
        sample = history[index]
        interval = later.time - sample.time
        if (interval > .65 or sample.brake is None or sample.brake >= .12
                or sample.wing_open is not False or sample.throttle is None):
            break
        if sample.throttle < .65:
            off_power += interval
            # A lift with measured speed loss ends the exit drive. Reapplying
            # power on the straight cannot establish a second corner exit.
            coasted = (sample.zone in {"straight", "deployment_straight"} and sample.zone == later.zone
                       and sample.throttle <= .05 and later.throttle <= .05
                       and index > 0 and type(sample.gear) is int and sample.gear > 0
                       and history[index-1].gear == sample.gear == later.gear == last.gear
                       and sample.speed_kph is not None and later.speed_kph is not None
                       and sample.speed_kph - later.speed_kph >= 2)
            if off_power > .25 or coasted:
                break
        if sample.zone in {"corner", "apex_rotation", "exit_traction"}:
            in_corner = True
        elif in_corner or sample.zone not in {"straight", "deployment_straight"}:
            break
        if (in_corner and sample.throttle >= .75
                and last.time - sample.time >= .45 and sample.lead - last.lead >= 2.):
            return True
        later = sample
    return False


def time_to_separate_lines(samples):
    # On a straight, diverging paths shorten the useful time for an entry-line preview.
    # This is a radio deadline, not evidence of priority or permission to pass.
    last = samples[-1]
    first = next((s for s in samples if last.time - s.time <= .65), last)
    span = last.time - first.time
    if (span < .35 or not first.heading or not last.heading or abs(turn_angle(first.heading, last.heading)) > 2
            or first.lateral is None or last.lateral is None or first.lateral * last.lateral < 0):
        return float("inf")
    opening = (abs(last.lateral) - abs(first.lateral)) / span
    if opening < .6:
        return float("inf")
    return max(0., 2 - abs(last.lateral)) / opening


def target_on_run(nearby, player_speed):
    if len(nearby) == 2:
        _, first, first_geo = nearby[0]
        lead, second, second_geo = nearby[1]
        if (
            first_geo
            and second_geo
            and number(first.speed_kph)
            and number(second.speed_kph)
            and first.speed_kph >= player_speed
            and player_speed - second.speed_kph >= 6
            and abs(first_geo[1]) >= 2.1
            and abs(second_geo[1]) <= 2.3
            and abs(first_geo[1] - second_geo[1]) >= 2.8
            and lead <= 32
        ):
            return nearby[1]
    return nearby[0]


def established_side(samples):
    """Confirm the current lateral position over consecutive samples of this pair."""
    last = samples[-1]
    if last.lateral is None or abs(last.lateral) < 2:
        return False
    for sample in reversed(samples):
        if sample.lateral is None or abs(sample.lateral) < 1.5 or sample.lateral * last.lateral <= 0:
            return False
        if last.time - sample.time >= .25:
            return True
    return False


def select_method(
    samples, zone, closing, advantage, forecast_ok, tow, braking_ahead, exit_drive=False, known_turn=0.0,
    *, opening_onto_straight=False, time_to_brake=None,
):
    first, last = samples[0], samples[-1]
    # Use the recent uninterrupted side of this car, independent of the longer closing-rate window.
    angle = turn_angle(first.heading, last.heading)
    brake_angle = known_turn or angle
    side = last.lateral
    same_side = established_side(samples)
    inside = same_side and abs(brake_angle) >= 5 and side * brake_angle < 0
    outside = same_side and abs(angle) >= 5 and side * angle > 0
    gaining = closing >= 1.0 and advantage >= 2.0
    braking = last.brake is not None and (last.brake >= 0.12 or
              last.lead > FIRST_OVERLAP_LEAD_M and braking_through_release(samples))
    accelerating = (
        last.throttle is not None and last.throttle >= 0.72 and last.brake is not None and last.brake < 0.12
    )
    corner = zone in {"braking", "braking_entry", "corner", "high_load_management", "apex_rotation"}
    exited = any(
        s.zone in {"apex_rotation", "corner", "exit_traction", "high_load_management"} for s in samples
    )
    if (
        gaining
        and accelerating
        and exited
        and side is not None
        and first.lateral is not None
        and abs(angle) >= 7
        and first.lateral * angle > 0
        and side * angle < 0
        and min(abs(first.lateral), abs(side)) >= 1.5
    ):
        return "switchback", "crossed_from_outside_on_exit"
    if gaining and braking and last.lead <= 32 and (corner or braking_ahead):
        return (
            ("inside_outbrake", "inside_and_gaining_under_braking")
            if inside
            else ("late_braking_lunge", "gaining_under_braking")
        )
    if gaining and outside and corner and last.brake is not None and not braking and last.lead <= 25:
        return "outside_carry", "outside_speed_advantage"
    if (
        accelerating
        and gaining
        and (zone == "exit_traction" or exit_drive and (zone in {"straight", "deployment_straight"} or opening_onto_straight))
        and last.lead <= 42
    ):
        return "traction_pass", "closing_under_exit_power"
    if zone in {"straight", "deployment_straight"} and (forecast_ok or gaining):
        if braking_ahead and gaining:
            if known_turn and same_side:
                if side * known_turn < 0 and last.lead <= 26:
                    return "inside_outbrake", "inside_run_toward_known_corner"
                if side * known_turn > 0 and last.lead <= 16:
                    return "outside_carry", "outside_run_toward_known_corner"
                if (not braking and last.brake is not None and time_to_brake is not None and 0 < time_to_brake <= 6
                        and last.lead <= 40 and last.lead - min(closing, advantage / 3.6) * time_to_brake <= 16
                        and all(s.lateral is not None and s.lateral * known_turn > 0 and abs(s.lateral) >= 1.5
                                for s in samples)):
                    return "outside_carry", "outside_setup_for_corner"
            return "late_braking_lunge", "closing_toward_braking"
        if tow and gaining:
            return "drs_tow", "aligned_in_tow"
        if not forecast_ok:
            return None, "insufficient_advantage"
        pressure_reason = "reachable_braking_point"
    elif last.lead <= 42 and (gaining or forecast_ok):
        pressure_reason = "sustained_close_pressure"
    else:
        return None, "insufficient_advantage"
    # A small longitudinal lead alone cannot establish a lane or a following position.
    if last.lead <= FIRST_OVERLAP_LEAD_M:
        return None, "too_close_for_following"
    return "pressure_build", pressure_reason


@dataclass(frozen=True)
class BrakeSample:
    lap: int
    time: float
    station: float
    speed: float
    pedal: float
    source_ms: float

    @classmethod
    def from_state(cls, state, now, length, conditions):
        weather, tyre = conditions
        if weather not in WEATHER_NAMES.values() or tyre not in ACTUAL_COMPOUNDS.values():
            return None
        raw = state.raw
        cache = raw.get("cache_quality") or {}
        if any(k in cache and (cache[k] or {}).get("quality") != "current"
               for k in ("Session", "CarStatus", "LapData", "CarTelemetry")):
            return None
        quality = (raw.get("input_quality") or {}).get("brake") or {}
        source_ms = number(quality.get("observed_at_ms"))
        stamp = number(getattr(state, "source_timestamp_ms", None))
        station = number(state.player.lap_distance_m)
        brake = valid_input("brake", raw.get("brake"))
        if (quality.get("source") != "CarTelemetry" or quality.get("quality") != "observed"
                or source_ms is None or source_ms < 0 or stamp is None or abs(stamp - source_ms) > 300
                or station is None or not 0 <= station < length or brake is None):
            return None
        return cls(state.player.lap, now, station, state.player.speed_kph, brake, source_ms)


class DriverBrakingHistory:
    """Learn early pedal application from consecutive visits to the same braking zone."""

    def __init__(self):
        self.previous = None
        self.onset = None
        self.references = {}
        self.last_source_ms = None

    def observe(self, profile, sample):
        if sample and self.last_source_ms is not None and sample.source_ms <= self.last_source_ms:
            self.previous = self.onset = None
            return
        if sample:
            self.last_source_ms = sample.source_ms
        previous, self.previous = self.previous, sample
        if previous and sample and (sample.lap < previous.lap or
                sample.lap == previous.lap and sample.station < previous.station):
            self.references.clear()
        if (previous is None or sample is None or sample.lap != previous.lap
                or not 0 < sample.time - previous.time <= .30 or sample.source_ms - previous.source_ms > 300
                or not 0 < sample.station - previous.station <= 30):
            self.onset = None
            return
        if sample.pedal <= .18:
            self.onset = None
            return
        if previous.pedal <= .18:
            # Bind the first pedal change to the immediately following mapped corner.
            # The last unbraked sample bounds onset between two telemetry packets.
            self.onset = None
            if profile.classify(previous.station).zone_type in {"straight", "deployment_straight"}:
                next_name = profile.next_segment(previous.station).zone_name
                gate = next((g for g in profile.braking_zones if g.name == next_name
                             and 0 < g.start_m - previous.station <= 100), None)
                if gate:
                    self.onset = previous, gate
        if self.onset:
            first, gate = self.onset
            if sample.station >= gate.end_m:
                self.onset = None
            elif (sample.station >= gate.start_m and previous.pedal > .18 and sample.time - first.time >= .15
                  and first.speed - sample.speed >= 8):
                points = self.references.setdefault(gate.start_m, deque(maxlen=2))
                if not points or points[-1][0] != sample.lap:
                    points.append((sample.lap, first.station))
                self.onset = None

    def reference(self, gate, lap):
        points = self.references.get(gate.start_m) if gate else None
        if not points or len(points) != 2:
            return None
        (first_lap, first), (last_lap, last) = points
        if (first_lap, last_lap) == (lap - 2, lap - 1) and abs(first - last) <= 20:
            return min(first, last), [first_lap, last_lap]
        return None


class AttackTactics:
    def __init__(self):
        self.scope = self.last = self.target = self.opened = None
        self.history = {}
        self.last_supported = None
        self.last_target_seen = self.target_rank = None
        self.turns = {}
        self.approach = None
        self.braking_history = DriverBrakingHistory()
        self.braking_conditions = None
        self.modulated_braking = None

    def observe_turn(self, profile, distance, direction):
        # Learn the direction at a braking point from an earlier measured traversal.
        # Using just the instantaneous steering can mistake a correction for a corner.
        if direction is None:
            self.approach = None
            return 0.0
        if self.approach:
            gate, end, initial = self.approach
            if 20 <= distance - end <= 90:
                angle = turn_angle(initial, direction)
                if 12 <= abs(angle) <= 165:
                    self.turns[gate] = angle
                self.approach = None
            elif distance < gate - 60 or distance > end + 90:
                self.approach = None
        for gate in profile.braking_zones:
            if -50 <= distance - gate.start_m and distance < gate.end_m:
                if self.approach is None and distance < gate.start_m + 15:
                    self.approach = gate.start_m, gate.end_m, direction
                return self.turns.get(gate.start_m, 0.0)
        return 0.0

    def observe(self, state, allowed, forecast, *, unstable=False):
        p, raw = state.player, state.raw
        now = number(raw.get("session_time_s"))
        profile = load_track_profile(state.track)
        scope = state.session_uid, state.session_epoch, state.track
        conditions = (getattr(state, "weather", None), getattr(getattr(p, "tyre", None), "compound", None))
        if scope != self.scope or now is None or self.last is None or now < self.last:
            self.turns.clear()
        if scope != self.scope or now is None or self.last is None or not 0 <= now - self.last <= 0.65:
            self.history.clear()
            self.target = None
            self.approach = None
            self.braking_history = DriverBrakingHistory()
        elif conditions != self.braking_conditions:
            self.braking_history = DriverBrakingHistory()
        self.braking_conditions = conditions
        previous_time = self.last
        self.scope, self.last = scope, now
        if (
            not allowed
            or now is None
            or profile is None
            or raw.get("session_paused")
            or raw.get("result_status") != 2
            or raw.get("pit_status_code") != 0
            or state.safety_car != "NONE"
            or raw.get("marshal_zone_flag") not in (0, 1)
            or raw.get("current_lap_invalid")
            or (number(p.speed_kph) or 0) < 40
        ):
            self.history.clear()
            self.target = None
            self.approach = None
            self.braking_history = DriverBrakingHistory()
            return {"method": None, "reason": "race_or_telemetry_unavailable"}
        if unstable:
            self.history.clear()
            self.target = self.approach = None
            self.braking_history.observe(profile, None)
            return {"method": None, "reason": "confirmed_instability"}
        brake_sample = BrakeSample.from_state(state, now, profile.lap_length_m, conditions)
        self.braking_history.observe(profile, brake_sample)
        heading = raw.get("world_forward_dir") or {}
        hx, hz = number(heading.get("x")), number(heading.get("z"))
        direction = (hx, hz) if hx is not None and hz is not None and 0.85 <= hypot(hx, hz) <= 1.01 else None
        known_turn = (
            self.observe_turn(profile, p.lap_distance_m, direction)
            if number(p.lap_distance_m) is not None
            else 0.0
        )
        nearby = contenders(state, profile.lap_length_m)
        if not nearby:
            self.history.clear()
            same_order = any(
                c.car_index == self.target
                and c.position == self.target_rank
                and c.position < p.position
                and c.pit_status == "NONE"
                for c in state.rivals
            )
            if not same_order or self.last_target_seen is None or now - self.last_target_seen > 0.65:
                self.target = None
            return {"method": None, "reason": "no_front_target"}
        zone = profile.classify(p.lap_distance_m)
        live = {car.car_index for _, car, _ in nearby}
        self.history = {k: v for k, v in self.history.items() if k in live}
        for lead, car, geo in nearby:
            samples = self.history.setdefault(car.car_index, deque(maxlen=64))
            while samples and now - samples[0].time > 6:
                samples.popleft()
            if not samples or now > samples[-1].time:
                samples.append(
                    Sample(
                        now,
                        lead,
                        geo[1] if geo else None,
                        direction,
                        zone.zone_type,
                        valid_input("throttle", raw.get("throttle")),
                        valid_input("brake", raw.get("brake")),
                        raw.get("drs_open"),
                        number(p.speed_kph),
                        raw.get("gear"),
                    )
                )
        lead, car, geo = target_on_run(nearby, p.speed_kph)
        self.last_target_seen, self.target_rank = now, car.position
        if self.target != car.car_index:
            self.target, self.opened = car.car_index, now
            self.last_supported = None
        current = {
            "id": f"{scope[0]}:{scope[1]}:duel:{car.car_index}:{self.opened}",
            "target": car.car_index,
            "name": car.name,
            "segment": zone.zone_name,
            "clock_s": now,
            "lead_m": round(lead, 2),
        }
        history = self.history[car.car_index]
        samples = [s for s in history if now - s.time <= 1.25]
        span = now - samples[0].time
        rival_lap = (raw.get("forecast_lap_times") or {}).get(str(car.car_index)) or {}
        if (
            rival_lap.get("current_lap_invalid")
            or span < 0.45
            or not number(car.speed_kph)
            or geo is None
            and (p.gap_confidence_ahead != "high" or car.position != p.position - 1)
        ):
            return dict(current, method=None, reason="awaiting_pair_evidence")
        closing = (samples[0].lead - lead) / span
        advantage = p.speed_kph - car.speed_kph
        # Gate projections provide preparation on their own approach, never in the preceding corner.
        f = forecast or {}
        projected = (
            f.get("recommended")
            and f.get("target") == car.car_index
            and 0 < f["remaining_m"] <= f["straight_m"]
            and zone.zone_type == "deployment_straight"
        )
        gate = min(
            profile.braking_zones,
            key=lambda z: (z.start_m - p.lap_distance_m) % profile.lap_length_m,
            default=None,
        )
        to_brake = 60.0
        if gate is not None:
            to_brake = ((gate.start_m - p.lap_distance_m) % profile.lap_length_m) / (p.speed_kph / 3.6)
            if to_brake <= 6 and zone.zone_type in {"straight", "deployment_straight"}:
                known_turn = self.turns.get(gate.start_m, known_turn)
        aligned = geo is not None and abs(geo[1]) <= 2.3 and lead <= 65
        # Some maps go directly from rotation to the straight without an exit segment.
        # Admit only the last second of that corner, with the steering already unwound.
        opening_onto_straight = False
        steer = valid_input("steer", raw.get("steer"))
        if zone.zone_type in {"apex_rotation", "corner"} and steer is not None and abs(steer) <= .16:
            at_exit = profile.classify(p.lap_distance_m + p.speed_kph / 3.6)
            opening_onto_straight = (at_exit.zone_type in {"straight", "deployment_straight"}
                                     and profile.next_segment(p.lap_distance_m).zone_name == at_exit.zone_name)
        exit_drive = sustained_exit_gain(history)
        contact = max(0.0, lead - FIRST_OVERLAP_LEAD_M) / max(0.1, closing, advantage / 3.6)
        # A car can gain the position under braking, through the corner or on exit.
        # An early preview needs a closing run into range, not overlap at brake onset.
        projected_lead = lead - min(closing, advantage / 3.6) * to_brake
        early_braking_run = (zone.zone_type in {"straight", "deployment_straight"}
                             and to_brake <= 12 and projected_lead <= 32 and closing >= 1 and advantage >= 2)
        method, reason = select_method(
            samples,
            zone.zone_type,
            closing,
            advantage,
            projected,
            aligned,
            to_brake <= 6 or early_braking_run,
            exit_drive,
            known_turn,
            opening_onto_straight=opening_onto_straight,
            time_to_brake=to_brake,
        )
        if method:
            if self.last_supported is not None and now - self.last_supported > 3:
                self.opened = now
                current["id"] = f"{scope[0]}:{scope[1]}:duel:{car.car_index}:{now}"
            self.last_supported = now
        # Conservative time to first overlap, updated while braking or passing the original forecast gate.
        runway = min(12.0, contact, to_brake)
        braking_zone = next((z for z in profile.braking_zones if z.start_m <= p.lap_distance_m < z.end_m), None)
        if braking_zone:
            # An approach preview has expired here. A newly observed braking manoeuvre
            # can still be relevant within this zone; the radio separately checks driver workload.
            braking_action = reason in {"inside_and_gaining_under_braking", "gaining_under_braking"}
            remaining = (braking_zone.end_m - p.lap_distance_m) / (p.speed_kph / 3.6)
            runway = min(12., contact, remaining) if braking_action else 0.
        deadline = now + runway
        brake_reference = None
        if reason == "closing_toward_braking":
            deadline = min(deadline, now + time_to_separate_lines(samples))
            if gate and self.braking_history.previous is not None:
                next_lap = int(gate.start_m < p.lap_distance_m)
                brake_reference = self.braking_history.reference(gate, p.lap + next_lap)
                if brake_reference:
                    station, _ = brake_reference
                    remaining = station + next_lap * profile.lap_length_m - p.lap_distance_m
                    deadline = min(deadline, now + max(0., remaining) / (p.speed_kph / 3.6))
        if reason == "reachable_braking_point":
            # The gate forecast ceases to apply as soon as the front car escapes the useful range.
            opening = max(-closing, -advantage / 3.6, 0.)
            if lead >= BRAKING_PREVIEW_MAX_LEAD_M:
                deadline = now
            elif opening > 0:
                deadline = min(deadline, now + (BRAKING_PREVIEW_MAX_LEAD_M - lead) / opening)
        instruction = attack_instruction(state, method, reason, deadline, forecast=f if projected else None)
        # Once the driver eases the pedal, keep the hold-line wording for this
        # uninterrupted braking manoeuvre even if they reapply it a moment later.
        if reason == "gaining_under_braking" and (samples[-1].brake < .12 or
                self.modulated_braking == (current["id"], previous_time)):
            instruction.update(text=instruction["compact_text"], compact_text=None, condition="holding_line_under_braking")
            self.modulated_braking = (current["id"], now)
        else:
            self.modulated_braking = None
        if brake_reference:
            instruction["brake_reference_m"], instruction["brake_reference_laps"] = brake_reference
        return dict(
            current,
            method=method,
            reason=reason,
            label=attack_method_label(method) if method else None,
            instruction=instruction,
            text=instruction["text"] if instruction else None,
            closing_mps=round(closing, 2),
            speed_advantage_kph=round(advantage, 1),
            lateral_m=round(geo[1], 2) if geo else None,
            runway_s=round(runway, 2),
            # Window evidence is independent of whether a particular line was found.
            window_supported=bool(projected or (closing >= 1.0 and advantage >= 2.0)),
            gate_forecast_id=f.get("id") if projected else None,
            traffic_close=sum(d <= 25 for d, _, _ in nearby) > 1,
        )
