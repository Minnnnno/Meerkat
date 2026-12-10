"""Build the replay site: the Meerkat dashboard as static files, with Live view replaying the demo clips.

Vercel (and any static host) can't run the pose model, so detection runs here, once, on this computer:

    python replay/build.py               # every clip in videos/ that a room in rooms/ was drawn for -> site/
    python replay/build.py --site-only   # keep the clips and detections; redo the zones, page files and data

For each such room it writes into site/replay/
  <clip>.mp4          the camera picture with faces blurred, H.264
  <clip>.jpg          its first frame, for the zone editor
  <clip>.det.json     who the model found in every frame (boxes, keypoints, track numbers)
  <clip>.default.json what Live view shows at each moment with the room's saved zones (engine.compute)
  <clip>.checks.json  the same with the movement and face-down checks switched on
and index.json (rooms, zones, teacher tags). The page draws zones and people over the video itself, and when a
visitor edits zones or tags a teacher it runs engine.py and meerkat/ in the browser (worker.js) on the same
detections. site/data/*.json is the dashboard's sample history. replay.js answers the page's /api/ calls.

Only the blurred picture is written. Check each clip before publishing: every face should be pixelated.
The teacher in each clip is listed in replay/teachers.json (track numbers).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
SITE = ROOT / "site"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

LABEL = "Replay of a recorded classroom session. Live mode runs on the centre's computer, see README."
OUT_W = 960                  # width of the published video
# The clips are public, so heads are blurred more generously than on the centre's own screen: a bigger area around
# each head (side-on and bent-over heads have face points close together) kept a little longer after a miss.
PUBLIC_BLUR = {"blur_pad": 1.6, "blur_box_top": 0.3, "blur_hold": 1.5}
# End of day: which dashboard room each demo clip stands for, and the time of day it is shown at.
CLIP_DAY = {"Child Jumping on Shelf Demo": ("n2", "10:15"), "Child on desk demo": ("k1", "09:40"),
            "Child Walking out Demo": ("k1", "15:20"), "walking out without looking": ("infant", "12:05")}
# What the browser needs to work out zones and alerts again (no pose model).
BROWSER_PY = ("__init__", "analyze", "behaviour", "config", "live", "live_session", "live_ui", "privacy", "render",
              "rooms", "wrist", "zone_events")

def _encoder(path, w, h, fps):
    """ffmpeg (from imageio-ffmpeg) reading raw BGR frames on stdin, writing a web-playable H.264 mp4."""
    import imageio_ffmpeg
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "27", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(path)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def demo_rooms():
    """(slug, room, clip path) for each saved room whose clip is in videos/."""
    out = []
    for js in sorted((ROOT / "rooms").glob("*.json")):
        room = json.loads(js.read_text(encoding="utf-8"))
        source = room.get("source") or ""
        clip = ROOT / "videos" / source[5:] if source.startswith("clip ") else None
        if clip is not None and clip.is_file():
            slug = "-".join(js.stem.lower().split())
            out.append((slug, {**room, "name": js.stem}, clip))
    return out


def export_clip(video, out, slug):
    """Detect and track people in every frame; write the blurred video, its first frame and the detections."""
    import cv2
    from meerkat.config import DEFAULTS
    from meerkat.live import detect_people
    from meerkat.live_session import _load_model
    from meerkat.privacy import HeadMemory, blur_faces, detect_still

    cfg = {**DEFAULTS, **PUBLIC_BLUR}
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"Can't open {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    size = (OUT_W, round(h * OUT_W / w / 2) * 2)
    out.mkdir(parents=True, exist_ok=True)
    enc = _encoder(out / f"{slug}.mp4", *size, fps)
    model, memory, frames = _load_model(cfg), HeadMemory(cfg["blur_hold"]), []
    finder = _load_model(cfg)             # a second, keener look used only for blurring (as for room snapshots)
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = len(frames) / fps
        people = detect_people(model, frame, cfg)
        blurred = blur_faces(frame.copy(), detect_still(finder, frame, cfg), cfg)   # people the tracker misses
        blurred = blur_faces(blurred, people, cfg, memory=memory, t=t)
        small = cv2.resize(blurred, size, interpolation=cv2.INTER_AREA)
        if not frames:
            cv2.imwrite(str(out / f"{slug}.jpg"), small, [cv2.IMWRITE_JPEG_QUALITY, 85])
        enc.stdin.write(small.tobytes())
        frames.append(people)
    cap.release()
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("ffmpeg failed to write the clip")
    data = {"fps": round(fps, 3), "width": w, "height": h, "half": list(size), "frames": frames}
    (out / f"{slug}.det.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return data


def export_replay(out, site_only=False):
    """Every demo room: its clip (unless site_only), the alerts with its saved zones, and index.json."""
    import engine
    from meerkat.rooms import ALERT_FOR, ZONE_KINDS
    from meerkat.zone_editor_assets import COLOURS

    teachers = json.loads((HERE / "teachers.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    clips, rooms = [], []
    for slug, room, video in demo_rooms():
        det = out / f"{slug}.det.json"
        if site_only:
            if not det.exists():
                raise SystemExit(f"No {det.name} yet: run without --site-only first.")
            data = json.loads(det.read_text(encoding="utf-8"))
        else:
            print(f"{video.name}: detecting people…", flush=True)
            data = export_clip(video, out, slug)
        tags = {str(i): "adult" for i in teachers.get(room["name"], [])}
        tl = engine.compute(data, room, tags)
        (out / f"{slug}.default.json").write_text(json.dumps(tl, separators=(",", ":")), encoding="utf-8")
        checked = engine.compute(data, room, tags, behaviour=True)   # worked out here: slow in the browser
        (out / f"{slug}.checks.json").write_text(json.dumps(checked, separators=(",", ":")), encoding="utf-8")
        print(f"{room['name']}: teacher {list(tags) or 'none'}, {len(tl['notices'])} alerts")
        for a in tl["log"]:
            print(f"  {a['start']:6.2f}-{a['end'] if a['end'] is not None else 'end':>6}  {a['kind']:<14} {a['zone']}")
        clips.append({"file": f"videos/{video.name}", "slug": slug, "half": data["half"],
                      "duration": round(len(data["frames"]) / data["fps"], 3)})
        check = engine.zone_check(room["zones"])
        rooms.append({"name": room["name"], "source": f"videos/{video.name}", "role_ref": room.get("role_ref"),
                      "tags": tags, **check, **engine.idle({**room, "zones": check["zones"]})})
        rooms[-1]["zones"], rooms[-1]["styles"] = check["zones"], engine.zone_styles(check["zones"])
    if not rooms:
        raise SystemExit("No room in rooms/ has its clip in videos/.")
    index = {"label": LABEL, "clips": clips, "rooms": rooms, "kinds": ZONE_KINDS, "alert_for": ALERT_FOR,
             "colours": COLOURS}
    (out / "index.json").write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")


def clip_cues(tl, fps):
    """The cues Live view would have sent the dashboard while playing a clip (dashboard/live_bridge.py): which
    alerts count, how long each stayed on, and whether the teacher was busy and where."""
    sys.path.insert(0, str(ROOT / "dashboard"))
    from live_bridge import SENT_KINDS

    def drawing(k):
        return tl["drawings"][tl["frames"][k]]

    cues = []
    for a in tl["log"]:
        if a["kind"] not in SENT_KINDS:
            continue
        first = min(round(a["start"] * fps), len(tl["frames"]) - 1)
        while first + 1 < len(tl["frames"]) and a["zone"] not in drawing(first)["alerting"]:
            first += 1                      # "start" is when they got there; the cue comes a moment later
        last = first
        while last + 1 < len(tl["frames"]) and a["zone"] in drawing(last + 1)["alerting"]:
            last += 1
        busy_at = next((p["zone"] for p in drawing(first)["people"] if p["busy"] and p["zone"]), None)
        cues.append({"zone": a["zone"], "start": a["start"], "seconds": max(1, round((last - first + 1) / fps)),
                     "tier": 1 if a["kind"] in ("out_of_bounds", "climb") else 2, "busy": busy_at is not None,
                     "busy_reason": f"at the {busy_at.lower()}" if busy_at else None})
    return cues


def add_clip_cues(store, replay):
    """Today's cues for the sample rooms, from the demo clips' alerts."""
    index = json.loads((replay / "index.json").read_text(encoding="utf-8"))
    clips = {c["file"]: c for c in index["clips"]}
    today = store.now().replace(hour=0, minute=0, second=0)
    for room in index["rooms"]:
        if room["name"] not in CLIP_DAY:
            continue
        rid, hm = CLIP_DAY[room["name"]]
        slug = clips[room["source"]]["slug"]
        tl = json.loads((replay / f"{slug}.default.json").read_text(encoding="utf-8"))
        fps = len(tl["frames"]) / clips[room["source"]]["duration"]
        for n, c in enumerate(clip_cues(tl, fps)):
            at = today + timedelta(minutes=store.hm_to_min(hm), seconds=round(c["start"]))
            cue_id = f"{slug}-{n}"
            store.cue_start(rid, c["zone"], c["tier"], c["busy"], c["busy_reason"], cue_id=cue_id, at=at)
            store.run("UPDATE cues SET cleared_at=?, cleared_by='child moved away', source='replay' WHERE id=?",
                      (store.ts(at + timedelta(seconds=c["seconds"])), cue_id))


def export_dashboard(out, replay=None):
    """The dashboard's sample history as the JSON its API would send, from a throwaway database. Rooms saved on
    this computer (rooms/) are left out: only the sample preschool's rooms appear."""
    if "store" in sys.modules:                  # already opened on another database: seeding would reset that one
        raise RuntimeError("export_dashboard needs a fresh process (the dashboard store is already loaded)")
    tmp = Path(tempfile.mkdtemp(prefix="meerkat-replay-"))
    os.environ["MEERKAT_DB"] = str(tmp / "sample.db")
    sys.path.insert(0, str(ROOT / "dashboard"))
    import seed
    import store
    store.ROOMS_DIR = tmp / "no-rooms"
    seed.seed(reset=True)
    store.refresh_rooms()
    if replay is not None:
        add_clip_cues(store, replay)
    out.mkdir(parents=True, exist_ok=True)
    (out / "day").mkdir(exist_ok=True)
    (out / "zone_settings").mkdir(exist_ok=True)

    def put(path, data):
        path.write_text(json.dumps(data, separators=(",", ":"), default=str), encoding="utf-8")
    put(out / "config.json", {"rooms": store.CONFIG["rooms"], "timetable": store.CONFIG["timetable"]})
    put(out / "now.json", store.now_view())
    put(out / "week.json", store.week_view())
    for r in store.CONFIG["rooms"]:
        put(out / "day" / f"{r['id']}.json", store.day_view(r["id"], None))
        put(out / "zone_settings" / f"{r['id']}.json", store.zone_settings(r["id"]))
    store.DB.close()
    shutil.rmtree(tmp, ignore_errors=True)


def build_site(site):
    """dashboard/static + the shared styles + the wrist page + replay.js, into site/ (keeps site/replay, site/data)."""
    from meerkat.live_ui import CSS
    from meerkat.zone_editor_assets import EDITOR_CSS, EDITOR_JS
    site.mkdir(exist_ok=True)
    static = ROOT / "dashboard" / "static"
    for p in static.rglob("*"):
        if p.is_file():
            dest = site / p.relative_to(static)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
    (site / "live-ui.css").write_text(CSS.replace("<style>", "").replace("</style>", ""), encoding="utf-8")
    (site / "zone-editor.css").write_text(EDITOR_CSS, encoding="utf-8")
    (site / "zone-editor.js").write_text(EDITOR_JS, encoding="utf-8")
    for name in ("replay.js", "replay.css", "worker.js"):
        shutil.copy2(HERE / name, site / name)
    (site / "py" / "meerkat").mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE / "engine.py", site / "py" / "engine.py")
    for name in BROWSER_PY:
        shutil.copy2(ROOT / "meerkat" / f"{name}.py", site / "py" / "meerkat" / f"{name}.py")

    page = (ROOT / "meerkat" / "wrist.html").read_text(encoding="utf-8")
    page = page.replace("/app/static/fonts/", "brand/fonts/")
    hook = ("<script>window.MEERKAT_SOURCE = function () {\n"
            "  try { return window.parent.MEERKAT_REPLAY.wrist(); } catch (e) { return { zones: [], cards: [] }; }\n"
            "};</script>\n")
    (site / "wrist.html").write_text(page.replace("<script>", hook + "<script>", 1), encoding="utf-8")

    index = (site / "index.html").read_text(encoding="utf-8")
    index = index.replace('<link rel="stylesheet" href="zone-editor.css">',
                          '<link rel="stylesheet" href="zone-editor.css">\n  <link rel="stylesheet" href="replay.css">')
    index = index.replace("<body>", f'<body class="replay">\n  <div class="replay-label" role="note">{LABEL}</div>', 1)
    index = index.replace('<script src="app.js"></script>', '<script src="replay.js"></script>\n  <script src="app.js"></script>')
    index = index.replace("<title>Meerkat</title>", "<title>Meerkat · replay</title>")
    (site / "index.html").write_text(index, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Build the static replay site (site/) for Vercel")
    ap.add_argument("--site-only", action="store_true", help="keep the clips and detections already in site/replay")
    args = ap.parse_args()
    os.chdir(ROOT)                                    # the model file is relative to the project
    export_replay(SITE / "replay", site_only=args.site_only)
    export_dashboard(SITE / "data", SITE / "replay")
    build_site(SITE)
    print(f"Site written to {SITE}. Try it: python -m http.server -d site 8090")


if __name__ == "__main__":
    main()
