# SafeCradle (HackRift 2026 prototype)

Preschool CCTV review assistant. YOLOv8-pose tracks everyone, tells adults from children by size,
and flags moments where an adult's or child's movement towards a child looks like a **strike, push,
yank or shake**, or where someone is **standing on marked furniture**, so the principal can review a short clip. Flags are for human review only, never a verdict.

**Test only with staged clips:** a teammate kneeling or sitting plays the child, with no real contact.

## 1. Setup (once, about 10 minutes)
Use Python 3.10, 3.11 or 3.12 (3.11 recommended).

Windows (PowerShell):
```
cd path/to/this/folder
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
Mac:
```
cd path/to/this/folder
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
The first analysis downloads the YOLOv8 pose model (~7 MB), so be online for that.

## 2. Run the interface
```
streamlit run app.py
```
Your browser opens. Upload a video (or drop files in `videos/` and pick one) and press **Analyse video**.

You get:
- **Annotated video**: blue = adult, orange = child, red = the pair being flagged, risk bar on top
- **Flagged for review**: snapshot, time, type, risk, "Jump to clip", Looks fine / Concerning
- **Risk timeline** with the alert threshold
- **Tuning chart**: adult wrist speed vs the strike threshold
- **People and roles**: fix wrong adult/child labels, then press *Re-run detection*
- **Check accuracy**: type the real incident times (e.g. `12-14, 31-33`) to see caught / missed / false alarms

Pose tracking is cached, so changing detection sliders and re-running is quick.

## 2b. Name the areas of the room (Room setup page)
Open **Room setup** in the sidebar:
1. Take a snapshot from the live camera (`0` = webcam, or the camera's `rtsp://` address), use the first frame of a clip in `videos/`, or upload a photo taken from the camera's position.
2. Drag on the picture to draw a zone as a box. Then shape it to the **floor** of that area as the camera sees it: click the zone, drag its corners (a square floor area seen from a high camera looks slanted), drag a small dot on an edge to add a corner for L-shapes, and double-click a corner to remove it. To move a zone, click it and drag inside it. Name each zone (e.g. "Reading corner", "Main door"). Select a zone and press Delete to remove it.
   - Outline the floor, not the furniture: a person's zone is decided by where their feet are.
   - Zones can touch but not overlap, so every spot on the floor belongs to at most one zone. Corners snap onto a nearby zone's corner or edge (and onto the picture edge), so neighbours share one exact boundary. To draw a neighbour, start the drag on the other zone's edge. A drag that would cover another zone springs back, overlapping zones show in red, and the room can't be saved until they are fixed.
   - Rooms saved before outlines were added open as 4-corner boxes, ready to reshape.
3. Save the room. On the main page pick it under **Room zones**: every flagged event then says where it happened, e.g. "possible push **in Reading corner**".

Rooms are saved in `rooms/` (gitignored, since snapshots show the classroom).

## 2c. Live view: see which zone each person is in
Open **Live view** in the sidebar, pick a saved room and press **Start**.
- **Camera source** is filled in from the room: `0` for a webcam, or a clip such as `videos/test1.mp4` to try it without a camera. A network camera's `rtsp://` address has to be typed each time, because it is never saved.
- Each person is labelled with their role and zone (e.g. "CHILD 3 - Reading corner"), and occupied zones are lightly shaded.
- The **Who is where** panel lists each zone with the people in it and how long they have been there.
- A person's zone only changes after they have stood in the new zone for 0.5 s (`zone_hold`), so standing on a shared boundary does not flicker.
- If the feed's shape differs from the room's snapshot, it shows a warning, because the zones may not line up. Redraw the room from that camera if so.

Nothing is recorded: frames are kept in memory only while the view runs. This step only tracks where people are; live alerts come later.

## 3. Command line (handy with Claude Code)
```
python analyze_video.py videos/test1.mp4
python analyze_video.py videos/test1.mp4 --strike_speed 10 --child 3
python analyze_video.py videos/test1.mp4 --room "Room 2"     # report the named zone of each event
```
Prints people, roles and flagged events. Saves `annotated.mp4`, `events.csv`, `result.json` and
event snapshots under `runs/`.

## 4. Filming test clips
- Camera high in a corner looking down, like real CCTV. Whole bodies in frame.
- 1 adult + 1 "child" (teammate kneeling or sitting so they're clearly shorter).
- Record **normal** clips: guiding by hand, lifting, hugging, helping dress, patting to sleep, high fives.
- Record **staged harmful** clips: strike, push, yank arm, shake. Fast movement that stops short, no real contact.
- Write down the time of each staged incident to use in *Check accuracy*.

## 5. Tuning tips
- Normal pats flagged as strikes: raise **Strike speed**, or raise **Sudden stop**.
- Staged strikes missed: open the wrist-speed chart, see how high the peak was, set Strike speed just below it.
- Wrong adult/child: set the **staff uniform** colour in *People and roles* (or `--staff <ID>`), or fix it in *People and roles*, or change **Child if shorter than...**
- Fast strikes look blurry: use **Analyse every Nth frame = 1** and model **yolov8s-pose**.

## 6. How the detection works
| Type | Rule |
|---|---|
| Strike | Wrist faster than *strike speed* after a wind-up, stopping suddenly at the child, and the child jolts (or the swing is very fast). Hand-to-hand contact (high fives) is ignored. |
| Push | Wrist moving towards the child faster than *push speed*, then the child jolts away. |
| Yank | Hand on child, wrist moving away faster than *yank speed*, child pulled towards adult. |
| Shake | Adult touching the child while the child's upper body moves back and forth 2–7 times a second. |
| Climbing | Feet stay inside a marked table top for *climb seconds*. Mark surfaces in the app or with `--zone x1 y1 x2 y2` (fractions 0-1). |

Speeds are measured in the adult's shoulder widths per second, so they work at any camera distance.
Child-to-child contact uses the same rules and can be switched off (`--child_child 0`). Run `python -m pytest tests` to check the rules on synthetic data.

## Safeguards
Flags are for human review only; no automatic verdicts or reports. Processing runs on this computer.
Cameras only in disclosed shared areas, never toilets or changing areas. Test with staged clips only.
