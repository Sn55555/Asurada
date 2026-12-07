"""Microphone capture, output-device discovery and dashboard turn status."""
import json
import os
import subprocess
import threading
import time

from asurada.cockpit_people import HINTS
from asurada.wake_word import WakeWordGate

WAKE_NAMES = WakeWordGate()
SPEECH_ARGS = ("--locale", "zh-CN", "--silence-timeout", "0.65", "--listen-timeout", "20")

CAPTURE_HINTS = (
    *WAKE_NAMES.phrases, "葵车队", "菅生车队", "车队领队", "G.S.X", "超级阿斯拉达", "明日香表白",
    "打开档位建议", "关闭档位建议", "开档位建议", "关档位建议", "档位建议开了吗",
    "报告胎损", "轮胎损伤", "轮胎还能撑几圈", *HINTS,
)


class Panel:
    def __init__(self, directory):
        self.path = directory / "state.json"
        self.lock = threading.Lock()
        self.data = {"phase": "preparing", "turns": []}
        self.update("preparing")

    def update(self, phase=None, *, new_turn=None, fields=None, error=None):
        with self.lock:
            if phase:
                self.data["phase"] = phase
            if new_turn:
                self.data["turns"].append(new_turn)
            if fields:
                self.data["turns"][-1].update(fields)
            if error:
                self.data["error"] = error
            temp = self.path.with_suffix(".new")
            temp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)


def output_device(player):
    result = subprocess.run([str(player)], capture_output=True, text=True, timeout=3)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "当前输出设备不可用。")
    device, rate = result.stdout.split()
    return device, int(rate)


def capture(helper, directory, panel, on_draft):
    ready = directory / "microphone-ready"
    ready.unlink(missing_ok=True)
    draft = directory / "partial-zh"
    draft.unlink(missing_ok=True)
    panel.update("opening_mic")
    with subprocess.Popen([str(helper), *SPEECH_ARGS], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={**os.environ, "ASURADA_MIC_READY_FILE": str(ready),
                               "ASURADA_SPEECH_DRAFT_FILE": str(draft),
                               "ASURADA_COCKPIT_NAME_HINTS": json.dumps(CAPTURE_HINTS, ensure_ascii=False)}, text=True) as proc:
        deadline = time.monotonic() + 100
        announced = False
        examined = ""
        while proc.poll() is None:
            if not announced and ready.exists():
                panel.update("listening")
                announced = True
            if draft.exists():
                text = draft.read_text(encoding="utf-8")
                if text != examined:
                    examined = text
                    on_draft(text)
            if time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("麦克风未就绪，请检查 Asurada Voice 的麦克风与语音识别权限。")
            time.sleep(0.025)
        if proc.returncode:
            raise RuntimeError("语音识别未启动，请检查 Asurada Voice 的麦克风与语音识别权限。")
        result = json.load(proc.stdout)
    if result["status"] in {"no_speech", "timeout_no_speech"}:
        return None
    if result["status"] in {"microphone_denied", "authorization_denied"}:
        raise RuntimeError("请在系统设置的隐私与安全性中允许 Asurada Voice 使用麦克风和语音识别。")
    if result["status"] not in {"recognized", "recognized_partial"} or not result["transcript_text"].strip():
        raise RuntimeError("中文识别未返回文字，请检查麦克风和系统语音识别。")
    return result


def speech_end(result):
    meta = result["metadata"]
    candidates = [("last_word_end_ms", "识别词尾")]
    if meta.get("endpoint_reason") != "sustained_sound":
        candidates.insert(0, ("last_mic_signal_ms", "麦克风声尾"))
    for key, label in candidates:
        stamp = int(meta.get(key, 0))
        if result["started_at_ms"] <= stamp <= result["ended_at_ms"]:
            return stamp, label
    return None, None
