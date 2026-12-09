"""Wrist mockup: a small web page that stands in for the teacher's watch. No hardware.

Live view calls publish() with the alerts going on now; the page asks for them a few times a second.
It only ever gets zone names: no picture, no people, no IDs. Served on this computer only.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8765
STALE_SECONDS = 3.0      # nothing published for this long (Live view stopped): the watch goes quiet
PAGE = Path(__file__).with_name("wrist.html")

_state = {"zones": [], "at": 0.0}
_server = None
_lock = threading.Lock()


TEXT = {"strike": "Possible strike", "push": "Possible push", "yank": "Possible yank", "shake": "Possible shaking",
        "facedown": "Check sleeper"}


def message(a):
    """What the watch shows for an alert: the zone, or what to check and where."""
    if a.get("kind") == "left":
        return f"Left {a['zone']}"
    if a.get("kind") in TEXT:
        where = "" if a["zone"] == "outside zones" else f" - {a['zone']}"
        return TEXT[a["kind"]] + where
    return a["zone"]


def publish(active):
    """active: the alerts going on now (live.ZoneAlerts). Newest first, each zone once."""
    zones = []
    for a in sorted(active, key=lambda a: a["start"], reverse=True):
        if message(a) not in zones:
            zones.append(message(a))
    _state.update(zones=zones, at=time.monotonic())


def current():
    return _state["zones"] if time.monotonic() - _state["at"] <= STALE_SECONDS else []


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/state"):
            body, kind = json.dumps({"zones": current()}).encode(), "application/json"
        else:
            body, kind = PAGE.read_bytes(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):       # a request every few hundred ms: keep the terminal clean
        pass


def serve(port=PORT):
    """Start the page once per process. Returns its address, or None if the port is taken."""
    global _server
    with _lock:
        if _server is None:
            try:
                _server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
            except OSError:
                return None
            threading.Thread(target=_server.serve_forever, daemon=True).start()
        return f"http://localhost:{_server.server_address[1]}"
