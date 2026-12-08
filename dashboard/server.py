"""Meerkat dashboard server. Python standard library only.

    python dashboard/server.py            # http://localhost:8780 (8765 is the wrist page)
    python dashboard/server.py --port 9000

Fills the database with sample data on first run (see seed.py).
"""
import argparse
import json
import re
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed  # noqa: E402
import store  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"


class Frames:
    """Newest JPEG per stream ("camera", "model"), in memory only. Nothing is written to disk."""
    def __init__(self):
        self.cond = threading.Condition()
        self.jpg = {}
        self.at = {}
        self.vision = {}
        self.vision_at = 0.0

    def put(self, name, data):
        with self.cond:
            self.jpg[name], self.at[name] = data, time.monotonic()
            self.cond.notify_all()

    def live(self):
        return bool(self.at) and time.monotonic() - max(self.at.values()) < 3.0


FRAMES = Frames()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, fmt, *args):
        line = str(args[0]) if args else ""
        if not any(k in line for k in ("/api/now", "/api/frame", "/api/vision", "/stream/")):
            sys.stderr.write("%s\n" % (fmt % args))

    # -------------------------------------------------------------- helpers
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    # -------------------------------------------------------------- routes
    def do_GET(self):
        u = urlparse(self.path)
        m = re.fullmatch(r"/stream/(camera|model)\.mjpg", u.path)
        if m:
            return self.stream(m.group(1))
        if not u.path.startswith("/api/"):
            return super().do_GET()
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/config":
                return self.send_json({"rooms": store.CONFIG["rooms"], "timetable": store.CONFIG["timetable"]})
            if u.path == "/api/now":
                return self.send_json(store.now_view())
            if u.path == "/api/week":
                return self.send_json(store.week_view())
            if u.path == "/api/day":
                return self.send_json(store.day_view(qs.get("room", "k1"), qs.get("date")))
            if u.path == "/api/vision":
                fresh = FRAMES.live()
                return self.send_json({"live": fresh, **(FRAMES.vision if fresh else {})})
            if u.path == "/api/zone_settings":
                return self.send_json(store.zone_settings(qs.get("room", "k1")))
            return self.send_json({"error": "Not found"}, 404)
        except ValueError as e:
            return self.send_json({"error": str(e)}, 400)

    def stream(self, name):
        """multipart MJPEG: an <img> tag shows it as live video."""
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = None
        try:
            while True:
                with FRAMES.cond:
                    FRAMES.cond.wait_for(lambda: FRAMES.at.get(name) != last, timeout=10)
                    data, last = FRAMES.jpg.get(name), FRAMES.at.get(name)
                if data is None:
                    continue
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                 str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return

    def do_POST(self):
        path = urlparse(self.path).path
        m = re.fullmatch(r"/api/frame/(camera|model)", path)
        if m:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n < 5_000_000:
                FRAMES.put(m.group(1), self.rfile.read(n))
            return self.send_json({"ok": True})
        try:
            b = self.body()
            if path == "/api/cues/start":
                cid = store.cue_start(b["room"], b["zone"], b.get("tier", 2), b.get("teacher_busy", True),
                                      b.get("busy_reason"), b.get("id"))
                return self.send_json({"id": cid})
            m = re.fullmatch(r"/api/cues/([\w-]+)/(clear|ack|feedback)", path)
            if m:
                cid, action = m.groups()
                if action == "clear":
                    store.cue_clear(cid, b.get("cleared_by", "child moved away"))
                elif action == "ack":
                    store.cue_ack(cid)
                else:
                    store.cue_feedback(cid, b.get("feedback"), b.get("reason"))
                return self.send_json({"ok": True})
            if path == "/api/vision":
                FRAMES.vision, FRAMES.vision_at = b, time.monotonic()
                return self.send_json({"ok": True})
            if path == "/api/heartbeat":
                store.heartbeat(b.get("room"), b.get("label"))
                return self.send_json({"ok": True})
            if path == "/api/missed":
                return self.send_json({"id": store.add_missed(b["room"], b.get("zone"), b.get("at"), b.get("note", ""))})
            if path == "/api/ideas":
                return self.send_json({"id": store.add_idea(b["room"], b.get("text", ""))})
            if path == "/api/trials":
                return self.send_json({"id": store.start_trial(b["room"], b["zone"], b["start_slot"], b["end_slot"],
                                                               b["action"])})
            m = re.fullmatch(r"/api/trials/(\d+)", path)
            if m:
                store.set_trial_status(int(m.group(1)), b.get("status"))
                return self.send_json({"ok": True})
            if path == "/api/demo/fast_forward":
                seed.fast_forward(int(b["trial_id"]))
                return self.send_json({"ok": True})
            if path == "/api/demo/reset":
                seed.seed(reset=True)
                return self.send_json({"ok": True})
            return self.send_json({"error": "Not found"}, 404)
        except (KeyError, ValueError, json.JSONDecodeError) as e:
            return self.send_json({"error": f"Bad request: {e}"}, 400)


def main():
    ap = argparse.ArgumentParser(description="Meerkat dashboard")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--host", default="127.0.0.1", help="Use 0.0.0.0 to open it from a phone on the same Wi-Fi")
    args = ap.parse_args()
    if seed.seed():
        print("First run: filled the database with four weeks of sample data.")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Meerkat dashboard on http://localhost:{args.port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
