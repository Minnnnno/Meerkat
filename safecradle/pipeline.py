"""Glue: extract (cached) -> analyze -> render -> save results."""
import csv
import hashlib
import json
from pathlib import Path

from .analyze import analyze
from .config import DEFAULTS
from .extract import extract
from .render import render

EXTRACT_KEYS = ("model", "conf", "imgsz", "frame_stride", "max_seconds")
EXTRACT_VERSION = 2   # raise when extract.py changes, so old cached tracking is not reused


def file_hash(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def run_dir(video_path, cfg, root="runs"):
    key = file_hash(video_path) + "_" + hashlib.sha1(
        json.dumps({"v": EXTRACT_VERSION, **{k: cfg[k] for k in EXTRACT_KEYS}}, sort_keys=True).encode()).hexdigest()[:6]
    d = Path(root) / f"{Path(video_path).stem}_{key}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_raw(video_path, cfg, out_dir, progress=None):
    """Pose tracking is slow, so it is cached per video + model settings."""
    p = Path(out_dir) / "raw.json"
    if p.exists():
        return json.loads(p.read_text())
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


def run(video_path, cfg=None, overrides=None, root="runs", progress=None, draw=True):
    cfg = {**DEFAULTS, **(cfg or {})}
    out = run_dir(video_path, cfg, root)
    raw = get_raw(video_path, cfg, out, progress)
    zones = load_zones(video_path)
    result = analyze(raw, cfg, overrides, zones)
    result["zones"] = zones
    if draw:
        render(video_path, raw, result, cfg, out, progress)
    (out / "result.json").write_text(json.dumps({"config": cfg, **result}))
    with open(out / "events.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "start", "end", "peak_t", "risk", "type", "actor", "target", "frame"])
        w.writeheader()
        w.writerows(result["events"])
    return out, raw, result
