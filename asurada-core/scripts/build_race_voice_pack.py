"""Build whole sentences using the existing candidate adapters. Resume an identical build safely."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

core = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(core / "src"))
from asurada.race_voice_catalog import key, phrases, tv_reply_phrases

p = argparse.ArgumentParser()
p.add_argument(
    "--install",
    action="store_true",
    help="Atomically select a completed pack for the next speech service start",
)
p.add_argument("--candidates", type=Path, default=core.parent / "output/jp-voice-v1")
p.add_argument("--root", type=Path, required=True)
p.add_argument(
    "--runtime", type=Path, default=Path.home() / ".asurada/voice/asurada-zh-v1"
)
args = p.parse_args()
root = args.root.resolve()
root.mkdir(parents=True, exist_ok=True)
# Keep resumed and new builds from updating one candidate directory concurrently.
lock = (root / ".build.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX)
c = args.candidates
cfg = {
    "base": str(args.runtime.resolve() / "model"),
    "python": str(args.runtime.resolve() / ".venv/bin/python"),
}
ja = next(
    r
    for r in map(
        json.loads, (c / "training/clean-corpus.jsonl").read_text().splitlines()
    )
    if r["audio"].endswith("/report-415.67.wav")
)
for lang, weights, prompt, script in [
    (
        "zh",
        c / "training/clean-31.safetensors",
        c / "training/pilot8-dev/development-explanation-2.wav",
        "你的判断正确。刚才的数据已经更新。",
    ),
    ("ja", c / "japanese/asurada-ja-31.safetensors", Path(ja["audio"]), ja["text"]),
]:
    spec = {
        "adapter": lang + ".safetensors",
        "prompt": lang + "-prompt.wav",
        "transcript": script,
    }
    for src, dst in [
        (weights, root / spec["adapter"]),
        (prompt, root / spec["prompt"]),
    ]:
        if dst.exists() and dst.read_bytes() != src.read_bytes():
            raise ValueError("use a new pack directory for changed voice")
        if not dst.exists():
            shutil.copyfile(src, dst)
    cfg[lang] = spec
digest = hashlib.sha256()
with (Path(cfg["base"]) / "model.safetensors").open("rb") as weights:
    for chunk in iter(lambda: weights.read(4 * 1024**2), b""):
        digest.update(chunk)
cfg["base_sha256"] = digest.hexdigest()
config_file = root / "voice.json"
if config_file.exists():
    previous = json.loads(config_file.read_text())
    if previous.get("base_sha256", cfg["base_sha256"]) != cfg["base_sha256"]:
        raise ValueError("Use a new voice pack directory for different base weights")
with tempfile.TemporaryDirectory(dir=root) as tmp:
    saved = Path(tmp) / "voice.json"
    saved.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    os.replace(saved, config_file)
catalog = {}
for category, zh, ja in phrases():
    record = {"category": category, "zh": zh, "ja": ja}
    if key(zh) in catalog and catalog[key(zh)] != record:
        raise ValueError(zh)
    catalog[key(zh)] = record
# The untagged Chinese index has one default reading. Tagged dialogue jobs can
# select other original Japanese readings for the same Chinese caption.
recordings = list(catalog.values())
known = {(r["zh"], r["ja"]) for r in recordings}
for category, zh, ja in tv_reply_phrases():
    if (zh, ja) not in known:
        recordings.append(dict(category=category, zh=zh, ja=ja))
        known.add((zh, ja))
worker = core / "src/asurada/race_voice_render.py"
# This staging index permits isolated development replays before installation.
(root / "staging.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2))
bulk = {"corner_gear", "tyre_damage", "tyre_wear", "attack_gap"}
hot = {"strategy", "flag", "brake_countdown", "battle", "personality", "setback"}


def phase(row):
    if row["category"] in hot:
        return 0
    return 2 if row["category"] in bulk else 1


from asurada.personality_voice_worker import valid_voice_file
from asurada.race_voice_trim import prepare_clip

for group in range(3):
    for lang in ("zh", "ja"):
        batch = [[key(r[lang]), r[lang]] for r in recordings if phase(r) == group]
        batch = [[asset, text] for asset, text in batch
                 if not valid_voice_file(root / lang / (asset + ".wav"), text)]
        if not batch:
            continue
        subprocess.run(
            [cfg["python"], str(worker), str(root), lang, "--batch-size", "4"],
            input=json.dumps(batch),
            text=True,
            check=True,
        )

for row in recordings:
    for lang in ("zh", "ja"):
        file = root / lang / (key(row[lang]) + ".wav")
        prepare_clip(file)
        if not valid_voice_file(file, row[lang]):
            raise RuntimeError(f"Incomplete voice pack: {lang} {row[lang]}")
if sys.platform == "darwin":
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        binary = Path(tmp) / "race-player"
        subprocess.run(
            [
                "swiftc",
                "-O",
                str(core / "scripts/macos_race_player.swift"),
                "-o",
                str(binary),
            ],
            check=True,
        )
        os.replace(binary, root / "race-player")
cache = root / "catalog.json.tmp"
cache.write_text(json.dumps(catalog, ensure_ascii=False, indent=2))
cache.replace(root / "catalog.json")

if args.install:
    link = Path.home() / ".asurada/voice/race-current"
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() and not link.is_symlink():
        raise ValueError(f"Existing voice directory is not a release symlink: {link}")
    with tempfile.TemporaryDirectory(dir=link.parent) as tmp:
        candidate = Path(tmp) / "active"
        candidate.symlink_to(root, target_is_directory=True)
        os.replace(candidate, link)
