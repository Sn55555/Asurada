"""Estimate wear from recent start-line observations on the same set of tyres."""
import json
import math
import os
import re
from functools import lru_cache

from .paths import RUNTIME_ROOT
from .wheel_telemetry import WHEEL_NAMES, WHEEL_NAMES_JA, tyre_damage_values


def _stint(uid, epoch, car, lap, compound, age, raw):
    return (uid, epoch, car, compound, lap - age, raw.get("num_pit_stops"),
            (raw.get("tyre_sets") or {}).get("fitted_idx"))


# The runtime writer puts the session, epoch and lap in the header of each
# JSONL row. Decode one full snapshot per lap per file, not every car at 10 Hz.
_HEADER = re.compile(rb'^(.{0,512}?"lap_number"\s*:\s*\d+)\s*,')


@lru_cache(maxsize=96)
def _lap_starts(path, inode, size):
    samples = []
    previous = None
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_ino != inode:
            raise OSError("telemetry log rotated")
        while stream.tell() < size:
            line = stream.readline()
            if not line.endswith(b"\n"):
                break
            match = _HEADER.match(line)
            header = match.group(1) if match else None
            if header is not None and header == previous:
                continue
            row = json.loads(line)
            raw, player = row["raw"], row["player"]
            lap, tyre = row["lap_number"], player["tyre"]
            stint = _stint(row["session_uid"], row.get("session_epoch", 0), player["car_index"],
                           lap, tyre["compound"], tyre["age_laps"], raw)
            distance, length = raw.get("lap_distance_m"), raw.get("track_length_m")
            wheels = tyre_damage_values(raw.get("tyres_wear_pct"))
            near_line = (isinstance(distance, (float, int)) and isinstance(length, (float, int))
                         and length > 0 and 0 <= distance <= length * .02)
            valid = near_line and len(wheels) == 4 and raw.get("pit_status_code") == 0
            sample = (row["source_timestamp_ms"], stint, lap, wheels if valid else None)
            if samples and samples[-1][1:3] == (stint, lap) and samples[-1][3] is None:
                samples[-1] = sample
            else:
                samples.append(sample)
            if valid:
                previous = header
    return samples


def recent_lap_starts(state, directory):
    lap = state.lap_number
    tyre = state.player.tyre
    stint = _stint(state.session_uid, state.session_epoch, state.player.car_index, lap,
                   tyre.compound, tyre.age_laps, state.raw)
    starts = {}
    paths = [directory / "session_log.jsonl", *sorted(directory.glob("session_log.*.jsonl"), reverse=True)]
    for path in paths:
        try:
            info = path.stat()
            samples = _lap_starts(path, info.st_ino, info.st_size)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, KeyError):
            break
        stop = False
        for timestamp, identity, number, wheels in reversed(samples):
            if timestamp > state.source_timestamp_ms:
                continue
            if identity != stint or number < lap - 3 or number > lap:
                stop = True
                break
            if wheels is not None:
                starts[number] = wheels
        if stop or lap - 3 in starts:
            break
    return starts


def wear_forecast(state, thresholds, directory=RUNTIME_ROOT, *, language="zh"):
    current = tyre_damage_values(state.raw.get("tyres_wear_pct"))
    if len(current) != 4 or state.raw.get("pit_status_code") != 0 or state.player.tyre.age_laps < 2:
        return None
    starts = recent_lap_starts(state, directory)
    lap = state.lap_number
    if lap not in starts:
        return None
    first = lap
    while first - 1 in starts and all(starts[first][w] >= starts[first - 1][w] for w in current):
        first -= 1
    count = lap - first
    if count < 2 or any(current[w] < starts[lap][w] for w in current):
        return None
    rates = {w: (starts[lap][w] - starts[first][w]) / count for w in current}
    peak = max(rates.values())
    if peak <= 0:
        return None
    leaders = [w for w in current if rates[w] == peak]
    names = "、".join(WHEEL_NAMES[w] for w in leaders)
    if len(leaders) == 4:
        names = "四轮"
    projections = [min(100., current[w] + 2 * peak) for w in leaders]
    if len(set(projections)) == 1:
        projected = f"{projections[0]:.1f}%"
    else:
        projected = "、".join(f"{WHEEL_NAMES[w]} {value:.1f}%" for w, value in zip(leaders, projections))
    average_rate = sum(rates.values()) / 4
    average = sum(current.values()) / 4
    if language == "ja":
        names = "4輪とも" if len(leaders) == 4 else "、".join(WHEEL_NAMES_JA[w] for w in leaders) + "が"
        def estimate(label, threshold):
            if average >= threshold:
                return f"{label}の目安に達している"
            return f"{label}の目安まであと約{math.ceil((threshold - average) / average_rate)}周"
        projected_ja = (f"{projections[0]:.1f}%" if len(set(projections)) == 1 else
                        "、".join(f"{WHEEL_NAMES_JA[w]}は{v:.1f}%" for w, v in zip(leaders, projections)))
        manage = estimate("タイヤ温存", thresholds["tyre_wear_warn"])
        box = estimate("ピットイン", thresholds["tyre_wear_box"])
        return (f"直近{count}周で、{names}1周につき最大{peak:.1f}ポイント摩耗した。"
                f"このペースならあと2周で{projected_ja}の見込みだ。4輪の平均摩耗で{manage}、{box}だ。")

    def remaining(label, threshold):
        if average >= threshold:
            return f"已到{label}线"
        laps = math.ceil((threshold - average) / average_rate)
        return f"约 {laps} 圈到{label}线"
    manage = remaining("保胎", thresholds["tyre_wear_warn"])
    box = remaining("进站磨损", thresholds["tyre_wear_box"])
    return (f"{names}磨得最快，最近 {count} 圈每圈增加 {peak:.1f} 个百分点。"
            f"照这个节奏，再跑两圈预计到 {projected}。按四轮平均磨损，{manage}，{box}。")
