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

from .rooms import distance_to_zone, zone_at

ANKLES = [15, 16]
SHOULDERS, HIPS, KNEES = [5, 6], [11, 12], [13, 14]
OUTSIDE = "Outside named zones"
UNCLEAR = "Zone unclear"   # legs hidden since this person appeared, and no upper-body estimate either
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


def kp_mid(kp, idx):
    """Midpoint of the visible keypoints idx (pixels), or None. kp: 17 x [x, y], NaN where unseen."""
    pts = kp[idx]
    good = ~np.isnan(pts[:, 0])
    return pts[good].mean(axis=0) if good.any() else None


def torso_len(kp):
    """Shoulder-midpoint to hip-midpoint in pixels: a body-size scale that shrinks with distance."""
    s, h = kp_mid(kp, SHOULDERS), kp_mid(kp, HIPS)
    return float(np.hypot(*(h - s))) if s is not None and h is not None else None


def visible_kp(p, kp_conf):
    """17 x [x, y] pixels of one detection, NaN where the keypoint is not confidently seen."""
    kp = np.asarray(p["kp"], float)
    xy = kp[:, :2].copy()
    xy[kp[:, 2] < kp_conf] = np.nan
    return xy


def clean_kp(kp_raw, cfg):
    """17 x [x, y] pixels, NaN where unseen, with legs held to a stricter standard.

    When legs are hidden the pose model still guesses knees and ankles, often at 0.3-0.5 confidence,
    so they need ankle_conf. Ankles must also sit clearly below the hips (>= 0.5 torso lengths):
    a guessed ankle up at hip height is dropped.
    """
    kp = np.asarray(kp_raw, float)
    xy = kp[:, :2].copy()
    xy[kp[:, 2] < cfg["kp_conf"]] = np.nan
    legs = KNEES + ANKLES
    xy[[i for i in legs if kp[i, 2] < cfg.get("ankle_conf", 0.5)]] = np.nan
    hips, tl = kp_mid(xy, HIPS), torso_len(xy)
    if hips is not None and tl:
        for i in ANKLES:
            if not np.isnan(xy[i, 0]) and xy[i, 1] - hips[1] < 0.5 * tl:
                xy[i] = np.nan
    return xy


def estimate_feet(kp, box, hist, cfg, t, w, h):
    """Where a person stands, as frame fractions, even when their ankles are hidden.

    Tries, best first:
      1. ankles visible            -> their midpoint                               ("high")
      2. feet seen recently        -> last feet, shifted sideways as the hips move ("high" <= 2 s, then "medium")
                                      (only sideways: when a child sits down the hips drop but the feet stay put)
      3. knees visible             -> shin_ratio x torso length below the knees      ("medium")
      4. hips + shoulders visible  -> hip_drop x torso length below the hips         ("medium")
         (only shoulders visible   -> (1 + hip_drop) x a remembered torso below them  ("low"))
         Needs no history: the torso, measured on the same person, is the ruler. Assumes standing; for a
         seated child the point lands a little in front of them (lower hip_drop for seated rooms).
      5. box not cut off           -> bottom of the box, if it is >= box_complete x the person's usual height ("low")
      6. nothing reliable          -> None: the caller keeps the person's last zone ("zone unclear" if none)
    kp: 17 x [x, y] pixels, NaN where unseen.
    hist: {"last_feet", "last_hips", "last_t", "usual_height", "torso", "torso_t"} (any may be missing) or None.
    Returns (point or None, level or None, source or None).
    """
    def frac(pt):
        return min(max(float(pt[0]) / w, 0.0), 1.0), min(max(float(pt[1]) / h, 0.0), 1.0)

    ankles = kp_mid(kp, ANKLES)
    if ankles is not None:
        return frac(ankles), "high", "ankles"
    hist = hist or {}
    hips = kp_mid(kp, HIPS)
    if hist.get("last_feet") is not None and hips is not None and hist.get("last_hips") is not None:
        age = abs(t - hist["last_t"])
        if age <= cfg["feet_memory"]:
            x = hist["last_feet"][0] + (hips[0] - hist["last_hips"][0])
            return frac((x, hist["last_feet"][1])), ("high" if age <= 2.0 else "medium"), "carried"
    # Torso length: this frame's, but never less than a recently remembered one (when the legs are hidden
    # the model tends to guess the hips too high, which makes the torso look short).
    ref = hist.get("torso")
    if ref and hist.get("torso_t") is not None:
        ref *= 0.9 ** max(0.0, t - hist["torso_t"])       # fades: people change distance to the camera
    tl = torso_len(kp)
    if tl is not None and ref:
        tl = max(tl, ref)
    knees = kp_mid(kp, KNEES)
    if knees is not None and tl:
        return frac((knees[0], knees[1] + cfg["shin_ratio"] * tl)), "medium", "knees"
    shoulders = kp_mid(kp, SHOULDERS)
    if hips is not None and tl:
        return frac((hips[0], hips[1] + cfg["hip_drop"] * tl)), "medium", "hips"
    if hips is None and shoulders is not None and ref:
        return frac((shoulders[0], shoulders[1] + (1 + cfg["hip_drop"]) * ref)), "low", "shoulders"
    b = np.asarray(box, float)
    usual = hist.get("usual_height")
    if not np.isnan(b[0]) and usual and (b[3] - b[1]) >= cfg["box_complete"] * usual:
        return frac(((b[0] + b[2]) / 2, b[3])), "low", "box"
    return None, None, None


def body_zone(kp, box, pt, zones, w, h, cfg):
    """Fallback zone for someone whose feet are hidden and whose estimate lands outside every zone.

    Follows the leg line, from the hips down to the estimated feet and 15% past them (estimates miss both
    ways), and returns the zone most of that line runs through, if at least body_min of it does. Without
    hips or without an estimate, the line runs from the middle of the box to its bottom.
    Helps with thin floor zones behind furniture, where a small estimate error falls just off the zone.
    kp: 17 x [x, y] pixels (NaN where unseen); box in pixels; pt in frame fractions or None.
    """
    if not zones:
        return None
    b = np.asarray(box, float)
    hips = kp_mid(kp, HIPS)
    if pt is not None and hips is not None:
        a = np.array([hips[0] / w, hips[1] / h])
        e = np.array(pt, float)
    elif not np.isnan(b[0]):
        a = np.array([(b[0] + b[2]) / 2 / w, (b[1] + b[3]) / 2 / h])
        e = np.array([(b[0] + b[2]) / 2 / w, b[3] / h])
    else:
        return None
    e = a + 1.15 * (e - a)
    counts = {}
    n = 21
    for i in range(n):
        x, y = a + (e - a) * i / (n - 1)
        z = zone_at(float(min(max(x, 0.0), 1.0)), float(min(max(y, 0.0), 1.0)), zones)
        if z is not None:
            counts[z] = counts.get(z, 0) + 1
    if not counts:
        return None
    best = max(counts, key=counts.get)
    return best if counts[best] >= cfg.get("body_min", 0.15) * n else None


def remember_feet(hist, kp, t):
    """After a frame with visible ankles: store where the feet and hips were, for step 2 later."""
    ankles, hips = kp_mid(kp, ANKLES), kp_mid(kp, HIPS)
    if ankles is not None:
        hist["last_feet"], hist["last_hips"], hist["last_t"] = ankles, hips, t


def remember_torso(hist, kp, t):
    """Keep the person's torso length (the larger of this frame's and the faded remembered one)."""
    tl = torso_len(kp)
    if tl is None:
        return
    old = hist.get("torso")
    if old and hist.get("torso_t") is not None:
        old *= 0.9 ** max(0.0, t - hist["torso_t"])
    hist["torso"], hist["torso_t"] = max(tl, old or 0.0), t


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
        {"id", "role", "zone", "sure", "known", "since", "seconds", "box", "kp", "point", "source"}
    zone is a zone name or None (outside every zone); since is when they entered it.
    known is False while there has never been any position for this person ("zone unclear").
    sure is False when this frame's position is an estimate (ankles hidden; see estimate_feet) or there
    was none and the last zone was kept. Estimates need zone_hold_weak (2 s) before they move someone.
    point is the smoothed position used (frame fractions, or None) and source the step that gave it.

    Steadying: the position is a short running median; someone near the edge of their current zone
    (within zone_margin) stays in it; and a new tracking ID that appears where a person was just lost
    takes over that person's zone and memory (the tracker often renumbers people when legs get hidden).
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

    def _handover(self, pid, box, t, present):
        """A new tracking ID right where someone was just lost (the tracker often renumbers people whose
        legs get hidden): give it that person's state, so their zone and body memory carry on."""
        cx, top, bw = (box[0] + box[2]) / 2, box[1], box[2] - box[0]
        best, best_d = None, None
        for old, st in self.state.items():
            if old in present or old == pid or st["last_seen"] >= t:
                continue
            ob = st["box"]
            ow = ob[2] - ob[0]
            if not (bw > 0 and ow > 0 and 0.5 <= bw / ow <= 2.0):      # box width barely changes when legs hide
                continue
            d = np.hypot(cx - (ob[0] + ob[2]) / 2, top - ob[1])         # head end of the box: stays put
            if d <= 0.6 * max(bw, ow) and (best_d is None or d < best_d):
                best, best_d = old, d
        return self.state.pop(best) if best is not None else None

    def update(self, people, t, w, h):
        cfg = self.cfg
        present = {p["id"] for p in people}
        for p in people:
            if p["id"] not in self.state:
                st = self._handover(p["id"], p["box"], t, present) or {
                    "heights": deque(maxlen=90), "full": deque(maxlen=90), "zone": _UNSET, "since": t,
                    "cand": _UNSET, "cand_since": t, "hist": {}}
                st.setdefault("ankle_seen", deque(maxlen=5))
                st.setdefault("pts", deque())
                st.setdefault("family", None)
                self.state[p["id"]] = st
            st = self.state[p["id"]]
            st["last_seen"], st["box"] = t, p["box"]
            kp = clean_kp(p["kp"], cfg)
            # Usual height comes only from frames with the feet in view (whole body), so a child hidden
            # behind a table for a while does not start to look "complete" (or smaller) when cut off.
            st["hist"]["usual_height"] = statistics.median(st["full"]) if st["full"] else None
            pt, level, source = estimate_feet(kp, p["box"], st["hist"], cfg, t, w, h)
            box_h = p["box"][3] - p["box"][1]
            st["heights"].append(box_h)
            st["ankle_seen"].append(source == "ankles")
            steady = source == "ankles" and sum(st["ankle_seen"]) >= 3   # one lucky ankle among guesses is a guess
            if steady:                                    # only steadily seen feet are remembered for later
                st["full"].append(box_h)
                remember_feet(st["hist"], kp, t)
            remember_torso(st["hist"], kp, t)
            sizes = st["full"] if len(st["full"]) >= 5 else st["heights"]
            st["height"] = statistics.median(sizes)
            if len(sizes) >= 5:
                self.ref_height = max(self.ref_height, st["height"])
            if source == "ankles" and not steady:        # "sure" only when the feet are seen steadily
                level = "medium"
            st["sure"] = level == "high"
            st["source"] = source
            hold = cfg["zone_hold"] if level == "high" else cfg["zone_hold_weak"]
            if pt is not None:
                # Smooth: median of the last point_smooth seconds, never mixing two methods
                # (ankles and remembered feet agree with each other; knees/hips/box are each their own).
                family = "feet" if source in ("ankles", "carried") else source
                if family != st["family"]:
                    st["pts"].clear()
                    st["family"] = family
                st["pts"].append((t, pt[0], pt[1]))
                while st["pts"] and t - st["pts"][0][0] > cfg.get("point_smooth", 0.6):
                    st["pts"].popleft()
                pt = (float(np.median([q[1] for q in st["pts"]])), float(np.median([q[2] for q in st["pts"]])))
            st["point"] = pt
            if pt is None:                                # nothing reliable: stay in the last zone (or unknown)
                z = st["zone"]
                if z is _UNSET:                           # never placed: the box may still sit over a zone
                    z = body_zone(kp, p["box"], None, self.zones, w, h, cfg) or _UNSET
                    if z is not _UNSET:
                        st["source"] = "line"
            else:
                z = zone_at(*pt, self.zones)
                if z is None and source not in ("ankles", "carried"):   # feet hidden, estimate just off every zone
                    z = body_zone(kp, p["box"], pt, self.zones, w, h, cfg)
                    if z is not None:
                        st["source"] = "line"
                cur = st["zone"]
                if z != cur and cur not in (None, _UNSET):  # near the edge of the current zone: stay in it
                    zone = next((q for q in self.zones if q["name"] == cur), None)
                    if zone is not None and distance_to_zone(*pt, zone) <= cfg.get("zone_margin", 0.03):
                        z = cur
            if z is _UNSET:                               # never had a position yet: still unknown
                pass
            elif st["zone"] is _UNSET:                    # first position: no waiting
                st["zone"], st["since"] = z, t
            elif z == st["zone"]:
                st["cand"] = _UNSET                       # back where they were: drop the candidate
            elif st["cand"] is _UNSET or z != st["cand"]:
                st["cand"], st["cand_since"] = z, t       # maybe moving: start the clock
            elif t - st["cand_since"] >= hold:
                st["zone"], st["since"], st["cand"] = z, st["cand_since"], _UNSET

        for pid in [pid for pid, st in self.state.items() if t - st["last_seen"] > cfg["forget_seconds"]]:
            del self.state[pid]

        out = []
        for p in people:
            st = self.state[p["id"]]
            known = st["zone"] is not _UNSET
            out.append({"id": p["id"], "role": self._role(st), "zone": st["zone"] if known else None,
                        "sure": st["sure"] and known, "known": known,
                        "since": st["since"], "seconds": t - st["since"], "box": p["box"], "kp": p["kp"],
                        "point": st["point"], "source": st["source"]})
        return out


def zone_summary(people, room_zones):
    """{zone name: [people]} in the room's zone order (empty zones included), then OUTSIDE."""
    out = {z["name"]: [] for z in room_zones}
    out[OUTSIDE] = []
    for p in sorted(people, key=lambda p: p["id"]):
        key = UNCLEAR if not p.get("known", True) else (p["zone"] or OUTSIDE)
        out.setdefault(key, []).append(p)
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
