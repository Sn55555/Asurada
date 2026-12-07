"""Keep the output device ready; the helper owns one cancellable WAV at a time."""

import json
import subprocess
import threading
import uuid
from dataclasses import dataclass, field


@dataclass
class PlayingClip:
    id: str
    done: threading.Event = field(default_factory=threading.Event)
    status: str = ""
    timing: dict = field(default_factory=dict)
    caption: str = ""

    def poll(self):
        if not self.done.is_set():
            return None
        return 0 if self.status in {"done", "cancelled"} else 1


class RaceWavPlayer:
    def __init__(self, binary, *, probe=False):
        self.binary = binary
        self.probe = probe
        self.process = None
        self.lock = threading.RLock()
        self.clips = {}

    def prepare(self):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                for clip in self.clips.values():
                    clip.status = "device_closed"
                    clip.done.set()
                self.clips.clear()
                args = [str(self.binary)]
                if self.probe:
                    args.append("--probe")
                proc = subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
                self.process = proc
                self.ready = threading.Event()
                self.ok = threading.Event()
                threading.Thread(
                    target=self._read, args=(proc, self.ready, self.ok), daemon=True
                ).start()
            ready, ok = self.ready, self.ok
        if not ready.wait(8) or not ok.is_set():
            self.close()
            raise RuntimeError("could not prepare race audio output")

    def _read(self, proc, ready, ok):
        try:
            for line in proc.stdout:
                event = json.loads(line)
                kind = event["event"]
                if kind == "ready":
                    ok.set()
                    ready.set()
                    continue
                with self.lock:
                    clip = self.clips.get(event.get("id"))
                    if clip:
                        if kind == "voiced":
                            clip.timing = event
                            if not self.probe and "presentation_wall_ms" in event:
                                print(f"voice_first_frame_ms={event['presentation_wall_ms']:.0f} caption={clip.caption!r}", flush=True)
                        else:
                            clip.status = kind
                            clip.done.set()
                            self.clips.pop(clip.id, None)
        finally:
            ready.set()
            with self.lock:
                if self.process is proc:
                    for clip in self.clips.values():
                        clip.status = "device_closed"
                        clip.done.set()
                    self.clips.clear()
            proc.stdout.close()

    def play(self, path, *, caption_zh=""):
        self.prepare()
        with self.lock:
            clip = PlayingClip(uuid.uuid4().hex, caption=caption_zh)
            self.clips[clip.id] = clip
            try:
                self._send({"op": "play", "id": clip.id, "path": str(path), "caption_zh": caption_zh})
            except (OSError, ValueError):
                self.clips.pop(clip.id, None)
                raise
            return clip

    def _send(self, msg):
        self.process.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def stop(self, clip):
        with self.lock:
            if not clip.done.is_set() and self.process and self.process.poll() is None:
                self._send({"op": "stop", "id": clip.id})

    def close(self):
        with self.lock:
            proc = self.process
            if not proc:
                return
            if not proc.stdin.closed:
                proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        with self.lock:
            if self.process is proc:
                for clip in self.clips.values():
                    clip.status = "closed"
                    clip.done.set()
                self.clips.clear()
                self.process = None
