"""Glue: extract (cached) -> analyze -> render -> save results."""
import csv
import hashlib
import json
from pathlib import Path

from .analyze import analyze, build_tracks
from .config import DEFAULTS
from .extract import add_colours, extract
from .render import render
from .rooms import load_room

STAFF_FILE = Path("staff_colour.json")   # one uniform colour list per camera setup
EXTRACT_KEYS = ("model", "conf", "imgsz", "frame_stride", "max_seconds")


def file_hash(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def run_dir(video_path, cfg, root="runs"):
    key = file_hash(video_path) + "_" + hashlib.sha1(
        json.dumps({k: cfg[k] for k in EXTRACT_KEYS}, sort_keys=True).encode()).hexdigest()[:6]
    d = Path(root) / f"{Path(video_path).stem}_{key}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_raw(video_path, cfg, out_dir, progress=None):
    """Pose tracking is slow, so it is cached per video + model settings."""
    p = Path(out_dir) / "raw.json"
    raw = None
    if p.exists():
        try:
            raw = json.loads(p.read_text())
        except ValueError:
            pass                          # damaged or half-written cache: rebuild it
    if raw is not None:
        if not raw.get("has_colour"):
            p.write_text(json.dumps(add_colours(video_path, raw)))
        return raw
    raw = extract(video_path, cfg, progress)
    p.write_text(json.dumps(raw))
    return raw


def zones_path(video_path):
    return Path(f"{video_path}.zones.json")


def load_zones(video_path):
    """Furniture surfaces marked for this video, saved next to it."""
    p = zones_path(video_path)
    return json.loads(p.read_text()) if p.exists() else []


def save_zones(video_path, zones):
    zones_path(video_path).write_text(json.dumps(zones))


def load_staff():
    return json.loads(STAFF_FILE.read_text()) if STAFF_FILE.exists() else []


def save_staff_from(raw, cfg, track_id):
    """Remember this person's shirt colour as the staff uniform. False if the shirt was never visible."""
    col = build_tracks(raw, cfg)[1].get(int(track_id), {}).get("col")
    if col:
        STAFF_FILE.write_text(json.dumps([col]))
    return bool(col)


def clear_staff():
    STAFF_FILE.unlink(missing_ok=True)


def room_zones_for(room):
    """Named zones of a saved room, or [] (no room chosen / room not found)."""
    data = load_room(room) if room else None
    return data["zones"] if data else []


def run(video_path, cfg=None, overrides=None, root="runs", progress=None, draw=True, staff_id=None, room=None):
    """room: name of a saved room (rooms/); its named zones are reported for every event."""
    cfg = {**DEFAULTS, **(cfg or {})}
    out = run_dir(video_path, cfg, root)
    raw = get_raw(video_path, cfg, out, progress)
    zones = load_zones(video_path)
    if staff_id is not None and not save_staff_from(raw, cfg, staff_id):
        raise SystemExit(f"Could not see a shirt for ID {staff_id}")
    room_zones = room_zones_for(room)
    result = analyze(raw, cfg, overrides, zones, load_staff(), room_zones)
    result["zones"], result["room"], result["room_zones"] = zones, room, room_zones
    if draw:
        render(video_path, raw, result, cfg, out, progress)
    (out / "result.json").write_text(json.dumps({"config": cfg, **result}))
    with open(out / "events.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "start", "end", "peak_t", "risk", "type", "zone", "actor", "target", "frame"])
        w.writeheader()
        w.writerows(result["events"])
    return out, raw, result
