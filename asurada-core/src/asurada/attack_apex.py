"""Retrospective corner overlap estimates from F1 25 telemetry, independent of penalty events."""
from __future__ import annotations

from bisect import bisect_left
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from math import hypot

from .attack_forecast import number
from .attack_outcome import relative_position
from .attack_tactics import turn_angle
from .track_model import load_track_profile


@dataclass
class Frame:
    time: float
    distance: float
    heading: tuple
    rivals: dict


@lru_cache(maxsize=64)
def corner_windows(track):
    profile = load_track_profile(track)
    if not profile:
        return ()
    corners = sorted(profile.corner_apexes, key=lambda apex: apex.distance_m)
    windows = []
    for i, apex in enumerate(corners):
        d = apex.distance_m
        left = corners[i-1].distance_m if i else 0.
        right = corners[i+1].distance_m if i+1 < len(corners) else profile.lap_length_m
        # Test the mapped apex at three locations. Do not include the next element of an S-bend.
        radius = min(apex.window_m, (d-left)/2, (right-d)/2)
        if radius >= 5:
            windows.append((apex.name, d, radius))
    return tuple(windows)


def position_bounds(side, ahead):
    """Player reference point lead on its local tangent, positive when ahead.

    Sensitivity model for 2025 F1: both UDP origins on the centreline between the axles,
    the other car pointing forwards along the local tangent, its mirrors between the axles.
    FIA 2025 Technical Regulations 3.4 bound wheelbase at 3.6 m and half-width at 1 m.
    These are bounds under stated assumptions, not measured in-game part locations.
    """
    wheelbase = 3.6
    if side == "outside":
        return ahead - wheelbase, ahead + wheelbase
    return ahead - wheelbase - 1., ahead + 2 * wheelbase + 1.


def sample_positions(frames, distances, locations, target):
    observations = []
    for location in locations:
        i = bisect_left(distances, location)
        if i < 2 or i+1 >= len(frames):
            observations.append(dict(distance_m=location, side="unknown", reason="insufficient_apex_samples"))
            continue
        previous, following = frames[i-1:i+1]
        a, b = previous.rivals.get(target), following.rivals.get(target)
        if not a or not b or following.distance <= previous.distance:
            observations.append(dict(distance_m=location, side="unknown", reason="missing_pair_geometry"))
            continue
        u = (location-previous.distance)/(following.distance-previous.distance)
        ahead = -(a[0] + u*(b[0]-a[0]))
        lateral = a[1] + u*(b[1]-a[1])
        left = max(0, bisect_left(distances, location-12)-1)
        right = min(len(frames)-1, bisect_left(distances, location+12))
        angle = turn_angle(frames[left].heading, frames[right].heading)
        # The outside front-axle bound assumes the opponent still points forwards.
        # Corroborate that with consecutive world positions; reject spinning or diverging paths.
        dx, dz = b[3]-a[3], b[4]-a[4]
        hx, hz = previous.heading
        step = hypot(dx, dz)
        aligned = step > .2 and (dx*hx+dz*hz)/step >= .90
        side = "unknown"
        if aligned and abs(angle) >= 3 and 1.2 <= abs(lateral) <= 8 and a[1]*b[1] > 0:
            side = "inside" if lateral*angle < 0 else "outside"
        point = dict(distance_m=round(location, 2), clock_s=round(previous.time+u*(following.time-previous.time), 3),
                     player_reference_ahead_m=round(ahead, 2), preceding_reference_ahead_m=round(-a[0], 2),
                     rival_lateral_m=round(lateral, 2), turn_deg=round(angle, 1), side=side)
        if side != "unknown":
            lo, hi = position_bounds(side, ahead)
            # Relative order can change between packets. Include both bracketing readings
            # in the uncertainty around the interpolated location.
            spread = abs(a[0]-b[0])
            lo, hi = lo-spread, hi+spread
            if side == "inside":
                # Sample immediately before the crossing as well as the interpolated crossing.
                lo0, hi0 = position_bounds(side, -a[0])
                lo, hi = min(lo, lo0), min(hi, hi0)
            point["margin_range_m"] = [round(lo, 2), round(hi, 2)]
            point["estimate"] = ("supported" if (lo >= 0 if side == "inside" else lo > 0) else
                                 "not_supported" if (hi < 0 if side == "inside" else hi <= 0) else "uncertain")
        observations.append(point)
    return observations


def rotation_peak(frames, distances, apex, radius):
    # Peak path curvature is a second observable proxy, distinct from the inside kerb.
    # Smooth over 24 m and reject a peak clipped by the search window or in a reversal.
    candidates = []
    for i in range(bisect_left(distances, apex-radius), bisect_left(distances, apex+radius)):
        d = distances[i]
        left = max(0, bisect_left(distances, d-12)-1)
        right = min(len(frames)-1, bisect_left(distances, d+12))
        span = distances[right]-distances[left]
        if span >= 20:
            angle = turn_angle(frames[left].heading, frames[right].heading)
            candidates.append((abs(angle)/span, d, angle))
    if not candidates:
        return None
    strength, d, angle = max(candidates)
    if abs(angle) < 6 or abs(d-apex) > radius-3 or any(
            other*angle < 0 and rate >= .7*strength for rate, _, other in candidates):
        return None
    return d


def assess_pair(frames, distances, apex, radius, target):
    observations = sample_positions(frames, distances, (apex-radius, apex, apex+radius), target)
    sides = {p["side"] for p in observations}
    if len(sides) != 1 or "unknown" in sides:
        return "unknown", "line_or_turn_ambiguous", observations
    estimates = {p["estimate"] for p in observations}
    return observations[1]["side"], estimates.pop() if len(estimates) == 1 else "uncertain", observations


class ApexReview:
    """Bind targets on entry. Publish once, only after the car traverses the observation window."""

    def __init__(self):
        self.scope = None
        self.frames = deque(maxlen=300)

    def observe(self, state):
        raw, player = state.raw, state.player
        now, distance = number(raw.get("session_time_s")), number(player.lap_distance_m)
        scope = state.session_uid, state.session_epoch, state.track, player.car_index, player.lap
        previous = self.frames[-1] if self.frames else None
        if scope != self.scope or previous and (now is None or now < previous.time
                or now-previous.time > .35 or distance is None or distance < previous.distance-.5):
            self.frames.clear()
            previous = None
        self.scope = scope
        heading = raw.get("world_forward_dir") or {}
        hx, hz = number(heading.get("x")), number(heading.get("z"))
        settings = raw.get("tyre_rule_settings") or {}
        if (now is None or distance is None or distance < 0 or raw.get("pit_status_code") != 0
                or raw.get("result_status") != 2 or state.safety_car != "NONE" or raw.get("session_paused")
                or raw.get("marshal_zone_flag") not in (0, 1)
                or settings.get("formula") != 0 or settings.get("session_type") not in (15, 16, 17)
                or hx is None or hz is None or not .85 <= hypot(hx, hz) <= 1.01):
            self.frames.clear()
            return []
        windows = corner_windows(state.track)
        if not windows or previous and (now == previous.time or distance <= previous.distance):
            return []
        nearby = {}
        for car in state.rivals:
            if (car.lap != player.lap or abs(car.position-player.position) > 2 or car.pit_status != "NONE"
                    or "not_racing" in car.status_tags or car.lap_distance_m is None or abs(car.lap_distance_m-distance)>85):
                continue
            geo = relative_position(player, car, heading)
            if geo:
                nearby[car.car_index] = (*geo, car.position < player.position, car.world_position_x,
                                         car.world_position_z, car.name)
        h = hypot(hx, hz)
        self.frames.append(Frame(now, distance, (hx/h, hz/h), nearby))
        while self.frames and distance-self.frames[0].distance > 400:
            self.frames.popleft()
        results = []
        for name, apex, radius in windows:
            end = apex+radius+12
            if previous is None or not previous.distance < end <= distance:
                continue
            frames = list(self.frames)
            dist = [f.distance for f in frames]
            entry = bisect_left(dist, max(0., apex-radius-75))
            if dist[0] > apex-radius-25 or entry >= len(frames):
                continue
            # Bind the attacker behind the target during the approach, before looking at apex positions.
            approach = [f for f in frames[entry:] if f.distance < apex-radius]
            entrants = {}
            for f in approach:
                for target, (lead, _, ranked_ahead, _, _, rival_name) in f.rivals.items():
                    if ranked_ahead and 0 < lead <= 65:
                        entrants.setdefault(target, (rival_name, f.time))
            if not entrants:
                continue
            peak = rotation_peak(frames, dist, apex, radius)
            for target, (rival_name, bound_at) in entrants.items():
                side, estimate, samples = assess_pair(frames, dist, apex, radius, target)
                actual_path = sample_positions(frames, dist, (peak,), target)[0] if peak is not None else None
                centre = samples[1]
                agreement = "uncertain"
                if (actual_path and centre.get("side") == actual_path.get("side")
                        and centre.get("estimate") in {"supported", "not_supported"}
                        and actual_path.get("estimate") == centre["estimate"]):
                    agreement = centre["estimate"]
                # Emit a firm positional conclusion only if shifting the mapped apex
                # within its uncertainty window preserves both the line and the result.
                conclusion = agreement if agreement == estimate else "uncertain"
                results.append(dict(lap=player.lap, target=target, name=rival_name, apex=name,
                                    apex_m=apex, radius_m=radius, entry_s=bound_at, observed_s=now,
                                    side=side, positional_estimate=estimate, samples=samples,
                                    rotation_peak=actual_path, two_proxy_estimate=agreement,
                                    position_conclusion=conclusion,
                                    geometry_basis="uncalibrated_between_axles_bounds",
                                    control_and_track_limits="not_established",
                                    ruleset="FIA_F1_2025", scope="mapped_apex_geometry_only"))
        return results
