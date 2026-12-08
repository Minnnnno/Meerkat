# Meerkat dashboard

The wristband handles the moment. The dashboard handles the pattern: it turns the week's cues
into one or two changes to the room or roster, then shows whether they worked.

No database server: data lives in `dashboard/data/meerkat.db` (SQLite) on the centre's own PC. The HTTP side is
Python standard library only; the **Camera** tab runs the camera and the pose model in the same process, so start it
from the project's venv (`pip install -r requirements.txt`, as for the app).

```
python dashboard/server.py
```

Open http://localhost:8780 (this computer only). The wrist view starts with it at http://localhost:8765. On first
run it fills the database with four weeks of **sample history** (labelled in the header). Everything the camera
sends is added on top, live.

## Camera tab: run the camera here

The Streamlit app is not needed for live watching. On **Camera**:

1. Pick a **Room** (the rooms saved in `rooms/`, shared with the Streamlit app's Room setup and Live view) or press
   **New room**, type a name, and draw its zones on a picture from the **Camera source**.
2. **Camera source**: `0` for this computer's webcam (1, 2... for others), an `rtsp://` / `http://` camera address,
   or a clip such as `videos/test1.mp4` (the list offers the clips in `videos/`). Addresses are never saved, not
   even in the browser; a room remembers "webcam 0" or the clip's name only.
3. **Start**. The camera picture and the model's output (people, roles, zones) play side by side, with Live view's
   panels under them: the status bar, the red alert banner, counts (adults, children, unsure, children per
   adult), a card per zone with **how many people are in it** (and its people limit), and the **Alerts** and
   **People** tabs. Switches: Show zones, Blur faces, Show estimated feet, Sound &
   notifications (a beep and a desktop notification per new alert).
4. **Tag as teacher**: type the number shown next to the teacher and press it (Untag / Clear tags undo it). A tagged
   teacher standing in a Task area counts as **Busy**, and Watch zones then use their shorter wait. Everyone else
   counts as a child (this tab doesn't guess adults from body size).
5. **Edit zones** pauses on the camera's current picture (or takes one, or uses the room's saved snapshot when no
   source is given) and opens the same zone editor as the Streamlit app: draw, reshape, snap, undo / redo,
   furniture outlines, and per zone the **Kind** (Normal, Out of bounds, Watch, Task area), **Alert for**, the
   Watch waits (teacher free / teacher busy), a **People limit** and No standing. Overlapping zones are refused.
   **Save** writes the room and its snapshot (faces blurred) and the camera carries on with the new zones.

Every Watch / Out of bounds / people-limit / standing-on-furniture alert becomes a cue on **This week** and **End of day**, in this
process (`camera.py` → `live_bridge.DashboardFeed(local=...)`), and the wrist view lights up. Nothing is recorded:
only the newest picture is kept, in memory. The camera keeps running when the page is closed, until **Stop** or the
server stops, so the wrist view and cues carry on.
It listens on this computer only. Started with `--host 0.0.0.0` (to open it from a phone), anyone on the same
network can open the Camera tab and its picture, and start or stop the camera; do that only on a trusted network. Other websites open in the same browser can't use it: the server only answers
its own pages (same Host and Origin).

**Rooms come from the Camera tab / Room setup** (`rooms/*.json`), re-read whenever a room file changes:

- A saved room named like a sample room ("K1" or "Kindergarten 1" → `k1`) joins it: its alert zones are listed
  first under the names you drew, and one that means a sample zone ("Main door" → Door) keeps that zone's history.
- Any other saved room with an alert zone (Out of bounds, Watch, or a People limit) is a room of its own on This
  week's heatmap and End of day. Rooms with only Normal / Task zones are left out: they can never raise a cue.
- The dashboard's own zone kind (exit / window / climb / corner: it picks the suggested fixes and End of day's
  waits) is guessed from the zone's name ("door", "gate" → exit; "shelf", "slide", "table" → climb).
- `rooms.json` holds the timetable and the sample-history rooms only; the dashboard never writes to it.

The busy reason comes from the Task area's name ("at the changing mat"). Cues carry zone names and timings only: no
people or IDs.

**What counts on This week.** Every camera cue is listed (cue count, "From the camera today", End of day), but
**uncovered minutes**, the heatmap, suggested fixes and trials count only cues raised while the teacher was
**Busy**: every tagged teacher in view standing in a Task area. Tag the teacher and draw a Task area to see camera
cues there. The heatmap covers 07:00 to 18:30, so cues outside school hours don't appear on it. End of day's
"Wait X s" is a suggestion from teachers' ratings; the camera itself uses each Watch zone's waits from Edit zones.

The Streamlit app's **Live view** can still feed this dashboard instead (it posts to http://127.0.0.1:8780); use one
or the other for a camera, not both at once. Only one of them can hold the wrist view's port.

## Screens

| Screen | For | What it does |
|---|---|---|
| **This week** (opens first) | Principal | Uncovered minutes (a child in a watch zone while every adult was busy, from the moment the wristband buzzed), a room-by-time heatmap, up to three suggested fixes with the evidence and options, and trials that compare two weeks before and after. **From the camera today** lists real cues as they happen, and the heatmap cell they land in flashes. |
| **Camera** | Running the room | Start / stop the camera, see the camera next to the model's output, counts, people per zone, alerts and people; tag the teacher; edit zones and their alert settings, or set up a new room. Nothing is saved but the rooms; only the newest picture is kept in memory. |
| **End of day** | Teachers (optional) | Tap Useful or Not needed on today's cues, report anything the camera missed, and share ideas the principal sees next to the fixes. |

There is no live monitoring screen in the menu on purpose: the wristband handles the moment, the dashboard
handles the pattern. (The old room-status view is still at `#now` if you need it.)

Everything is counted per room and per time slot. Nothing identifies or scores a teacher.

## Sending cues from anything else

```python
from dashboard.cue_client import cue_start, cue_clear, zone_wait_seconds

cid = cue_start("k1", "door", busy_reason="at the changing table")   # child entered, teacher busy
cue_clear(cid, "child moved away")                                   # or "adult arrived"
zone_wait_seconds("k1")   # {'door': 0, 'window': 2, 'nook': 5}  suggested waits from teachers' ratings
```

Room and zone ids live in `rooms.json`; match them to the zones drawn in the zone editor.
If the dashboard isn't running, the client prints a warning instead of crashing the live view.

HTTP, if you'd rather not import: `POST /api/cues/start {room, zone, busy_reason}` returns `{id}`;
`POST /api/cues/<id>/clear {cleared_by}`.

## Demo

The **Demo** button (bottom right) stands in for the camera if it isn't connected: start a cue, then clear it. On This week, start a trial, then "Skip ahead 2 weeks (demo)" to show
the before/after. "Reset sample data" (press twice) restores the starting state.

Suggested 30-second story: This week → the lunch-to-nap block in Kindergarten 1 → pick
"Floater from 12:00 to 12:30" → Try for 2 weeks → skip ahead → uncovered minutes drop.

## Files

- `server.py`: HTTP server and JSON API
- `store.py`: SQLite storage and the analysis (uncovered minutes, heatmap, suggestions, trials, tuning)
- `seed.py`: sample data (`python dashboard/seed.py --reset` to refill)
- `camera.py`: the Camera tab's server side (session, options, tags, zone editing; rooms in `rooms/`)
- `live_bridge.py`: turns alerts into cues and pictures (over HTTP from Streamlit's Live view, or in-process from
  the Camera tab); background threads, never blocks the video
- `cue_client.py`: simple helper for sending cues from other code
- `live_view_hook.patch`: the small change to `pages/2_Live_view.py` on `meerkat-demo`
- `rooms.json`: rooms, zones and the daily timetable
- `static/`: the interface (HTML, CSS, JS; no build step)
