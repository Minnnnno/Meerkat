"""Connects the Live view to the Meerkat dashboard.

Live view calls feed.update(...) once per frame, right next to wrist.publish(active). This module works out
which alerts started and which ended since the last frame and sends them to the dashboard on a background
thread, so a slow or stopped dashboard never stalls the video. Cues carry zone names and timings only: no
people, no IDs. Pictures go only to the Camera tab (see below). The dashboard's own Camera tab (dashboard/camera.py)
uses a DashboardFeed(local=...) that makes the same calls in-process.

    from dashboard.live_bridge import feed
    ...
    active, new = sess["alerts"].update(people, t)
    wrist.publish(active)
    feed.update(active, sess["alerts"].teacher_busy, sess["room"], people)
    feed.frames(picture, annotated)   # optional: the Camera tab (camera on the left, model output on the right)
    ...
    feed.stop()          # when the session stops (clears anything still open)

Frames are sent at most FRAME_FPS times a second, shrunk to FRAME_WIDTH and JPEG-encoded on the background
thread; only the newest frame is kept, so the video loop never waits. The left picture is the one Live view
shows (faces blurred unless that switch is off). Nothing is saved: the dashboard keeps the latest frame in memory.
"""
import json
import queue
import threading
import time
import urllib.request

DASHBOARD = "http://127.0.0.1:8780"
HEARTBEAT_S = 3.0
FRAME_FPS = 8
FRAME_WIDTH = 720
SENT_KINDS = {"out_of_bounds", "watch", "crowd", "climb"}


class DashboardFeed:
    def __init__(self, url=DASHBOARD, local=None):
        """local(path, payload) -> reply: handle the calls in this process instead of over HTTP (the dashboard's
        own Camera tab uses this; payload is bytes for a picture). url is then unused."""
        self.url = url
        self.local = local
        self.open = {}            # alert key -> dashboard cue id (or None until the start call returns)
        self.q = queue.Queue(maxsize=500)
        self.last_beat = 0.0
        self.warned = False
        self._thread = None
        self._lock = threading.Lock()
        self._frame = None            # (picture, annotated) newest only
        self._frame_ev = threading.Event()
        self._frame_thread = None
        self.vision = {}

    # ---------------------------------------------------------------- called by Live view
    def update(self, active, teacher_busy=False, room=None, people=None):
        """active: ZoneAlerts.update's first return value. teacher_busy: ZoneAlerts.teacher_busy."""
        self._ensure_thread()
        now = time.monotonic()
        if now - self.last_beat >= HEARTBEAT_S:
            self.last_beat = now
            self._put(("beat", {"room": room, "label": room}))
        reason = busy_reason(people) if teacher_busy else None
        self.vision = vision_summary(people, active, teacher_busy, reason, room)
        keys = set()
        for a in active:
            if a.get("kind") not in SENT_KINDS:
                continue
            key = alert_key(a)
            keys.add(key)
            with self._lock:
                if key in self.open:
                    continue
                self.open[key] = None
            busy = a.get("teacher_busy", teacher_busy)
            self._put(("start", key, {
                "room": room, "zone": a["zone"], "tier": 1 if a["kind"] in ("out_of_bounds", "climb") else 2,
                "teacher_busy": bool(busy), "busy_reason": reason if busy else None,
            }))
        with self._lock:
            ended = [k for k in self.open if k not in keys]
        for key in ended:
            self._put(("clear", key))

    def frames(self, picture, annotated):
        """Newest camera picture and the model's drawn output (BGR numpy arrays). Never blocks."""
        self._frame = (picture, annotated)
        self._frame_ev.set()
        if self._frame_thread is None or not self._frame_thread.is_alive():
            self._frame_thread = threading.Thread(target=self._run_frames, name="meerkat-dashboard-frames", daemon=True)
            self._frame_thread.start()

    def _run_frames(self):
        import cv2  # Live view already depends on OpenCV
        gap = 1.0 / FRAME_FPS
        while True:
            self._frame_ev.wait()
            self._frame_ev.clear()
            pair, self._frame = self._frame, None
            if pair is None:
                continue
            t = time.monotonic()
            for name, img in zip(("camera", "model"), pair):
                try:
                    h, w = img.shape[:2]
                    if w > FRAME_WIDTH:
                        img = cv2.resize(img, (FRAME_WIDTH, int(h * FRAME_WIDTH / w)))
                    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 72])
                    if ok:
                        self._post_bytes(f"/api/frame/{name}", buf.tobytes())
                except Exception as e:
                    print(f"[meerkat] frame not sent: {e}")
            self._post("/api/vision", self.vision)
            time.sleep(max(0.0, gap - (time.monotonic() - t)))

    def _post_bytes(self, path, data):
        if self.local:
            return self.local(path, data)
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "image/jpeg"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=1.0):
                pass
        except OSError:
            pass

    def stop(self):
        """Live view stopped: end every cue still open."""
        with self._lock:
            keys = list(self.open)
        for key in keys:
            self._put(("clear", key))

    # ---------------------------------------------------------------- background sender
    def _put(self, item):
        try:
            self.q.put_nowait(item)
        except queue.Full:
            pass

    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="meerkat-dashboard-feed", daemon=True)
            self._thread.start()

    def _run(self):
        while True:
            item = self.q.get()
            try:
                if item[0] == "beat":
                    self._post("/api/heartbeat", item[1])
                elif item[0] == "start":
                    _, key, payload = item
                    r = self._post("/api/cues/start", payload)
                    with self._lock:
                        if key in self.open:
                            self.open[key] = r and r.get("id")
                        elif r and r.get("id"):          # ended before the start call came back
                            self._post(f"/api/cues/{r['id']}/clear", {"cleared_by": "child moved away"})
                elif item[0] == "clear":
                    with self._lock:
                        cid = self.open.pop(item[1], None)
                    if cid:
                        self._post(f"/api/cues/{cid}/clear", {"cleared_by": "child moved away"})
            except Exception as e:  # never let the feed thread die
                print(f"[meerkat] dashboard feed error: {e}")

    def _post(self, path, payload):
        if self.local:
            return self.local(path, payload)
        req = urllib.request.Request(self.url + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=1.5) as r:
                self.warned = False
                return json.loads(r.read().decode("utf-8"))
        except OSError as e:
            if not self.warned:
                print(f"[meerkat] dashboard not reachable at {self.url} ({e}). Start it with: python dashboard/server.py")
                self.warned = True
            return None


def alert_key(a):
    """Stable for one alert while it lasts: who, where and when it started."""
    return (str(a.get("id")), a.get("zone"), a.get("kind"), round(float(a.get("start") or 0), 2))


def vision_summary(people, active, teacher_busy, reason, room):
    """What the model sees right now, as counts and zone names only."""
    people = people or []
    tagged = [p for p in people if p.get("tagged") and p.get("role") == "adult"]
    return {
        "room": room,
        "children": sum(1 for p in people if p.get("role") in ("child", "unknown") and not p.get("tagged")),
        "teachers": len(tagged),
        "teacher_busy": bool(teacher_busy),
        "busy_reason": reason,
        "alerts": [{"zone": a.get("zone"), "kind": a.get("kind")} for a in active if a.get("kind") in SENT_KINDS],
    }


def busy_reason(people):
    """'at the changing mat' from the Task area a busy teacher is standing in."""
    for p in people or []:
        if p.get("busy") and p.get("zone"):
            return f"at the {str(p['zone']).lower()}"
    return None


feed = DashboardFeed()
