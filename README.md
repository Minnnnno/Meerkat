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
   - **Undo / redo:** Ctrl+Z / Ctrl+Y or the buttons above the picture. This also covers renames, 🗑 deletes and **Start over**.
   - **📍** next to a zone's name selects that zone on the picture and makes it flash.
   - **New picture, same zones:** taking a new snapshot (or clip frame / photo) keeps your zones, for when the lighting changed or the camera was re-aimed slightly. You get a warning if the new picture has a different shape, because the zones may then not line up.
   - The zone list shows how much of the picture the zones cover. People standing anywhere else show as "outside named zones".
3. Save the room. On the main page pick it under **Room zones**: every flagged event then says where it happened, e.g. "possible push **in Reading corner**".

Rooms are saved in `rooms/` (gitignored, since snapshots show the classroom).

## 2c. Live view: see which zone each person is in
Open **Live view** in the sidebar, pick a saved room and press **Start**.
- **Camera source** is filled in from the room: `0` for a webcam, or a clip such as `videos/test1.mp4` to try it without a camera. A network camera's `rtsp://` address has to be typed each time, because it is never saved.
- Each person is labelled with their role and zone (e.g. "CHILD 3 - Reading corner"), and occupied zones are lightly shaded.
- **Adult or child** is worked out from height, but only from frames where the whole body is seen (feet steadily visible, not cut off at the picture edge):
  - A new person shows as **UNSURE** until there are 10 such frames (`role_min_frames`). Someone who is never seen whole (e.g. always behind a table) stays unsure.
  - Height is adjusted for distance: people further back look shorter, so the view learns where the horizon is from anyone walking towards or away from the camera, and compares people's sizes, not their pixel heights. An adult walking right up to the camera no longer makes the adults further back look like children. Until someone has walked far enough (about 15% of the picture's height), plain heights are used as before.
  - Once decided, the role only changes when the person is clearly on the other side of the child threshold (`child_ratio` ± `role_margin`), so it no longer flips back and forth.
  - Limits: it assumes a flat floor; the tallest person seen sets the adult size (with no adult in view, the tallest child looks like an adult); a tall child or short adult can still be mislabelled.
- The **Who is where** panel lists each zone with the people in it and how long they have been there.
- A person's zone only changes after they have stood in the new zone for 0.5 s (`zone_hold`), so standing on a shared boundary does not flicker.
- **When the feet are hidden** (behind a table, another child or the picture edge), the position is worked out from, best first:
  1. where the feet were seen in the last 10 s, moved sideways as the hips move (`feet_memory`);
  2. the knees: the feet are taken to be 0.8 torso lengths below them (`shin_ratio`);
  3. the hips: the feet are taken to be 1.5 torso lengths below them (`hip_drop`). This needs no history, so it also works for someone who was never seen whole (e.g. already sitting at a table when the view starts);
  4. the shoulders, if the hips are hidden too, using the torso length remembered from earlier frames;
  5. the bottom of the person's box, but only if the box is as tall as when their whole body was seen (`box_complete`).

  **Leg line:** if the feet are hidden and the estimate lands just outside every zone (common with a thin strip of floor behind a bed or table), the zone that the line from the hips down to the estimated feet mostly crosses is used instead (`body_min`). Seen feet are never overridden.

  If none of these works, the person **stays in the last zone they were seen in**. If they were never placed at all, they show as **"zone unclear"**, not "outside zones". Estimated positions are marked "?" on the video and "feet hidden, estimated" in the panel. An estimate must hold for 2 s (`zone_hold_weak`) before it moves someone to another zone. On the main page, events show "(estimated)" or "zone unclear: feet hidden".
- **Keeping the zone steady:**
  - Knees and ankles count only at confidence 0.5 or more (`ankle_conf`), because the model also guesses hidden legs. An "ankle" up at hip height is ignored.
  - A position counts as sure only after the ankles are seen in 3 of the last 5 frames.
  - The zone is decided from the median position over the last 0.6 s (`point_smooth`).
  - Someone near the edge of their current zone stays in it until they are clearly past it (`zone_margin`, 3% of the picture).
  - When the tracker gives a person a new number (common when legs get hidden), the new number takes over that person's zone if it appears where they just were.
- **Show estimated feet** (checkbox above the video) draws a dot where each person is taken to stand. The letter says how it was worked out: A ankles, M remembered, K knees, H hips, S shoulders, B box, L leg line. Green means sure, orange means estimated. Use it to see why a zone looks wrong.
- **Seated children:** the hips sit lower when sitting, so the hips estimate lands a little in front of the child (toward the camera). For classrooms where children mostly sit, lower `hip_drop` to about 1.0, and draw table zones to include the chairs and a little floor in front.
- **Best fix, no code:** mount the camera high in a corner or overhead, looking down. Furniture then hides far fewer legs.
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
- Wrong adult/child: fix it in *People and roles*, or change **Child if shorter than...**
- Fast strikes look blurry: use **Analyse every Nth frame = 1** and model **yolov8s-pose**.

## 6. How the detection works
| Type | Rule |
|---|---|
| Strike | Adult wrist moving faster than *strike speed*, stopping suddenly at the child. Extra points if the child jolts. |
| Push | Wrist moving towards the child faster than *push speed*, then the child jolts away. |
| Yank | Hand on child, wrist moving away faster than *yank speed*, child pulled towards adult. |
| Shake | Adult touching the child while the child's upper body moves back and forth 2–7 times a second. |
| Climbing | Feet stay inside a marked table top for *climb seconds*. Mark surfaces in the app or with `--zone x1 y1 x2 y2` (fractions 0-1). |

Speeds are measured in the adult's shoulder widths per second, so they work at any camera distance.
Child-to-child contact uses the same rules and can be switched off (`--child_child 0`). Run `python -m pytest tests` to check the rules on synthetic data.

## Safeguards
Flags are for human review only; no automatic verdicts or reports. Processing runs on this computer.
Cameras only in disclosed shared areas, never toilets or changing areas. Test with staged clips only.
