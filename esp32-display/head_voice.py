"""Mac-side local speech recognition, Asurada dialogue, and Japanese TTS."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from urllib.request import Request, urlopen

CORE = Path(__file__).resolve().parents[1] / "asurada-core"
sys.path.insert(0, str(CORE / "src"))
sys.path.insert(0, str(CORE / "scripts"))
APPLE_APP = CORE.parent / "output/esp32-display/apple-speech/Asurada Head Speech.app"
SCHEMA = {"type": "object", "properties": {"ja": {"type": "string"}, "zh": {"type": "string"}},
          "required": ["ja", "zh"], "additionalProperties": False}


def transcribe(path):
    from cockpit_capture import CAPTURE_HINTS, SPEECH_ARGS

    path = path.resolve(strict=True)
    if not APPLE_APP.is_dir():
        raise RuntimeError("Apple Speech 未构建，请用 head-local.sh 启动。")
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        directory = Path(temp)
        hints = directory / "hints.json"
        result_path = directory / "result.json"
        hints.write_text(json.dumps(CAPTURE_HINTS, ensure_ascii=False), encoding="utf-8")
        subprocess.run(["/usr/bin/open", "-n", "-g", "-W", "-a", str(APPLE_APP), "--args",
                        *SPEECH_ARGS, "--audio-file", str(path), "--hints-file", str(hints),
                        "--result-file", str(result_path)],
                       check=True, timeout=44, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not result_path.is_file():
            raise RuntimeError("Apple Speech 未返回结果，请检查系统语音识别权限。")
        return json.loads(result_path.read_text(encoding="utf-8"))


def interpret(recognition, context):
    from asurada.cockpit_people import ALIASES, Pending, resolve_person

    def restore(value):
        if value is None:
            return None
        return Pending(value["question"], value["token"], ALIASES.get(value["proposed"]),
                       tuple(restore(x) for x in value["remaining"]))

    def preserve(pending):
        if pending is None:
            return None
        return {"question": pending.question, "token": pending.token,
                "proposed": pending.proposed.name if pending.proposed else None,
                "remaining": [preserve(x) for x in pending.remaining]}

    status = recognition["status"]
    metadata = recognition.get("metadata") or {}
    code = metadata.get("error_code")
    domain = metadata.get("error_domain")
    details = {"status": status, "error_code": code, "error_domain": domain}
    if status == "authorization_denied":
        return {"error": "请在系统设置的「语音识别」中允许 Asurada Head Speech。", "status": status}
    if status == "recognizer_unavailable":
        return {"error": "Apple 中文语音识别当前不可用。", "status": status}
    if status == "recognition_timeout":
        return {"error": "Apple Speech 识别超时，请再试一次。", "status": status}
    if status == "audio_file_error":
        return {"error": "Mac 无法解码 ESP 录音。", **details}
    if status == "error" and domain == "kAFAssistantErrorDomain":
        if code == "1110":
            return {"text": "", "status": "no_speech", "error_code": code, "error_domain": domain}
        if code == "1101":
            return {"error": "Apple Speech 服务连接中断（1101）。", **details}
    if status not in ("recognized", "recognized_partial", "no_speech", "timeout_no_speech"):
        suffix = f"（{code}）" if code and str(code).lstrip("-").isdigit() else ""
        return {"error": f"Apple Speech 识别失败{suffix}。", **details}
    if not recognition["transcript_text"].strip():
        return {"text": "", "status": status}
    decision = resolve_person(recognition, restore(context.get("pending")), context.get("previous_question", ""))
    line = None if decision.line is None else dict(zip(("ja", "zh"), decision.line))
    return {"text": decision.question, "status": status, "resolution": decision.status,
            "pending": preserve(decision.pending), "line": line,
            "candidate_count": len(recognition.get("candidates") or ())}


def answer(question, history):
    from asurada.cockpit_persona import BASE_PERSONA, ORIGINS, OUTPUT_STYLE

    system = "\n".join((BASE_PERSONA, ORIGINS, OUTPUT_STYLE,
                         "这是独立对话模式，没有实时比赛遥测，也不能控制游戏。"
                         "回答用一句简短的日语，中文字幕是完整对应翻译，尽量不超过40字。"))
    messages = [{"role": "system", "content": system}, *history[-6:],
                {"role": "user", "content": question}]
    body = {"model": "qwen3:8b", "messages": messages, "think": False, "stream": False,
            "keep_alive": "10m", "format": SCHEMA,
            "options": {"num_ctx": 4096, "num_predict": 256, "temperature": 0.23}}
    req = Request("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(),
                  {"Content-Type": "application/json"})
    with urlopen(req, timeout=90) as response:
        result = json.load(response)
    reply = json.loads(result["message"]["content"])
    ja, zh = (reply.get(key, "").strip() for key in ("ja", "zh"))
    if not re.search(r"[ぁ-ヿ]", ja) or not re.search(r"[\u3400-\u9fff]", zh):
        raise ValueError("8B did not return Japanese speech and Chinese translation")
    return {"ja": ja, "zh": zh}


def speak(text, output):
    from asurada.race_voice_render import synthesize

    voice = Path(os.getenv("ASURADA_HEAD_VOICE_DIR", str(Path.home() / ".asurada/voice/race-current")))
    spec = json.loads((voice / "voice.json").read_text())["ja"]
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        for name in ("voice.json", spec["adapter"], spec["prompt"]):
            (root / name).symlink_to((voice / name).resolve(strict=True))
        asset = "ad" * 32
        with redirect_stdout(sys.stderr):
            synthesize(root, "ja", [(asset, text)])
        shutil.move(str(root / "ja" / (asset + ".wav")), output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("hear", "answer", "speak"))
    parser.add_argument("value")
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.action == "hear":
        # The previous bridge passed a WAV path directly. Keep an already-running
        # bridge usable until it is restarted with the new turn protocol.
        payload = json.loads(args.value) if args.value.startswith("{") else {"path": args.value}
        heard = interpret(transcribe(Path(payload["path"])), payload)
        print(json.dumps(heard, ensure_ascii=False))
    elif args.action == "answer":
        payload = json.loads(args.value)
        print(json.dumps(answer(payload["text"], payload.get("history", [])), ensure_ascii=False))
    elif args.output:
        speak(args.value, args.output)
    else:
        parser.error("speak requires a WAV output path")


if __name__ == "__main__":
    main()
