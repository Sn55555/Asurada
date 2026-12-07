"""Isolated, cancellable MLX synthesis for a versioned Asurada voice pack."""

import argparse
import fcntl
import json
import os
import re
import sys
import tempfile
import wave
from pathlib import Path
if __package__:
    from .race_translation import gap_translation_error, has_timed_gap, japanese_radio_reading
else:
    from race_translation import gap_translation_error, has_timed_gap, japanese_radio_reading


def japanese_dialogue(text):
    # Only the optional free-dialogue process calls the local translator.
    import urllib.request

    payload = {
        "model": os.getenv("ASURADA_RACE_TRANSLATION_MODEL", "qwen3:4b"),
        "messages": [
            {
                "role": "system",
                "content": "Translate into terse, natural Japanese pit radio. Keep each fact, driver, direction, number and negation. Use Arabic digits for time gaps. No preamble, polite endings, additional action, trend or lap. Return the Japanese words to speak."
                + (" Keep the instruction to defend: use 守りを優先 or ディフェンス, not military terms." if "防守" in text else "")
                + (" Translate 刚才那一圈 as 先ほどのラップ." if "刚才那一圈" in text else ""),
            },
            {"role": "user", "content": text},
        ],
        "format": {"type": "object", "properties": {"japanese": {"type": "string"}}, "required": ["japanese"]},
        "stream": False,
        "think": False,
        "keep_alive": 0,
        "options": {
            "temperature": 0,
            "num_ctx": min(4096, max(512, 4 * len(text) + 200)),
            "num_predict": min(768, max(64, 2 * len(text) + 32)),
        },
    }
    for _ in range(2):
        request = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=90) as response:
            translated = json.loads(json.load(response)["message"]["content"])["japanese"].strip()
        if len(translated) > max(40, 4 * len(text)) or not any("ぁ" <= c <= "ヿ" for c in translated):
            raise ValueError("Japanese dialogue translation unavailable")
        error = gap_translation_error(text, translated)
        if not error:
            return translated
        payload["messages"][0]["content"] += " " + error
    raise ValueError("Japanese dialogue translation changed telemetry: " + error)


def synthesize(root, language, requests, *, dialogue=False, batch_size=1, seed=42, resident=None, publish_chunk=None,
               streaming_interval=0.96):
    import mlx.core as mx

    # Keep the offline builder from retaining gigabytes of unused Metal buffers.
    mx.set_cache_limit(128 * 1024**2)
    import mlx.nn as nn
    import numpy as np
    from mlx_audio.tts.utils import load_model

    cfg = json.loads((root / "voice.json").read_text())
    spec = cfg[language]
    model = None

    class Projection(nn.Module):
        def __init__(self, base, a, b):
            super().__init__()
            self.base, self.a, self.b = base, a, b

        def __call__(self, x):
            return self.base(x) + ((x @ self.a) @ self.b).astype(x.dtype)

    def load():
        model = load_model(cfg["base"])
        w = mx.load(str(root / spec["adapter"]))
        layer = model.talker.model.layers[-1].self_attn
        for proj in ("q_proj", "v_proj"):
            pre = f"talker.model.layers.{len(model.talker.model.layers) - 1}.self_attn.{proj}."
            setattr(
                layer,
                proj,
                Projection(getattr(layer, proj), w[pre + "a"], w[pre + "b"]),
            )
        model.extract_speaker_embedding = lambda *a, **k: w["asurada_voice"]
        return model

    if __package__:
        from .personality_voice_worker import max_voice_seconds, valid_voice_file
    else:
        from personality_voice_worker import max_voice_seconds, valid_voice_file

    if resident is not None:
        if not resident:
            resident.append(load())
        model = resident[0]

    def usable(asset, text):
        dest = root / language / (asset + ".wav")
        if dialogue and language == "ja":
            try:
                translated = dest.with_suffix(".txt").read_text()
                if gap_translation_error(text, translated):
                    return False
                text = translated
            except FileNotFoundError:
                return False
        return valid_voice_file(dest, text)

    def store(asset, text, x):
        dest = root / language / (asset + ".wav")
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            path = Path(tmp) / "clip.wav"
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, model.sample_rate, 0, "NONE", ""))
                f.writeframes(
                    np.rint(np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
                )
            if __package__:
                from .race_voice_trim import prepare_clip
            else:
                from race_voice_trim import prepare_clip
            if language == "zh" and (text == "跟车加速。" or
                    asset == "b276dc16453571dba17e3ac1f66d820505fa8e50b86296f68063f93f0d9f0d0d"):
                prepare_clip(path, threshold=128, preroll=1920)
            else:
                prepare_clip(path)
            os.replace(path, dest)

    def reading(text):
        if language == "zh":
            if "刹车点" in text or "报三二一" in text:
                if __package__:
                    from .race_voice_catalog import brake_zone_reading
                else:
                    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                    from asurada.race_voice_catalog import brake_zone_reading
                text = re.sub(r"Corner \d+ Braking|T\d+ (?:Hairpin Braking|Braking|Turn-in Build)|S Curves Entry",
                              lambda match: brake_zone_reading(match.group(), "zh"), text)
            text = re.sub(r"^Corner 0*(\d+) Apex，", r"第\1段弯心，", text)
            text = re.sub(r"\bT0*(\d+)(?=[/，])", r"\1号弯", text)
            if text == "动态不稳定":
                return "动态不稳定！"
            return text.replace("隼人", "笋人")
        # Explicit kana preserves the four morae in コーナー on this short call.
        if text == "第8コーナー、6速。":
            return "だいはちコーナー、ろくそく。"
        if text == "第3コーナー、進入、4速。":
            return "だいさんコーナー、進入、4速。"
        if text == "第10コーナー、進入、2速。":
            return "だいじゅうコーナー、しんにゅう、にそく。"
        return text

    pending = {}
    for asset, text in requests:
        if (
            not text.strip()
            or len(asset) != 64
            or any(c not in "0123456789abcdef" for c in asset)
        ):
            raise ValueError("invalid race voice asset")
        if not usable(asset, text):
            pending[asset] = text
    (root / language).mkdir(exist_ok=True)
    reviewed = {
        ("zh", "安全车出动。"): 137,
        ("zh", "安全车本圈驶离，准备重启。"): 137,
        ("zh", "安全车已驶离。"): 137,
        ("ja", "セーフティカーが出た。"): 137,
        ("ja", "セーフティカーはこの周で戻る。再スタートに備えろ。"): 137,
        ("ja", "セーフティカーはピットに戻った。"): 137,
        ("ja", "イチ！"): 192,
        ("ja", "第8コーナー、6速。"): 237,
        ("zh", "动态不稳定"): 192,
        ("zh", "你在追近。留意入弯的空位。"): 192,
        ("zh", "刹车时距离在缩短。保持线路。"): 137,
        ("zh", "出弯速度比前车快，继续追。"): 137,
        ("zh", "跟车加速。"): 192,
        ("zh", "你比他快，追。"): 192,
        ("ja", "立ち上がりで詰めている。追撃を続けろ。"): 137,
        ("ja", "立ち上がりで詰めろ。"): 42,
        ("ja", "進入で空くラインを見ろ。"): 137,
        ("ja", "ストレートエンドだ。前のマシンのブレーキに注意。"): 192,
    }
    if batch_size > 1 and pending:
        model = load()
        # Group similar lengths to avoid padding large gaps within a batch.
        items = sorted((pair for pair in pending.items() if (language, pair[1]) not in reviewed), key=lambda x: len(x[1]))
        for start in range(0, len(items), batch_size):
            group = items[start : start + batch_size]
            mx.random.seed(seed)
            texts = [reading(t) for _, t in group]
            limit = max(120, max(map(len, texts)) * 10)
            for part in model.batch_generate(
                texts=texts,
                ref_audio=str(root / spec["prompt"]),
                ref_text=spec["transcript"],
                lang_code="chinese" if language == "zh" else "japanese",
                temperature=0.5,
                max_tokens=limit,
            ):
                asset, text = group[part.sequence_idx]
                x = np.asarray(part.audio).ravel()
                if (
                    part.token_count
                    >= min(
                        limit, max(75, len(model.tokenizer.encode(reading(text))) * 6)
                    )
                    or not 0.2 <= len(x) / model.sample_rate <= max_voice_seconds(text)
                    or not np.isfinite(x).all()
                    or np.max(abs(x)) <= 0.015
                ):
                    continue
                store(asset, text, x)
                print(language, asset, text, flush=True)
            mx.clear_cache()
    for asset, text in pending.items():
        dest = root / language / (asset + ".wav")
        if usable(asset, text):
            continue
        with (dest.parent / (asset + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if usable(asset, text):
                continue
            read_gap = dialogue and language == "ja" and has_timed_gap(text)
            if dialogue and language == "ja" and not re.search("[ぁ-ヿ]", text):
                text = japanese_dialogue(text)
            pronunciation = japanese_radio_reading(text) if read_gap else reading(text)
            if model is None:
                model = load()
            limit = max(120, len(text) * 10)
            preferred_seed = reviewed.get((language, text), seed)
            for attempt_seed in dict.fromkeys((preferred_seed, 137, 192)):
                mx.random.seed(attempt_seed)
                generated = model.generate(
                    text=pronunciation,
                    ref_audio=str(root / spec["prompt"]),
                    ref_text=spec["transcript"],
                    lang_code="chinese" if language == "zh" else "japanese",
                    temperature=0.5,
                    max_tokens=limit,
                    **({"stream": True, "streaming_interval": streaming_interval} if publish_chunk else {}),
                )
                parts = []
                tokens = 0
                for part in generated:
                    parts.append(part)
                    tokens += part.token_count
                    if publish_chunk:
                        samples = np.asarray(part.audio).ravel()
                        if tokens >= limit or not np.isfinite(samples).all():
                            raise ValueError("invalid streaming audio")
                        if len(samples):
                            publish_chunk(np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(),
                                          model.sample_rate)
                if not parts or any(p.token_count >= limit for p in parts):
                    continue
                x = np.concatenate([np.asarray(p.audio).ravel() for p in parts])
                if (
                    np.isfinite(x).all()
                    and 0.2 <= len(x) / model.sample_rate <= max_voice_seconds(text)
                    and np.max(np.abs(x)) > 0.015
                ):
                    break
                if publish_chunk:
                    raise ValueError("invalid streaming reply")
            else:
                raise ValueError(f"failed to render {text}")
            store(asset, text, x)
            if dialogue and language == "ja":
                with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                    transcript = Path(tmp) / "spoken.txt"
                    transcript.write_text(text)
                    os.replace(transcript, dest.with_suffix(".txt"))
            print(language, asset, text, flush=True)
        mx.clear_cache()


def serve(root, language):
    from contextlib import redirect_stdout
    resident = []
    with redirect_stdout(sys.stderr):
        synthesize(root, language, [], resident=resident)
    for line in sys.stdin:
        try:
            asset, text, dialogue, directory = json.loads(line)
            # Each file is private to the active turn. Notify only after the WAV
            # is closed; the shared cache is committed only after full validation.
            def publish(pcm, rate):
                with tempfile.NamedTemporaryFile(dir=directory, suffix=".wav", delete=False) as file:
                    with wave.open(file, "wb") as clip:
                        clip.setparams((1, 2, rate, 0, "NONE", ""))
                        clip.writeframes(pcm)
                print("chunk " + Path(file.name).name, file=protocol, flush=True)
            protocol = sys.stdout
            with redirect_stdout(sys.stderr):
                synthesize(root, language, [(asset, text)], dialogue=dialogue, resident=resident,
                           publish_chunk=publish if directory else None)
            print("clip-ready", flush=True)
        except Exception as exc:
            print(f"render failed: {exc}", file=sys.stderr, flush=True)
            print("clip-failed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("language", choices=["zh", "ja"])
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--play")
    parser.add_argument("--dialogue", action="store_true")
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.serve:
        serve(args.root, args.language)
        sys.exit(0)
    requests = json.load(sys.stdin)
    synthesize(
        args.root,
        args.language,
        requests,
        dialogue=args.dialogue,
        batch_size=args.batch_size,
        seed=args.seed,
    )
    if args.play:
        if len(requests) != 1:
            raise ValueError("play requires one line")
        os.execl(
            args.play,
            args.play,
            str(args.root / args.language / (requests[0][0] + ".wav")),
        )
