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


SHOW_FOR = 4.0     # a brief event (a strike lasts a fraction of a second) stays on the watch this long


def items(events, dismissed=()):
    """What the watch would have shown for each flagged event of a recording: {"start", "end", "text", "note"}.
    dismissed: ids of events a reviewer marked "Looks fine": the watch stays quiet for them."""
    out = []
    for e in events:
        if e["id"] in dismissed:
            continue
        a = {"kind": "climb" if e["type"] == "climb" else e["type"], "zone": e.get("zone") or "outside zones"}
        note = ("cued after %g s, teacher %s" % (e["cue_after"], "busy" if e["teacher_busy"] else "free")
                if e.get("cue_after") is not None else "")
        out.append({"start": e["start"], "end": max(e["end"], e["start"] + SHOW_FOR), "text": message(a), "note": note})
    return out


def embed_html(items_):
    """The wrist page for the review page: lights up while the video's playback time is inside an event.
    It looks for the page's <video> from inside the iframe it is shown in (same origin)."""
    page = PAGE.read_text(encoding="utf-8")
    source = """<script>
  const ITEMS = %s;
  window.MEERKAT_SOURCE = function () {
    let t = 0;
    try { const v = window.parent.document.querySelector('video'); t = v ? v.currentTime : 0; } catch (e) {}
    const now = ITEMS.filter(i => t >= i.start && t <= i.end);
    return { zones: now.map(i => i.text), note: now.length ? now[0].note : '' };
  };
</script>
""" % json.dumps(items_)
    return page.replace("<script>", source + "<script>", 1)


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
