"""One local dashboard tab owns the microphone and its conversation."""
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path


class CockpitSession:
    def __init__(self, feed, app):
        self.feed, self.app = feed.resolve(), app
        self.lock = threading.Lock()
        self.process = None
        self.work = None
        self.owner = None
        self.stopping = False
        self.last = {"phase": "idle", "turns": []}

    def _read(self):
        try:
            self.last = json.loads((Path(self.work.name) / "state.json").read_bytes())
        except (FileNotFoundError, ValueError):
            pass

    def _refresh(self):
        if self.process is None:
            return
        self._read()
        lease = Path(self.work.name) / "lease"
        if lease.exists() and time.time() - lease.stat().st_mtime >= 12:
            self.stopping = True
            lease.unlink(missing_ok=True)
        if self.process.poll() is not None:
            if self.stopping:
                self.last["phase"] = "stopped"
            elif self.last["phase"] != "error":
                self.last.update(phase="error", error="语音应用已退出，请重新开始问答。")
            self.process = None
            self.work.cleanup()
            self.work = None

    def command(self, action, owner):
        if not re.fullmatch(r"[a-f0-9-]{36}", owner):
            return 400, {"error": "无效的问答会话。"}
        with self.lock:
            self._refresh()
            if action == "start":
                if self.process is not None:
                    if owner == self.owner and not self.stopping:
                        return 200, self.last
                    return 409, {"error": "已有面板在问答，请先结束那次会话。"}
                self.work = tempfile.TemporaryDirectory(prefix="asurada-cockpit-")
                path = Path(self.work.name)
                (path / "settings.json").write_text(json.dumps({"feed": str(self.feed)}))
                (path / "lease").touch()
                self.owner, self.stopping = owner, False
                self.last = {"phase": "preparing", "turns": []}
                try:
                    # LaunchServices has its own environment. Carry the dashboard's driver scope.
                    profile_env = []
                    for name in ("ASURADA_DRIVER_ID", "ASURADA_RELATIONSHIP_DB", "ASURADA_TRAINING_MEMORY_DB"):
                        if os.environ.get(name):
                            profile_env.extend(("--env", f"{name}={os.environ[name]}"))
                    self.process = subprocess.Popen(["/usr/bin/open", "-g", "-j", "-n", "-W", *profile_env,
                                                     str(self.app), "--args", "--cockpit-qa", str(path)])
                except OSError:
                    self.work.cleanup()
                    self.work = None
                    self.last.update(phase="error", error="未能启动 Asurada Voice。")
                    return 503, self.last
            elif owner != self.owner:
                return 404, {"error": "问答会话已结束。"}
            elif action == "stop" and self.process is not None:
                self.stopping = True
                (Path(self.work.name) / "lease").unlink(missing_ok=True)
            elif action == "status" and self.process is not None and not self.stopping:
                (Path(self.work.name) / "lease").touch()
            if self.process is not None and self.stopping:
                return 200, {**self.last, "phase": "stopping"}
            return 200, self.last

    def meter_path(self, owner):
        with self.lock:
            if owner and owner == self.owner and self.work and not self.stopping:
                return Path(self.work.name) / "meter.json"
        return None
