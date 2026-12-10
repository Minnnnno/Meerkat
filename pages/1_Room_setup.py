"""Room setup: draw named zones on the camera view.

Run the app (streamlit run app.py) and open "Room setup" in the sidebar.
1. Get a picture of the room: a picture from the camera's live preview, a frame from a clip, or a photo.
2. Drag on the picture to draw a zone, then drag its corners to follow the floor (add or remove
   corners for odd shapes). Name it.
3. Save the room. On the main page, pick the room: every flagged event says which zone it happened in.
Every new picture has the faces of the people in it blurred before it is used or saved (privacy.py).
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root, so meerkat imports work
from meerkat import live_ui as ui  # noqa: E402
from meerkat import hosting, privacy  # noqa: E402
from meerkat.config import DEFAULTS  # noqa: E402
from meerkat.live import FrameSource  # noqa: E402
from meerkat.rooms import (find_overlaps, grab_frame, list_rooms, load_room, load_snapshot,  # noqa: E402
                              save_room, shape_mismatch)
from meerkat.zone_editor import zone_panel  # noqa: E402

st.set_page_config(page_title="Meerkat · Room setup", page_icon=ui.FAVICON, layout="wide")
ui.page_chrome(st)
ss = st.session_state
VIDEOS = Path("videos")
WORK = hosting.workspace(ss)      # online: this visitor's own rooms
HOSTED = hosting.hosted()         # online there is no camera to preview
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


def stop_preview():
    preview = ss.pop("preview", None)
    if preview:
        preview["src"].close()


@st.cache_resource(show_spinner="Loading the pose model...")
def preview_model():
    from ultralytics import YOLO
    model = YOLO(DEFAULTS["model"])
    model.predict(np.zeros((480, 640, 3), np.uint8), imgsz=640, verbose=False)   # the first run is slow too
    return model


def start_preview(source):
    stop_preview()
    preview_model()                                  # first: loading it can outlast the camera's idle limit
    try:
        src = FrameSource(source, idle_close=15.0)   # closes itself if this page is left
    except ValueError as e:
        ss.preview_error = f"{e}. Check the camera is connected and nothing else is using it."
        return
    label = f"webcam {source.strip()}" if source.strip().isdigit() else "network camera"   # never store passwords
    ss.preview = {"src": src, "label": label, "frame": None, "heads": privacy.HeadMemory(DEFAULTS["blur_hold"])}


def take_picture():
    preview = ss.get("preview")
    if preview and preview["frame"] is not None:
        ss.taken = (preview["frame"], preview["label"])   # blurred properly by use_frame() below
        stop_preview()


@st.fragment(run_every=0.05)
def preview_frame():
    """The camera's newest picture, faces blurred. Nothing is saved until Take picture is pressed.
    Plays for a while in one run, like Live view's video; the run inside a page run is short, so the page finishes."""
    preview = ss.get("preview")
    if preview is None or preview["src"].closed:
        return
    cfg = {**DEFAULTS, "blur_snap_imgsz": 640}            # quicker than for the picture that gets saved
    model, slot = preview_model(), st.empty()
    end = time.monotonic() + (0.5 if ss.pop("preview_page_run", False) else 60.0)
    while True:
        frame, t = preview["src"].read()
        if frame is None:
            slot.error("The camera stopped sending pictures. Press Stop preview, then Start preview.")
            time.sleep(1.0)
            return
        preview["frame"] = frame
        people = privacy.detect_still(model, frame, cfg)
        for n, person in enumerate(people):
            person["id"] = (n, t)                         # no tracking here: keep each recent head blurred
        slot.image(privacy.blur_faces(frame.copy(), people, cfg, memory=preview["heads"], t=t), channels="BGR",
                   width="stretch")
        if time.monotonic() >= end:
            return


def camera_tab():
    """The Live camera tab (not shown online)."""
    src = st.text_input("Camera", "0", help="0 = this computer's webcam, or the camera's stream address, "
                                            "e.g. rtsp://user:pass@192.168.1.20/stream")
    running = "preview" in ss and not ss.preview["src"].closed
    b1, b2, b3 = st.columns(3)
    b1.button("Start preview", on_click=start_preview, args=(src,), disabled=running or not src.strip(),
              type="secondary" if running else "primary", width="stretch")
    b2.button("Take picture", icon=":material/photo_camera:", on_click=take_picture, disabled=not running,
              type="primary" if running else "secondary", width="stretch")
    b3.button("Stop preview", on_click=stop_preview, disabled=not running, width="stretch")
    if ss.get("preview_error"):
        st.error(ss.pop("preview_error"))
    if running:
        _, middle, _ = st.columns([1, 4, 1])
        with middle:
            ss.preview_page_run = True
            preview_frame()


ss.setdefault("zones", [])
ss.setdefault("snap", None)
ss.setdefault("source", None)
ss.setdefault("doc", 0)        # bumped when another room is opened: the editor starts a fresh undo history
ss.setdefault("shape_warn", None)
if ss.get("pending_room"):   # open a saved room before any widget is drawn
    name = ss.pop("pending_room")
    room = load_room(name, WORK.rooms)
    ss.zones, ss.source, ss.room_name = room["zones"], room.get("source"), room["name"]
    ss.snap = load_snapshot(name, WORK.rooms)
    ss.zones_dirty, ss.shape_warn = False, None
    ss.doc += 1

if "taken" in ss:               # picture taken from the preview, before the page is drawn
    use_frame(*ss.pop("taken"))

# ---------------------------------------------------------------- page
st.html(ui.hero_html("Room setup", "Draw the areas of the room on the camera view and name them. Flagged events "
                     "then say which zone they happened in."
                     + ("" if HOSTED else " Everything stays on this computer.")))

st.html(ui.step_html(1, "Get a picture of the room", ("" if HOSTED else "live camera, ") + "a clip, a photo or a saved room",
                     done=ss.snap is not None))
with st.expander("Picture source" if ss.snap is None else "Change the picture, or open another saved room",
                 expanded=ss.snap is None, icon=":material/photo_camera:"):
    if ss.zones:
        st.caption(f"Your {len(ss.zones)} zones are kept when you take a new picture: use this when the lighting "
                   "changed or the camera was re-aimed slightly. Opening a saved room replaces them.")
    names = ["Video clip", "Photo", "Saved rooms"]
    *live, clip, photo, saved = st.tabs(names if HOSTED else ["Live camera"] + names)
    if live:
        with live[0]:
            camera_tab()
    with clip:
        clips = sorted(p.name for p in VIDEOS.glob("*") if p.suffix.lower() in VIDEO_EXTS) if VIDEOS.exists() else []
        if clips:
            name = st.selectbox("Demo clip" if HOSTED else "Clip in videos/", clips,
                                help="Use the clip you will analyse, so the zones match its view.")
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
        rooms = list_rooms(WORK.rooms)
        if rooms:
            pick = st.selectbox("Saved rooms", rooms)
            if st.button("Open room"):
                ss.pending_room = pick
                st.rerun()
        else:
            st.caption("No saved rooms yet.")

if ss.snap is None:
    st.info("Start by taking a picture from " + ("" if HOSTED else "the live camera, ") + "a clip or a photo.")
    st.stop()

st.html(ui.step_html(2, "Draw and name the zones", "drag to draw, drag corners to follow the floor",
                     done=bool(ss.zones)))
if ss.shape_warn:
    st.warning(ss.shape_warn)
zone_panel("zones", ss.snap, ss.doc)

st.html(ui.step_html(3, "Save the room"))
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
        existed = name in list_rooms(WORK.rooms)
        save_room(name, ss.zones, ss.snap, ss.source, WORK.rooms)
        ss.zones_dirty = False
        st.success(f"{'Updated' if existed else 'Saved'} '{name}' with {len(ss.zones)} zones. "
                   "Pick it under **Room zones** on " +
                   ("the Clip review page." if HOSTED else "the main page, or on **Live view**."))
s3.caption(":orange[Unsaved changes]" if ss.get("zones_dirty") else "")
