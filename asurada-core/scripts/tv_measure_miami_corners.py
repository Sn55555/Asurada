"""Reproduce Miami reference-line measurements from archived, rotated race snapshots."""

from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median, quantiles

from asurada.track_model import load_track_profile


def measure(root=None):
    root = root or Path(__file__).resolve().parents[2]
    folder = root / "output/live-telemetry-20261123-004337"
    manifest = json.loads((root / "output/miami-live-radio-fix-20261123/final/race.json").read_text())["archive_sha256"]
    apexes = load_track_profile("Miami").corner_apexes
    samples = defaultdict(lambda: defaultdict(list))
    for name, expected in sorted(manifest.items()):
        if name == "session_log.jsonl":
            continue  # Reused by the receiver; the rotated files contain laps 2–28.
        digest = sha256()
        with (folder / name).open("rb") as stream:
            for index, line in enumerate(stream):
                digest.update(line)
                if index % 2:
                    continue
                frame = json.loads(line)
                if frame["session_uid"] != "209786566427720173" or frame["track"] != "Miami":
                    raise ValueError(f"Unexpected capture identity: {name}")
                car = frame["player"]
                pos = car.get("lap_distance_m")
                lap = frame["lap_number"]
                if pos is None or not 2 <= lap <= 28 or car["pit_status"] != "NONE":
                    continue
                for apex in apexes:
                    if abs(pos - apex.distance_m) < 110:
                        raw = frame["raw"]
                        samples[apex.distance_m][lap].append((
                            pos, (car["world_position_x"], car["world_position_z"]),
                            car["world_position_y"], raw["steer"], raw["world_forward_dir"]))
        if digest.hexdigest() != expected:
            raise ValueError(f"Archive checksum mismatch: {name}")
    rows = {}
    for distance, laps in sorted(samples.items()):
        radii, turns, rises, steers = [], [], [], []
        for frames in laps.values():
            refs = [min(frames, key=lambda f: abs(f[0]-distance-offset)) for offset in (-45,-35,0,35,45)]
            if any(abs(f[0]-distance-offset) > 12 for f,offset in zip(refs,(-45,-35,0,35,45))):
                continue
            start, before, apex, after, end = refs
            if apex[3] is None:
                continue
            a,b,c = before[1],apex[1],after[1]
            cross = (b[0]-a[0])*(c[1]-b[1]) - (b[1]-a[1])*(c[0]-b[0])
            if abs(cross)<1:
                continue
            # Circumradius of three observed positions, in the horizontal plane.
            radii.append(math.dist(a,b)*math.dist(b,c)*math.dist(a,c)/abs(2*cross))
            u,v=start[4],end[4]
            turns.append(math.degrees(math.atan2(u["x"]*v["z"]-u["z"]*v["x"],u["x"]*v["x"]+u["z"]*v["z"])))
            rises.append(after[2]-before[2])
            steers.append(apex[3])
        if len(radii)>=2:
            rows[int(distance)] = dict(laps=len(radii), radius_quartiles_m=[round(x) for x in quantiles(radii,n=4)],
                heading_quartiles_deg=[round(x) for x in quantiles(turns,n=4)],
                rise_quartiles_m=[round(x,2) for x in quantiles(rises,n=4)], steer=round(median(steers),2))
    return rows


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
