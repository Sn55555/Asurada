"""A cancellable sequence of full-sentence clips, rendered ahead of playback."""
from collections import deque
import json
from pathlib import Path
import subprocess
import threading
import tempfile

from .personality_voice_worker import valid_voice_file
from .race_translation import gap_translation_error


class QueryRenderer:
    def __init__(self, root, language):
        self.root = root
        self.language = language
        self.lock = threading.Lock()
        self.serial = threading.Lock()
        self.process = self.owner = None

    def prepare(self):
        with self.lock:
            return self._worker()

    def _worker(self):
        if self.process is None or self.process.poll() is not None:
            cfg = json.loads((self.root / "voice.json").read_text())
            self.process = subprocess.Popen(
                [cfg["python"], "-u", str(Path(__file__).with_name("race_voice_render.py")),
                 str(self.root), self.language, "--serve"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
                start_new_session=True,
            )
        return self.process

    def cancel(self, owner=None):
        with self.lock:
            if owner is not None and self.owner is not owner:
                return
            worker, self.process = self.process, None
            if worker is not None:
                worker.kill()
                worker.wait()
                worker.stdin.close()
                # A reader in render may still own stdout; it closes on EOF.
                if self.owner is None:
                    worker.stdout.close()

    def render(self, owner, asset, text, translate, stream_caption=None):
        path = self.root / self.language / (asset + ".wav")
        check_text = text
        if translate:
            try:
                check_text = path.with_suffix(".txt").read_text()
                if gap_translation_error(text, check_text):
                    check_text = ""
            except FileNotFoundError:
                check_text = ""
        if check_text and valid_voice_file(path, check_text):
            return path
        with self.serial:
            with self.lock:
                if owner.cancelled.is_set():
                    raise InterruptedError
                worker = self._worker()
                self.owner = owner
            try:
                directory = owner.directory.name if stream_caption is not None else None
                streamed = False
                worker.stdin.write(json.dumps([asset, text, translate, directory], ensure_ascii=False) + "\n")
                worker.stdin.flush()
                for line in worker.stdout:
                    if directory and line.startswith("chunk "):
                        chunk = Path(directory) / Path(line[6:].strip()).name
                        owner.enqueue(chunk, stream_caption)
                        streamed = True
                    if line.strip() == "clip-ready":
                        return None if streamed else path
                    if line.strip() == "clip-failed":
                        break
                raise RuntimeError("query clip generation failed")
            finally:
                with self.lock:
                    self.owner = None
                    if worker is not self.process:
                        worker.stdout.close()


class QueryPlayback:
    def __init__(self, renderer, player, segments):
        self.renderer, self.player = renderer, player
        self.directory = tempfile.TemporaryDirectory(prefix="asurada-query-")
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.pending = deque()
        self.finished = self.failed = False
        self.clip = None
        threading.Thread(target=self._render, args=(segments,), daemon=True).start()

    def enqueue(self, path, caption):
        with self.lock:
            if not self.cancelled.is_set():
                self.pending.append((path, caption))

    def _render(self, segments):
        try:
            for i, (asset, text, translate, caption) in enumerate(segments):
                if self.cancelled.is_set():
                    break
                path = self.renderer.render(self, asset, text, translate, caption if i == 0 else None)
                if path is not None:
                    self.enqueue(path, caption)
        except (OSError, RuntimeError, ValueError):
            self.failed = True
        finally:
            with self.lock:
                self.finished = True
                if self.cancelled.is_set():
                    self.directory.cleanup()

    def poll(self):
        with self.lock:
            if self.cancelled.is_set():
                return 0
            if self.clip is not None:
                status = self.clip.poll()
                if status != 0:
                    return status
                self.clip = None
            if self.pending:
                path, caption = self.pending.popleft()
                try:
                    self.clip = self.player.play(path, caption_zh=caption)
                except (OSError, ValueError, RuntimeError):
                    self.failed = True
                    return 1
                return None
            if self.finished:
                self.directory.cleanup()
                return int(self.failed)
            return None

    def stop(self):
        with self.lock:
            self.cancelled.set()
            self.pending.clear()
            if self.finished:
                self.directory.cleanup()
            if self.clip is not None:
                self.player.stop(self.clip)
        self.renderer.cancel(self)
