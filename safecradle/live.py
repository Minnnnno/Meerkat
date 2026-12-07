"""Live view: track people on a camera feed and say which named zone each one is in.

The zone logic is pure Python (no camera, no YOLO) so it can be tested with made-up
detections. Nothing here saves frames: everything stays in memory.
"""
import statistics
import threading
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from .rooms import zone_at

ANKLES = [15, 16]
OUTSIDE = "Outside named zones"
_UNSET = object()   # "no zone decided yet" (None is a real answer: outside every zone)


def torso_colour(frame, kp, kp_conf=0.3):
    """Median shirt colour (OpenCV Lab) between shoulders and hips, or None if hidden."""
    kp = np.asarray(kp, float)
    if (kp[[5, 6], 2] < kp_conf).any():
        return None
    sh = kp[[5, 6], :2]
    width = np.linalg.norm(sh[0] - sh[1])
    hips = kp[[11, 12], :2] if (kp[[11, 12], 2] >= kp_conf).all() else sh + [0, 1.2 * width]
    quad = np.array([sh[0], sh[1], hips[1], hips[0]])
    quad = quad.mean(0) + 0.7 * (quad - quad.mean(0))          # stay inside the shirt
    x1, y1 = np.maximum(quad.min(0).astype(int), 0)
    x2, y2 = np.minimum(quad.max(0).astype(int) + 1, [frame.shape[1], frame.shape[0]])
    if x2 - x1 < 3 or y2 - y1 < 3:
        return None
    lab = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return [int(v) for v in np.median(lab, axis=0)]


# ---------------------------------------------------------------- detection (shared with extract.py)
def detect_people(model, frame, cfg):
    """YOLOv8-pose + ByteTrack on one frame -> [{"id", "box", "kp", "col"}] (kp: 17 x [x, y, conf])."""
    res = model.track(
        frame, persist=True, tracker="bytetrack.yaml", conf=cfg["conf"],
        imgsz=cfg["imgsz"], classes=[0], verbose=False,
    )[0]
    people = []
    if res.boxes is not None and len(res.boxes) and res.keypoints is not None:
        boxes = res.boxes.xyxy.cpu().numpy()
        ids = res.boxes.id.cpu().numpy().astype(int) if res.boxes.id is not None else None
        kps = res.keypoints.data.cpu().numpy()  # (n, 17, 3)
        for j in range(len(boxes)):
            if ids is None:
                continue  # tracker has not confirmed this person yet
            people.append({
                "id": int(ids[j]),
                "box": [round(float(v), 1) for v in boxes[j]],
                "kp": np.round(kps[j], 2).tolist(),
                "col": torso_colour(frame, kps[j]),
            })
    return people


# ---------------------------------------------------------------- where a person stands
def feet_point(ankles_xy, box, w, h):
    """Feet position as frame fractions: middle of the visible ankles, else bottom-centre of the box.

    ankles_xy: 2 x [x, y] in pixels, NaN where the ankle is not visible.
    """
    ankles = np.asarray(ankles_xy, float)
    good = ~np.isnan(ankles[:, 0])
    if good.any():
        x, y = ankles[good].mean(axis=0)
    else:
        b = np.asarray(box, float)
        if np.isnan(b[0]):
            return None
        x, y = (b[0] + b[2]) / 2, b[3]
    return float(x) / w, float(y) / h


def person_feet(p, kp_conf, w, h):
    """feet_point for one detection from detect_people()."""
    kp = np.asarray(p["kp"], float)[ANKLES]
    xy = kp[:, :2].copy()
    xy[kp[:, 2] < kp_conf] = np.nan
    return feet_point(xy, p["box"], w, h)


# ---------------------------------------------------------------- zone tracking
class ZoneTracker:
    """Keeps each tracked person's zone, steadied so standing on a zone edge does not flicker.

    update() returns, for every person in the frame:
        {"id", "role", "zone", "since", "seconds", "box", "kp"}
    zone is a zone name or None (outside every zone); since is when they entered it.
    """

    def __init__(self, room_zones, cfg):
        self.zones = room_zones or []
        self.cfg = cfg
        self.state = {}
        self.ref_height = 0.0   # tallest person seen this session (median box height)

    def _role(self, st):
        if len(st["heights"]) < 5:
            return "child" if self.ref_height and st["height"] < self.cfg["child_ratio"] * self.ref_height \
                else "unknown"
        return "child" if st["height"] < self.cfg["child_ratio"] * self.ref_height else "adult"

    def update(self, people, t, w, h):
        hold = self.cfg["zone_hold"]
        for p in people:
            st = self.state.setdefault(p["id"], {"heights": deque(maxlen=90), "zone": _UNSET, "since": t,
                                                 "cand": _UNSET, "cand_since": t})
            st["last_seen"] = t
            st["heights"].append(p["box"][3] - p["box"][1])
            st["height"] = statistics.median(st["heights"])
            if len(st["heights"]) >= 5:
                self.ref_height = max(self.ref_height, st["height"])

            pt = person_feet(p, self.cfg["kp_conf"], w, h)
            z = zone_at(*pt, self.zones) if pt else (None if st["zone"] is _UNSET else st["zone"])
            if st["zone"] is _UNSET:                      # first sighting: no waiting
                st["zone"], st["since"] = z, t
            elif z == st["zone"]:
                st["cand"] = _UNSET                       # back where they were: drop the candidate
            elif st["cand"] is _UNSET or z != st["cand"]:
                st["cand"], st["cand_since"] = z, t       # maybe moving: start the clock
            elif t - st["cand_since"] >= hold:
                st["zone"], st["since"], st["cand"] = z, st["cand_since"], _UNSET

        for pid in [pid for pid, st in self.state.items() if t - st["last_seen"] > self.cfg["forget_seconds"]]:
            del self.state[pid]

        out = []
        for p in people:
            st = self.state[p["id"]]
            out.append({"id": p["id"], "role": self._role(st), "zone": st["zone"], "since": st["since"],
                        "seconds": t - st["since"], "box": p["box"], "kp": p["kp"]})
        return out


def zone_summary(people, room_zones):
    """{zone name: [people]} in the room's zone order (empty zones included), then OUTSIDE."""
    out = {z["name"]: [] for z in room_zones}
    out[OUTSIDE] = []
    for p in sorted(people, key=lambda p: p["id"]):
        out.setdefault(p["zone"] or OUTSIDE, []).append(p)
    return out


# ---------------------------------------------------------------- camera / file input
def parse_source(source):
    """"0" -> webcam 0, an existing file -> video file, anything else -> stream URL."""
    s = str(source).strip()
    if s.isdigit():
        return int(s), True
    if Path(s).is_file():
        return s, False
    return s, True


class FrameSource:
    """Frames from a camera, stream or video file.

    Live sources are read on a background thread that keeps only the newest frame, so a slow
    model drops frames instead of falling further and further behind the room.
    read() -> (frame, t) with t in seconds (wall clock for live, video time for files), or (None, None).
    """

    def __init__(self, source):
        import cv2
        src, self.live = parse_source(source)
        self.cap = cv2.VideoCapture(src)
        if not self.cap.isOpened():
            raise ValueError(f"Cannot open camera or video: {source}")
        fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.fps = fps if 1 < fps <= 240 else 30.0
        self.idx = 0
        self.t0 = time.monotonic()
        self._frame, self._new, self._ok = None, threading.Event(), True
        self._stop = threading.Event()
        if self.live:
            self._thread = threading.Thread(target=self._reader, daemon=True)
            self._thread.start()

    def _reader(self):
        fails = 0
        while not self._stop.is_set():
            ok, f = self.cap.read()
            if ok:
                fails = 0
                self._frame = f
                self._new.set()
            else:
                fails += 1
                if fails > 50:
                    self._ok = False
                    self._new.set()
                    return
                time.sleep(0.02)

    def read(self, timeout=5.0):
        if not self.live:
            ok, f = self.cap.read()
            if not ok:
                return None, None
            self.idx += 1
            return f, (self.idx - 1) / self.fps
        if not self._new.wait(timeout) or not self._ok:
            return None, None
        self._new.clear()
        return self._frame, time.monotonic() - self.t0

    def close(self):
        self._stop.set()
        if self.live:
            self._thread.join(timeout=1.0)
        self.cap.release()
