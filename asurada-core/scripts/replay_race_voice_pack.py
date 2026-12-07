"""Replay archived frames through the current scheduler and the installed bilingual lookup."""

import argparse
import json
import resource
import sys
import tempfile
import wave
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import attack_forecast_archive_replay as replay

from asurada.battle_speech import phrase_seconds
from asurada.race_voice import RaceVoice


def main():
    p = argparse.ArgumentParser()
    p.add_argument("logs", type=Path)
    p.add_argument("uid")
    p.add_argument("output", type=Path)
    p.add_argument("--pack", type=Path)
    p.add_argument("--language", choices=("zh", "ja"), default="zh")
    args = p.parse_args()
    backend = RaceVoice(args.pack, args.language) if args.pack else None
    rows = []

    class Radio(replay.RadioClock):
        def start(self, job):
            route, path, spoken = (
                backend.resolve(job) if backend else ("inventory", None, None)
            )
            if path is not None and path.is_file():
                with wave.open(str(path)) as wav:
                    duration = wav.getnframes() / wav.getframerate()
            elif backend:
                duration = 0
            else:
                duration = phrase_seconds(job.speak_text)
            self.durations[job.speak_text] = duration
            rows.append(
                dict(
                    frame=self.index,
                    category=job.source_kind,
                    code=job.action_code,
                    route=route,
                    text=job.speak_text,
                    spoken=spoken,
                    duration=duration,
                )
            )
            if backend and path is None:
                raise FileNotFoundError("uncached race radio: " + job.action_code)
            return super().start(job)

    with tempfile.TemporaryDirectory() as d, patch.object(replay, "RadioClock", Radio):
        out = Path(d) / "stream"
        replay.replay(args.logs, args.uid, {}, out, discard_out_of_order=True)
        evidence = json.loads(out.with_suffix(".json").read_text())
    args.output.write_text(
        json.dumps(
            dict(
                frames=evidence["frames"],
                discarded_out_of_order=evidence["discarded_out_of_order"],
                source=evidence["archive_sha256"],
                language=args.language,
                peak_replay_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                * (1 if sys.platform == "darwin" else 1024),
                routes=dict(Counter(r["route"] for r in rows)),
                starts=rows,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
