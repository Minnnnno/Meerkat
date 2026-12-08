"""SafeCradle prototype interface.  Run:  streamlit run app.py"""
import json
from pathlib import Path

import altair as alt
import cv2
import pandas as pd
import streamlit as st

from safecradle.analyze import analyze
from safecradle.config import DEFAULTS
from safecradle.pipeline import get_raw, load_zones, run_dir, save_zones
from safecradle.render import render

st.set_page_config(page_title="SafeCradle", layout="wide")
UPLOADS = Path("uploads"); UPLOADS.mkdir(exist_ok=True)
VIDEOS = Path("videos"); VIDEOS.mkdir(exist_ok=True)
ss = st.session_state
ss.setdefault("start", 0)
ss.setdefault("overrides", {})

st.markdown("""<style>
.block-container{padding-top:1.4rem}
.ev{border:1px solid #ddd;border-radius:10px;padding:10px 12px;margin-bottom:10px}
.big{font-size:30px;font-weight:700}
</style>""", unsafe_allow_html=True)
st.title("SafeCradle")
st.caption("Preschool CCTV review assistant: flags possible rough contact and climbing on furniture "
           "for the principal to review. Prototype; flags are not verdicts.")

# ------------------------------------------------------------ sidebar settings
with st.sidebar:
    st.header("Pose model (re-runs the model)")
    cfg = dict(DEFAULTS)
    cfg["model"] = st.selectbox("Model", ["yolov8n-pose.pt", "yolov8s-pose.pt", "yolov8m-pose.pt"],
                                help="n = fastest, s/m = more accurate but slower")
    cfg["frame_stride"] = st.select_slider("Analyse every Nth frame", [1, 2, 3, 4], value=DEFAULTS["frame_stride"])
    cfg["max_seconds"] = st.number_input("Max seconds of video", 10, 3600, DEFAULTS["max_seconds"], 10)
    cfg["conf"] = st.slider("Person confidence", 0.1, 0.9, DEFAULTS["conf"], 0.05)

    st.header("Detection (instant)")
    cfg["role_mode"] = st.radio("Adult / child detection", ["staged", "real"], horizontal=True,
                                index=["staged", "real"].index(DEFAULTS["role_mode"]),
                                help="staged = shorter person is the child (teammate sitting or kneeling). "
                                     "real = judge by body size, for real classrooms with 5 or more people")
    cfg["child_ratio"] = st.slider("Child if shorter than this x tallest person", 0.4, 0.95, DEFAULTS["child_ratio"], 0.05,
                                   help="Used in staged mode, and in real mode when fewer than 5 people are in view")
    if cfg["role_mode"] == "real":
        cfg["adult_size"] = st.slider("Adult if body is this x typical size", 1.0, 2.0, DEFAULTS["adult_size"], 0.05)
    cfg["contact_margin"] = st.slider("Touch distance (shoulder widths)", 0.0, 1.5, DEFAULTS["contact_margin"], 0.05)
    cfg["strike_speed"] = st.slider("Strike speed (shoulder widths / s)", 3.0, 25.0, DEFAULTS["strike_speed"], 0.5,
                                    help="Lower = more sensitive. Check the wrist-speed chart to tune.")
    cfg["strike_margin"] = st.slider("Strike reach (shoulder widths from head or body)", 0.2, 2.0, DEFAULTS["strike_margin"], 0.1)
    cfg["stop_drop"] = st.slider("Sudden stop: speed drop", 0.2, 0.95, DEFAULTS["stop_drop"], 0.05)
    cfg["push_speed"] = st.slider("Push speed (shoulder widths / s)", 1.0, 15.0, DEFAULTS["push_speed"], 0.5)
    cfg["yank_speed"] = st.slider("Yank speed (shoulder widths / s)", 1.0, 15.0, DEFAULTS["yank_speed"], 0.5)
    cfg["disp_speed"] = st.slider("Child jolt speed (body heights / s)", 0.3, 4.0, DEFAULTS["disp_speed"], 0.1)
    cfg["shake_amp"] = st.slider("Shake size (fraction of child height)", 0.01, 0.15, DEFAULTS["shake_amp"], 0.005)
    cfg["child_child"] = int(st.checkbox("Also check child-to-child contact", value=bool(DEFAULTS["child_child"])))
    cfg["child_child_factor"] = st.slider("Child-to-child strictness", 1.0, 4.0, DEFAULTS["child_child_factor"], 0.25,
                                          help="2 = a child's movement must be twice as strong as an adult's to be flagged")
    cfg["climb_seconds"] = st.slider("On furniture for at least (s)", 0.2, 3.0, DEFAULTS["climb_seconds"], 0.1)
    cfg["alert_threshold"] = st.slider("Alert threshold (risk)", 30, 95, DEFAULTS["alert_threshold"], 5)

# ------------------------------------------------------------ choose video
c1, c2 = st.columns([3, 2])
with c1:
    up = st.file_uploader("Upload a CCTV-style video", type=["mp4", "mov", "avi", "mkv", "m4v"])
with c2:
    existing = sorted(p.name for p in VIDEOS.iterdir() if p.suffix.lower() in {".mp4", ".mov", ".avi", ".mkv", ".m4v"})
    pick = st.selectbox("...or pick from the videos/ folder", ["—"] + existing)

video_path = None
if up is not None:
    video_path = UPLOADS / up.name
    if not video_path.exists() or video_path.stat().st_size != up.size:
        video_path.write_bytes(up.getbuffer())
elif pick != "—":
    video_path = VIDEOS / pick

if video_path is not None:
    with st.expander("Mark tables or other furniture nobody should stand on"):
        cap = cv2.VideoCapture(str(video_path))
        ok, first = cap.read()
        cap.release()
        if ok:
            saved = load_zones(video_path)
            key = video_path.name
            n = st.number_input("Number of surfaces", 0, 3, min(len(saved), 3), key=f"zn{key}")
            h, w = first.shape[:2]
            zones, controls, preview = [], *st.columns([2, 3])
            for i in range(int(n)):
                z = saved[i] if i < len(saved) else [0.35, 0.5, 0.65, 0.65]
                x = controls.slider(f"Surface {i + 1}: left / right %", 0, 100,
                                    (round(z[0] * 100), round(z[2] * 100)), key=f"zx{key}{i}")
                y = controls.slider(f"Surface {i + 1}: top / bottom %", 0, 100,
                                    (round(z[1] * 100), round(z[3] * 100)), key=f"zy{key}{i}")
                zones.append([x[0] / 100, y[0] / 100, x[1] / 100, y[1] / 100])
                cv2.rectangle(first, (x[0] * w // 100, y[0] * h // 100), (x[1] * w // 100, y[1] * h // 100),
                              (0, 215, 255), max(2, w // 300))
            preview.image(first, channels="BGR")
            st.caption("Box the top surface only, where feet would be if someone stood on it. "
                       "Then press Analyse video.")
            if zones != saved:
                save_zones(video_path, zones)

go = st.button("Analyse video", type="primary", disabled=video_path is None)
redo = st.button("Re-run detection with current settings / roles", disabled="raw" not in ss)

if go or redo:
    if go:
        ss.video, ss.overrides, ss.start = str(video_path), {}, 0
    bar = st.progress(0.0, "Starting...")
    try:
        out = run_dir(ss.video, cfg)
        ss.raw = get_raw(ss.video, cfg, out, lambda f, m: bar.progress(min(f, 1.0), m))
        zones = load_zones(ss.video)
        ss.result = analyze(ss.raw, cfg, ss.overrides, zones)
        ss.result["zones"] = zones
        render(ss.video, ss.raw, ss.result, cfg, out, lambda f, m: bar.progress(min(f, 1.0), m))
        (out / "result.json").write_text(json.dumps({"config": cfg, **ss.result}))
        pd.DataFrame(ss.result["events"]).to_csv(out / "events.csv", index=False)
        ss.out, ss.cfg = str(out), cfg
        bar.empty()
    except ModuleNotFoundError as e:
        bar.empty(); st.error(f"Missing package: {e.name}. Run: pip install -r requirements.txt")
        st.stop()
    except Exception as e:
        bar.empty(); st.exception(e); st.stop()

if "result" not in ss:
    st.info("Upload a video and press **Analyse video**. Staged clips only: a teammate kneeling or sitting "
            "plays the child, and no real contact.")
    st.stop()

res, out, rcfg = ss.result, Path(ss.out), ss.cfg
for n in res["notes"]:
    st.warning(n)

# ------------------------------------------------------------ summary + player
left, right = st.columns([3, 2])
with left:
    st.video(str(out / "annotated.mp4"), start_time=int(ss.start))
    st.caption("Blue = adult, orange = child, red = the pair being flagged. Bar on top = risk score.")
with right:
    roles = res["roles"]
    n_ad = sum(r["role"] == "adult" for r in roles.values())
    n_ch = sum(r["role"] == "child" for r in roles.values())
    m1, m2, m3 = st.columns(3)
    m1.metric("Flagged events", len(res["events"]))
    m2.metric("Highest risk", f"{max(res['risk'] or [0]):.0f}")
    m3.metric("Adults / children", f"{n_ad} / {n_ch}")

    st.subheader("Flagged for review")
    if not res["events"]:
        st.success("Nothing above the alert threshold.")
    for e in res["events"]:
        with st.container(border=True):
            a, b = st.columns([2, 3])
            img = out / "events" / f"event_{e['id']}.jpg"
            if img.exists():
                a.image(str(img))
            who = " → ".join(f"{roles[str(i)]['role']} {i}" for i in (e["actor"], e["target"]) if i is not None)
            what = "climbing on furniture" if e["type"] == "climb" else e["type"]
            b.markdown(f"**#{e['id']} · possible {what} - review · risk {e['risk']:.0f}**  \n"
                       f"{e['start']:.1f}s – {e['end']:.1f}s · {who}")
            if b.button("Jump to clip", key=f"j{e['id']}"):
                ss.start = max(0, e["start"] - 2); st.rerun()
            fb = b.radio("Review", ["Not reviewed", "Looks fine", "Concerning"], key=f"fb{e['id']}",
                         horizontal=True, label_visibility="collapsed")
            if fb != "Not reviewed":
                fbp = out / "feedback.json"
                data = json.loads(fbp.read_text()) if fbp.exists() else {}
                data[str(e["id"])] = fb
                fbp.write_text(json.dumps(data))

# ------------------------------------------------------------ timeline
st.subheader("Risk timeline")
df = pd.DataFrame({"t": res["t"], "risk": res["risk"], "type": [x or "-" for x in res["type"]]})
line = alt.Chart(df).mark_line().encode(x=alt.X("t:Q", title="seconds"), y=alt.Y("risk:Q", scale=alt.Scale(domain=[0, 100])),
                                        tooltip=["t", "risk", "type"])
thr = alt.Chart(pd.DataFrame({"y": [rcfg["alert_threshold"]]})).mark_rule(strokeDash=[4, 4], color="red").encode(y="y:Q")
layers = [line, thr]
if res["events"]:
    ev = pd.DataFrame(res["events"])
    layers.insert(0, alt.Chart(ev).mark_rect(opacity=0.15, color="red").encode(x="start:Q", x2="end:Q"))
st.altair_chart(alt.layer(*layers).properties(height=220), width="stretch")

with st.expander("Tuning: wrist speed (use this to set the strike speed)"):
    rows = []
    for tid, sp in res["wrist_speed"].items():
        rows += [{"t": t, "speed": s, "person": f"{res['roles'][tid]['role']} {tid}"} for t, s in zip(res["t"], sp) if s is not None]
    if rows:
        sdf = pd.DataFrame(rows)
        ch = alt.Chart(sdf).mark_line().encode(x="t:Q", y=alt.Y("speed:Q", title="shoulder widths / s"), color="person:N")
        rule = alt.Chart(pd.DataFrame({"y": [rcfg["strike_speed"]]})).mark_rule(color="red", strokeDash=[4, 4]).encode(y="y:Q")
        st.altair_chart(ch + rule, width="stretch")
        st.caption("Normal actions (pats, guiding) should stay under the red line; staged strikes should cross it.")
    else:
        st.write("No wrist data.")

# ------------------------------------------------------------ roles
with st.expander("People and roles (fix adult/child mistakes here)", expanded=bool(res["notes"])):
    new = {}
    for tid, r in sorted(roles.items(), key=lambda kv: int(kv[0])):
        c_a, c_b = st.columns([3, 2])
        c_a.write(f"ID {tid} · height ratio {r['height_ratio']} · body size {r['size_ratio'] or '-'} · on screen {r['seconds']}s · auto: {r['auto']}")
        opts = ["adult", "child", "ignored"]
        new[tid] = c_b.selectbox("role", opts, index=opts.index(r["role"]), key=f"role{tid}",
                                 label_visibility="collapsed")
    if st.button("Apply roles"):
        ss.overrides = {k: v for k, v in new.items() if v != roles[k]["auto"]}
        st.info("Roles saved. Press **Re-run detection** at the top.")

# ------------------------------------------------------------ accuracy check
with st.expander("Check accuracy against what really happened"):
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

# ------------------------------------------------------------ downloads + safeguards
d1, d2, d3 = st.columns(3)
d1.download_button("Annotated video", (out / "annotated.mp4").read_bytes(), "annotated.mp4")
d2.download_button("Events CSV", (out / "events.csv").read_bytes() if (out / "events.csv").exists() else b"", "events.csv")
d3.download_button("Full results JSON", (out / "result.json").read_bytes(), "result.json")
st.caption("Safeguards: flags are for human review only, never a verdict or automatic report. "
           "Video is processed on this computer. Cameras only in areas the school has disclosed; "
           "never toilets or changing areas. Test only with staged clips.")
