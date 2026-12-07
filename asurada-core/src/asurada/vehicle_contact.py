"""Causal contact recognition from accepted game events and synchronized motion frames."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from statistics import median

CAR_CONTACT = "CAR_CONTACT"
WALL_CONTACT = "POSSIBLE_WALL_CONTACT"
CONTACT_LINES = {CAR_CONTACT: "与其他赛车发生接触。", WALL_CONTACT: "疑似擦墙。"}
CHECK_SECONDS = 0.4
RADIO_SECONDS = 2.0


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def collision_pair(detail, player):
    if not isinstance(detail, dict):
        return None
    a, b = detail.get("vehicle_1_idx"), detail.get("vehicle_2_idx")
    if type(a) is int and type(b) is int and 0 <= a < 22 and 0 <= b < 22 and a != b and player in (a, b):
        return b if a == player else a
    return None


def closest_racing_car(motion, lap_data, player):
    return racing_car_clearance(motion, lap_data, player)[0]


def racing_car_clearance(motion, lap_data, player):
    """Return the nearest observed rival and whether every racing slot was observed."""
    position = motion.get("world_position") or {}
    if not all(number(position.get(k)) for k in ("x", "z")):
        return None, False
    racing = {
        car["car_index"]
        for car in lap_data.get("all_cars", ())
        if car.get("result_status") == 2 and car.get("car_index") != player
    }
    distances = {}
    for car in motion.get("all_cars", ()):
        point = car.get("world_position") or {}
        if car.get("car_index") in racing and all(number(point.get(k)) for k in ("x", "z")):
            distances[car["car_index"]] = math.hypot(point["x"] - position["x"], point["z"] - position["z"])
    complete = (bool(racing) and set(distances) == racing and len(lap_data.get("all_cars", ())) == 22
                and len(motion.get("all_cars", ())) == 22)
    return min(distances.values(), default=None), complete


def _confirmed(state):
    raw = state.raw
    if "recent_player_collisions" in raw:
        return raw["recent_player_collisions"]
    # Older snapshots retained only the latest event. Its receive time, not the
    # physics frame repeating it, identifies that notification.
    rival = collision_pair(raw.get("event_detail"), state.player.car_index)
    at = ((raw.get("cache_quality") or {}).get("Event") or {}).get("observed_at_ms")
    if (
        raw.get("event_code") == "COLL"
        and rival is not None
        and number(at)
        and 0 <= state.source_timestamp_ms - at <= 1500
    ):
        return [dict(rival=rival, received_ms=at, event_id=f"cached:{at}:{rival}")]
    return ()


@dataclass
class _Motion:
    time: float
    lap: int
    distance: float
    x: float
    z: float
    right: tuple
    velocity: tuple
    lateral_g: float
    wheel_lat_force: tuple
    yaw_rate: float
    veto: str | None
    damage: tuple

    @classmethod
    def read(cls, state, now):
        raw, p = state.raw, state.player
        right = raw.get("world_right_dir") or {}
        front = raw.get("world_forward_dir") or {}
        local = raw.get("local_velocity") or {}
        fields = (
            p.lap_distance_m,
            p.world_position_x,
            p.world_position_z,
            raw.get("g_force_lateral"),
            raw.get("g_force_vertical"),
            raw.get("brake"),
            raw.get("throttle"),
            p.speed_kph,
            right.get("x"),
            right.get("z"),
            front.get("x"),
            front.get("z"),
            local.get("x"),
            local.get("z"),
        )
        if not all(number(value) for value in fields) or not 0 <= p.lap_distance_m <= 35000:
            return None
        if not all(0.8 <= math.hypot(axis["x"], axis["z"]) <= 1.02 for axis in (front, right)):
            return None
        forces = raw.get("wheel_lat_force") or ()
        yaw_rate = (raw.get("angular_velocity") or {}).get("y")
        if len(forces) != 4 or not all(number(v) for v in forces) or not number(yaw_rate):
            return None
        vel = tuple(front[a] * local["z"] - right[a] * local["x"] for a in ("x", "z"))
        wings = raw.get("wing_damage_pct") or {}
        damage = (
            wings.get("front_left"),
            wings.get("front_right"),
            wings.get("rear"),
            raw.get("floor_damage_pct"),
            raw.get("sidepod_damage_pct"),
            raw.get("diffuser_damage_pct"),
            *(raw.get("tyres_damage_pct") or ()),
        )
        surfaces = raw.get("wheel_surface_type")
        loads = raw.get("wheel_vert_force") or ()
        nearest = raw.get("closest_other_car_m")
        if "closest_other_car_m" not in raw:
            distances = [
                math.hypot(p.world_position_x - r.world_position_x, p.world_position_z - r.world_position_z)
                for r in state.rivals
                if number(r.world_position_x) and number(r.world_position_z)
            ]
            nearest = min(distances, default=None)
        veto = None
        if surfaces is not None and (
            not isinstance(surfaces, (list, tuple))
            or len(surfaces) != 4
            or any(type(v) is not int or v != 0 for v in surfaces)
        ):
            veto = "wheel_off_tarmac"
        elif (
            abs(raw["g_force_vertical"]) > 0.8
            or len(loads) != 4
            or any(not number(v) or v < 250 for v in loads)
        ):
            veto = "vertical_shock_or_unloaded_wheel"
        elif len(damage) != 10 or not all(number(v) and 0 <= v <= 100 for v in damage):
            veto = "damage_unavailable"
        elif not number(nearest) or nearest <= 20:
            veto = "traffic_or_missing_positions"
        elif raw["brake"] > 0.02 or raw["throttle"] < 0.9 or p.speed_kph < 65:
            veto = "driver_inputs_or_speed"
        return cls(
            now,
            state.lap_number,
            p.lap_distance_m,
            p.world_position_x,
            p.world_position_z,
            (right["x"], right["z"]),
            vel,
            raw["g_force_lateral"],
            tuple(forces),
            yaw_rate,
            veto,
            damage,
        )


class VehicleContactDetector:
    """Keep only past-lap reference points and a short window for curb/damage vetoes."""

    def __init__(self):
        self.scope = None
        self.last_time = None
        self.motion = deque(maxlen=128)
        self.line = {}
        self.notices = {}
        self.pending = self.active = None
        self.last_impact = -math.inf

    def _learn_line(self, prev, cur):
        span = cur.distance - prev.distance
        if prev.lap != cur.lap or not 0 < span < 32:
            return
        for cell in range(math.floor(prev.distance / 10) + 1, math.floor(cur.distance / 10) + 1):
            f = (cell * 10 - prev.distance) / span
            samples = self.line.setdefault(cell, deque(maxlen=12))
            if not samples or samples[-1][0] != cur.lap:
                samples.append((cur.lap, prev.x + f * (cur.x - prev.x), prev.z + f * (cur.z - prev.z)))

    def _impact(self, prev, cur):
        dt = cur.time - prev.time
        dv = sum(
            (b - a) * (u + v) * 0.5 for a, b, u, v in zip(prev.velocity, cur.velocity, prev.right, cur.right)
        )
        residual = abs(dv + 9.81 * (cur.lateral_g + prev.lateral_g) * 0.5 * dt)
        if residual < 3 or cur.time - self.last_impact < 1.6:
            return None
        refs = self.line.get(round(cur.distance / 10), ())
        offsets = [
            (cur.x - x) * cur.right[0] + (cur.z - z) * cur.right[1] for lap, x, z in refs if lap < cur.lap
        ]
        shift = median(offsets) if offsets else None
        evidence = dict(
            residual_mps=round(residual, 2),
            past_passages=len(offsets),
            offset_m=round(shift, 2) if shift is not None else None,
        )
        # Strong impacts can be assessed before a reference line is populated.
        # Weaker ones must also be on the edge of the previous passing lines.
        if (
            max(abs(a - b) for a, b in zip(cur.wheel_lat_force, prev.wheel_lat_force)) < 2000
            and abs(cur.yaw_rate - prev.yaw_rate) < 0.25
        ):
            evidence["veto"] = "no_wheel_or_yaw_response"
        elif len(offsets) < 3:
            if residual < 4.5:
                evidence["veto"] = "insufficient_track_position_evidence"
        elif abs(shift) < 1.0 or sum(off * shift < 0 for off in offsets) > len(offsets) * 0.2:
            evidence["veto"] = "insufficient_track_position_evidence"
        return evidence

    def observe(self, state):
        raw = state.raw
        now = raw.get("session_time_s")
        scope = (state.session_uid, state.session_epoch, state.player.car_index, state.track)
        if scope != self.scope or (number(now) and self.last_time is not None and now < self.last_time):
            old_scope, old_line = self.scope, self.line
            self.__init__()
            self.scope = scope
            if (
                old_scope
                and old_scope[0] == scope[0]
                and old_scope[2:] == scope[2:]
                and scope[1] > old_scope[1]
            ):
                # A flashback revokes the rewound lap. Earlier completed laps are
                # still observations the driver had at the restored position.
                for cell, passes in old_line.items():
                    retained = deque((p for p in passes if p[0] < state.lap_number), maxlen=12)
                    if retained:
                        self.line[cell] = retained
        if not number(now) or raw.get("session_paused") or raw.get("result_status") != 2:
            self.motion.clear()
            self.pending = self.active = None
            return None
        if self.last_time == now:
            return self.active
        gap = self.last_time is not None and now - self.last_time > 0.23
        self.last_time = now
        if gap:
            self.motion.clear()
            self.pending = self.active = None
        if self.active and now - self.active["recognized_s"] > RADIO_SECONDS:
            self.active = None
        repeat_notice = None
        for event in _confirmed(state):
            rival, at = event["rival"], event["received_ms"]
            if not 0 <= state.source_timestamp_ms - at <= 1500:
                continue
            last = self.notices.get(rival)
            if last and (last[1] == event["event_id"] or at <= last[0]):
                continue
            self.notices[rival] = (at, event["event_id"])
            self.pending = None
            self.last_impact = now
            fresh = not last or at - last[0] > 5000
            if fresh:
                self.active = dict(
                    code=CAR_CONTACT,
                    id=event["event_id"],
                    rival=rival,
                    recognized_s=now,
                    observed_ms=at,
                    status="recognized",
                )
            else:
                repeat_notice = dict(
                    code=CAR_CONTACT,
                    id=event["event_id"],
                    rival=rival,
                    recognized_s=now,
                    observed_ms=at,
                    status="same_opponent_contact",
                )
        if raw.get("pit_status_code") != 0:
            self.pending = None
            self.motion.clear()
            if self.active and self.active["code"] == WALL_CONTACT:
                self.active = None
            return self.active
        cur = _Motion.read(state, now)
        if cur is None:
            self.motion.clear()
            self.pending = None
            return self.active
        prev = self.motion[-1] if self.motion else None
        if prev and prev.lap != cur.lap:
            self.motion.clear()
            self.pending = None
        self.motion.append(cur)
        while len(self.motion) > 1 and now - self.motion[0].time > 0.6:
            self.motion.popleft()
        if prev and prev.lap == cur.lap and 0.008 <= now - prev.time <= 0.23:
            self._learn_line(prev, cur)
            evidence = self._impact(prev, cur)
            if evidence is not None and self.pending is None:
                reason = next((m.veto for m in self.motion if m.veto), None)
                reason = reason or (
                    "damage_changed" if any(m.damage != cur.damage for m in self.motion) else None
                )
                reason = reason or evidence.pop("veto", None)
                note = dict(
                    code=WALL_CONTACT,
                    id=f"impact:{state.source_timestamp_ms}",
                    observed_ms=state.source_timestamp_ms,
                    recognized_s=now,
                    status="candidate",
                    **evidence,
                )
                if reason:
                    if self.active is None:
                        return dict(note, status=reason)
                elif now - self.motion[0].time >= 0.3:
                    self.pending = (now, cur.damage, note)
        if self.pending:
            start, baseline, note = self.pending
            if cur.veto or cur.damage != baseline:
                self.pending = None
                return self.active or dict(note, status=cur.veto or "damage_changed")
            if now - start >= CHECK_SECONDS:
                self.pending = None
                self.last_impact = now
                self.active = dict(note, recognized_s=now, status="recognized")
        return self.active or repeat_notice
