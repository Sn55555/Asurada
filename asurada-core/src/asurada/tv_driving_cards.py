"""Driving dialogue for the live microphone and the race announcer."""

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files

from .attack_forecast import number
from .radio_turns import number_at_apex, upcoming_opening_turn, verified_turns
from .dynamics_radio import WHEELSPIN, dynamics_line
from .personality_runtime import RACE_SESSIONS
from .track_model import CornerApex, load_track_profile
from .tv_dialogue import tv_dialogue_line
from .wheel_telemetry import TYRE_DAMAGE, WHEEL_NAMES, spoken_percent, tyre_alert, tyre_damage_values


@dataclass(frozen=True)
class Cue:
    line_id: str
    condition: str
    question: re.Pattern
    zh: str
    ja: str


@lru_cache(maxsize=1)
def _cues():
    with files(__package__).joinpath("dialogue_assets/driving-cues.tsv").open(encoding="utf-8") as stream:
        return tuple(Cue(r["line_id"], r["condition"], re.compile(r["question_pattern"], re.I),
                         r["zh"], r["ja"]) for r in csv.DictReader(stream, delimiter="\t"))


def _text(text):
    return re.sub(r"[？?！!。．，,、\s]", "", text or "").removeprefix("阿斯拉达")


def _matching(text):
    text = _text(text)
    return (cue for cue in _cues() if cue.question.fullmatch(text))


def driving_query_matches(text):
    return next(_matching(text), None) is not None


def _running(state):
    return (state is not None and state.raw.get("session_type") in RACE_SESSIONS
            and not state.raw.get("session_paused") and state.raw.get("result_status") == 2
            and 1 <= state.lap_number <= state.total_laps)


def _green(state):
    return (state.raw.get("pit_status_code") == 0 and not state.raw.get("pit_lane_timer_active")
            and state.safety_car == "NONE" and state.raw.get("marshal_zone_flag") in (0, 1)
            and state.raw.get("track_status") not in (3, 4, "YELLOW", "RED"))


def _track(state):
    p = state.player
    profile = load_track_profile(state.track)
    position = number(p.lap_distance_m)
    if profile and position is not None and 0 <= position < profile.lap_length_m:
        return profile, position
    return None, None


def _approaching(state, *, opening=False):
    """Only map named corners; the automatic 'Corner 01' labels are not official turn numbers."""
    profile, pos = _track(state)
    speed = number(state.player.speed_kph)
    if not profile or speed is None or not 40 <= speed <= 360 or not _green(state):
        return None
    if opening:
        row = upcoming_opening_turn(profile, pos)
        if row is None:
            return None
        apex = CornerApex(name=f"T{row['number']}", distance_m=row["apex_m"], window_m=0.)
    else:
        apex = min(profile.corner_apexes, key=lambda a: (a.distance_m - pos) % profile.lap_length_m, default=None)
    if not apex:
        return None
    delta = (apex.distance_m - pos) % profile.lap_length_m
    if not 1.5 <= delta / (speed / 3.6) <= 10.0:
        return None
    return profile, apex, delta


def _corner_kind(state, apex, profile):
    name = apex.name
    number = number_at_apex(profile, apex.distance_m)
    if number == 1:
        return "first_opener" if state.lap_number == 1 else "first_later"
    if number == 2:
        return "second"
    if "S Curve 1" in name:
        return "s_bend"
    if "Hairpin" in name or any("Hairpin" in z.name and 0 < apex.distance_m - z.start_m <= 260
                                for z in profile.braking_zones):
        return "hairpin"
    return None


# Miami game coordinate, not official corner number. Recomputed by
# scripts/tv_measure_miami_corners.py on laps 2–28 of the archived race.
_MIAMI_APEX = {
    "miami_r40": 420, "miami_right_angle": 420, "miami_fast_left": 1215,
    "miami_l36": 3155, "miami_r42": 3285, "miami_rising_left": 3485,
    "miami_l65": 3485, "miami_second_right": 3515, "miami_l28": 4930,
}
_MIAMI_LEFT = {1215, 1650, 3155, 3485, 3600, 4930}


def _gear_difference(state, profile, pos, apex):
    matches = [row for row in verified_turns(profile.track, profile.lap_length_m)
               if abs(row["apex_m"] - apex.distance_m) <= 30]
    target = matches[0]["gear"] if len(matches) == 1 else None
    return (target and type(state.raw.get("gear")) is int and state.raw["gear"] == target + 1
            and any(z.start_m <= pos < z.end_m and pos < apex.distance_m <= z.end_m + 150
                    for z in profile.braking_zones))


def _conditions(cue, state, question):
    kind = cue.condition
    raw = state.raw
    if kind == "teach":
        return True
    if raw.get("pit_status_code") != 0 or raw.get("pit_lane_timer_active"):
        return None
    wet = state.weather in {"LightRain", "HeavyRain", "Storm"}
    yellow = raw.get("marshal_zone_flag") == 3
    if kind == "wheelspin_question":
        profile, pos = _track(state)
        return bool(profile and profile.classify(pos).zone_type == "exit_traction"
                    and dynamics_line(state) == WHEELSPIN)
    if kind == "wet":
        return wet
    if kind == "yellow":
        return yellow
    if kind == "sc":
        return state.safety_car == "FULL"
    if kind == "body":
        parts = ("floor_damage_pct",) if "底板" in question else ("floor_damage_pct", "sidepod_damage_pct", "diffuser_damage_pct")
        return any(75 <= value <= 100 for key in parts
                   if (value := number(raw.get(key))) is not None)
    if kind == "engine_worn":
        damage = number(raw.get("engine_damage_pct"))
        return (damage is not None and 60 <= damage <= 100 and raw.get("engine_blown") is False
                and raw.get("engine_seized") is False and (number(state.player.speed_kph) or 0) > 0)
    if kind == "engine_failed":
        return raw.get("engine_blown") is True or raw.get("engine_seized") is True
    if kind == "severe_tyre":
        damage, wear = raw.get("tyres_damage_pct"), raw.get("tyres_wear_pct")
        alert = tyre_alert(damage, wear)
        confirmed = tyre_damage_values(damage)
        observed_wear = tyre_damage_values(wear)
        return (alert and alert[0] == TYRE_DAMAGE and any(
            val >= 85 and wheel in observed_wear and val > observed_wear[wheel] + 1
            for wheel, val in confirmed.items()))
    if kind == "early":
        return 1 <= state.lap_number <= 2 and state.total_laps - state.lap_number >= 5
    if kind == "last":
        return 0 <= state.total_laps - state.lap_number <= 1
    if not _green(state):
        return None
    profile, pos = _track(state)
    if not profile:
        return None
    if kind == "braking":
        return any(z.start_m <= pos < z.end_m for z in profile.braking_zones)
    if kind == "straight":
        current = next((s for s in profile.semantic_segments if s.start_m <= pos < s.end_m), None)
        if current and current.zone_type == "deployment_straight":
            # A semantic split within the same mapped straight is not its endpoint.
            end = current.end_m
            for segment in profile.semantic_segments:
                if segment.start_m == end and segment.zone_type == "deployment_straight":
                    end = segment.end_m
            remaining = int((end - pos) // 100) * 100
            if 100 <= remaining <= 2500:
                return remaining
        return None
    ahead = _approaching(state, opening=kind in ("first_opener", "first_later", "second"))
    if not ahead:
        return None
    profile, apex, delta = ahead
    if kind in ("gear", "miami_left_downshift"):
        if kind == "miami_left_downshift" and (profile.track != "Miami" or apex.distance_m not in _MIAMI_LEFT):
            return None
        return _gear_difference(state, profile, pos, apex)
    if kind in _MIAMI_APEX:
        if profile.track != "Miami" or int(profile.lap_length_m) != 5412:
            return None
        if kind == "miami_second_right":
            ordered = sorted(profile.corner_apexes, key=lambda a: (a.distance_m-pos) % profile.lap_length_m)
            return (len(ordered) >= 2 and apex.distance_m == 3485 and ordered[1].distance_m == _MIAMI_APEX[kind]
                    and (ordered[1].distance_m-pos) / (state.player.speed_kph / 3.6) <= 9)
        return apex.distance_m == _MIAMI_APEX[kind]
    if kind == "hairpin_exit":
        return (profile.track == "Austria" and apex.name == "T3 Apex"
                and any(s.name == "Back Straight" and s.start_m == 1520 for s in profile.semantic_segments))
    return _corner_kind(state, apex, profile) == kind


def _words(cue, value=True):
    source = tv_dialogue_line(cue.line_id)
    if cue.zh == "@straight":
        zh, ja = f"这段直道还剩大约{value}米。", f"この直線は、あとおよそ{value}メートルだ。"
    elif cue.zh.startswith("#"):
        idx = int(cue.zh[1:]) - 1
        zh, ja = (word.split("。")[idx] + "。" for word in (source.chinese, source.japanese))
    else:
        zh, ja = cue.zh or source.chinese, cue.ja or source.japanese
    use = ("exact" if (zh, ja) == (source.chinese, source.japanese)
           else "excerpt" if zh in source.chinese and ja in source.japanese else "adapted")
    return dict(tv_dialogue_id=cue.line_id, tv_dialogue_use=use, tv_dialogue_zh=zh, tv_dialogue_ja=ja)


def driving_query_words(state, text):
    if _running(state):
        for cue in _matching(text):
            if value := _conditions(cue, state, text):
                return _words(cue, value)
    return None


_JAPANESE_WHEELS = {"rl": "左リア", "rr": "右リア", "fl": "左フロント", "fr": "右フロント"}


# Short calls for distinct open approaches. The other bends in the reference
# lap are too closely spaced for a useful unsolicited radius/gear lecture.
_MIAMI_ALERTS = {
    420: ("tv13-028368", "前方接近直角的右弯。", "前方は直角に近い右コーナー。"),
    1215: ("tv18-101780", "前面是一个较缓的左弯。", "前方は緩い左コーナーだ。"),
    3155: ("tv34-104998", "前方左弯。", "前方は左コーナー。"),
    4930: ("tv16-094009", "前方急左弯。", "前方はきつい左コーナー。"),
}


def _bound(line_id, zh, ja):
    return dict(tv_dialogue_id=line_id, tv_dialogue_use="adapted",
                tv_dialogue_zh=zh, tv_dialogue_ja=ja)


def _pit_warning():
    line = tv_dialogue_line("tv01-087006")
    return _bound(line.line_id, "维修区超速，请减速。", "ピットレーンで速度超過。速度を落としたまえ。")


def _tyre_warning(wheel, percent):
    line = tv_dialogue_line("tv28-084142")
    zh = f"轮胎受损。{WHEEL_NAMES[wheel]}，{spoken_percent(percent)}。"
    ja = f"タイヤに損傷。{_JAPANESE_WHEELS[wheel]}、{percent}パーセント。"
    return _bound(line.line_id, zh + line.chinese.split("。")[-2] + "。",
                  ja + line.japanese.split("。")[-2] + "。")


def _blister_warning(wheel):
    return _bound("tv36-111173", f"{WHEEL_NAMES[wheel]}已经起泡。", f"{_JAPANESE_WHEELS[wheel]}タイヤにブリスター発生。")


@lru_cache(maxsize=None)
def _source_words(kind):
    return _words(next(cue for cue in _cues() if cue.condition == kind))


def _severe_tyre_alert(state, fallback):
    raw = state.raw
    damage = tyre_damage_values(raw.get("tyres_damage_pct"))
    wear = tyre_damage_values(raw.get("tyres_wear_pct"))
    if tyre_alert(raw.get("tyres_damage_pct"), raw.get("tyres_wear_pct")) != (TYRE_DAMAGE, fallback):
        return None
    wheels = [w for w in damage if w in wear and damage[w] >= 85 and damage[w] - wear[w] > 1]
    if wheels:
        wheel = max(wheels, key=damage.get)
        return _tyre_warning(wheel, round(damage[wheel]))
    return None


def driving_idle_reports(state):
    if not _running(state):
        return
    raw = state.raw
    speed = number(state.player.speed_kph)
    if speed is None:
        return
    if raw.get("pit_status_code") in (1, 2) and raw.get("pit_lane_timer_active") is True:
        limit = raw.get("pit_speed_limit_kph")
        if type(limit) is int and 30 <= limit <= 120 and speed > limit + 2:
            yield {**_pit_warning(), "tv_alert_key": f"pit:{raw.get('num_pit_stops')}"}
        return
    if not _green(state) or speed < 60:
        return
    if any(75 <= value <= 100 for key in ("floor_damage_pct", "sidepod_damage_pct", "diffuser_damage_pct")
           if (value := number(raw.get(key))) is not None):
        yield {**_source_words("body"), "tv_alert_key": "body", "tv_once_per_session": True}
    blisters = tyre_damage_values(raw.get("tyre_blisters_pct"))
    if len(blisters) == 4 and max(blisters.values()) >= 10:
        wheel = max(blisters, key=blisters.get)
        yield {**_blister_warning(wheel), "tv_alert_key": f"blister:{wheel}:{raw.get('num_pit_stops')}",
                "tv_once_per_session": True}
    if state.weather in ("HeavyRain", "Storm"):
        yield {**_source_words("wet"), "tv_alert_key": "heavy-rain", "tv_once_per_session": True}
    if corner := _corner_report(state):
        yield corner


def driving_phrases():
    for cue in _cues():
        values = range(100, 2501, 100) if cue.condition == "straight" else (True,)
        for value in values:
            words = _words(cue, value)
            yield cue.line_id, words["tv_dialogue_zh"], words["tv_dialogue_ja"]
    extra = [_pit_warning(), *(_blister_warning(wheel) for wheel in WHEEL_NAMES),
             *(_bound(*values) for values in _MIAMI_ALERTS.values())]
    for wheel in WHEEL_NAMES:
        extra.extend(_tyre_warning(wheel, pct) for pct in range(85, 101))
    for words in extra:
        yield words["tv_dialogue_id"], words["tv_dialogue_zh"], words["tv_dialogue_ja"]


def driving_alert_words(state, action_code, fallback_text):
    if not _running(state):
        return None
    if action_code == TYRE_DAMAGE:
        return _severe_tyre_alert(state, fallback_text)
    if action_code == "NONE":
        return next(driving_idle_reports(state), None)
    return None


def _corner_report(state):
    # Only announce on an unloaded approach, with time for the complete line before turn-in.
    brake, steer = number(state.raw.get("brake")), number(state.raw.get("steer"))
    if (brake is None or steer is None or brake > .05 or abs(steer) > .12
            or "unstable" in state.player.status_tags or state.raw.get("current_lap_invalid")
            or dynamics_line(state) or any(g is None or g < 2.0 for g in
                                       (state.player.gap_ahead_s, state.player.gap_behind_s))):
        return None
    ahead = _approaching(state)
    # Preserve the descriptive calls on other layouts. Where a numbered opening
    # was authored, measure the actual T1/T2 from the verified lap geometry.
    profile, _ = _track(state)
    if profile and any(a.name.startswith("T1") for a in profile.corner_apexes):
        ahead = _approaching(state, opening=True) or ahead
    if not ahead:
        return None
    profile, apex, delta = ahead
    seconds = delta / (state.player.speed_kph / 3.6)
    # Reserve a reaction margin before the first mapped braking zone on this approach.
    for zone in profile.braking_zones:
        to_braking = (zone.start_m - state.player.lap_distance_m) % profile.lap_length_m
        if 0 < to_braking < delta:
            seconds = min(seconds, to_braking / (state.player.speed_kph / 3.6))
    if not 2.5 <= seconds <= 8.0:
        return None
    if profile.track == "Miami" and profile.lap_length_m == 5412 and apex.distance_m in _MIAMI_ALERTS:
        words = _bound(*_MIAMI_ALERTS[apex.distance_m])
        return {**words, "tv_max_seconds": seconds - .65,
                "tv_alert_key": f"miami:{apex.distance_m:g}", "tv_once_per_session": True}
    kind = _corner_kind(state, apex, profile)
    cue = next((c for c in _cues() if c.condition == kind), None)
    if cue:
        target_lap = state.lap_number + int(apex.distance_m < state.player.lap_distance_m)
        return {**_words(cue), "tv_max_seconds": seconds - .65, "tv_alert_key": f"{state.track}:{target_lap}:{apex.name}"}
    return None
