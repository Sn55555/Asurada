"""Numbered radio calls use the reviewed layout registry, never a telemetry segment index."""
from __future__ import annotations

import json
import math
from functools import lru_cache

from .paths import ASSET_ROOT


@lru_cache(maxsize=1)
def _layouts():
    try:
        data = json.loads((ASSET_ROOT / "data/tracks/verified_radio_corners.json").read_text())
    except (OSError, ValueError):
        return {}
    return data["layouts"] if isinstance(data, dict) and data.get("version") == 1 and isinstance(data.get("layouts"), dict) else {}


def _number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low < value <= high


@lru_cache(maxsize=64)
def verified_turns(track, length):
    layout = _layouts().get(track.casefold())
    if not isinstance(layout, dict) or layout.get("length_m") != length:
        return ()
    if not _number(length, 0, 30000):
        return ()
    anchors = {r["number"]:r for r in layout.get("anchors", ())
               if isinstance(r, dict) and type(r.get("number")) is int and _number(r.get("apex_m"), 0, length)}
    records = layout.get("turns")
    if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
        return ()
    numbers = [r.get("number") for r in records]
    if any(type(n) is not int or not 1 <= n <= 99 for n in numbers) or len(set(numbers)) != len(numbers):
        return ()
    result = []
    for row in records:
        if row.get("suspended") is True:
            continue
        apex, gear = row.get("apex_m"), row.get("gear")
        if not _number(apex, 0, length) or type(gear) is not int or not 1 <= gear <= 8:
            continue
        anchor = anchors.get(row["number"])
        if anchor is None or abs(anchor["apex_m"]-apex) > 8:
            continue
        deadline, brake, speed = (row.get(k) for k in ("entry_gear_by_m", "braking_start_m", "approach_kph"))
        reference, alternate = row.get("reference_only", False), row.get("alternate_gear")
        if type(reference) is not bool or reference and (speed is None or row.get("exit_gear") is not None):
            continue
        announce_turn = row.get("announce_turn", False)
        if type(announce_turn) is not bool or announce_turn and (not reference or not anchor.get("label_verified", True)):
            continue
        if alternate is not None and (not reference or type(alternate) is not int or not gear < alternate <= 8):
            continue
        if deadline is None and brake is None:
            continue
        if deadline is not None and not _number(deadline, 0, apex):
            continue
        if brake is not None and not _number(brake, 0, apex):
            continue
        if speed is not None and (deadline is None or not _number(speed, 0, 400)
                                  or not _number(row.get("earliest_m", 0), -1, deadline)):
            continue
        preview, preview_alt = row.get("exit_preview_gear"), row.get("exit_preview_alternate_gear")
        if preview is not None and (speed is None or type(preview) is not int or not 1 <= preview <= 8):
            continue
        if preview_alt is not None and (preview is None or type(preview_alt) is not int or not preview < preview_alt <= 8):
            continue
        preview_required = row.get("exit_preview_required", False)
        if type(preview_required) is not bool or preview_required and preview is None:
            continue
        if row.get("exit_gear") is not None and (type(row["exit_gear"]) is not int or row["exit_gear"] != gear + 1
                or row["exit_gear"] > 8 or not _number(row.get("exit_shift_m"), apex, length)):
            continue
        result.append(row)
    return tuple(result)


def verified_phrases():
    for layout in _layouts().values():
        if isinstance(layout, dict) and isinstance(layout.get("track"), str):
            for row in verified_turns(layout["track"], layout.get("length_m")):
                yield row


def zone_number(profile, name):
    layout = _layouts().get(profile.track.casefold(), {})
    if layout.get("length_m") != profile.lap_length_m:
        return None
    zones = layout.get("braking_zones", {})
    n = zones.get(name) if isinstance(zones, dict) else None
    return n if type(n) is int and 1 <= n <= 99 else None


def number_at_apex(profile, position):
    layout = _layouts().get(profile.track.casefold(), {})
    if layout.get("length_m") != profile.lap_length_m:
        return None
    matches = [r["number"] for r in layout.get("anchors", ())
               if r.get("label_verified", True) and abs(r["apex_m"]-position) <= 30]
    return matches[0] if len(matches) == 1 else None


def layout_matches_frame(profile, raw):
    length = raw.get("track_length_m")
    return length is None or (_number(length, 0, 30000) and abs(length-profile.lap_length_m) <= 20)


def upcoming_opening_turn(profile, distance):
    layout = _layouts().get(profile.track.casefold(), {})
    if layout.get("length_m") != profile.lap_length_m:
        return None
    for row in layout.get("anchors", ()):
        if row["number"] in (1, 2) and row["previous_m"] <= distance < row["apex_m"]:
            return row
    return None
