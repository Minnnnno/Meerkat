"""End of day: a short recap of the day's cues in one room, for the demo.

Run the app (streamlit run app.py) and open "End of day" in the sidebar.
Everything on this page is SAMPLE data (CUES below), labelled as such: four headline numbers, the day's cues with
how each was handled, where they happened, and two ideas for tomorrow. Teachers can tap Useful / Not needed on a
cue; the answers live in this browser session only and are never saved.
"""
import datetime
import sys
from collections import Counter
from html import escape
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root, so meerkat imports work
from meerkat import live_ui as ui  # noqa: E402

st.set_page_config(page_title="Meerkat · End of day", page_icon=ui.FAVICON, layout="wide")
ui.page_chrome(st)
ss = st.session_state

ROOM = "Kindergarten 1"
# What kind of cue it was, and the colour of its chip (same colours as Clip review: zone alerts blue, climbing teal).
KIND = {"door": ("Out of bounds", "#0277bd"), "watch": ("Watch: stayed", "#0277bd"),
        "climb": ("Standing on furniture", "#00897b"), "crowd": ("Too many", "#89618B")}
# Sample day: (time, zone, kind, what happened, how it ended, seconds until an adult was there).
CUES = [
    ("08:52", "Door", "door", "A child walked out through the door while adults were busy at the desk.", "room", 6),
    ("10:14", "Shelf 1", "climb", "A child stood on the shelf for 9 seconds.", "room", 9),
    ("11:03", "Play mat", "crowd", "9 children on the play mat (limit 8) for 40 seconds.", "room", 12),
    ("13:37", "Table 2", "climb", "A child climbed onto the table for 12 seconds.", "room", 8),
    ("15:20", "Door", "watch", "A child stayed by the door for 14 seconds while adults were looking away.", "backup", 21),
    ("16:45", "Shelf 2", "climb", "A child stood on the shelf for 5 seconds.", "room", 5),
]
IDEAS = [
    ("Door", "Both door cues came while adults were at the desk. Keep one adult facing the door during sign-in."),
    ("Shelves", "Children climbed the shelves twice. Moving the heavy tubs to the bottom shelf makes them harder to climb."),
]

CSS = """<style>
.sc-eod-cue { display: flex; gap: 16px; align-items: flex-start; }
.sc-eod-time { font-family: var(--display); font-weight: 800; font-size: 18px; min-width: 52px; }
.sc-eod-cue .sc-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 3px; }
.sc-eod-out { margin-top: 6px; font-size: 12px; font-weight: 600; display: inline-flex; align-items: center; gap: 6px; }
.sc-eod-out i { width: 8px; height: 8px; border-radius: 50%; background: var(--c); display: inline-block; }
.sc-eod-bar { display: grid; grid-template-columns: 76px 1fr 18px; gap: 10px; align-items: center; margin: 9px 0; }
.sc-eod-bar .sc-meter { height: 10px; }
.sc-eod-bar b { text-align: right; font-family: var(--display); }
.sc-eod-idea { padding: 10px 0; border-top: 1px solid var(--line); }
.sc-eod-idea:first-of-type { border-top: 0; padding-top: 4px; }
</style>"""


def status_html(day):
    parts = ['<span class="sc-badge">SAMPLE DATA</span>', f"<b>{ROOM}</b>",
             f'<span class="sc-muted">{escape(day)}</span>', "Camera on 07:30 – 18:30"]
    return ui._ui('<div class="sc-status">' + '<span class="sc-sep">·</span>'.join(parts) + "</div>")


def tiles_html(cues):
    in_room = sum(1 for c in cues if c[4] == "room")
    avg = round(sum(c[5] for c in cues) / len(cues))
    tiles = [(len(cues), "cues today", "var(--saffron)"), (in_room, "handled in the room", "var(--ok)"),
             (len(cues) - in_room, "backup calls", "var(--dusk)"),
             (f'{avg}<span class="sc-of">s</span>', "average time to respond", "var(--adult)")]
    return ui._ui('<div class="sc-tiles sc-4">' + "".join(
        f'<div class="sc-tile" style="--c:{c}"><div class="sc-n">{n}</div><div class="sc-l">{label}</div></div>'
        for n, label, c in tiles) + "</div>")


def cue_html(time, zone, kind, text, outcome, secs):
    label, colour = KIND[kind]
    done = (f"Handled in the room · adult there in {secs} s" if outcome == "room"
            else f"Backup called · help arrived in {secs} s")
    return ui._ui(
        f'<div class="sc-eod-cue"><div class="sc-eod-time">{time}</div><div>'
        f'<div class="sc-top"><b>{escape(zone)}</b><span class="sc-type" style="--c:{colour}">{label}</span></div>'
        f'<div class="sc-muted">{escape(text)}</div>'
        f'<div class="sc-eod-out" style="--c:{"var(--ok)" if outcome == "room" else "var(--dusk)"}"><i></i>{done}</div>'
        "</div></div>")


def where_html(cues):
    counts = Counter("Shelves" if c[1].startswith("Shelf") else "Tables" if c[1].startswith("Table") else c[1]
                     for c in cues).most_common()
    top = counts[0][1]
    return ui._ui('<div class="sc-card">' + "".join(
        f'<div class="sc-eod-bar"><span>{escape(z)}</span>'
        f'<div class="sc-meter" style="--c:var(--saffron)"><div style="--w:{100 * n / top:.0f}%"></div></div><b>{n}</b></div>'
        for z, n in counts) + "</div>")


def ideas_html():
    return ui._ui('<div class="sc-card">' + "".join(
        f'<div class="sc-eod-idea"><b>{escape(z)}</b><div class="sc-muted">{escape(t)}</div></div>' for z, t in IDEAS)
        + "</div>")


# ---------------------------------------------------------------- page
st.html(CSS)
day = datetime.date.today().strftime("%A, %d %B").replace(" 0", " ")
st.html(ui.hero_html("End of day", f"A recap of today in {ROOM}: every cue, how it was handled, and what to try "
                     "tomorrow. Sample data for the demo."))
st.html(status_html(day))
st.html(tiles_html(CUES))

left, right = st.columns([3, 2], gap="large")
with left:
    rated = sum(1 for i in range(len(CUES)) if ss.get(f"eod_rate_{i}"))
    st.html(ui.section_html("Today's cues", f"{rated} of {len(CUES)} rated · optional: tap Useful or Not needed"))
    for i, cue in enumerate(CUES):
        with st.container(border=True):
            st.html(cue_html(*cue))
            st.segmented_control("Was this cue useful?", ["Useful", "Not needed"], key=f"eod_rate_{i}",
                                 label_visibility="collapsed")
with right:
    st.html(ui.section_html("Where they happened"))
    st.html(where_html(CUES))
    st.html(ui.section_html("Worth trying tomorrow"))
    st.html(ideas_html())

st.html(ui._ui('<div class="sc-foot">Room-level information only. Meerkat never records who a teacher is or scores '
               "anyone.</div>"))
