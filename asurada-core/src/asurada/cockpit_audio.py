"""A pinned output stream whose process is owned and stopped by the radio scheduler."""
from contextlib import contextmanager
import os
from pathlib import Path
import select
import socket
import subprocess
import time
import uuid

VOICE_DIR = Path(__file__).resolve().parents[3] / "output/macos-voice"
HELPER = VOICE_DIR / "cockpit-output"
if not HELPER.is_file():
    HELPER = VOICE_DIR / "Asurada Voice.app/Contents/Helpers/cockpit-airpods"


class RadioInterrupted(Exception):
    pass


class HeadsetBackend:
    def __init__(self, fd, device, rate):
        self.fd, self.device, self.rate = fd, device, rate
        self.process = None

    def start(self, job):
        self.job = job
        self.process = subprocess.Popen([str(HELPER), str(self.device), str(self.rate)],
                                        stdin=self.fd, stdout=self.fd, stderr=subprocess.DEVNULL)
        return self.process

    def is_active(self, proc):
        return proc.poll() is None

    def stop(self, proc):
        proc.kill()

    def completion_error(self, proc):
        return "headset_stream_failed" if proc.returncode else None


def serve_audio(owner, control, request):
    from .speech_service import write_message
    marker, fds, flags, _ = socket.recv_fds(control, 1, 1)
    try:
        if marker != b"A" or len(fds) != 1 or flags & socket.MSG_CTRUNC:
            raise ValueError("missing_cockpit_stream")
        params = request["params"]
        device, rate = params["device"], params["rate"]
        if any(type(n) is not int or n <= 0 for n in (device, rate)) or rate > 192000:
            raise ValueError("invalid_headset_format")
        with socket.socket(fileno=os.dup(fds[0])) as stream:
            if stream.family != socket.AF_UNIX or stream.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM:
                raise ValueError("invalid_cockpit_stream")
            stream.getpeername()
        backend = HeadsetBackend(fds[0], device, rate)
        result = owner.dispatch(request, cockpit_backend=backend)
    finally:
        for fd in fds:
            os.close(fd)
    try:
        write_message(control, {"ok": True, "result": result})
        if result != "start":
            return
        while backend.process.poll() is None:
            if select.select([control], [], [], .025)[0]:
                return  # Dashboard stopped or its process exited.
        reason = backend.job.metadata.get("cancel_reason")
        write_message(control, {"outcome": "interrupted" if reason else
                               "failed" if backend.process.returncode else "complete", "reason": reason})
    finally:
        if backend.process is not None and backend.process.poll() is None:
            owner.output.close_cockpit_turn(backend.job.request_id)


@contextmanager
def headset_stream(client, device, rate, context):
    from .speech_service import read_message, write_message
    token = uuid.uuid4().hex
    deadline = time.monotonic() + 15  # Same expiry as other queued question replies.
    while True:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as control, _audio_pair() as pair:
            local, remote = pair
            control.settimeout(1)
            control.connect(client.path)
            write_message(control, dict(version="speech-ipc-v1", method="open_cockpit_audio",
                request_id=token, expires_at=time.time()+1, params={"device":int(device), "rate":rate,
                "owner":context["owner"], "scope":context["scope"]}))
            socket.send_fds(control, [b"A"], [remote.fileno()])
            remote.close()
            result = read_message(control)
            if not result.get("ok"):
                raise RuntimeError(result.get("error", "电台调度不可用。"))
            if result["result"] == "start":
                yield local, control
                return
            if result["result"] != "busy" or time.monotonic() >= deadline:
                if result["result"] in {"busy", "session_changed"}:
                    raise RadioInterrupted(result["result"])
                raise RuntimeError("电台未能启动所选音频设备。")
        time.sleep(.04)


@contextmanager
def _audio_pair():
    local, remote = socket.socketpair()
    with local, remote:
        yield local, remote
