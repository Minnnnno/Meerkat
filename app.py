"""Meerkat prototype interface.  Run:  streamlit run app.py"""
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from meerkat import live_ui as ui
from meerkat.analyze import analyze
from meerkat.config import DEFAULTS, DETECTIONS
from meerkat.pipeline import (clear_staff, get_raw, load_staff, room_zones_for, run_dir,
                                 save_staff_from)
from meerkat import hosting, wrist
from meerkat.render import render
from meerkat.rooms import list_rooms, room_for_clip

st.set_page_config(page_title="Meerkat · Clip review", page_icon=ui.FAVICON, layout="wide")
WORK = hosting.workspace(st.session_state)      # online: this visitor's own folders
UPLOADS = WORK.uploads; UPLOADS.mkdir(parents=True, exist_ok=True)
VIDEOS = Path("videos"); VIDEOS.mkdir(exist_ok=True)
UPLOAD_DETECTIONS = [k for k in DETECTIONS if k != "facedown"]   # face down is checked in Live view only
ss = st.session_state
# Demo clips set up by hand: role fixes by track ID, and which flagged moments stay on the review list
# (the rest start out removed; Restore brings them back; no "keep" = keep them all). Applied when the clip is analysed.
CLIP_PRESETS = {
    "Child Jumping on Shelf Demo.mp4": {
        "roles": {"1": "adult", "2": "adult", "5": "adult", "6": "child"},
        "keep": lambda e: e["type"] == "climb" and e.get("zone") == "Shelf 1",
    },
    "Child Walking out Demo.mp4": {
        "roles": {"2": "child", "3": "child", "4": "child"},
        "keep": lambda e: e["type"] == "out_of_bounds" and e.get("zone") == "Door",
    },
    "Child on desk demo.mp4": {
        "roles": {"3": "adult", "5": "child"},
        "keep": lambda e: e["type"] == "climb" and e.get("zone") == "Table 1",
    },
    "walking out without looking.mp4": {
        "roles": {"1": "adult", "2": "child", "3": "child"},
    },
    "walking out while looking.mp4": {               # trimmed: its first 3 seconds were cut
        "roles": {"1": "child", "2": "adult", "3": "child"},
    },
}
ss.setdefault("start", 0)
ss.setdefault("overrides", {})

ui.page_chrome(st)
st.html(ui.hero_html("Clip review", "Turns hours of CCTV into a few moments to check: possible rough contact and "
                     "climbing on furniture, for the principal to review. Flags are never verdicts.",
                     eyebrow="Meerkat · for the moments you can't be everywhere"))

# ------------------------------------------------------------ sidebar settings
with st.sidebar:
    st.caption("Settings")
    cfg = dict(DEFAULTS)
    look_box = st.expander("What to flag", icon=":material/checklist:", expanded=True)
    look_box.caption("Untick a type to stop flagging it, then press Re-run detection (quick: the pose model "
                     "does not run again).")
    cfg["detect"] = [k for k in UPLOAD_DETECTIONS
                     if look_box.checkbox(DETECTIONS[k], value=k in DEFAULTS["detect"], key=f"detect_{k}")]
    if not cfg["detect"]:
        look_box.warning("Nothing ticked: only zone alerts from the chosen room are flagged.", icon=":material/info:")
    pose_box = st.expander("Pose model", icon=":material/accessibility_new:")
    pose_box.caption("Changing these runs the pose model again.")
    cfg["model"] = pose_box.selectbox("Model", ["yolov8n-pose.pt", "yolov8s-pose.pt", "yolov8m-pose.pt"],
                                help="n = fastest, s/m = more accurate but slower")
    cfg["frame_stride"] = pose_box.select_slider("Analyse every Nth frame", [1, 2, 3, 4], value=DEFAULTS["frame_stride"])
    cfg["max_seconds"] = pose_box.number_input("Max seconds of video", 10, 3600, DEFAULTS["max_seconds"], 10)
    cfg["conf"] = pose_box.slider("Person confidence", 0.1, 0.9, DEFAULTS["conf"], 0.05)

    priv_box = st.expander("Privacy", icon=":material/visibility_off:", expanded=True)
    cfg["blur_faces"] = int(priv_box.checkbox("Blur faces", value=bool(DEFAULTS["blur_faces"]),
                                        help="Pixelate each person's head on the annotated video and event "
                                             "snapshots. Switch off only when someone must be identified, then "
                                             "press Re-run detection (the pose model does not run again)."))

    who_box = st.expander("Adults and children", icon=":material/group:")
    cfg["role_mode"] = who_box.radio("Adult / child detection", ["staged", "real"], horizontal=True,
                                index=["staged", "real"].index(DEFAULTS["role_mode"]),
                                help="staged = shorter person is the child, allowing for distance when seen whole. "
                                     "real = judge by body size, for real classrooms with 5 or more people")
    cfg["child_ratio"] = who_box.slider("Child if shorter than this x tallest person", 0.4, 0.95, DEFAULTS["child_ratio"], 0.05,
                                   help="Used in staged mode, and in real mode when fewer than 5 people are in view")
    if cfg["role_mode"] == "real":
        cfg["adult_size"] = who_box.slider("Adult if body is this x typical size", 1.0, 2.0, DEFAULTS["adult_size"], 0.05)
    hit_box = st.expander("Strike, push and yank", icon=":material/back_hand:")
    hit_box.caption("Detection settings apply instantly with Re-run.")
    cfg["contact_margin"] = hit_box.slider("Touch distance (shoulder widths)", 0.0, 1.5, DEFAULTS["contact_margin"], 0.05)
    cfg["strike_speed"] = hit_box.slider("Strike speed (shoulder widths / s)", 3.0, 25.0, DEFAULTS["strike_speed"], 0.5,
                                    help="Lower = more sensitive. Check the wrist-speed chart to tune.")
    cfg["strike_margin"] = hit_box.slider("Strike reach (shoulder widths from head or body)", 0.2, 2.0, DEFAULTS["strike_margin"], 0.1)
    cfg["stop_drop"] = hit_box.slider("Sudden stop: speed drop", 0.2, 0.95, DEFAULTS["stop_drop"], 0.05)
    cfg["push_speed"] = hit_box.slider("Push speed (shoulder widths / s)", 1.0, 15.0, DEFAULTS["push_speed"], 0.5)
    cfg["yank_speed"] = hit_box.slider("Yank speed (shoulder widths / s)", 1.0, 15.0, DEFAULTS["yank_speed"], 0.5)
    cfg["disp_speed"] = hit_box.slider("Child jolt speed (body heights / s)", 0.3, 4.0, DEFAULTS["disp_speed"], 0.1)
    more_box = st.expander("Shake, children and climbing", icon=":material/vibration:")
    cfg["shake_amp"] = more_box.slider("Shake size (fraction of child height)", 0.01, 0.15, DEFAULTS["shake_amp"], 0.005)
    cfg["child_child"] = int(more_box.checkbox("Also check child-to-child contact", value=bool(DEFAULTS["child_child"])))
    cfg["child_child_factor"] = more_box.slider("Child-to-child strictness", 1.0, 4.0, DEFAULTS["child_child_factor"], 0.25,
                                          help="2 = a child's movement must be twice as strong as an adult's to be flagged")
    cfg["climb_seconds"] = more_box.slider("On furniture for at least (s)", 0.2, 3.0, DEFAULTS["climb_seconds"], 0.1)
    alert_box = st.expander("Alerts", icon=":material/notifications:", expanded=True)
    cfg["alert_threshold"] = alert_box.slider("Alert threshold (risk)", 30, 95, DEFAULTS["alert_threshold"], 5)

# ------------------------------------------------------------ choose video
st.html(ui.section_html("Choose a clip", "upload one, or pick " + ("a demo clip" if hosting.hosted()
                                                            else "from the videos/ folder")))
def match_room(key):
    """A clip was chosen: pick the room drawn for it (see rooms.room_for_clip), or None if there is none."""
    clip = ss.get(key)
    clip = getattr(clip, "name", clip)            # an upload, or a file name from the videos/ list
    room = room_for_clip(clip, WORK.rooms) if clip and clip != "—" else None
    ss.room_pick = room or "None"


c1, c2 = st.columns([3, 2])
with c1:
    up = st.file_uploader("Upload a CCTV-style video", type=["mp4", "mov", "avi", "mkv", "m4v"],
                          key="upload", on_change=match_room, args=("upload",))
with c2:
    existing = sorted(p.name for p in VIDEOS.iterdir() if p.suffix.lower() in {".mp4", ".mov", ".avi", ".mkv", ".m4v"})
    pick = st.selectbox("...or pick a demo clip" if hosting.hosted() else "...or pick from the videos/ folder",
                        ["—"] + existing,
                        key="video_pick", on_change=match_room, args=("video_pick",))
    rooms = list_rooms(WORK.rooms)
    if ss.get("room_pick") not in ["None"] + rooms:   # first visit, or the room was deleted
        ss.room_pick = "None"
    room_pick = st.selectbox("Room zones (named areas)", ["None"] + rooms, key="room_pick",
                             help="Zones drawn on the Room setup page. Each flagged event says which zone it "
                                  "happened in. Use a room drawn on the same camera view as this video. Picking a clip "
                                  "picks the room drawn for it, if there is one.")
    if not rooms:
        st.caption("No rooms yet: draw named zones on the **Room setup** page (sidebar).")
    st.caption("Climbing is only flagged for furniture marked **No standing** in the chosen room.")

video_path = None
if up is not None:
    video_path = UPLOADS / up.name
    if not video_path.exists() or video_path.stat().st_size != up.size:
        video_path.write_bytes(up.getbuffer())
elif pick != "—":
    video_path = VIDEOS / pick


g1, g2, _ = st.columns([1.2, 2.2, 3])
go = g1.button("Analyse video", icon=":material/play_arrow:", type="primary", disabled=video_path is None,
               width="stretch")
redo = g2.button("Re-run detection with current settings / roles", icon=":material/refresh:",
                 disabled="raw" not in ss, width="stretch")

if go or redo:
    preset = CLIP_PRESETS.get(video_path.name) if go else None
    if go:
        ss.video, ss.overrides, ss.start = str(video_path), dict(preset["roles"]) if preset else {}, 0
        ss.removed = set()                           # moments taken off the review list (this session only)
    ss.room = None if room_pick == "None" else room_pick
    look = st.empty()
    look.html(ui.lookout_html())                     # static card; only the bar below updates as frames go by
    bar = st.progress(0.0, "Starting...")
    try:
        out = run_dir(ss.video, cfg, WORK.runs)
        ss.raw = get_raw(ss.video, cfg, out, lambda f, m: bar.progress(min(f, 1.0), m))
        room_zones = room_zones_for(ss.room, WORK.rooms)
        ss.result = analyze(ss.raw, cfg, ss.overrides, staff=load_staff(WORK.staff), room_zones=room_zones)
        ss.result["room"], ss.result["room_zones"] = ss.room, room_zones
        if preset and "keep" in preset:
            ss.removed = {e["id"] for e in ss.result["events"] if not preset["keep"](e)}
        render(ss.video, ss.raw, ss.result, cfg, out, lambda f, m: bar.progress(min(f, 1.0), m))
        (out / "result.json").write_text(json.dumps({"config": cfg, **ss.result}))
        pd.DataFrame(ss.result["events"]).to_csv(out / "events.csv", index=False)
        ss.out, ss.cfg = str(out), cfg
        bar.empty(); look.empty()
    except ModuleNotFoundError as e:
        bar.empty(); look.empty(); st.error(f"Missing package: {e.name}. Run: pip install -r requirements.txt")
        st.stop()
    except Exception as e:
        bar.empty(); look.empty(); st.exception(e); st.stop()

if "result" not in ss:
    st.html(ui.empty_review_html())
    st.html(ui.safeguards_html())
    st.stop()

res, out, rcfg = ss.result, Path(ss.out), ss.cfg
for n in res["notes"]:
    st.warning(n)

# ------------------------------------------------------------ summary + player
roles = res["roles"]
n_ad = sum(r["role"] == "adult" for r in roles.values())
n_ch = sum(r["role"] == "child" for r in roles.values())
n_people = sum(r["role"] != "ignored" for r in roles.values())
seconds = (res["t"][-1] - res["t"][0]) if len(res["t"]) > 1 else 0
st.html(ui.review_status_html(Path(ss.video).name, res.get("room"), seconds, n_people, len(res["events"])))
st.html(ui.review_tiles_html(len(res["events"]), max(res["risk"] or [0]), rcfg["alert_threshold"], n_ad, n_ch))

removed = ss.setdefault("removed", set())
shown = [e for e in res["events"] if e["id"] not in removed]
player, band = st.columns([3, 1])
with player:
    st.video(str(out / "annotated.mp4"), start_time=int(ss.start))
    st.html(ui.legend_html())
    st.caption("The teacher's wristband (right) lights up as the video reaches each flagged moment. "
               "Moments you mark *Looks fine* no longer do.")
with band:
    # Its own window, as tall as the video (the page inside sets its height once the video is laid out).
    fine = {e["id"] for e in res["events"] if ss.get(f"fb{e['id']}") == "Looks fine"} | removed   # choices from the cards
    components.html(wrist.embed_html(wrist.items(res["events"], fine)), height=420)

# ------------------------------------------------------------ flagged for review
verdicts = [ss.get(f"fb{e['id']}", "Not reviewed") for e in shown]   # choices made on the cards
st.html(ui.review_progress_html(len(shown), verdicts.count("Looks fine"), verdicts.count("Concerning")))
if removed:
    if st.button(f"Restore {len(removed)} removed moment{'s' if len(removed) != 1 else ''}", icon=":material/undo:",
                 type="tertiary"):
        removed.clear(); st.rerun()
if not res["events"]:
    st.html(ui.nothing_flagged_html())
elif not shown:
    st.html(ui.all_removed_html())
grid = st.columns(2) if shown else []                 # full width now: two cards side by side
for i, e in enumerate(shown):
    with grid[i % 2], st.container(border=True):
        a, b = st.columns([2, 3])
        img = out / "events" / f"event_{e['id']}.jpg"
        if img.exists():
            a.image(str(img))
        a.button("Remove", icon=":material/delete:", key=f"rm{e['id']}", type="tertiary",
                 on_click=removed.add, args=(e["id"],), help="Take this moment off the list (Restore brings it back)")
        b.html(ui.event_head_html(e, roles, bool(res.get("room_zones")), rcfg["alert_threshold"]))
        if b.button("Jump to clip", icon=":material/replay:", key=f"j{e['id']}"):
            ss.start = max(0, e["start"] - 2); st.rerun()
        fb = st.segmented_control("Review", ["Not reviewed", "Looks fine", "Concerning"], key=f"fb{e['id']}",
                                  default="Not reviewed", required=True, format_func=ui.REVIEW_CHOICE.get,
                                  label_visibility="collapsed", width="stretch") or "Not reviewed"
        if fb != "Not reviewed":
            fbp = out / "feedback.json"
            data = json.loads(fbp.read_text()) if fbp.exists() else {}
            data[str(e["id"])] = fb
            fbp.write_text(json.dumps(data))

# ------------------------------------------------------------ timeline
st.html(ui.section_html("Risk timeline", "shaded = flagged, dashed line = alert threshold"))
df = pd.DataFrame({"t": res["t"], "risk": res["risk"], "type": [x or "-" for x in res["type"]]})
line = alt.Chart(df).mark_line(color=ui.BRAND["dusk"], strokeWidth=2).encode(x=alt.X("t:Q", title="seconds"), y=alt.Y("risk:Q", scale=alt.Scale(domain=[0, 100])),
                                        tooltip=["t", "risk", "type"])
thr = alt.Chart(pd.DataFrame({"y": [rcfg["alert_threshold"]]})).mark_rule(strokeDash=[4, 4], color="#eb3232").encode(y="y:Q")
layers = [line, thr]
if res["events"]:
    ev = pd.DataFrame(res["events"])
    layers.insert(0, alt.Chart(ev).mark_rect(opacity=0.14, color="#eb3232").encode(x="start:Q", x2="end:Q"))
st.altair_chart(ui.brand_chart(alt.layer(*layers), height=220), width="stretch")

# ------------------------------------------------------------ tabs: tuning, roles, accuracy, downloads
t_tune, t_roles, t_acc, t_dl = st.tabs(["Tuning", "People and roles", "Accuracy", "Downloads"], key="review_tabs",
                                       default="People and roles" if res["notes"] else None)
with t_tune:
    st.caption("Wrist speed of each person: use this to set the strike speed.")
    rows = []
    for tid, sp in res["wrist_speed"].items():
        rows += [{"t": t, "speed": s, "person": f"{res['roles'][tid]['role']} {tid}"} for t, s in zip(res["t"], sp) if s is not None]
    if rows:
        sdf = pd.DataFrame(rows)
        ch = alt.Chart(sdf).mark_line().encode(x="t:Q", y=alt.Y("speed:Q", title="shoulder widths / s"), color="person:N")
        rule = alt.Chart(pd.DataFrame({"y": [rcfg["strike_speed"]]})).mark_rule(color="#eb3232", strokeDash=[4, 4]).encode(y="y:Q")
        st.altair_chart(ui.brand_chart(ch + rule), width="stretch")
        st.caption("Normal actions (pats, guiding) should stay under the red line; staged strikes should cross it.")
    else:
        st.write("No wrist data.")

with t_roles:
    st.markdown("**Staff uniform** (recommended): pick one staff member. People in that shirt colour are "
                "adults, everyone else is a child. Applies to every video from this camera.")
    s_a, s_b, s_c = st.columns([3, 2, 2])
    sid = s_a.selectbox("Which ID is staff?", sorted(roles, key=int), key="staff_id")
    if s_b.button("Use this shirt colour"):
        if save_staff_from(ss.raw, rcfg, sid, WORK.staff):
            st.info("Staff colour saved. Press **Re-run detection** at the top.")
        else:
            st.error("That person's shirt was never clearly visible. Pick someone else.")
    if s_c.button("Clear staff colour", disabled=not load_staff(WORK.staff)):
        clear_staff(WORK.staff)
        st.info("Cleared. Press **Re-run detection** at the top.")
    st.caption("Staff colour is set." if load_staff(WORK.staff) else "No staff colour set: roles are guessed from body size.")
    st.divider()
    new = {}
    for tid, r in sorted(roles.items(), key=lambda kv: int(kv[0])):
        c_a, c_b = st.columns([3, 2])
        c_a.html(ui.role_row_html(tid, r))
        opts = ["adult", "child", "ignored"]
        new[tid] = c_b.selectbox("role", opts, index=opts.index(r["role"]), key=f"role{tid}",
                                 label_visibility="collapsed")
    if st.button("Apply roles", icon=":material/check:"):
        ss.overrides = {k: v for k, v in new.items() if v != roles[k]["auto"]}
        st.info("Roles saved. Press **Re-run detection** at the top.")

with t_acc:
    st.write("Type the times of the staged incidents, e.g. `12-14, 31.5-33`")
    truth_txt = st.text_input("True incident times (seconds)")
    tol = st.number_input("Allowed timing slack (s)", 0.0, 5.0, 1.0, 0.5)
    if truth_txt.strip():
        try:
            truth = [tuple(float(x) for x in seg.split("-")) for seg in truth_txt.replace(" ", "").split(",") if seg]
            evs = res["events"]
            hit = lambda e, s, en: e["start"] <= en + tol and e["end"] >= s - tol
            caught = sum(any(hit(e, s, en) for e in evs) for s, en in truth)
            false = sum(not any(hit(e, s, en) for s, en in truth) for e in evs)
            dur_h = (res["t"][-1] - res["t"][0]) / 3600 if len(res["t"]) > 1 else 0
            a1, a2, a3 = st.columns(3)
            a1.metric("Incidents caught", f"{caught} / {len(truth)}")
            a2.metric("False alarms", false)
            a3.metric("False alarms per hour", f"{false / dur_h:.1f}" if dur_h else "-")
        except ValueError:
            st.error("Use the format start-end, start-end (seconds).")

with t_dl:
    d1, d2, d3 = st.columns(3)
    d1.download_button("Annotated video", (out / "annotated.mp4").read_bytes(), "annotated.mp4",
                       icon=":material/download:", width="stretch")
    d2.download_button("Events CSV", (out / "events.csv").read_bytes() if (out / "events.csv").exists() else b"",
                       "events.csv", icon=":material/download:", width="stretch")
    d3.download_button("Full results JSON", (out / "result.json").read_bytes(), "result.json",
                       icon=":material/download:", width="stretch")
st.html(ui.safeguards_html())
