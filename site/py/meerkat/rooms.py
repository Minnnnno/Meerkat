"""Rooms: one camera view with named zones outlined by the teacher.

Saved as rooms/<name>.json (+ rooms/<name>.jpg snapshot). A zone is an outline of 3 or more
points in frame fractions (0-1), so it fits any resolution from the same camera. A zone starts
as a dragged box and can be reshaped to follow the floor as the camera sees it. Zones may share
boundaries but not overlap (find_overlaps), so every spot on the floor belongs to at most one zone.

    {"name": "Room 2", "source": "webcam 0",
     "zones": [{"id": "z1", "name": "Reading corner", "points": [[x, y], [x, y], [x, y], [x, y]]}]}

Older rooms saved with "rect": [x1, y1, x2, y2] are read as 4-point outlines.
"""
import json
import math
import re
from pathlib import Path

ROOMS_DIR = Path("rooms")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def safe_name(name):
    """Room name -> safe file name ('Room 2 / K1' -> 'Room_2_K1')."""
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name).strip()).strip("_")
    return s or "room"


MIN_AREA = 0.0001   # smaller outlines (about 1% x 1% of the picture) are dropped as slips


def rect_points(rect):
    """[x1, y1, x2, y2] -> the 4 corners, clockwise from top-left."""
    x1, y1, x2, y2 = rect
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


def zone_points(z):
    """A zone's outline; old-style zones with only "rect" give their 4 corners."""
    return z["points"] if z.get("points") is not None else rect_points(z["rect"])


def polygon_area(points):
    """Area of an outline (shoelace formula), as a fraction of the picture."""
    n = len(points)
    return abs(sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1]
                   for i in range(n))) / 2


def _on_segment(x, y, a, b, eps=1e-9):
    cross = (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])
    return (abs(cross) <= eps and min(a[0], b[0]) - eps <= x <= max(a[0], b[0]) + eps
            and min(a[1], b[1]) - eps <= y <= max(a[1], b[1]) + eps)


def point_in_zone(x, y, points):
    """True if (x, y) is inside the outline or on its edge."""
    inside = False
    n = len(points)
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        if _on_segment(x, y, a, b):
            return True
        if (a[1] > y) != (b[1] > y):
            if x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                inside = not inside
    return inside


# Zones may touch along a shared boundary but must not overlap. Overlap is measured by sampling a
# fixed grid of points (the Room setup editor uses the same grid, so both always agree); slivers
# smaller than OVERLAP_TOL (about 0.02% of the picture, a few pixels wide) are ignored.
OVERLAP_TOL = 0.0002
OVERLAP_STEP, OVERLAP_OFFSET = 0.002, 0.000137   # grid spacing and a small offset so shared edges never fall on the grid


def _inside_grid(X, Y, pts):
    """Even-odd test for arrays of points (strict: edges are not sampled thanks to the grid offset)."""
    import numpy as np
    inside = np.zeros(X.shape, bool)
    n = len(pts)
    for i in range(n):
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
        if ay == by:
            continue
        cross = (ay > Y) != (by > Y)
        with np.errstate(divide="ignore", invalid="ignore"):
            xint = ax + (Y - ay) * (bx - ax) / (by - ay)
        inside ^= cross & (X < xint)
    return inside


def overlap_area(a, b, step=OVERLAP_STEP):
    """Approximate shared area of two outlines, as a fraction of the picture."""
    import math
    import numpy as np
    x1, y1 = max(min(p[0] for p in a), min(p[0] for p in b)), max(min(p[1] for p in a), min(p[1] for p in b))
    x2, y2 = min(max(p[0] for p in a), max(p[0] for p in b)), min(max(p[1] for p in a), max(p[1] for p in b))
    if x2 <= x1 or y2 <= y1:
        return 0.0
    xs = (np.arange(math.ceil((x1 - OVERLAP_OFFSET) / step - 0.5), math.floor((x2 - OVERLAP_OFFSET) / step - 0.5) + 1) + 0.5) * step + OVERLAP_OFFSET
    ys = (np.arange(math.ceil((y1 - OVERLAP_OFFSET) / step - 0.5), math.floor((y2 - OVERLAP_OFFSET) / step - 0.5) + 1) + 0.5) * step + OVERLAP_OFFSET
    if not len(xs) or not len(ys):
        return 0.0
    X, Y = np.meshgrid(xs, ys)
    return float((_inside_grid(X, Y, a) & _inside_grid(X, Y, b)).sum()) * step * step


def find_overlaps(zones):
    """[(name, name)] for every pair of zones that overlap (touching along an edge is fine)."""
    zones = [z for z in zones if not z.get("no_standing")]   # furniture sits on top of floor zones
    pts = [zone_points(z) for z in zones]
    return [(zones[i]["name"], zones[j]["name"])
            for i in range(len(zones)) for j in range(i + 1, len(zones))
            if overlap_area(pts[i], pts[j]) > OVERLAP_TOL]


def clean_zones(zones):
    """Keep well-formed zones: 3+ points clamped to 0-1, not tiny; names trimmed. Accepts old "rect" zones."""
    out = []
    for n, z in enumerate(zones, 1):
        try:
            raw = z["points"] if z.get("points") is not None else rect_points([float(v) for v in z["rect"]])
            pts = []
            for x, y in raw:
                pt = [round(min(max(float(x), 0.0), 1.0), 4), round(min(max(float(y), 0.0), 1.0), 4)]
                if not pts or pt != pts[-1]:
                    pts.append(pt)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) < 3 or polygon_area(pts) < MIN_AREA:
            continue
        clean = {"id": str(z.get("id") or f"z{n}"), "name": str(z.get("name") or f"Zone {n}").strip(),
                 "points": pts}
        settings = alert_settings(z)
        most = settings.pop("max_people")
        if settings["kind"] != "normal":                # normal zones carry no kind settings
            clean.update(settings)
        if most is not None:                            # a people limit, on a zone of any kind
            clean["max_people"], clean["alert_for"] = most, settings["alert_for"]
        if z.get("no_standing"):                      # furniture outline: standing inside it is flagged
            clean["no_standing"] = True
        out.append(clean)
    return out


# ---------------------------------------------------------------- alert zones
# A zone's kind: "normal" only tracks who is where; "out_of_bounds" alerts as soon as someone is in it;
# "watch" alerts when someone stays in it for watch_seconds. alert_for says who counts: "children" (children
# and people not yet known to be adults, so an unsure child is not missed) or "anyone".
# Any zone, of any kind, may also have a people limit, max_people: one alert for the zone when more than that
# many people (who count, as above) are in it. None = no limit.
ZONE_KINDS = {"normal": "Normal", "out_of_bounds": "Out of bounds", "watch": "Watch", "task": "Task area",
              "keep_in": "Keep inside"}
ALERT_FOR = {"children": "Children", "anyone": "Anyone"}
WATCH_SECONDS = 10.0
BUSY_SECONDS = 3.0    # a Watch zone's shorter wait while the teacher is busy (tagged teacher in a Task area)


def alert_settings(z):
    """{"kind", "alert_for", "watch_seconds", "max_people"} of a zone; missing or unknown values get the defaults
    (max_people None: no people limit)."""
    kind = z.get("kind") if z.get("kind") in ZONE_KINDS else "normal"
    who = z.get("alert_for") if z.get("alert_for") in ALERT_FOR else "children"
    try:
        secs = max(0.0, float(z.get("watch_seconds", WATCH_SECONDS)))
    except (TypeError, ValueError):
        secs = WATCH_SECONDS
    try:
        most = None if z.get("max_people") is None else max(0, int(z["max_people"]))
    except (TypeError, ValueError):
        most = None
    out = {"kind": kind, "alert_for": who, "watch_seconds": secs, "max_people": most}
    if kind == "watch":                                   # only Watch zones are timed
        try:
            out["busy_seconds"] = max(0.0, float(z.get("busy_seconds", BUSY_SECONDS)))
        except (TypeError, ValueError):
            out["busy_seconds"] = BUSY_SECONDS
    return out


def distance_to_zone(x, y, zone):
    """How far (x, y) is from the zone, in frame fractions: 0 inside or on the edge, else to the nearest edge."""
    pts = zone_points(zone)
    if point_in_zone(x, y, pts):
        return 0.0
    best = float("inf")
    for i in range(len(pts)):
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % len(pts)]
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        u = 0.0 if L == 0 else min(1.0, max(0.0, ((x - ax) * dx + (y - ay) * dy) / L))
        best = min(best, math.hypot(x - (ax + u * dx), y - (ay + u * dy)))
    return best


def zone_at(x, y, zones):
    """Name of the zone containing point (x, y) in frame fractions, or None.

    Overlapping zones: the smallest one wins (the most specific place).
    """
    hits = [z for z in zones if point_in_zone(x, y, zone_points(z))]
    if not hits:
        return None
    def rank(z):                                    # zones with alerts first, then the smallest
        s = alert_settings(z)
        return (s["kind"] == "normal" and s["max_people"] is None, polygon_area(zone_points(z)))

    return min(hits, key=rank)["name"]


def coverage(zones):
    """Share of the picture covered by zones (0-1). Exact, since zones don't overlap."""
    return min(1.0, sum(polygon_area(zone_points(z)) for z in zones if not z.get("no_standing")))


def shape_mismatch(a_shape, b_shape, tol=0.05):
    """True if two pictures (numpy .shape) differ in width/height ratio by more than tol (5%),
    a sign of a different camera or setting, so zones drawn on one may not line up on the other."""
    a = a_shape[1] / a_shape[0]
    b = b_shape[1] / b_shape[0]
    return abs(a - b) / a > tol


# ---------------------------------------------------------------- storage
def _room_files(root=ROOMS_DIR):
    """{room name: its .json file} for every readable room file (damaged files are skipped)."""
    out = {}
    root = Path(root)
    if not root.exists():
        return out
    for p in sorted(root.glob("*.json")):
        try:
            name = json.loads(p.read_text(encoding="utf-8"))["name"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        out.setdefault(str(name).strip(), p)
    return out


def list_rooms(root=ROOMS_DIR):
    return sorted(_room_files(root))


def room_for_clip(filename, root=ROOMS_DIR):
    """The room drawn for a video clip: the one saved with source "clip <file name>", else the one named like
    the file, with or without its extension (case ignored). None if no room matches."""
    name = Path(str(filename)).name
    files = _room_files(root)
    for room, js in files.items():
        if _read(js).get("source") == f"clip {name}":
            return room
    names = {name.strip().lower(), Path(name).stem.strip().lower()}
    return next((room for room in files if room.lower() in names), None)


def room_paths(name, root=ROOMS_DIR):
    """A room's .json and .jpg files. Rooms are found by their saved name, so two names that make the
    same file name ('Room 2' / 'Room_2', or names in other scripts) never overwrite each other."""
    name = str(name).strip()
    js = _room_files(root).get(name)
    if js is None:
        base = safe_name(name)
        js, n = Path(root) / f"{base}.json", 2
        while js.exists():
            js, n = Path(root) / f"{base}_{n}.json", n + 1
    return js, js.with_suffix(".jpg")


def save_room(name, zones, snapshot=None, source=None, root=ROOMS_DIR):
    """Save zones (and the snapshot they were drawn on, BGR array) under rooms/."""
    js, jpg = room_paths(name, root)
    js.parent.mkdir(parents=True, exist_ok=True)
    doc = {"name": str(name).strip(), "source": source, "zones": clean_zones(zones)}
    old = _read(js)
    if old.get("role_ref"):                      # the learnt adult size outlives zone edits...
        doc["role_ref"] = old["role_ref"]
    if snapshot is not None:
        import cv2
        prev = cv2.imread(str(jpg)) if jpg.exists() else None
        if prev is not None and shape_mismatch(prev.shape, snapshot.shape):
            doc.pop("role_ref", None)            # ...but not a change of camera
        cv2.imwrite(str(jpg), snapshot)
    js.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return js


def _read(js):
    try:
        return json.loads(js.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


ROLE_REF_KEEP = 20   # adult sizes remembered per room (the newest)


def save_role_ref(name, ref, root=ROOMS_DIR):
    """Store the adult size learnt in Live view ({"horizon", "adult_sizes"}, see ZoneTracker.role_ref) with a
    saved room, or forget it (ref=None). Only numbers are stored: no picture, no camera address."""
    js, _ = room_paths(name, root)
    doc = _read(js)
    if not doc:
        return False
    if ref and ref.get("adult_sizes"):
        doc["role_ref"] = {"horizon": ref.get("horizon"),
                           "adult_sizes": [round(float(v), 5) for v in ref["adult_sizes"]][-ROLE_REF_KEEP:]}
    else:
        doc.pop("role_ref", None)
    js.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return True


def load_room(name, root=ROOMS_DIR):
    """{"name", "source", "zones"} (+ "role_ref" once Live view has learnt an adult size) or None if there is
    no such room."""
    js, _ = room_paths(name, root)
    if not js.exists():
        return None
    d = json.loads(js.read_text(encoding="utf-8"))
    d["zones"] = clean_zones(d.get("zones") or [])
    return d


def load_snapshot(name, root=ROOMS_DIR):
    import cv2
    _, jpg = room_paths(name, root)
    return cv2.imread(str(jpg)) if jpg.exists() else None


# ---------------------------------------------------------------- camera
def grab_frame(source, warmup=10):
    """One frame (BGR) from an image file, webcam index ("0"), RTSP/HTTP URL or video file."""
    import cv2
    if Path(str(source)).suffix.lower() in IMAGE_EXTS:
        frame = cv2.imread(str(source))
        if frame is None:
            raise ValueError(f"Cannot read image: {source}")
        return frame
    src = int(source) if str(source).strip().isdigit() else str(source).strip()
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        raise ValueError(f"Cannot open camera or video: {source}")
    is_live = isinstance(src, int) or "://" in str(src)
    frame = None
    for _ in range(warmup if is_live else 1):   # live cameras often send dark first frames
        ok, f = cap.read()
        if ok:
            frame = f
    cap.release()
    if frame is None:
        raise ValueError(f"No frame received from: {source}")
    return frame
