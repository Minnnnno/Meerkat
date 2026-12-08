# Meerkat dashboard

The wristband handles the moment. The dashboard handles the pattern: it turns the week's cues
into one or two changes to the room or roster, then shows whether they worked.

Standard library only (Python 3.10+). No extra installs, no database server: data lives in
`dashboard/data/meerkat.db` (SQLite) on the centre's own PC.

```
python dashboard/server.py
```

Open http://localhost:8780 (8765 is the wrist page). On first run it fills the database with four weeks
of **sample history** (labelled in the header). Everything the camera sends is added on top, live.

## Live + sample, together

1. Start the dashboard: `python dashboard/server.py`
2. Start the app as usual: `streamlit run app.py` → **Live view** → Start.
3. Live view sends every Watch / Out of bounds / people-limit alert to the dashboard as it starts and ends,
   plus up to 8 pictures a second for the Camera tab (`dashboard/live_bridge.py`, hooked in next to
   `wrist.publish`). The header shows **Camera live**.
4. Live cues appear under **From the camera today** on This week as they happen, count into the week's numbers
   and heatmap, and show on **End of day** with a *Live* tag. Screens refresh themselves when new data arrives
   (not while you're typing).

Camera names are matched to the dashboard: room "Kindergarten 1" or "K1" → `k1`; any other room name
goes to `live_room` in `rooms.json` (K1 by default). Zone "Main door" → Door; a zone name the dashboard
doesn't know is added to that room automatically. The busy reason comes from the Task area's name
("at the changing mat"). Only zone names and timings are sent: no pictures, people or IDs.
If the dashboard isn't running, Live view carries on normally and prints one warning.

## Screens

| Screen | For | What it does |
|---|---|---|
| **This week** (opens first) | Principal | Uncovered minutes (a child in a watch zone while every adult was busy, from the moment the wristband buzzed), a room-by-time heatmap, up to three suggested fixes with the evidence and options, and trials that compare two weeks before and after. **From the camera today** lists real cues as they happen, and the heatmap cell they land in flashes. |
| **Camera** | Showing the CV | The camera picture on the left and the model's output on the right (people, roles, zones), with a live readout: children, teachers, busy or free, open alerts. Fed by Live view; nothing is saved, only the newest picture is kept in memory. |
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
- `live_bridge.py`: connects Live view (background sender, never blocks the video)
- `cue_client.py`: simple helper for sending cues from other code
- `live_view_hook.patch`: the small change to `pages/2_Live_view.py` on `meerkat-demo`
- `rooms.json`: rooms, zones and the daily timetable
- `static/`: the interface (HTML, CSS, JS; no build step)
