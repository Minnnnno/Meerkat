"""A live camera session without Streamlit: the per-frame loop of the Live view page on a background thread.

The Meerkat dashboard (dashboard/camera.py) runs one of these. Each frame: read the camera, detect and track
people (live.detect_people), work out their zones (ZoneTracker) and alerts (ZoneAlerts), blur faces, draw the
overlay (render.draw_live), then hand the result to on_frame (the dashboard sends it to its Camera tab, the
wrist view and the week's cues). state() gives the panels as live_ui HTML, the same pieces Live view shows.

Nothing is recorded: only the newest picture is kept, in memory. Model, camera and detector can be injected
(load_model / open_source / detect), so tests need neither YOLO nor a camera.
"""
import threading
import time
import uuid

from . import live_ui as ui
from . import telegram
from .config import DEFAULTS
from .behaviour import Behaviour
from .live import ZoneAlerts, ZoneTracker

OPTIONS = {"show_zones": True, "show_feet": False, "blur_faces": True, "guess_roles": False}
FPS_ALPHA = 0.1


def _load_model(cfg):
    from ultralytics import YOLO
    return YOLO(cfg["model"])   # fresh per session: tracking IDs start again


def _open_source(source):
    from .live import FrameSource
    return FrameSource(source)


def _detect(model, frame, cfg):
    from .live import detect_people
    return detect_people(model, frame, cfg)


def aspect_warning(snapshot, frame):
    from .rooms import shape_mismatch
    if snapshot is None:
        return None
    if shape_mismatch(snapshot.shape, frame.shape):
        return (f"This feed's shape ({frame.shape[1]}×{frame.shape[0]}) differs from the room's snapshot "
                f"({snapshot.shape[1]}×{snapshot.shape[0]}). It may be a different camera or setting, "
                "so the zones may not line up. Use Edit zones to redraw them on this camera's picture.")
    return None


class LiveSession:
    """One room watched through one camera source until stop(). status: starting / running / stopped / error."""

    def __init__(self, room, source, cfg=None, options=None, log=None, snapshot=None,
                 load_model=_load_model, open_source=_open_source, detect=_detect, on_frame=None, on_stop=None,
                 save_role_ref=None):
        self.room, self.source = room, str(source).strip()
        self.zones = room.get("zones") or []
        self.cfg = dict(cfg or DEFAULTS)
        self.options = {**OPTIONS, **(options or {})}
        self.cfg["live_roles"] = "auto" if self.options["guess_roles"] else "tagged"
        self.tracker = ZoneTracker(self.zones, self.cfg, role_ref=room.get("role_ref"))
        self.alerts = ZoneAlerts(self.zones, log=log if log is not None else [], crowd_hold=self.cfg["crowd_hold"],
                                 climb_seconds=self.cfg["climb_seconds"])
        self.behaviour = Behaviour(self.cfg)
        self.snapshot = snapshot
        self.source_label = ui.source_label(self.source)
        self._load_model, self._open_source, self._detect = load_model, open_source, detect
        self.on_frame, self.on_stop, self._save_role_ref = on_frame, on_stop, save_role_ref
        self.status, self.message, self.warn = "starting", None, None
        self.people, self.active, self.fps, self.frames = [], [], 0.0, 0
        self.frame = None          # newest picture with faces blurred (for Edit zones / the room snapshot)
        self.wall0 = None          # tracker time -> clock time, for "there since"
        self.notices = []          # every new alert as (title, body, tag), for the page's beep + notification
        self.blur_mem = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._src = None
        self._thread = threading.Thread(target=self._run, name="meerkat-live", daemon=True)
        self.id = uuid.uuid4().hex[:8]   # the page restarts its alert count when the session changes

    # ---------------------------------------------------------------- control
    def start(self):
        self._thread.start()
        return self

    def stop(self, message=None, wait=5.0):
        """Stop the loop and close the camera; remembers the adult size learnt (not from a mismatched feed)."""
        self._stop.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(wait)
        self._finish(message)

    def _finish(self, message=None):
        with self._lock:
            if self.status in ("stopped", "error"):
                return
            self.status = "stopped"
            if message:
                self.message = message
        if self._src is not None:
            self._src.close()
        if self._save_role_ref and self.frames and not self.warn:
            ref = self.tracker.role_ref()
            if ref:
                self._save_role_ref(self.room["name"], ref)
        if self.on_stop:
            self.on_stop(self)

    @property
    def running(self):
        return self.status in ("starting", "running")

    def set_options(self, **opts):
        for k, v in opts.items():
            if k in OPTIONS:
                self.options[k] = bool(v)
        self.cfg["live_roles"] = "auto" if self.options["guess_roles"] else "tagged"   # the tracker reads this dict

    def tag(self, pid, role):
        """role "adult" / "child" fixes a person's role, None removes their tag, "clear" removes every tag."""
        if role == "clear":
            self.tracker.clear_tags()
        elif role is None:
            self.tracker.untag(pid)
        else:
            self.tracker.tag(pid, role)

    # ---------------------------------------------------------------- loop
    def _run(self):
        from .privacy import HeadMemory
        try:
            model = self._load_model(self.cfg)
            self._src = self._open_source(self.source)
        except Exception as e:   # no camera, bad address, model missing
            with self._lock:
                self.status, self.message = "error", f"{e}. Check the camera is connected and the source is right."
            if self.on_stop:
                self.on_stop(self)
            return
        self.blur_mem = HeadMemory(self.cfg["blur_hold"])
        with self._lock:
            stopped = self._stop.is_set() or self.status != "starting"   # Stop pressed while the model loaded
            if not stopped:
                self.status = "running"
        if stopped:
            self._src.close()
            return
        t_start, t_prev = time.monotonic(), None
        while not self._stop.is_set():
            frame, t = self._src.read()
            if frame is None:
                live = getattr(self._src, "live", True)
                self._finish("The clip has ended." if not live else "The camera stopped sending pictures.")
                return
            if not getattr(self._src, "live", True):          # a clip: play no faster than real time
                ahead = t - (time.monotonic() - t_start)
                if ahead > 0:
                    time.sleep(min(ahead, 0.5))
            try:
                self._step(model, frame, t)
                if self.message and self.message.startswith("Frame skipped"):
                    self.message = None                       # working again
            except Exception as e:   # keep the camera loop alive; say what went wrong
                self.message = f"Frame skipped: {e}"
            now = time.monotonic()
            if t_prev is not None:
                rate = 1 / max(now - t_prev, 1e-6)
                self.fps = (1 - FPS_ALPHA) * self.fps + FPS_ALPHA * rate if self.fps else rate
            t_prev = now

    def _step(self, model, frame, t):
        from .privacy import blur_faces
        from .render import draw_live
        if not self.frames:
            self.warn = aspect_warning(self.snapshot, frame)
            if self.warn:                   # another camera: the room's remembered adult size does not apply
                self.tracker.use_saved(None)
            self.wall0 = time.time() - t
        h, w = frame.shape[:2]
        people = self.tracker.update(self._detect(model, frame, self.cfg), t, w, h)
        active, new = self.alerts.update(people, t, events=self.behaviour.update(people, t, w, h))
        clean = blur_faces(frame.copy(), people, self.cfg, memory=self.blur_mem, t=t)
        picture = clean if self.options["blur_faces"] else frame
        alerting = {a["zone"] for a in active}
        drawn_zones = self.zones if self.options["show_zones"] else [z for z in self.zones if z["name"] in alerting]
        drawn = draw_live(picture, people, drawn_zones, self.cfg, show_feet=self.options["show_feet"],
                          alerting=alerting)
        with self._lock:
            self.people, self.active, self.frame = people, active, clean
            self.notices.extend(ui.notify_message(a) for a in new)
            self.frames += 1
        if new and self.cfg.get("telegram_alerts"):
            telegram.notifier().alerts(new, self.room.get("name"))
        if self.on_frame:
            self.on_frame(self, picture, drawn, people, active, new)

    # ---------------------------------------------------------------- what the page shows
    def state(self, since=0):
        """Panels (live_ui HTML), status and the alerts that started after notice number `since`."""
        with self._lock:
            people, active = list(self.people), list(self.active)
            notices = self.notices[since:]
            n = len(self.notices)
            log = list(self.alerts.log)
        alerting = {a["zone"] for a in active}
        running = self.status == "running"
        return {
            "session": self.id, "status": self.status, "message": self.message, "warn": self.warn, "room": self.room["name"],
            "source_label": self.source_label, "fps": round(self.fps, 1), "options": dict(self.options),
            "tags": {str(k): v for k, v in sorted(self.tracker.tags.items())},
            "teacher_busy": bool(self.alerts.teacher_busy),
            "notices": [{"title": a, "body": b, "tag": c} for a, b, c in notices], "notice_count": n,
            "panels": {
                "status": ui.status_html(self.room["name"], self.source_label, len(people) if running else None,
                                         running=self.running),
                "banner": ui.banner_html(active),
                "tiles": ui.tiles_html(people),
                "zones": ui.zone_cards_html(people, self.zones, alerting),
                "alerts": ui.alerts_html(log),
                "people": ui.people_html(people, self.wall0),
            },
        }
