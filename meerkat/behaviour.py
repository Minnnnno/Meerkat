"""Live checks on what people are doing, from the last few seconds of poses. For human review only.

Strike / push / yank / shake use the same rules as the upload page (analyze.py), run on a short rolling
window. Face down: someone lying with no face visible for a while. A live feed has far fewer frames a
second than a recording, so quick movements are missed more often than on the upload page.
cfg["detect"] says which of these to look for (read on every update, so it can change while the view runs).
"""
from collections import deque

import numpy as np

from .analyze import analyze
from .live import HIPS

WINDOW = 4.0          # seconds of poses kept
CHECK_EVERY = 0.5     # seconds between runs of the movement rules
RECENT = 1.5          # report a movement only if it ended this recently
CONTACT = ("strike", "push", "yank", "shake")
NOSE_EYES = [0, 1, 2]
SHOULDERS = [5, 6]


def _mid(kp, idx, conf):
    good = [kp[i, :2] for i in idx if kp[i, 2] >= conf]
    return np.mean(good, axis=0) if good else None


def face_down(person, cfg):
    """Lying (body more across the picture than up it) with neither nose nor eyes seen."""
    kp = np.asarray(person["kp"], float)
    shoulders, hips = _mid(kp, SHOULDERS, cfg["kp_conf"]), _mid(kp, HIPS, cfg["kp_conf"])
    if shoulders is None or hips is None:
        return False
    dx, dy = np.abs(shoulders - hips)
    return bool(dx > dy and (kp[NOSE_EYES, 2] < cfg["face_conf"]).all())


class Behaviour:
    """update(people, t, w, h) takes ZoneTracker's people and returns what is happening now:
    [{"kind", "id": the person to check, "actor", "zone"}], for ZoneAlerts.update(events=...)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.frames = deque()
        self.down = {}                # id -> (face down since, last seen face down)
        self.checked = None
        self.found = []

    def update(self, people, t, w, h):
        self.frames.append({"i": 0, "t": t, "people": [{"id": p["id"], "box": p["box"], "kp": p["kp"]} for p in people],
                            "roles": {p["id"]: "adult" if p["role"] == "adult" else "child" for p in people}})
        while self.frames and t - self.frames[0]["t"] > WINDOW:
            self.frames.popleft()
        if self.checked is None or t - self.checked >= CHECK_EVERY:
            self.checked, self.found = t, self._movements(t, w, h)
        zones = {p["id"]: p.get("zone") for p in people}
        out = [{**e, "zone": zones.get(e["id"])} for e in self.found]
        look_for_face_down = "facedown" in self.cfg.get("detect", ("facedown",))
        for p in people:                                          # face down for long enough
            if not look_for_face_down or p["role"] == "adult" or not face_down(p, self.cfg):
                continue
            since, last = self.down.get(p["id"], (t, t))
            if t - last > 1.0:                                    # got up in between: start again
                since = t
            self.down[p["id"]] = (since, t)
            if t - since >= self.cfg["facedown_seconds"]:
                out.append({"kind": "facedown", "id": p["id"], "actor": p["id"], "zone": p.get("zone")})
        return out

    def _movements(self, t, w, h):
        if len(self.frames) < 6 or not set(CONTACT) & set(self.cfg.get("detect", CONTACT)):   # nothing to look for
            return []
        times = [f["t"] for f in self.frames]
        raw = {"video": {"fps": 1 / max(float(np.median(np.diff(times))), 1e-3), "width": w, "height": h},
               "frames": list(self.frames)}
        roles = {}
        for f in self.frames:
            roles.update(f["roles"])
        result = analyze(raw, self.cfg, overrides=roles)          # roles as Live view has them (tags)
        return [{"kind": e["type"], "id": e["target"], "actor": e["actor"]} for e in result["events"]
                if e["type"] in CONTACT and t - e["end"] <= RECENT]
