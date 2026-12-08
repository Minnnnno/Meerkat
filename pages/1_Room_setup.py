"""Room setup: draw named zones on the camera view.

Run the app (streamlit run app.py) and open "Room setup" in the sidebar.
1. Get a picture of the room: live camera snapshot, a frame from a clip, or a photo.
2. Drag on the picture to draw a zone, then drag its corners to follow the floor (add or remove
   corners for odd shapes). Name it.
3. Save the room. On the main page, pick the room: every flagged event says which zone it happened in.
Every new picture has the faces of the people in it blurred before it is used or saved (privacy.py).
"""
import sys
from pathlib import Path

import cv2
import numpy as np
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root, so safecradle imports work
from safecradle import privacy  # noqa: E402
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.rooms import (find_overlaps, grab_frame, list_rooms, load_room, load_snapshot,  # noqa: E402
                              save_room, shape_mismatch)
from safecradle.zone_editor import zone_panel  # noqa: E402

st.set_page_config(page_title="SafeCradle: room setup", layout="wide")
ss = st.session_state
VIDEOS = Path("videos")
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v"}


# ---------------------------------------------------------------- state helpers
def use_frame(frame, source):
    """New picture; the zones are kept. Warn if its shape differs, since the zones may then not line up.
    Faces are blurred first (privacy.py): this picture is saved as the room's snapshot."""
    with st.spinner("Blurring faces..."):
        frame = privacy.blur_snapshot(frame, DEFAULTS)
    old = ss.snap
    ss.shape_warn = None
    if old is not None and ss.zones and shape_mismatch(old.shape, frame.shape):
        ss.shape_warn = (f"The new picture ({frame.shape[1]}×{frame.shape[0]}) has a different shape from the "
                         f"previous one ({old.shape[1]}×{old.shape[0]}), so the zones may not line up. Check them, "
                         "or use Undo / Start over and redraw.")
    ss.snap, ss.source = frame, source
    ss.zones_dirty = True


ss.setdefault("zones", [])
ss.setdefault("snap", None)
ss.setdefault("source", None)
ss.setdefault("doc", 0)        # bumped when another room is opened: the editor starts a fresh undo history
ss.setdefault("shape_warn", None)
if ss.get("pending_room"):   # open a saved room before any widget is drawn
    name = ss.pop("pending_room")
    room = load_room(name)
    ss.zones, ss.source, ss.room_name = room["zones"], room.get("source"), room["name"]
    ss.snap = load_snapshot(name)
    ss.zones_dirty, ss.shape_warn = False, None
    ss.doc += 1

# ---------------------------------------------------------------- page
st.title("Room setup: named zones")
st.caption("Draw the areas of the room on the camera view and name them. Flagged events then say which zone "
           "they happened in. Everything stays on this computer.")

with st.expander("1. Get a picture of the room, or open a saved room", expanded=ss.snap is None):
    if ss.zones:
        st.caption(f"Your {len(ss.zones)} zones are kept when you take a new picture: use this when the lighting "
                   "changed or the camera was re-aimed slightly. Opening a saved room replaces them.")
    live, clip, photo, saved = st.tabs(["Live camera", "Video clip", "Photo", "Saved rooms"])
    with live:
        src = st.text_input("Camera", "0", help="0 = this computer's webcam, or the camera's stream address, "
                                                "e.g. rtsp://user:pass@192.168.1.20/stream")
        if st.button("Take snapshot", type="primary"):
            try:
                with st.spinner("Connecting to the camera..."):
                    frame = grab_frame(src)
                label = f"webcam {src}" if src.strip().isdigit() else "network camera"   # never store passwords
                use_frame(frame, label)
            except ValueError as e:
                st.error(str(e))
    with clip:
        clips = sorted(p.name for p in VIDEOS.glob("*") if p.suffix.lower() in VIDEO_EXTS) if VIDEOS.exists() else []
        if clips:
            name = st.selectbox("Clip in videos/", clips, help="Use the clip you will analyse, so the zones match its view.")
            if st.button("Use first frame"):
                use_frame(grab_frame(VIDEOS / name), f"clip {name}")
        else:
            st.caption("No clips in videos/ yet.")
    with photo:
        up = st.file_uploader("Photo taken from the camera's position", type=["jpg", "jpeg", "png", "bmp", "webp"])
        if up is not None and st.button("Use this photo"):
            frame = cv2.imdecode(np.frombuffer(up.getvalue(), np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                st.error("Could not read that image.")
            else:
                use_frame(frame, "photo")
    with saved:
        rooms = list_rooms()
        if rooms:
            pick = st.selectbox("Saved rooms", rooms)
            if st.button("Open room"):
                ss.pending_room = pick
                st.rerun()
        else:
            st.caption("No saved rooms yet.")

if ss.snap is None:
    st.info("Start by taking a snapshot from the live camera, a clip or a photo.")
    st.stop()

st.subheader("2. Draw and name the zones")
if ss.shape_warn:
    st.warning(ss.shape_warn)
zone_panel("zones", ss.snap, ss.doc)

st.subheader("3. Save the room")
s1, s2, s3 = st.columns([2, 1, 2], vertical_alignment="bottom")
s1.text_input("Room name", key="room_name", placeholder="e.g. Room 2 (K1)")
if s2.button("Save room", type="primary", width="stretch"):
    name = (ss.get("room_name") or "").strip()
    if not name:
        st.error("Give the room a name first.")
    elif not ss.zones:
        st.error("Draw at least one zone first.")
    elif find_overlaps(ss.zones):
        st.error("Some zones overlap (shown in red). Fix them before saving.")
    else:
        existed = name in list_rooms()
        save_room(name, ss.zones, ss.snap, ss.source)
        ss.zones_dirty = False
        st.success(f"{'Updated' if existed else 'Saved'} '{name}' with {len(ss.zones)} zones. "
                   "Pick it under **Room zones** on the main page, or on **Live view**.")
s3.caption(":orange[Unsaved changes]" if ss.get("zones_dirty") else "")
