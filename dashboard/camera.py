"""The dashboard's Camera tab, server side: runs Live view's camera loop inside the dashboard process.

One Camera object (server.CAMERA) holds the running LiveSession (safecradle/live_session.py), the alert history
(memory only), the view options and the zone editing in progress. Rooms are the same files Room setup and Live
view use (rooms/<name>.json + .jpg), so a room set up here works there and the other way round.

Each frame the session hands its result to on_frame: the wrist view gets the active alerts, and a
DashboardFeed(local=...) turns alerts into this dashboard's cues and pictures for the Camera tab's MJPEG
streams, all in this process. Camera addresses are never saved (a room keeps "webcam 0" or "clip x.mp4" only),
and room snapshots are always face-blurred.

Heavy imports (OpenCV, the pose model) happen on first use, so the dashboard still starts without them.
"""
import re
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROOMS_DIR = ROOT / "rooms"
VIDEOS = ROOT / "videos"
CLIP_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".webm"}


def resolve_source(source):
    """What the user typed -> what OpenCV opens: "0" (webcam), an rtsp:// / http:// address, or a clip path
    (relative paths are tried from the project folder too, e.g. videos/test1.mp4)."""
    s = str(source or "").strip()
    if not s or s.isdigit() or "://" in s:
        return s
    p = Path(s)
    if not p.is_absolute() and not p.exists() and (ROOT / p).exists():
        return str(ROOT / p)
    return s


def label_for_room(source):
    """The source to remember with a room: "webcam 0" or "clip name.mp4". Network addresses are never saved."""
    s = str(source or "").strip()
    if s.isdigit():
        return f"webcam {s}"
    if not s or "://" in s:
        return None
    from safecradle.rooms import IMAGE_EXTS
    if Path(s).suffix.lower() in IMAGE_EXTS:
        return "photo"
    return f"clip {Path(s).name}"


def source_from_label(label):
    """The camera source to suggest for a room, from its saved label."""
    label = label or ""
    m = re.fullmatch(r"webcam (\d+)", label)
    if m:
        return m.group(1)
    if label.startswith("clip "):
        return f"videos/{label[5:]}"
    return ""


def zone_check(zones):
    """The zones as Python cleans them (same rules as the Streamlit editor), plus what's wrong with them."""
    from safecradle.rooms import clean_zones, coverage, find_overlaps
    clean = clean_zones(zones or [])
    names = [z["name"] for z in clean]
    return {"zones": clean, "overlaps": [list(p) for p in find_overlaps(clean)], "coverage": coverage(clean),
            "dupes": sorted({n for n in names if names.count(n) > 1})}


class Camera:
    def __init__(self, frames, store, session_factory=None):
        from live_bridge import DashboardFeed
        self.frames, self.store = frames, store
        self.lock = threading.RLock()
        self.session = None
        self.log = []                 # every alert since the dashboard started (memory only)
        self.options = None
        self.edit = None              # zone editing in progress: room, picture, source, whether to resume
        self.doc = 0                  # bumped per edit, so the editor's undo history starts afresh
        self.msg = None               # one-off message for the page ("The clip has ended.")
        self.feed = DashboardFeed(local=self._local)
        self._factory = session_factory

    # ---------------------------------------------------------------- feed, in-process
    def _local(self, path, payload):
        st = self.store
        if path == "/api/heartbeat":
            st.heartbeat(payload.get("room"), payload.get("label"))
        elif path == "/api/cues/start":
            return {"id": st.cue_start(payload["room"], payload["zone"], payload.get("tier", 2),
                                       payload.get("teacher_busy", True), payload.get("busy_reason"))}
        elif path == "/api/vision":
            self.frames.vision, self.frames.vision_at = payload, time.monotonic()
        else:
            m = re.fullmatch(r"/api/cues/([\w-]+)/clear", path)
            if m:
                st.cue_clear(m.group(1), payload.get("cleared_by", "child moved away"))
            m = re.fullmatch(r"/api/frame/(camera|model)", path)
            if m:
                self.frames.put(m.group(1), payload)
        return {"ok": True}

    def _on_frame(self, sess, picture, drawn, people, active, new):
        from safecradle import wrist
        wrist.publish(active)
        self.feed.update(active, sess.alerts.teacher_busy, sess.room["name"], people)
        self.feed.frames(picture, drawn)

    def _on_stop(self, sess):
        from safecradle import wrist
        wrist.publish([])
        self.feed.stop()
        if sess.message:
            self.msg = sess.message

    # ---------------------------------------------------------------- rooms
    def _room(self, name):
        from safecradle.rooms import load_room
        room = load_room(name, ROOMS_DIR) if name else None
        if room is None:
            raise ValueError(f"No saved room called '{name}'")
        return room

    def rooms(self):
        from safecradle.rooms import list_rooms, load_room
        out = []
        for name in list_rooms(ROOMS_DIR):
            room = load_room(name, ROOMS_DIR)
            ref = room.get("role_ref") or {}
            out.append({"name": room["name"], "source": source_from_label(room.get("source")),
                        "zones": len(room["zones"]), "adult_sizes": len(ref.get("adult_sizes") or [])})
        clips = sorted(p.name for p in VIDEOS.glob("*") if p.suffix.lower() in CLIP_EXTS) if VIDEOS.exists() else []
        return {"rooms": out, "clips": [f"videos/{c}" for c in clips]}

    # ---------------------------------------------------------------- session
    def _options(self):
        from safecradle.live_session import OPTIONS
        if self.options is None:
            self.options = dict(OPTIONS)
        self.options["guess_roles"] = False   # the Camera tab always uses tagging: a child unless tagged as teacher
        return self.options

    def start(self, room_name, source):
        from safecradle.live_session import LiveSession
        from safecradle.rooms import load_snapshot, save_role_ref
        source = str(source or "").strip()
        if not source:
            raise ValueError("Type a camera source first: 0 for the webcam, a camera address, or a clip")
        room = self._room(room_name)
        with self.lock:
            if self.edit:
                raise ValueError("Finish editing the zones first (Save or Cancel)")
            self._stop_session()
            factory = self._factory or LiveSession
            self.session = factory(
                room, resolve_source(source), options=self._options(), log=self.log,
                snapshot=load_snapshot(room["name"], ROOMS_DIR),
                on_frame=self._on_frame, on_stop=self._on_stop,
                save_role_ref=lambda name, ref: save_role_ref(name, ref, ROOMS_DIR)).start()
            self.msg = None
        return {"ok": True}

    def _stop_session(self):
        sess, self.session = self.session, None
        if sess is not None:
            sess.stop()
        return sess

    def stop(self):
        with self.lock:
            self._stop_session()
            self.msg = None
        return {"ok": True}

    def set_options(self, opts):
        with self.lock:
            from safecradle.live_session import OPTIONS
            self._options().update({k: bool(v) for k, v in opts.items() if k in OPTIONS and k != "guess_roles"})
            if self.session:
                self.session.set_options(**self.options)
        return {"options": self.options}

    def tag(self, pid, role):
        with self.lock:
            if not self.session or not self.session.running:
                raise ValueError("Start the camera first")
            if role not in ("adult", "child", None, "clear"):
                raise ValueError("Unknown role")
            self.session.tag(int(pid or 0), role)
            return {"tags": {str(k): v for k, v in self.session.tracker.tags.items()}}

    def clear_alerts(self):
        with self.lock:
            self.log.clear()          # in place: the running ZoneAlerts writes to this same list
        return {"ok": True}

    def forget_adult(self, room_name):
        from safecradle.rooms import save_role_ref
        save_role_ref(self._room(room_name)["name"], None, ROOMS_DIR)
        return {"ok": True}

    def state(self, room_name=None, since=0):
        from safecradle import live_ui as ui
        with self.lock:
            sess, msg, self.msg = self.session, self.msg, None
            editing = self.edit is not None
        if sess is not None and sess.running:
            out = sess.state(since)
            out.update(running=True, editing=editing)
        else:
            out = {"running": False, "editing": editing, "status": "stopped", "session": None,
                   "options": dict(self._options()),
                   "notices": [], "notice_count": 0, "tags": {}, "warn": None, "fps": 0}
            panels = {"status": "", "banner": "", "tiles": "", "zones": "", "people": "",
                      "alerts": ui.alerts_html(self.log)}
            try:
                room = self._room(room_name) if room_name else None
            except ValueError:
                room = None
            if room is not None:
                panels["status"] = ui.status_html(room["name"], "camera off", running=False)
                panels["zones"] = ui.zone_cards_html([], room["zones"])
            out["panels"] = panels
            if sess is not None and sess.message and not msg:
                msg = sess.message
        out["message"] = msg or out.get("message")
        return out

    # ---------------------------------------------------------------- zone editing
    def edit_begin(self, room_name=None, source="", new_name=None):
        """Open the editor: on the running camera's newest picture (it pauses), else a fresh picture from the
        source, else the room's saved snapshot. new_name: start a new room with no zones."""
        from safecradle.rooms import list_rooms, load_snapshot
        from safecradle.zone_editor_assets import to_data_url
        with self.lock:
            if new_name is not None:
                name = str(new_name).strip()
                if not name:
                    raise ValueError("Give the new room a name")
                if name in list_rooms(ROOMS_DIR):
                    raise ValueError(f"There is already a room called '{name}'. Pick it and press Edit zones")
                room = {"name": name, "zones": [], "source": None}
            else:
                room = self._room(room_name)
            sess = self.session
            resume = None
            frame = None
            if sess is not None and sess.running and sess.frame is not None:
                frame = sess.frame                       # faces already blurred
                if sess.room["name"] == room["name"]:
                    resume = sess.source
                self._stop_session()
            if frame is None and str(source or "").strip():
                frame = self._grab(source)
            if frame is None and new_name is None:
                frame = load_snapshot(room["name"], ROOMS_DIR)
            if frame is None:
                raise ValueError("No picture to draw on: type a camera source (0 for the webcam, or a clip)")
            self.doc += 1
            self.edit = {"room": room, "frame": frame, "source": str(source or "").strip() or resume,
                         "resume": resume, "new": new_name is not None}
            from safecradle.rooms import ALERT_FOR, ZONE_KINDS
            from safecradle.zone_editor_assets import COLOURS
            return {"name": room["name"], "new": self.edit["new"], "image": to_data_url(frame), "doc": self.doc,
                    "resume": bool(resume), "kinds": ZONE_KINDS, "alert_for": ALERT_FOR, "colours": COLOURS,
                    **zone_check(room["zones"])}

    def _grab(self, source):
        from safecradle import privacy
        from safecradle.config import DEFAULTS
        from safecradle.rooms import grab_frame
        return privacy.blur_snapshot(grab_frame(resolve_source(source)), DEFAULTS)   # saved as the snapshot: blurred

    def edit_picture(self, source):
        """A new picture for the zones being edited (lighting changed, camera re-aimed); the zones are kept."""
        from safecradle.rooms import shape_mismatch
        from safecradle.zone_editor_assets import to_data_url
        with self.lock:
            if not self.edit:
                raise ValueError("Not editing zones")
            frame = self._grab(source)
            old = self.edit["frame"]
            warn = None
            if old is not None and shape_mismatch(old.shape, frame.shape):
                warn = (f"The new picture ({frame.shape[1]}×{frame.shape[0]}) has a different shape from the previous "
                        f"one ({old.shape[1]}×{old.shape[0]}), so the zones may not line up. Check them.")
            self.edit.update(frame=frame, source=str(source).strip())
            return {"image": to_data_url(frame), "warn": warn}

    def edit_save(self, zones, resume=True):
        from safecradle.rooms import save_room
        with self.lock:
            if not self.edit:
                raise ValueError("Not editing zones")
            check = zone_check(zones)
            if not check["zones"]:
                raise ValueError("Draw at least one zone first")
            if check["overlaps"]:
                raise ValueError("Some zones overlap (shown in red). Fix them before saving")
            room, ed = self.edit["room"], self.edit
            label = room.get("source") or label_for_room(ed["source"])
            save_room(room["name"], check["zones"], ed["frame"], label, root=ROOMS_DIR)
            self.edit = None
            n = len(check["zones"])
            msg = f"Saved {n} zone{'s' if n != 1 else ''} for '{room['name']}'."
        if resume and ed["resume"]:
            try:
                self.start(room["name"], ed["resume"])
            except Exception as e:               # saved anyway: say why the camera didn't carry on
                msg += f" The camera could not restart: {e}"
        return {"ok": True, "name": room["name"], "message": msg}

    def edit_cancel(self):
        with self.lock:
            ed, self.edit = self.edit, None
        if ed and ed["resume"] and not ed["new"]:
            try:
                self.start(ed["room"]["name"], ed["resume"])
            except Exception as e:
                return {"ok": True, "message": f"The camera could not restart: {e}"}
        return {"ok": True}
