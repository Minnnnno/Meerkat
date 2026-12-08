"""Meerkat dashboard server. The HTTP side is Python standard library only; the Camera tab (camera.py) runs the
camera, the pose model and the zone editor in this same process, using the app's packages (OpenCV, ultralytics).

    python dashboard/server.py            # http://localhost:8780 (8765 is the wrist page, started too)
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
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))   # project root, for safecradle (Camera tab)
import seed  # noqa: E402
import store  # noqa: E402
from camera import Camera  # noqa: E402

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
CAMERA = Camera(FRAMES, store)


def _asset(name):
    """Browser files shared with the Streamlit app: the zone editor module and the Live view panel styles."""
    if name == "zone-editor.js":
        from safecradle.zone_editor_assets import EDITOR_JS
        return EDITOR_JS.encode("utf-8"), "text/javascript; charset=utf-8"
    if name == "zone-editor.css":
        from safecradle.zone_editor_assets import EDITOR_CSS
        return EDITOR_CSS.encode("utf-8"), "text/css; charset=utf-8"
    if name == "live-ui.css":
        from safecradle.live_ui import CSS
        return CSS.replace("<style>", "").replace("</style>", "").encode("utf-8"), "text/css; charset=utf-8"
    return None


LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


class Handler(SimpleHTTPRequestHandler):
    # Only this computer's own pages may use the API: the Camera tab can start the webcam and hands out room
    # pictures, so no other website may drive it. any_host is set when started with --host for the local network.
    any_host = False

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def allowed(self):
        """Host must be this server (stops DNS rebinding); a browser's Origin, if sent, must be this same host
        (stops other websites posting to the API). Python callers (Live view's bridge, cue_client) send no Origin."""
        host = self.headers.get("Host", "")
        if not self.any_host and host.rsplit(":", 1)[0].lower() not in LOCAL_HOSTS:
            return False
        origin = self.headers.get("Origin")
        return not origin or urlparse(origin).netloc == host

    def refuse(self):
        return self.send_json({"error": "Not allowed from this page"}, 403)

    def log_message(self, fmt, *args):
        line = str(args[0]) if args else ""
        if not any(k in line for k in ("/api/now", "/api/frame", "/api/vision", "/stream/", "/api/live/state")):
            sys.stderr.write("%s\n" % (fmt % args))

    # -------------------------------------------------------------- helpers
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, body, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_OPTIONS(self):                    # no cross-site requests: the page and its API share one origin
        self.send_response(405)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # -------------------------------------------------------------- routes
    def do_GET(self):
        if not self.allowed():
            return self.refuse()
        u = urlparse(self.path)
        m = re.fullmatch(r"/stream/(camera|model)\.mjpg", u.path)
        if m:
            return self.stream(m.group(1))
        asset = _asset(u.path.lstrip("/")) if u.path.count("/") == 1 else None
        if asset:
            return self.send_bytes(*asset)
        if not u.path.startswith("/api/"):
            return super().do_GET()
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/live/rooms":
                return self.send_json(CAMERA.rooms())
            if u.path == "/api/live/state":
                return self.send_json(CAMERA.state(qs.get("room"), int(qs.get("since") or 0)))
            if u.path == "/api/config":
                store.refresh_rooms()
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
        except (ValueError, KeyError) as e:
            return self.send_json({"error": f"Bad request: {e}"}, 400)
        except Exception as e:               # keep serving; say what failed
            return self.send_json({"error": f"Something went wrong: {e}"}, 500)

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
        if not self.allowed():
            return self.refuse()
        path = urlparse(self.path).path
        m = re.fullmatch(r"/api/frame/(camera|model)", path)
        if m:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n < 5_000_000:
                FRAMES.put(m.group(1), self.rfile.read(n))
            return self.send_json({"ok": True})
        try:
            b = self.body()
            if path.startswith("/api/live/"):
                return self.send_json(self.live_post(path[len("/api/live/"):], b))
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
        except json.JSONDecodeError as e:
            return self.send_json({"error": f"Bad request: {e}"}, 400)
        except ValueError as e:              # a message for the user ("Draw at least one zone first")
            return self.send_json({"error": str(e)}, 400)
        except KeyError as e:
            return self.send_json({"error": f"Bad request: {e}"}, 400)
        except Exception as e:               # the camera side (OpenCV, model): say what failed, keep serving
            return self.send_json({"error": f"Something went wrong: {e}"}, 500)


def _live_post(action, b):
    """The Camera tab's buttons. Errors the user can fix come back as ValueError (400) with a plain message."""
    if action == "start":
        return CAMERA.start(b.get("room"), b.get("source"))
    if action == "stop":
        return CAMERA.stop()
    if action == "options":
        return CAMERA.set_options(b)
    if action == "tag":
        return CAMERA.tag(b.get("id"), b.get("role"))
    if action == "clear_alerts":
        return CAMERA.clear_alerts()
    if action == "forget_adult":
        return CAMERA.forget_adult(b.get("room"))
    if action == "edit/begin":
        return CAMERA.edit_begin(b.get("room"), b.get("source", ""), b.get("new_name"))
    if action == "edit/picture":
        return CAMERA.edit_picture(b.get("source", ""))
    if action == "edit/check":
        from camera import zone_check
        return zone_check(b.get("zones"))
    if action == "edit/save":
        return CAMERA.edit_save(b.get("zones"), b.get("resume", True))
    if action == "edit/cancel":
        return CAMERA.edit_cancel()
    raise KeyError(action)


Handler.live_post = staticmethod(_live_post)


def main():
    ap = argparse.ArgumentParser(description="Meerkat dashboard")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--host", default="127.0.0.1", help="Use 0.0.0.0 to open it from a phone on the same Wi-Fi")
    args = ap.parse_args()
    Handler.any_host = args.host not in ("127.0.0.1", "localhost", "::1")
    import os
    os.chdir(Path(__file__).resolve().parents[1])   # the model file and camera paths are relative to the project
    from safecradle import wrist
    wrist_url = wrist.serve()
    print(f"Wrist view on {wrist_url}" if wrist_url else f"Wrist view not started: port {wrist.PORT} in use "
          "(the Streamlit app's Live view may have it)")
    if seed.seed():
        print("First run: filled the database with four weeks of sample data.")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Meerkat dashboard on http://localhost:{args.port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        CAMERA.stop()


if __name__ == "__main__":
    main()
