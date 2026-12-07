"""Prepare the fixed TV lines used in races with the selected pack's own voice."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

core = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(core / "src"))
from asurada.personality_voice_worker import valid_voice_file
from asurada.race_voice_catalog import key, race_query_phrases, tv_reply_phrases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(os.environ.get(
        "ASURADA_RACE_VOICE_PACK", "~/.asurada/voice/race-current")))
    parser.add_argument("--pairs", type=Path, help="Render just these bilingual replay utterances (JSON pairs)")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    config = json.loads((root / "voice.json").read_text())
    rows = ([("tv_replay", pair["zh"], pair["ja"]) for pair in json.loads(args.pairs.read_text())]
            if args.pairs else [*tv_reply_phrases(), *race_query_phrases()])
    for index, lang in enumerate(("zh", "ja"), start=1):
        texts = dict.fromkeys(row[index] for row in rows)
        missing = [[key(text), text] for text in texts
                   if not valid_voice_file(root / lang / (key(text) + ".wav"), text)]
        if missing:
            print(f"{lang}: rendering {len(missing)} missing lines", flush=True)
            subprocess.run(
                [config["python"], str(core / "src/asurada/race_voice_render.py"), str(root), lang],
                input=json.dumps(missing, ensure_ascii=False), text=True, check=True,
            )
        for text in texts:
            if not valid_voice_file(root / lang / (key(text) + ".wav"), text):
                raise ValueError(f"{lang}: missing or invalid TV audio for {text}")
        print(f"{lang}: {len(texts)} complete WAVs ready", flush=True)


if __name__ == "__main__":
    main()
