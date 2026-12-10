"""Live view: watch a camera feed and see which named zone each person is in.

Run the app (streamlit run app.py) and open "Live view" in the sidebar.
1. Pick a room saved on the Room setup page (its zones are used here).
2. Check the camera source: 0 = webcam, an rtsp:// address, or a clip in videos/ to test.
3. Start. Each person is labelled with their zone; the side panel shows counts and zones, and the tabs
   under the video list alerts and people.
"Edit zones" pauses on the current picture to reshape the room's zones, then carries on.
Roles: everyone counts as a child unless tagged as the teacher by ID (under the video); "Guess adult/child from
body size" switches to the size-based guess instead (tags still win).
Nothing is recorded: frames are only kept in memory while the view is running. Faces are blurred (privacy.py):
on screen unless "Blur faces" is switched off, and always in a picture kept for Edit zones / the room snapshot.

The camera, model and tracker are kept in session state while running, so ticking a checkbox (which
reruns this page) carries on where it was instead of starting again. If the page is left, the camera
closes itself after IDLE_CLOSE seconds. The panels are HTML from meerkat/live_ui.py.
"""
import re
import sys
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root, so meerkat imports work
from meerkat import live_ui as ui  # noqa: E402
from meerkat import privacy, telegram, wrist  # noqa: E402
from meerkat.behaviour import Behaviour  # noqa: E402
from meerkat.config import DEFAULTS, DETECTIONS  # noqa: E402
from meerkat.live import FrameSource, ZoneAlerts, ZoneTracker, detect_people  # noqa: E402
from meerkat.render import draw_live  # noqa: E402
from meerkat.rooms import (find_overlaps, grab_frame, list_rooms, load_room, load_snapshot,  # noqa: E402
                              save_role_ref, save_room, shape_mismatch)
from meerkat.zone_editor import zone_panel  # noqa: E402
from dashboard.live_bridge import feed as dashboard_feed  # noqa: E402  (sends alerts to the Meerkat dashboard)

VIDEOS = Path("videos")
BURST_SECONDS = 60.0  # each refresh of the video plays frames for this long, then the next one starts
FIRST_BURST = 0.5     # ...but the one inside a page run is short, so the page run ends and clears leftovers
BURST_GAP = 0.05      # seconds between one burst ending and the next starting
WRIST_HEIGHT = 420    # the embedded wristband beside the video (same as on Clip review)
PANEL_EVERY = 0.5     # seconds between panel refreshes (at once when an alert starts or ends)
FPS_EVERY = 2.0       # seconds between frame-rate updates under the video
IDLE_CLOSE = 5.0      # close the camera when nothing has read from it for this long (page left)

st.set_page_config(page_title="Meerkat · Live view", page_icon=ui.FAVICON, layout="wide")
ss = st.session_state
ss.setdefault("live_on", False)
ss.setdefault("live_edit", False)
ss.setdefault("edit_doc", 0)
ss.setdefault("alert_log", [])   # every alert this browser session (memory only, never saved)
ui.page_chrome(st)


def source_from_label(label):
    """Camera source to suggest for a room, from the label saved with it (URLs are never saved)."""
    label = label or ""
    m = re.fullmatch(r"webcam (\d+)", label)
    if m:
        return m.group(1)
    if label.startswith("clip "):
        return str(VIDEOS / label[5:])
    return ""


def aspect_warning(snapshot, frame):
    if snapshot is None:
        return None
    if shape_mismatch(snapshot.shape, frame.shape):
        return (f"This feed's shape ({frame.shape[1]}×{frame.shape[0]}) differs from the room's snapshot "
                f"({snapshot.shape[1]}×{snapshot.shape[0]}). It may be a different camera or setting, "
                "so the zones may not line up. Use Edit zones to redraw them on this camera's picture.")
    return None


def stop_session():
    sess = ss.pop("live", None)
    if sess:
        wrist.publish([])
        dashboard_feed.stop()
        sess["src"].close()
        # Remember the adult size learnt for the room, so the next session can tell adults from children
        # sooner (and a lone child is not called an adult). Not from a feed that does not match the room.
        if sess["checked"] and not sess["warn"]:
            ref = sess["tracker"].role_ref()
            if ref:
                save_role_ref(sess["room"], ref)


def start():
    ss.live_on = True


def stop():
    ss.live_on = False
    stop_session()


def start_edit(room, source):
    """Pause on the current picture (or take one if not running) and open the editor with the room's zones."""
    sess = ss.get("live")
    frame = sess.get("frame") if sess else None
    stop_session()
    if frame is None:
        try:
            with st.spinner("Blurring faces..."):
                frame = privacy.blur_snapshot(grab_frame(source), DEFAULTS)   # saved as the room's snapshot
        except ValueError as e:
            ss.live_msg = f"{e}. Check the camera is connected and the source is right."
            return
    ss.resume_after_edit = ss.live_on
    ss.live_on, ss.live_edit = False, True
    ss.edit_frame = frame
    ss.edit_zones = [dict(z, points=[list(p) for p in z["points"]]) for z in room["zones"]]
    ss.edit_zones_dirty = False
    ss.edit_doc += 1


def end_edit(resume):
    ss.live_edit = False
    ss.live_on = resume
    ss.pop("edit_frame", None)   # the picture is only kept while editing


def set_tag(role):
    """Tag button: fix the role of the person ID typed in (role None = remove the tag, "clear" = remove all)."""
    sess = ss.get("live")
    if sess is None:
        return
    tracker, pid = sess["tracker"], int(ss.tag_id)
    if role == "clear":
        tracker.clear_tags()
    elif role is None:
        tracker.untag(pid)
    else:
        tracker.tag(pid, role)


def tabs_changed():
    """Tab picked: nothing to do, but having a callback makes Streamlit remember the tab between refreshes."""


# ---------------------------------------------------------------- page
st.html(ui.hero_html("Live view", "Tracks people on the camera feed and shows the named zone each one is "
                     "standing in, using a room saved on Room setup. Nothing is recorded."))
wrist_url = wrist.serve()
if wrist_url:
    st.link_button("Open wrist view (the teacher's wristband)", wrist_url, icon=":material/vibration:")
else:
    st.warning(f"The wrist view could not start: port {wrist.PORT} is in use. Close the other copy of the app.")

rooms = list_rooms()
if not rooms:
    st.info("No saved rooms yet. Draw and save the zones on the **Room setup** page first.")
    st.stop()

busy = ss.live_on or ss.live_edit
c1, c2, c3 = st.columns([2, 2.6, 3.6], vertical_alignment="bottom")   # room for "Edit zones" in full
room_name = c1.selectbox("Room", rooms, disabled=busy)
room = load_room(room_name)
source = c2.text_input("Camera source", value=source_from_label(room.get("source")), key=f"src_{room_name}",
                       disabled=busy,
                       help="0 = this computer's webcam (1, 2... for others), an rtsp:// or http:// camera "
                            "address, or a clip such as videos/test1.mp4 to try it out. Not saved.")
with c3:
    b1, b2, b3 = st.columns([1, 1, 1.4])
    b1.button("Start", icon=":material/play_arrow:", type="primary", disabled=busy or not source.strip(),
              width="stretch", on_click=start)
    b2.button("Stop", icon=":material/stop:", disabled=not ss.live_on, width="stretch", on_click=stop)
    b3.button("Edit zones", icon=":material/edit:", disabled=ss.live_edit or not source.strip(), width="stretch",
              on_click=start_edit, args=(room, source),
              help="Pause on the camera's current picture and reshape, add, rename or set the kind of this room's zones.")

if ss.live_edit:
    st.html(ui.section_html(f"Edit zones: {room['name']}"))
    st.caption("Paused on the camera's picture from when you pressed Edit zones. Saving updates the room and "
               "its snapshot, then the view carries on.")
    zone_panel("edit_zones", ss.edit_frame, ss.edit_doc)
    e1, e2, e3 = st.columns([1.2, 1, 3], vertical_alignment="center")
    if e1.button("Save and resume" if ss.resume_after_edit else "Save", type="primary", width="stretch"):
        if not ss.edit_zones:
            st.error("Draw at least one zone first.")
        elif find_overlaps(ss.edit_zones):
            st.error("Some zones overlap (shown in red). Fix them before saving.")
        else:
            save_room(room["name"], ss.edit_zones, ss.edit_frame, room.get("source"))
            n = len(ss.edit_zones)
            ss.live_msg = f"Saved {n} zone{'s' if n != 1 else ''} for '{room['name']}'."
            end_edit(ss.resume_after_edit)
            st.rerun()
    if e2.button("Cancel", width="stretch"):
        end_edit(ss.resume_after_edit)
        st.rerun()
    e3.caption(":orange[Unsaved changes]" if ss.get("edit_zones_dirty") else "")
    st.stop()

with st.container(border=True):
    st.html(ui.section_html("Display & alerts"))
    o1, o6, o2 = st.columns(3, vertical_alignment="center")      # two rows of three, so no label is cut short
    o4, o5, o3 = st.columns(3, vertical_alignment="center")
    o1.toggle("Show zones", value=True, key="show_zones", help="Draw the room's zones on the video. "
              "Zones with an alert going on are always drawn.")
    o6.toggle("Blur faces", value=True, key="blur_faces",
              help="Pixelate each person's head on the video, for privacy. Switch off only when someone must be "
                   "identified. Pictures kept for Edit zones and the room snapshot are always blurred.")
    o2.toggle("Show estimated feet", key="show_feet",
              help="Draws a dot where each person is taken to be standing, with a letter for how it "
                   "was worked out: A ankles seen, M feet remembered, K from the knees, H from the "
                   "hips, S from the shoulders, B box bottom, L the zone the legs cross (feet estimate just "
                   "outside every zone). Handy when a zone looks wrong.")
    o4.toggle("Sound & notifications", value=True, key="alert_notify",
              help="Beep and show a desktop notification when an alert starts. The browser asks once for "
                   "permission after your next click. Notifications work when the app is opened on this computer "
                   "(localhost) or over https; otherwise only the beep plays.")
    o5.toggle("Guess adult/child from body size", key="guess_roles",
              help="Off: everyone counts as a child unless you tag them as the teacher (below the video). "
                   "On: adults and children are told apart by body size once someone is seen whole for about a "
                   "second (\"unsure\" until then). Tags always win.")
    tg_ready = telegram.notifier().ready
    st.toggle("Telegram alerts", value=tg_ready and bool(DEFAULTS["telegram_alerts"]), key="telegram_on",
              disabled=not tg_ready,
              help="Ask for a floater on Telegram (text only, no pictures) when a high-risk alert goes on for 2 minutes "
                   "or more than 10 go on at once. "
                   + ("" if tg_ready else "Not set up yet: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to the "
                                           ".env file (see meerkat/telegram.py), then restart the app."))
    st.pills("Flag these", list(DETECTIONS), selection_mode="multi", default=DEFAULTS["detect"], key="live_detect",
             format_func=DETECTIONS.get,
             help="Click a type to stop or start flagging it; it can be changed while the view runs. Flags are for "
                  "a person to check, never a verdict. The live frame rate is low, so quick movements "
                  "can be missed and ordinary play can be flagged. Climbing is only checked on furniture marked "
                  "No standing.")
if ss.alert_notify:
    st.html(ui.NOTIFY_SETUP, unsafe_allow_javascript=True)   # runs once per browser tab (it guards itself)
if o3.button("Clear alerts", icon=":material/delete_sweep:", disabled=not ss.alert_log, width="stretch",
             help="Empty the alert history (it is kept in memory only, never saved)."):
    ss.alert_log.clear()

if ss.get("live_msg"):
    st.toast(ss.pop("live_msg"))
if not room["zones"]:
    st.warning(f"Room **{room['name']}** has no zones yet; everyone will show as outside named zones.")
if not ss.live_on:
    stop_session()
    st.html(ui.status_html(room["name"], ui.source_label(source) if source.strip() else "no source", running=False))
    _, side = st.columns([3, 1])
    side.html(ui.zone_cards_html([], room["zones"]))
    st.caption("Press **Start** to begin.")
    ref = room.get("role_ref")
    if ref:
        n = len(ref["adult_sizes"])
        f1, f2 = st.columns([4, 1], vertical_alignment="center")
        f1.caption(f"Adult size remembered for this room from {n} adult{'s' if n != 1 else ''} seen in earlier "
                   "sessions: people are told apart from it straight away. Forget it if children were taken "
                   "for adults (e.g. a child was alone in view the first time).")
        if f2.button("Forget adult size", icon=":material/restart_alt:", width="stretch"):
            save_role_ref(room["name"], None)
            ss.live_msg = "Forgot the remembered adult size. It is learnt again in the next session."
            st.rerun()
    st.stop()

# ---------------------------------------------------------------- running
# Each page run ends straight away; only live_frame() below re-runs, in bursts of BURST_SECONDS. (A page run
# that never ends would leave everything an earlier run drew on screen, faded: Streamlit removes it only
# when a run ends.) The camera, model and tracker stay in session state between runs.
sess = ss.get("live")
if sess and sess["src"].closed:            # closed itself while the page was left
    stop_session()
    ss.live_on = False
    ss.live_msg = "The camera was closed while you were on another page. Press Start to carry on."
    st.rerun()

if sess is None:
    from ultralytics import YOLO

    cfg = dict(DEFAULTS)
    with st.spinner("Loading the pose model..."):
        model = YOLO(cfg["model"])   # fresh per Start: tracking IDs start again and no state is shared between viewers
    try:
        src = FrameSource(source, idle_close=IDLE_CLOSE)
    except ValueError as e:
        ss.live_on = False
        ss.live_msg = f"{e}. Check the camera is connected and the source is right."
        st.rerun()
    ss.live = {"cfg": cfg, "model": model, "src": src, "tracker": ZoneTracker(room["zones"], cfg, role_ref=room.get("role_ref")),
               "alerts": ZoneAlerts(room["zones"], log=ss.alert_log, crowd_hold=cfg["crowd_hold"],
                                            climb_seconds=cfg["climb_seconds"]),
               "behaviour": Behaviour(cfg),
               "snapshot": load_snapshot(room_name), "zones": room["zones"], "frame": None,
               "room": room["name"], "source_label": ui.source_label(source), "wall0": None,
               "blur_mem": privacy.HeadMemory(cfg["blur_hold"]),
               "t_start": time.monotonic(), "t_prev": None, "fps": 0.0, "warn": None, "checked": False}


def next_frame(sess):
    """Newest camera frame, or the clip's next frame played no faster than real time."""
    src = sess["src"]
    frame, t = src.read()
    if frame is not None and not src.live:
        ahead = t - (time.monotonic() - sess["t_start"])
        if ahead > 0:
            time.sleep(min(ahead, 0.5))
    return frame, t


@st.fragment(run_every=BURST_GAP)
def live_frame():
    """Plays frames for BURST_SECONDS, updating the picture and panels in place, then ends; run_every starts
    the next burst. One browser round trip per burst instead of per frame keeps the video smooth, and long
    bursts avoid a visible redraw every few seconds. The burst run as part of a page run is FIRST_BURST
    only: the page run must end soon, since only then does Streamlit remove what earlier runs left on screen.

    Panels are rewritten only when their HTML changes, so their animations (pulsing alert zones, the banner
    sliding in) play when something happens rather than restarting every refresh."""
    sess = ss.get("live")
    if sess is None or not ss.live_on:
        return
    src, cfg, zones = sess["src"], sess["cfg"], sess["zones"]
    show_zones, show_feet = ss.get("show_zones", True), ss.get("show_feet", False)

    status_slot, banner_slot = st.empty(), st.empty()
    view, side = st.columns([3, 1])
    frame_slot, fps_slot, warn_slot = view.empty(), view.empty(), view.empty()
    wrist_slot, tiles_slot, zones_slot = side.empty(), side.empty(), side.empty()
    if wrist_url:                      # the teacher's wristband beside the video, as on Clip review (live: it polls /state)
        with wrist_slot:
            components.iframe(wrist_url + "?embed", height=WRIST_HEIGHT)
    alerts_tab, people_tab = st.tabs(["Alerts", "People"], key="live_tabs", on_change=tabs_changed)
    alerts_slot, people_slot = alerts_tab.empty(), people_tab.empty()
    notify_slot = st.empty()   # an invisible script, written only when alerts start
    shown = {}

    def put(slot, name, html):
        """Write a panel only if it changed (rewriting restarts its animations)."""
        if shown.get(name) != html:
            shown[name] = html
            # A statement, not "a if c else b": Streamlit "magic" displays any bare expression in a page script,
            # inside functions too, and would show the returned element's help text on the page.
            if html:
                slot.html(html)
            else:
                slot.empty()

    burst = FIRST_BURST if ss.pop("live_page_run", False) else BURST_SECONDS
    end, last_panel, last_fps = time.monotonic() + burst, 0.0, 0.0
    while time.monotonic() < end:
        frame, t = next_frame(sess)
        if frame is None:
            stop_session()
            ss.live_on = False
            ss.live_msg = "The clip has ended." if not src.live else "The camera stopped sending pictures."
            st.rerun(scope="app")
        if not sess["checked"]:
            sess["warn"], sess["checked"] = aspect_warning(sess["snapshot"], frame), True
            if sess["warn"]:                   # another camera: the room's remembered adult size does not apply
                sess["tracker"].use_saved(None)
            sess["wall0"] = time.time() - t   # tracker time -> clock time, for "there since"
        h, w = frame.shape[:2]
        people = sess["tracker"].update(detect_people(sess["model"], frame, cfg), t, w, h)
        events = sess["behaviour"].update(people, t, w, h)   # looks only for the types ticked in "Flag these"
        active, new = sess["alerts"].update(people, t, events=events)   # (new: what a phone / wristband notifier would send)
        wrist.publish(active)
        dashboard_feed.update(active, sess["alerts"].teacher_busy, sess["room"], people)
        if new and ss.get("alert_notify", True):
            notify_slot.html(ui.notify_html(new), unsafe_allow_javascript=True)
        if new and ss.get("telegram_on"):
            telegram.notifier().alerts(new, sess["room"])
        clean = privacy.blur_faces(frame.copy(), people, cfg, memory=sess["blur_mem"], t=t)
        sess["frame"] = clean                 # the picture Edit zones / the room snapshot use: always blurred
        picture = clean if ss.get("blur_faces", True) else frame
        now = time.monotonic()
        if sess["t_prev"] is not None:   # smoothed frames per second
            rate = 1 / max(now - sess["t_prev"], 1e-6)
            sess["fps"] = 0.9 * sess["fps"] + 0.1 * rate if sess["fps"] else rate
        sess["t_prev"] = now

        alerting = {a["zone"] for a in active}
        drawn = zones if show_zones else [z for z in zones if z["name"] in alerting]   # alert zones always show
        drawn_img = draw_live(picture, people, drawn, cfg, show_feet=show_feet, alerting=alerting)
        frame_slot.image(drawn_img, channels="BGR", width="stretch")
        dashboard_feed.frames(picture, drawn_img)
        if sess["warn"]:
            put(warn_slot, "warn", ui._ui(f'<div class="sc-none">⚠ {sess["warn"]}</div>'))
        if new or len(active) != len(shown.get("active", ())) or now - last_panel >= PANEL_EVERY:
            shown["active"] = active
            put(status_slot, "status", ui.status_html(sess["room"], sess["source_label"], len(people)))
            put(banner_slot, "banner", ui.banner_html(active))
            put(tiles_slot, "tiles", ui.tiles_html(people))
            put(zones_slot, "zones", ui.zone_cards_html(people, zones, alerting))
            put(alerts_slot, "alerts", ui.alerts_html(sess["alerts"].log))
            put(people_slot, "people", ui.people_html(people, sess["wall0"]))
            last_panel = now
        if now - last_fps >= FPS_EVERY:
            fps_slot.caption(f"{sess['fps']:.1f} frames/s")
            last_fps = now


sess = ss.live
sess["cfg"]["live_roles"] = "auto" if ss.get("guess_roles") else "tagged"   # the tracker reads the same dict
sess["cfg"]["detect"] = list(ss.get("live_detect", DEFAULTS["detect"]))     # ...and so does Behaviour
sess["alerts"].climb = "climb" in sess["cfg"]["detect"]

ss.live_page_run = True   # tells live_frame() it is running inside this page run
live_frame()

t1, t2, t3, t4, t5 = st.columns([1, 1.2, 1.1, 1, 3], vertical_alignment="bottom")
t1.number_input("Person ID", min_value=0, step=1, key="tag_id",
                help="The number shown next to the person on the video (also in the People tab).")
t2.button("Tag as teacher", icon=":material/badge:", width="stretch", on_click=set_tag, args=("adult",))
if ss.get("guess_roles"):
    t3.button("Tag as child", icon=":material/child_care:", width="stretch", on_click=set_tag, args=("child",))
else:
    t3.button("Untag", width="stretch", on_click=set_tag, args=(None,))
t4.button("Clear tags", width="stretch", on_click=set_tag, args=("clear",), disabled=not sess["tracker"].tags)
tags = sess["tracker"].tags
t5.caption(("Tagged: " + ", ".join(f"{'teacher' if r == 'adult' else r} {i}" for i, r in sorted(tags.items()))
            if tags else "Nobody tagged yet.")
           + " A tag stays with the person's ID; if they come back with a new number, tag them again.")
