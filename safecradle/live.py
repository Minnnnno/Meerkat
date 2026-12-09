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

from .rooms import distance_to_zone, point_in_zone, zone_at, zone_points

ANKLES = [15, 16]
SHOULDERS, HIPS, KNEES = [5, 6], [11, 12], [13, 14]
OUTSIDE = "Outside named zones"
UNCLEAR = "Zone unclear"   # legs hidden since this person appeared, and no upper-body estimate either
_UNSET = object()   # "no zone decided yet" (None is a real answer: outside every zone)
HERE = Path(__file__).resolve().parent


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
def tracker_path(name):
    """Tracker settings for model.track: a file of that name in safecradle/ (e.g. botsort_reid.yaml), else the
    name itself (one that ships with ultralytics, e.g. bytetrack.yaml)."""
    own = HERE / name
    return str(own) if own.is_file() else name


def detect_people(model, frame, cfg):
    """YOLOv8-pose + tracking (cfg["tracker"]) on one frame -> [{"id", "box", "kp", "col"}] (kp: 17 x [x, y, conf])."""
    res = model.track(
        frame, persist=True, tracker=tracker_path(cfg.get("tracker", "bytetrack.yaml")), conf=cfg["conf"],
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


# ---------------------------------------------------------------- body size (adult / child), shared with analyze.py
# A "good" sample is (feet y, box height) in frame fractions, from a frame with the feet steadily seen and the
# box clear of the picture edge. On a flat floor, height in the picture = size * (feet y - horizon y), so once
# the horizon is known, size does not change as a person walks nearer or further.
MIN_DEPTH = 0.05      # feet this close below the horizon give no usable size
MIN_SPREAD = 0.15     # a person must cover this much of the picture's height to help find the horizon


def fit_horizon(groups, min_frames, min_spread=MIN_SPREAD):
    """Horizon y (frame fraction) from each person's good samples: median over the people who walked far
    enough towards or away from the camera, or None if nobody did."""
    guesses = []
    for good in groups:
        if len(good) < min_frames:
            continue
        y, hh = np.asarray(good, float).T
        if np.ptp(y) < min_spread:
            continue
        m, c = np.polyfit(y, hh, 1)                   # height = m * (y - horizon)
        if m > 0:
            y0 = -c / m
            if -2.0 < y0 < y.min() - 0.02:            # above their feet, and not absurdly far up
                guesses.append(y0)
    return float(np.median(guesses)) if guesses else None


def sizes_of(good, horizon, min_depth=MIN_DEPTH):
    """Size of each good sample: box height / (feet y - horizon), or the plain box height without a horizon."""
    y, hh = np.asarray(good, float).reshape(-1, 2).T
    if horizon is None:
        return hh
    d = y - horizon
    return hh[d > min_depth] / d[d > min_depth]


def person_size(good, horizon, min_frames):
    """Median size over a person's good samples, or None with fewer than min_frames usable ones."""
    s = sizes_of(good, horizon) if len(good) else []
    return float(np.median(s)) if len(s) >= min_frames else None


def clear_of_edge(box, w, h, margin=0.01):
    x1, y1, x2, y2 = box
    return x1 > margin * w and y1 > margin * h and x2 < (1 - margin) * w and y2 < (1 - margin) * h


# ---------------------------------------------------------------- zone tracking
class ZoneTracker:
    """Keeps each tracked person's zone, steadied so standing on a zone edge does not flicker.

    update() returns, for every person in the frame:
        {"id", "role", "tagged", "zone", "sure", "known", "since", "seconds", "box", "kp", "point", "source"}
    tagged is True when the role was set by hand (tag()).
    zone is a zone name or None (outside every zone); since is when they entered it.
    known is False while there has never been any position for this person ("zone unclear").
    sure is False when this frame's position is an estimate (ankles hidden; see estimate_feet) or there
    was none and the last zone was kept. Estimates need zone_hold_weak (2 s) before they move someone.
    point is the smoothed position used (frame fractions, or None) and source the step that gave it.

    Steadying: the position is a short running median; someone near the edge of their current zone
    (within zone_margin) stays in it; and a new tracking ID that appears where a person was just lost
    takes over that person's zone and memory (the tracker often renumbers people when legs get hidden).

    Roles: a person tagged by hand (tag(); e.g. the teacher as "adult") always has that role. The tag belongs to
    the tracking ID, survives this tracker forgetting the person (the ID may come back) and moves with them when
    they are renumbered (handover). Everyone else depends on cfg["live_roles"]:
      "tagged" (default): a child. Nobody waits to be sized up, and a child who comes back with a new ID is still
                          a child; only the teacher needs tagging again if their ID changes.
      "auto": guessed from body size (adult / child / "unknown" = unsure), as below.
    Sizes are collected in both modes, so auto can be switched on mid-session and role_ref still learns.

    Size guess (auto): see _role. Only "good" frames count (feet steadily seen,
    box clear of the picture edge). Each one gives a size: box height / (feet y - horizon y), which stays the
    same as a person walks nearer or further (flat floor). The horizon is learnt from anyone who walks
    towards or away from the camera (_refresh); until then the plain box height is used. A person's size is
    compared with the room's remembered adult size (role_ref: median of adults from earlier sessions, with the
    horizon they were measured against) or, without one, the largest seen this session. The role only changes
    when clearly past the threshold.
    """

    REFRESH_EVERY = 10    # updates between re-fitting the horizon and the reference size

    def __init__(self, room_zones, cfg, role_ref=None):
        self.zones = room_zones or []
        from .rooms import alert_settings
        self.task_zones = {z["name"] for z in self.zones if alert_settings(z)["kind"] == "task"}
        # "No standing" furniture outlines (table tops): checked against the ankles actually seen, as the offline
        # review does (analyze._on_surface), never against an estimated feet point.
        self.furniture = [(z["name"], zone_points(z)) for z in self.zones if z.get("no_standing")]
        self.cfg = cfg
        self.state = {}
        self.archive = deque(maxlen=200)   # every person's good-frame samples, kept after they are forgotten
        self.horizon = None                # learnt horizon y (frame fraction), None = not yet known
        self.ref_size = None               # size people are compared with (see _refresh)
        self.saved = None                  # adult sizes remembered for this room from earlier sessions
        self._updates = 0
        self.tags = {}                     # person id -> role set by hand (kept even when the person is forgotten)
        self.use_saved(role_ref)

    def tag(self, pid, role="adult"):
        """Fix a person's role by hand (e.g. tag the teacher as "adult")."""
        self.tags[int(pid)] = role

    def untag(self, pid):
        self.tags.pop(int(pid), None)

    def clear_tags(self):
        self.tags.clear()

    def use_saved(self, role_ref):
        """Start from an adult size remembered for the room (rooms.save_role_ref), or drop it (None).
        Its sizes were measured against its horizon, so that horizon is kept for the session (not re-fitted).
        One without a horizon is ignored: plain box heights mostly say how near the camera someone stood."""
        ref = role_ref or {}
        sizes = [float(v) for v in ref.get("adult_sizes") or [] if v and v > 0]
        self.saved = {"horizon": ref["horizon"], "adult_sizes": sizes} if sizes and ref.get("horizon") is not None else None
        self.horizon = self.saved["horizon"] if self.saved else None
        self.ref_size = float(np.median(sizes)) if sizes else None
        if self.archive:
            self._refresh()

    def role_ref(self):
        """What to remember for the room after this session: the horizon used and the sizes of the people
        clearly adult-sized (past child_ratio + role_margin; the newest rooms.ROLE_REF_KEEP are kept by
        save_role_ref). None if nothing was learnt, or no horizon was known (sizes not comparable then)."""
        if not self.ref_size or self.horizon is None:
            return None
        sizes = [s for s in (self._person_size(g) for g in self.archive) if s is not None]
        thr = self.cfg["child_ratio"] + self.cfg["role_margin"]
        adults = [s for s in sizes if s / self.ref_size >= thr]
        old = self.saved["adult_sizes"] if self.saved else []
        if not adults:
            return self.saved
        return {"horizon": self.horizon, "adult_sizes": old + adults}

    def _person_size(self, good):
        return person_size(good, self.horizon, self.cfg["role_min_frames"])

    def _refresh(self):
        """Re-fit the horizon (median over people who covered enough depth) and the reference size: the
        median remembered adult size of the room if there is one, else the largest person seen this session."""
        if self.saved:
            return
        self.horizon = fit_horizon(self.archive, self.cfg["role_min_frames"])
        sizes = [s for s in (self._person_size(g) for g in self.archive) if s is not None]
        self.ref_size = max(sizes) if sizes else None

    def _role(self, pid, st):
        """A tag wins; else "child" in tagged mode; else the size guess (_size_role)."""
        if pid in self.tags:
            return self.tags[pid]
        if self.cfg.get("live_roles", "auto") == "tagged":
            return "child"
        return self._size_role(st)

    def _size_role(self, st):
        """Sticky role: decided once there are role_min_frames good frames, then changed only when the
        size ratio is role_margin past child_ratio on the other side. "unknown" until then."""
        size = self._person_size(st["good"])
        if size is None or not self.ref_size:
            return st["role"]
        r = size / self.ref_size
        st["role_ratio"] = r
        thr, m = self.cfg["child_ratio"], self.cfg["role_margin"]
        if st["role"] == "unknown":
            st["role"] = "adult" if r >= thr else "child"
        elif st["role"] == "adult" and r < thr - m:
            st["role"] = "child"
        elif st["role"] == "child" and r > thr + m:
            st["role"] = "adult"
        return st["role"]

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
        if best is None:
            return None
        if best in self.tags and pid not in self.tags:   # a hand-set role follows the person
            self.tags[pid] = self.tags.pop(best)
        return self.state.pop(best)

    def update(self, people, t, w, h):
        cfg = self.cfg
        present = {p["id"] for p in people}
        for p in people:
            if p["id"] not in self.state:
                st = self._handover(p["id"], p["box"], t, present) or {
                    "full": deque(maxlen=90), "zone": _UNSET, "since": t,
                    "cand": _UNSET, "cand_since": t, "hist": {}}
                st.setdefault("ankle_seen", deque(maxlen=5))
                st.setdefault("pts", deque())
                st.setdefault("family", None)
                st.setdefault("role", "unknown")
                if "good" not in st:                      # (a handed-over state brings its own)
                    st["good"] = deque(maxlen=90)         # (feet y, box height) from good frames, fractions
                    self.archive.append(st["good"])
                self.state[p["id"]] = st
            st = self.state[p["id"]]
            st["last_seen"], st["box"] = t, p["box"]
            kp = clean_kp(p["kp"], cfg)
            # Usual height comes only from frames with the feet in view (whole body), so a child hidden
            # behind a table for a while does not start to look "complete" (or smaller) when cut off.
            st["hist"]["usual_height"] = statistics.median(st["full"]) if st["full"] else None
            pt, level, source = estimate_feet(kp, p["box"], st["hist"], cfg, t, w, h)
            box_h = p["box"][3] - p["box"][1]
            st["ankle_seen"].append(source == "ankles")
            steady = source == "ankles" and sum(st["ankle_seen"]) >= 3   # one lucky ankle among guesses is a guess
            if steady:                                    # only steadily seen feet are remembered for later
                st["full"].append(box_h)
                remember_feet(st["hist"], kp, t)
                if clear_of_edge(p["box"], w, h):         # not cut off by the picture edge
                    st["good"].append((pt[1], box_h / h))
            remember_torso(st["hist"], kp, t)
            if source == "ankles" and not steady:        # "sure" only when the feet are seen steadily
                level = "medium"
            st["sure"] = level == "high"
            st["source"] = source
            st["furniture"] = self._on_furniture(kp, w, h)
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

        self._updates += 1
        if self.ref_size is None or self._updates % self.REFRESH_EVERY == 0:
            self._refresh()
        out = []
        for p in people:
            st = self.state[p["id"]]
            known = st["zone"] is not _UNSET
            role, tagged = self._role(p["id"], st), p["id"] in self.tags
            busy = tagged and role == "adult" and known and st["zone"] in self.task_zones   # teacher at a task
            out.append({"id": p["id"], "role": role, "tagged": tagged, "busy": busy, "zone": st["zone"] if known else None,
                        "sure": st["sure"] and known, "known": known,
                        "since": st["since"], "seconds": t - st["since"], "box": p["box"], "kp": p["kp"],
                        "point": st["point"], "source": st["source"], "furniture": st.get("furniture")})
        return out

    def _on_furniture(self, kp, w, h):
        """Name of the "no standing" outline every seen ankle is inside (standing on the table), or None.
        kp: clean_kp output, so only ankles seen clearly and below the hips count."""
        if not self.furniture:
            return None
        seen = [(x / w, y / h) for x, y in kp[ANKLES] if not np.isnan(x)]
        if not seen:
            return None
        for name, pts in self.furniture:
            if all(point_in_zone(x, y, pts) for x, y in seen):
                return name
        return None


def zone_summary(people, room_zones):
    """{zone name: [people]} in the room's zone order (empty zones included), then OUTSIDE."""
    out = {z["name"]: [] for z in room_zones}
    out[OUTSIDE] = []
    for p in sorted(people, key=lambda p: p["id"]):
        key = UNCLEAR if not p.get("known", True) else (p["zone"] or OUTSIDE)
        out.setdefault(key, []).append(p)
    return out


class ZoneAlerts:
    """Alerts for people in out-of-bounds and watch zones, and for zones over their people limit
    (see rooms.alert_settings).

    update(people, t) takes ZoneTracker.update's output and returns (active, new): the alerts going on now
    and the ones that started this frame. new is what a phone / wristband notifier would send. log keeps every
    alert of the session, newest last (memory only). An alert:
        {"id", "role", "tagged", "zone", "kind", "start", "end", "wall"}
    start / end are tracker times (end None while ongoing); wall is the clock time it started (time.time()).
    A zone is entered only after the tracker's zone_hold, so stepping on a boundary does not alert, and an
    alert ends only once the person has been out of the zone (or out of sight) for end_grace seconds, so a
    missed detection or two does not end it and start it again.

    A people limit (max_people, on a zone of any kind) alerts once for the whole zone, not per person: when more
    than max_people who count (alert_for) have been in it for crowd_hold seconds. Such an alert has kind "crowd",
    id and role None, and also
        {"count": people in it now, "most": the highest count, "limit": max_people, "alert_for"}
    Its start is when the count went over the limit; it ends once the count has been at or under it for end_grace.

    Standing on furniture (kind "climb"): someone who counts (the outline's alert_for, children by default) whose
    seen ankles have stayed inside a "no standing" outline for climb_seconds (ZoneTracker's "furniture"). Short
    gaps (a missed ankle, up to climb_gap seconds) don't restart the clock. "zone" is the furniture's name.
    Set .climb = False to stop looking for it (the "Climbing" setting); it can change while the view runs.
    """

    def __init__(self, room_zones, end_grace=2.0, log=None, crowd_hold=2.0, climb_seconds=0.7, climb_gap=0.5):
        self.end_grace = end_grace
        self.crowd_hold = crowd_hold
        self.climb_seconds, self.climb_gap = climb_seconds, climb_gap
        self.climb = True
        self.on_since, self.on_last = {}, {}   # (person id, furniture) -> when they got on it / were last seen on it
        self.over_since = {}   # zone name -> when its count went over its people limit
        self.busy_seen = None  # when the teacher was last seen busy
        self.keep, self.inside = {}, set()   # "Keep inside" zones; (person id, zone) seen in one
        self.teacher_busy = False
        from .rooms import alert_settings
        self.zones, self.limits = {}, {}   # zone name -> settings: per-person kinds / people limits
        for z in room_zones or []:
            s = alert_settings(z)
            if s["kind"] in ("out_of_bounds", "watch"):
                self.zones[z["name"]] = s
            if s["kind"] == "keep_in":
                self.keep[z["name"]] = s
            if s["max_people"] is not None:
                self.limits[z["name"]] = s
        self.furniture = {z["name"]: alert_settings(z) for z in room_zones or [] if z.get("no_standing")}
        self.active = {}   # (person id, zone name) -> alert
        self.log = [] if log is None else log   # pass a list to keep one log across restarts

    def _counts(self, p, s):
        return s["alert_for"] == "anyone" or p["role"] in ("child", "unknown")

    def _busy(self, people, t):
        """Busy = every tagged teacher in view is in a Task area. A free teacher in view ends it at once; a teacher
        briefly missed by the detector stays busy for end_grace."""
        teachers = [p for p in people if p.get("tagged") and p["role"] == "adult"]
        if teachers:
            if all(p.get("busy") for p in teachers):
                self.busy_seen = t
                return True
            self.busy_seen = None
            return False
        return self.busy_seen is not None and t - self.busy_seen <= self.end_grace

    def update(self, people, t, wall=None, events=()):
        """events: behaviour.Behaviour's output (possible strike, face down...), alerted at once."""
        wall = time.time() if wall is None else wall
        now, new = set(), []
        busy = self.teacher_busy = self._busy(people, t)
        for p in people:
            s = self.zones.get(p["zone"])
            if s is None or not p.get("known", True) or not self._counts(p, s):
                continue
            key = (p["id"], p["zone"])
            wait = None
            if s["kind"] == "watch":
                wait = min(s["busy_seconds"], s["watch_seconds"]) if busy else s["watch_seconds"]
                if key not in self.active and p["seconds"] < wait:   # once cued, it stays until they leave
                    continue
            now.add(key)
            if key not in self.active:
                a = {"id": p["id"], "role": p["role"], "zone": p["zone"], "kind": s["kind"],
                     "start": t, "end": None, "wall": wall}
                if wait is not None:                      # which timing applied
                    a["cue_after"], a["teacher_busy"] = wait, busy
                self.active[key] = a
                self.log.append(a)
                new.append(a)
            self.active[key]["role"] = p["role"]   # may become known (or be tagged) while it goes on
            self.active[key]["tagged"] = p.get("tagged", False)
            self.active[key]["seen"] = t
        for p in people:                                       # standing on furniture
            name = p.get("furniture")
            s = self.furniture.get(name)
            if not self.climb or s is None or not self._counts(p, s):
                continue
            key = ("climb", p["id"], name)
            since = self.on_since.setdefault(key, t)
            self.on_last[key] = t
            if key not in self.active and t - since < self.climb_seconds:
                continue                                      # not on it long enough yet
            now.add(key)
            if key not in self.active:
                a = {"id": p["id"], "role": p["role"], "zone": name, "kind": "climb", "start": since, "end": None,
                     "wall": wall - (t - since)}
                self.active[key] = a
                self.log.append(a)
                new.append(a)
            a = self.active[key]
            a["role"], a["tagged"], a["seen"] = p["role"], p.get("tagged", False), t
        for key in [k for k, last in self.on_last.items() if t - last > self.climb_gap]:
            self.on_last.pop(key)                             # off the furniture: the clock starts again next time
            self.on_since.pop(key, None)
        for p in people:                                       # left a "Keep inside" zone
            if not p.get("known", True):
                continue
            for zone, s in self.keep.items():
                if not self._counts(p, s):
                    continue
                key = ("left", p["id"], zone)
                if p["zone"] == zone:
                    self.inside.add((p["id"], zone))
                elif (p["id"], zone) in self.inside:
                    now.add(key)
                    if key not in self.active:
                        a = {"id": p["id"], "role": p["role"], "zone": zone, "kind": "left", "start": t, "end": None,
                             "wall": wall, "hold": 30.0}       # stays on if they then go out of sight
                        self.active[key] = a
                        self.log.append(a)
                        new.append(a)
                    self.active[key]["seen"] = t
                    continue
                if p["zone"] == zone and key in self.active:   # back inside: end it now
                    a = self.active.pop(key)
                    a["end"], _ = t, a.pop("seen")
        roles = {p["id"]: p for p in people}
        for e in events:                                       # possible strike / push / face down...
            p = roles.get(e["id"])
            if p is None:
                continue
            key = (e["kind"], e["id"])
            now.add(key)
            if key not in self.active:
                a = {"id": e["id"], "role": p["role"], "zone": e["zone"] or "outside zones", "kind": e["kind"],
                     "start": t, "end": None, "wall": wall, "hold": 6.0}   # long enough to read on the wristband
                self.active[key] = a
                self.log.append(a)
                new.append(a)
            self.active[key]["tagged"], self.active[key]["seen"] = p.get("tagged", False), t
        for zone, s in self.limits.items():
            n = sum(1 for p in people if p["zone"] == zone and p.get("known", True) and self._counts(p, s))
            key = ("crowd", zone)
            if n <= s["max_people"]:
                self.over_since.pop(zone, None)
                continue
            since = self.over_since.setdefault(zone, t)
            if key not in self.active and t - since < self.crowd_hold:
                continue                                      # not over the limit long enough yet
            now.add(key)
            if key not in self.active:
                a = {"id": None, "role": None, "zone": zone, "kind": "crowd", "count": n, "most": n,
                     "limit": s["max_people"], "alert_for": s["alert_for"], "start": since, "end": None,
                     "wall": wall - (t - since)}
                self.active[key] = a
                self.log.append(a)
                new.append(a)
            a = self.active[key]
            a["count"], a["most"], a["seen"] = n, max(a["most"], n), t
        for key in [k for k, a in self.active.items() if k not in now and t - a["seen"] > a.get("hold", self.end_grace)]:
            a = self.active.pop(key)                          # left the zone, or out of sight
            a["end"] = a.pop("seen")
        return list(self.active.values()), new


def count_roles(people):
    """{"adult": n, "child": n, "unknown": n} for people from ZoneTracker.update ("unknown" = unsure)."""
    out = {"adult": 0, "child": 0, "unknown": 0}
    for p in people:
        out[p["role"] if p["role"] in out else "unknown"] += 1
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
    idle_close: close by itself when read() has not been called for this many seconds (e.g. the page
    showing it was left), so a camera is never held open with nobody watching. closed tells if it did.
    """

    def __init__(self, source, idle_close=None):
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
        self._lock = threading.Lock()
        self.closed = False
        self._last_read = time.monotonic()
        if self.live:
            self._thread = threading.Thread(target=self._reader, daemon=True)
            self._thread.start()
        if idle_close:
            threading.Thread(target=self._watchdog, args=(idle_close,), daemon=True).start()

    def _watchdog(self, idle):
        while not self._stop.wait(0.5):
            if time.monotonic() - self._last_read > idle:
                self.close()
                return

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
        self._last_read = time.monotonic()
        if not self.live:
            with self._lock:
                ok, f = (False, None) if self.closed else self.cap.read()
            if not ok:
                return None, None
            self.idx += 1
            return f, (self.idx - 1) / self.fps
        if self.closed or not self._new.wait(timeout) or not self._ok:
            return None, None
        self._new.clear()
        return self._frame, time.monotonic() - self.t0

    def close(self):
        with self._lock:
            if self.closed:
                return
            self.closed = True
            self._stop.set()
        if self.live and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        with self._lock:
            self.cap.release()
