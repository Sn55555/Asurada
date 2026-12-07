"""Trim only digital silence before the onset. Retain 40 ms before any audible sample."""

import os
import sys
import tempfile
import wave
from array import array
from pathlib import Path


def prepare_clip(path, *, threshold=32, preroll=960):
    with wave.open(str(path), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
            1,
            2,
            24000,
        ):
            raise ValueError(f"Unexpected race voice format: {path}")
        params = source.getparams()
        raw = source.readframes(source.getnframes())
    samples = array("h", raw[: 24000 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    # About -60 dBFS. Restrict trimming to the quiet prefix.
    onset = next((i for i, v in enumerate(samples) if abs(v) > threshold), None)
    if onset is None:
        return 0
    cut = max(0, onset - preroll)
    if cut < 240:
        return 0
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        target = Path(directory) / "clip.wav"
        with wave.open(str(target), "wb") as wav:
            wav.setparams(params)
            wav.writeframes(raw[cut * 2 :])
        os.replace(target, path)
    return cut / 24000
