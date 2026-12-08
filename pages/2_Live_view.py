"""Live view: watch a camera feed and see which named zone each person is in.

Run the app (streamlit run app.py) and open "Live view" in the sidebar.
1. Pick a room saved on the Room setup page (its zones are used here).
2. Check the camera source: 0 = webcam, an rtsp:// address, or a clip in videos/ to test.
3. Start. Each person is labelled with their zone; the panel lists who is where.
Nothing is recorded: frames are only kept in memory while the view is running.
"""
import re
import sys
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root, so safecradle imports work
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.live import OUTSIDE, UNCLEAR, FrameSource, ZoneTracker, detect_people, zone_summary  # noqa: E402
from safecradle.render import draw_live  # noqa: E402
from safecradle.rooms import list_rooms, load_room, load_snapshot, shape_mismatch  # noqa: E402

VIDEOS = Path("videos")
PANEL_EVERY = 0.5   # seconds between "who is where" refreshes

st.set_page_config(page_title="SafeCradle: live view", layout="wide")
ss = st.session_state
ss.setdefault("live_on", False)


def source_from_label(label):
    """Camera source to suggest for a room, from the label saved with it (URLs are never saved)."""
    label = label or ""
    m = re.fullmatch(r"webcam (\d+)", label)
    if m:
        return m.group(1)
    if label.startswith("clip "):
        return str(VIDEOS / label[5:])
    return ""


def fmt_secs(s):
    s = int(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s"


def panel_markdown(people, room_zones, fps):
    lines = []
    for zone, who in zone_summary(people, room_zones).items():
        if zone in (OUTSIDE, UNCLEAR) and not who:
            continue
        head = f"**{zone}** · {len(who)}" if who else f"{zone} · empty"
        lines.append(head)
        lines += [f"- {('unsure' if p['role'] == 'unknown' else p['role']).capitalize()} {p['id']} · "
                  f"{fmt_secs(p['seconds'])}" + ("" if p.get("sure", True) else " · _feet hidden, estimated_")
                  for p in who]
    lines.append(f"\n{len(people)} people in view · {fps:.1f} frames/s")
    return "\n".join(lines)


def aspect_warning(snapshot, frame):
    if snapshot is None:
        return None
    if shape_mismatch(snapshot.shape, frame.shape):
        return (f"This feed's shape ({frame.shape[1]}×{frame.shape[0]}) differs from the room's snapshot "
                f"({snapshot.shape[1]}×{snapshot.shape[0]}). It may be a different camera or setting, "
                "so the zones may not line up. Redraw the room from this camera on Room setup if they look wrong.")
    return None


# ---------------------------------------------------------------- page
st.title("Live view: who is in which zone")
st.caption("Tracks people on the camera feed and shows the named zone each one is standing in, "
           "using a room saved on the Room setup page. Nothing is recorded.")

rooms = list_rooms()
if not rooms:
    st.info("No saved rooms yet. Draw and save the zones on the **Room setup** page first.")
    st.stop()

c1, c2, c3 = st.columns([2, 3, 2])
room_name = c1.selectbox("Room", rooms, disabled=ss.live_on)
room = load_room(room_name)
source = c2.text_input("Camera source", value=source_from_label(room.get("source")), key=f"src_{room_name}",
                       disabled=ss.live_on,
                       help="0 = this computer's webcam (1, 2... for others), an rtsp:// or http:// camera "
                            "address, or a clip such as videos/test1.mp4 to try it out. Not saved.")
with c3:
    st.write("")
    b1, b2 = st.columns(2)
    if b1.button("Start", type="primary", disabled=ss.live_on or not source.strip(), width="stretch"):
        ss.live_on = True
        st.rerun()
    if b2.button("Stop", disabled=not ss.live_on, width="stretch"):
        ss.live_on = False
        st.rerun()
show_feet = st.checkbox("Show estimated feet", key="show_feet", disabled=ss.live_on,
                        help="Draws a dot where each person is taken to be standing, with a letter for how it "
                             "was worked out: A ankles seen, M feet remembered, K from the knees, H from the "
                             "hips, S from the shoulders, B box bottom, L the zone the legs cross (feet estimate just "
                             "outside every zone). Handy when a zone looks wrong.")

if not room["zones"]:
    st.warning(f"Room **{room['name']}** has no zones yet; everyone will show as outside named zones.")
if not ss.live_on:
    if ss.get("live_msg"):
        st.info(ss.pop("live_msg"))
    st.caption(f"Room **{room['name']}**: " + (", ".join(z["name"] for z in room["zones"]) or "no zones"))
    st.stop()

# ---------------------------------------------------------------- running
cfg = dict(DEFAULTS)
view, side = st.columns([3, 1])
frame_slot = view.empty()
warn_slot = view.empty()
with side:
    st.subheader("Who is where")
    panel_slot = st.empty()

from ultralytics import YOLO  # noqa: E402

with st.spinner("Loading the pose model..."):
    model = YOLO(cfg["model"])   # fresh per Start: tracking IDs start again and no state is shared between viewers
tracker = ZoneTracker(room["zones"], cfg)
snapshot = load_snapshot(room_name)

try:
    src = FrameSource(source)
except ValueError as e:
    ss.live_on = False
    ss.live_msg = f"{e}. Check the camera is connected and the source is right."
    st.rerun()

last_panel, n, t_start, checked = 0.0, 0, time.monotonic(), False
try:
    while True:
        frame, t = src.read()
        if frame is None:
            ss.live_on = False
            ss.live_msg = "The clip has ended." if not src.live else "The camera stopped sending pictures."
            break
        if not checked:
            msg = aspect_warning(snapshot, frame)
            if msg:
                warn_slot.warning(msg)
            checked = True
        if not src.live:   # play clips at real speed, like a camera would
            time.sleep(max(0.0, t - (time.monotonic() - t_start)))
        h, w = frame.shape[:2]
        people = tracker.update(detect_people(model, frame, cfg), t, w, h)
        frame_slot.image(draw_live(frame, people, room["zones"], cfg, show_feet=show_feet), channels="BGR", width="stretch")
        n += 1
        now = time.monotonic()
        if now - last_panel >= PANEL_EVERY:
            panel_slot.markdown(panel_markdown(people, room["zones"], n / max(now - t_start, 1e-6)))
            last_panel = now
finally:
    src.close()
    ss.live_on = False   # also when leaving the page: the camera never restarts without pressing Start
st.rerun()
