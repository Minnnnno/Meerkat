"""Build the replay site: the Meerkat dashboard as static files, with Live view playing a recorded clip.

Vercel (and any static host) can't run the pose model, so detection runs here, once, on this computer:

    python replay/build.py videos/IMG_5314.mp4 --teacher 2 --no-behaviour   # clip + timeline + dashboard data -> site/
    python replay/build.py --site-only                          # only re-copy the page files and data

It runs the same LiveSession the dashboard's Camera tab runs, frame by frame, and saves
  site/replay/clip.mp4        the camera picture (faces blurred) and the model's view, side by side, H.264
  site/replay/timeline.json   what Live view showed at each moment: its panels (live_ui HTML), the wristband,
                              the teacher-busy state and every alert as it started
  site/data/*.json            the dashboard's sample history (This week, End of day), from a throwaway database
and copies dashboard/static with replay.js, which answers the page's /api/ calls from those files.

Only the blurred picture is written. Check the clip before publishing it: every face should be pixelated.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
SITE = ROOT / "site"
sys.path.insert(0, str(ROOT))

LABEL = "Replay of a recorded classroom session. Live mode runs on the centre's computer, see README."
HALF_W = 960                 # width of each half of the side-by-side video
# The clip is public, so heads are blurred more generously than on the centre's own screen: a bigger area around
# each head (side-on and bent-over heads have face points close together) kept a little longer after a miss.
PUBLIC_BLUR = {"blur_pad": 1.6, "blur_box_top": 0.3, "blur_hold": 1.5}


def _encoder(path, w, h, fps):
    """ffmpeg (from imageio-ffmpeg) reading raw BGR frames on stdin, writing a web-playable H.264 mp4."""
    import imageio_ffmpeg
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "27", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(path)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def export_clip(video, room, teachers, out, wall_start=None, behaviour=True, cfg=None):
    """Run Live view over the clip; write clip.mp4 and timeline.json into out/. Returns the timeline.
    behaviour=False leaves out the movement checks (possible strike, push...): zone, busy and climbing alerts only."""
    import cv2
    from meerkat import live_ui as ui
    from meerkat import wrist
    from meerkat.config import DEFAULTS
    from meerkat.live_session import LiveSession, _detect, _load_model
    from meerkat.privacy import HeadMemory

    cfg = {**DEFAULTS, **(cfg or {})}
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"Can't open {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    half_h = round(h * HALF_W / w / 2) * 2
    out.mkdir(parents=True, exist_ok=True)
    enc = _encoder(out / "clip.mp4", 2 * HALF_W, half_h, fps)

    wall0 = (wall_start or datetime.now().replace(hour=10, minute=15, second=0, microsecond=0)).timestamp()
    sess = LiveSession(room, "Recorded clip", cfg=cfg, options={"blur_faces": True, "show_zones": True})
    for pid in teachers:
        sess.tag(pid, "adult")
    alerts_update = sess.alerts.update        # alert times on the session's clock, not the time of this export
    sess.alerts.update = lambda people, t, wall=None, events=(): alerts_update(people, t, wall=wall0 + t, events=events)
    if not behaviour:
        sess.behaviour.update = lambda *a, **k: []
    sess.status, sess.fps, sess.blur_mem = "running", round(fps, 1), HeadMemory(cfg["blur_hold"])

    def on_frame(_s, picture, drawn, *_):
        size = (HALF_W, half_h)
        both = cv2.hconcat([cv2.resize(picture, size, interpolation=cv2.INTER_AREA),
                            cv2.resize(drawn, size, interpolation=cv2.INTER_AREA)])
        enc.stdin.write(both.tobytes())
    sess.on_frame = on_frame
    model = _load_model(cfg)

    states, index, samples, notices = [], {}, [], []
    k = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = k / fps
        before = len(sess.notices)
        sess._step(model, frame, t)
        if k == 0:
            sess.wall0 = wall0
        st = sess.state()
        wrist.publish(sess.active)
        for title, body, _tag in sess.notices[before:]:
            notices.append({"t": round(t, 3), "title": title, "body": body})
        shown = {"panels": st["panels"], "busy": st["teacher_busy"],
                 "wrist": {"zones": list(wrist._state["zones"]), "cards": list(wrist._state["cards"])}}
        key = json.dumps(shown, sort_keys=True)
        if key not in index:
            index[key] = len(states)
            states.append(shown)
        if not samples or samples[-1][1] != index[key]:
            samples.append([round(t, 3), index[key]])
        k += 1
        if k % 60 == 0:
            print(f"  {t:5.1f} s  people {len(sess.people)}  alerts so far {len(sess.alerts.log)}", flush=True)
    cap.release()
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("ffmpeg failed to write the clip")

    zones = room.get("zones") or []
    idle = {"panels": {"status": ui.status_html(room["name"], "Recorded clip", None, running=False),
                       "banner": ui.banner_html([]), "tiles": ui.tiles_html([]),
                       "zones": ui.zone_cards_html([], zones, set()), "alerts": ui.alerts_html([]),
                       "people": ui.people_html([], None)},
            "busy": False, "wrist": {"zones": [], "cards": []}}
    timeline = {"label": LABEL, "room": room["name"], "source_label": "Recorded clip", "fps": round(fps, 3),
                "duration": round(k / fps, 3), "frames": k, "half": [HALF_W, half_h],
                "options": dict(sess.options), "tags": {str(p): "adult" for p in teachers},
                "idle": idle, "states": states, "samples": samples, "notices": notices,
                "log": [{"kind": a["kind"], "zone": a["zone"], "start": round(a["start"], 2),
                         "end": None if a["end"] is None else round(a["end"], 2)} for a in sess.alerts.log]}
    (out / "timeline.json").write_text(json.dumps(timeline, separators=(",", ":")), encoding="utf-8")
    return timeline


def export_dashboard(out):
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
    from meerkat.zone_editor_assets import EDITOR_CSS
    site.mkdir(exist_ok=True)
    static = ROOT / "dashboard" / "static"
    for p in static.rglob("*"):
        if p.is_file():
            dest = site / p.relative_to(static)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
    (site / "live-ui.css").write_text(CSS.replace("<style>", "").replace("</style>", ""), encoding="utf-8")
    (site / "zone-editor.css").write_text(EDITOR_CSS, encoding="utf-8")
    for name in ("replay.js", "replay.css"):
        shutil.copy2(HERE / name, site / name)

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
    ap.add_argument("video", nargs="?", help="the clip to run Live view on, e.g. videos/IMG_5314.mp4")
    ap.add_argument("--room", default=str(HERE / "demo_room.json"), help="room file: zones as Room setup saves them")
    ap.add_argument("--teacher", type=int, action="append", default=[],
                    help="track ID to tag as teacher (as in Live view); repeat for more than one")
    ap.add_argument("--no-behaviour", action="store_true",
                    help="leave out the movement checks (possible strike, push...): for a clip where they misfire")
    ap.add_argument("--site-only", action="store_true", help="skip the clip: re-copy the page files and data only")
    args = ap.parse_args()
    os.chdir(ROOT)                                    # the model file is relative to the project
    if not args.site_only:
        if not args.video:
            ap.error("give the clip, or --site-only")
        from meerkat.rooms import clean_zones
        room = json.loads(Path(args.room).read_text(encoding="utf-8"))
        room["zones"] = clean_zones(room.get("zones") or [])
        print(f"Running Live view on {args.video} ({room['name']}, teacher {args.teacher or 'none'})")
        tl = export_clip(Path(args.video), room, args.teacher, SITE / "replay", behaviour=not args.no_behaviour,
                         cfg=PUBLIC_BLUR)
        print(f"Clip: {tl['frames']} frames, {len(tl['states'])} distinct panel states, {len(tl['notices'])} alerts")
        for a in tl["log"]:
            print(f"  {a['start']:6.2f}-{a['end'] if a['end'] is not None else 'end':>6}  {a['kind']:<14} {a['zone']}")
    elif not (SITE / "replay" / "timeline.json").exists():
        raise SystemExit("No site/replay/timeline.json yet: run with the clip first.")
    export_dashboard(SITE / "data")
    build_site(SITE)
    print(f"Site written to {SITE}. Try it: python -m http.server -d site 8090")


if __name__ == "__main__":
    main()
