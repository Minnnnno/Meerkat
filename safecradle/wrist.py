"""Wrist mockup: a small web page that stands in for the teacher's wristband. No hardware.

Live view calls publish() with the alerts going on now; the page asks for them a few times a second.
It only ever gets zone names and what kind of alert it is: no picture, no people, no IDs. Served on this computer only.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8765
STALE_SECONDS = 3.0      # nothing published for this long (Live view stopped): the wristband goes quiet
PAGE = Path(__file__).with_name("wrist.html")
FONTS = Path(__file__).resolve().parent.parent / "static" / "fonts"   # the brand fonts, at the same path as Streamlit

_state = {"zones": [], "cards": [], "at": 0.0}
_server = None
_lock = threading.Lock()


TEXT = {"strike": "Possible strike", "push": "Possible push", "yank": "Possible yank", "shake": "Possible shaking",
        "facedown": "Check sleeper"}


def message(a):
    """What the wristband shows for an alert: the zone, or what to check and where."""
    if a.get("kind") == "left":
        return f"Left {a['zone']}"
    if a.get("kind") in TEXT:
        where = "" if a["zone"] == "outside zones" else f" - {a['zone']}"
        return TEXT[a["kind"]] + where
    return a["zone"]


DETAIL = {"out_of_bounds": "Out of bounds", "watch": "Stayed too long", "keep_in": "Child left area",
          "left": "Child left area", "climb": "Possible climbing"}


def card(a):
    """The two lines of the wristband's screen: {"title": where, "detail": what}. A plain zone alert has no detail."""
    kind, zone = a.get("kind"), a.get("zone") or "outside zones"
    title = "Check now" if zone == "outside zones" else zone
    if kind == "crowd":
        detail = "Too many: %s / %s" % (a.get("count", "?"), a.get("limit", "?")) if a.get("limit") else "Too many"
    else:
        detail = TEXT.get(kind) or DETAIL.get(kind, "")
    return {"title": title, "detail": detail}


SHOW_FOR = 4.0     # a brief event (a strike lasts a fraction of a second) stays on the wristband this long


def items(events, dismissed=()):
    """What the wristband would have shown for each flagged event of a recording: {"start", "end", "text", "note"}.
    dismissed: ids of events a reviewer marked "Looks fine": the wristband stays quiet for them."""
    out = []
    for e in events:
        if e["id"] in dismissed:
            continue
        a = {"kind": "climb" if e["type"] == "climb" else e["type"], "zone": e.get("zone") or "outside zones"}
        note = ("cued after %g s, teacher %s" % (e["cue_after"], "busy" if e["teacher_busy"] else "free")
                if e.get("cue_after") is not None else "")
        out.append({"start": e["start"], "end": max(e["end"], e["start"] + SHOW_FOR), "text": message(a), "note": note,
                    **card(a)})
    return out


def embed_html(items_):
    """The wrist page for the review page: lights up while the video's playback time is inside an event.
    It looks for the page's <video> from inside the iframe it is shown in (same origin), and keeps its own
    window as tall as the video, so it can sit beside it."""
    page = PAGE.read_text(encoding="utf-8")
    source = """<script>
  const ITEMS = %s;
  document.documentElement.classList.add('embed');
  function matchVideo(v) {
    const f = window.frameElement, h = v && Math.round(v.getBoundingClientRect().height);
    if (!f || !h || Math.abs(f.offsetHeight - h) <= 1) return;
    f.style.height = h + 'px';
    f.height = h;
    const box = f.closest('[data-testid="stElementContainer"]');   // Streamlit's box keeps the first height
    if (box) box.style.height = h + 'px';
  }
  window.MEERKAT_SOURCE = function () {
    let t = 0;
    try { const v = window.parent.document.querySelector('video'); t = v ? v.currentTime : 0; matchVideo(v); }
    catch (e) {}
    const now = ITEMS.filter(i => t >= i.start && t <= i.end);
    return { zones: now.map(i => i.text), cards: now.map(i => ({ title: i.title, detail: i.detail })),
             note: now.length ? now[0].note : '' };
  };
</script>
""" % json.dumps(items_)
    return page.replace("<script>", source + "<script>", 1)


def publish(active):
    """active: the alerts going on now (live.ZoneAlerts). Newest first, each zone once."""
    zones, cards = [], []
    for a in sorted(active, key=lambda a: a["start"], reverse=True):
        if message(a) not in zones:
            zones.append(message(a))
            cards.append(card(a))
    _state.update(zones=zones, cards=cards, at=time.monotonic())


def current():
    return _state["zones"] if time.monotonic() - _state["at"] <= STALE_SECONDS else []


def current_cards():
    return _state["cards"] if time.monotonic() - _state["at"] <= STALE_SECONDS else []


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/state"):
            body, kind = json.dumps({"zones": current(), "cards": current_cards()}).encode(), "application/json"
        elif self.path.startswith("/app/static/fonts/"):
            font = FONTS / Path(self.path.split("?")[0]).name           # file name only: nothing outside the folder
            if font.suffix != ".woff2" or not font.is_file():
                self.send_error(404)
                return
            body, kind = font.read_bytes(), "font/woff2"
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
