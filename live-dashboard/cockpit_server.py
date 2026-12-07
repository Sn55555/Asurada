"""Serve the cockpit and local F1 telemetry on the same loopback origin."""

import argparse
import json
import math
import subprocess
import sys
import threading
import time
from contextlib import closing
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from qa_session import CockpitSession
from debug_history import DebugHistory
from debug_audio import DebugAudio


def voice_meter(path):
    try:
        data = json.loads(path.read_bytes())
        age_ms = time.time() * 1000 - data["updated_at_ms"]
        bands = data["amplitude_bands"]
        level = data["amplitude_level"]
        if (data["playback_active"] is True and 0 <= age_ms <= 400
                and len(bands) == 4 and all(math.isfinite(x) and 0 <= x <= 1 for x in [level, *bands])):
            caption = data.get("caption_zh")
            return {"playback_active": True, "amplitude_level": level, "amplitude_bands": bands,
                    "caption_zh": caption if isinstance(caption, str) else ""}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"playback_active": False, "amplitude_level": 0, "amplitude_bands": [0, 0, 0, 0], "caption_zh": ""}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed", type=Path, help="Receiver's live_payload.json")
    parser.add_argument("--assets", type=Path, default=Path(__file__).resolve().parent / "gsx",
                        help="G.S.X cockpit static directory (defaults to the bundled frontend)")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--replay-runner", type=Path, help="Local replay command script")
    args = parser.parse_args()
    replay_lock = threading.Lock()
    replay_process = None
    dist = args.assets.resolve()
    missing = [name for name in ("index.html", "circuits.html", "questions.js") if not (dist / name).is_file()]
    if missing:
        parser.error(f"G.S.X 静态目录 {dist} 缺少 {', '.join(missing)}。请核对检出文件或 --assets 路径。")

    app = Path(__file__).resolve().parents[1] / "output/macos-voice/Asurada Voice.app"
    qa = CockpitSession(args.feed, app)
    history = DebugHistory(args.feed.resolve().parent.parent)
    replay_audio = DebugAudio(history)
    debug_assets = Path(__file__).resolve().parent / "static"

    class CockpitHandler(SimpleHTTPRequestHandler):
        def __init__(self, *values, **kwargs):
            super().__init__(*values, directory=str(dist), **kwargs)

        def do_POST(self):
            nonlocal replay_process
            origin = f"http://127.0.0.1:{args.port}"
            if self.headers.get("Origin") != origin or self.headers.get("Host") != f"127.0.0.1:{args.port}":
                return self.send_error(403)
            if self.path in ("/api/qa/start", "/api/qa/stop"):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 100:
                        raise ValueError("bad length")
                    owner = self.rfile.read(length).decode("ascii")
                except (UnicodeError, ValueError):
                    return self.send_error(400)
                return self.qa_result(self.path.rsplit("/", 1)[1], owner)
            if self.path != "/api/replay" or not args.replay_runner:
                return self.send_error(404)
            with replay_lock:
                if replay_process is None or replay_process.poll() is not None:
                    replay_process = subprocess.Popen([sys.executable, str(args.replay_runner)])
            self.send_body(202, "application/json", b'{"status":"playing"}')

        def do_GET(self):
            route = urlsplit(self.path).path
            if route.startswith("/api/debug/"):
                if self.headers.get("Host") != f"127.0.0.1:{args.port}":
                    return self.send_error(403)
                try:
                    params = dict(parse_qsl(urlsplit(self.path).query))
                    if route in ("/api/debug/audio", "/api/debug/clip"):
                        history.start()
                        with closing(history.connect()) as db:
                            if route.endswith("/clip"):
                                path = replay_audio.clip(db, int(params["id"]))
                                if path is None:
                                    return self.send_error(404)
                                return self.send_body(200, "audio/wav", path.read_bytes())
                            result = replay_audio.timeline(db, params["race"])
                    else:
                        result = history.request(route.rsplit("/", 1)[-1], params)
                except (KeyError, ValueError, OverflowError):
                    return self.send_error(400)
                except FileNotFoundError:
                    result = {"waiting": True} if route.endswith("/live") else None
                except OSError:
                    return self.send_error(503)
                if result is None:
                    return self.send_error(404)
                return self.send_body(200, "application/json; charset=utf-8",
                                      json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode())
            if route in ("/debug", "/debug.html", "/debug.css", "/debug.js"):
                filename = "debug.html" if route == "/debug" else route[1:]
                mime = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
                return self.send_body(200, mime[Path(filename).suffix]+"; charset=utf-8",
                                      (debug_assets / filename).read_bytes())
            if route == "/api/qa/status":
                if self.headers.get("Host") != f"127.0.0.1:{args.port}":
                    return self.send_error(403)
                return self.qa_result("status", self.headers.get("X-Conversation", ""))
            if route == "/api/voice-meter":
                path = qa.meter_path(self.headers.get("X-Conversation", ""))
                data = voice_meter(path) if path else {}
                if data.get("playback_active"):
                    data["source"] = "cockpit_qa"
                else:
                    data = voice_meter(args.feed.with_name("voice_meter.json"))
                return self.send_body(200, "application/json", json.dumps(data).encode())
            if route == "/api/live-telemetry":
                return self.serve_telemetry()
            if route in ("/", "/index.html"):
                html = (dist / "index.html").read_bytes()
                html = html.replace(b'<html lang="zh-CN">', b'<html lang="zh-CN" data-local-telemetry>', 1)
                # The local page shares the mode switcher of the deployed onboard computer.
                nav = html.find(b'<nav class="modes"')
                end = html.find(b"</nav>", nav) if nav >= 0 else -1
                if end >= 0:
                    html = html[:end] + b'<a class="debug-nav-link" href="/debug">Debug</a>' + html[end:]
                    html = html.replace(b"</head>", b'<link rel="stylesheet" href="/debug.css"></head>', 1)
                if args.replay_runner:
                    html = html.replace(b"data-local-telemetry>", b"data-local-telemetry data-telemetry-replay>", 1)
                return self.send_body(200, "text/html; charset=utf-8", html)
            super().do_GET()

        def qa_result(self, action, owner):
            code, result = qa.command(action, owner)
            self.send_body(code, "application/json; charset=utf-8", json.dumps(result).encode())

        def serve_telemetry(self):
            try:
                raw = args.feed.read_bytes()
                data = json.loads(raw)
                source_time = data["source_timestamp_ms"]
                car = data["car"]
                age_ms = time.time() * 1000 - source_time
                if not 0 <= age_ms <= 2500 or not all(
                    math.isfinite(car[key]) for key in ("speed_kph", "throttle", "brake")
                ):
                    raise ValueError("Telemetry is stale or missing")
            except (OSError, ValueError, KeyError, TypeError):
                if urlsplit(self.path).query == "standby=empty":
                    self.send_body(204, "application/json", b"")
                else:
                    self.send_body(503, "application/json", b'{"status":"waiting"}')
                return
            self.send_body(200, "application/json", raw)

        def send_body(self, code, content_type, content):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def log_request(self, code="-", size="-"):
            if not self.path.startswith("/api/"):
                super().log_request(code, size)

    with ThreadingHTTPServer(("127.0.0.1", args.port), CockpitHandler) as server:
        print(f"Local cockpit: http://127.0.0.1:{args.port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
