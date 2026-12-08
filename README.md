# SafeCradle (HackRift 2026 prototype)

Preschool CCTV review assistant. YOLOv8-pose and BoT-SORT track everyone; the app tells adults from children by size,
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

## 3. Command line (handy with Claude Code)
```
python analyze_video.py videos/test1.mp4
python analyze_video.py videos/test1.mp4 --strike_speed 10 --child 3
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
- Real classroom footage: switch **Adult / child detection** to *real* (`--role_mode real`). It judges body size, so a
  seated teacher is not taken for a child. It needs 5 or more people in view, mostly children. Keep *staged* for clips
  where a teammate plays the child.
- Fast strikes look blurry: use model **yolov8s-pose**.
- Analysis too slow: set **Analyse every Nth frame = 2**. It takes about half the time but can miss quick strikes.

## 6. How the detection works
| Type | Rule |
|---|---|
| Strike | Wrist moving towards the child's head or body faster than *strike speed*, stopping suddenly within *strike reach*. Extra points if the child jolts. High fives and handshakes (hands meeting away from the body) are ignored. |
| Push | Wrist moving towards the child faster than *push speed*, then the child jolts away. |
| Yank | Hand on child, wrist moving away faster than *yank speed*, child pulled towards adult. |
| Shake | Adult touching the child while the child's upper body moves back and forth 2–7 times a second. |
| Climbing | Feet stay inside a marked table top for *climb seconds*. Mark surfaces in the app or with `--zone x1 y1 x2 y2` (fractions 0-1). |

Speeds are measured in the adult's shoulder widths per second, so they work at any camera distance.
Child-to-child contact uses the same rules, but the movement must be twice as strong (`--child_child_factor 2`). Switch it off with `--child_child 0`.
Alerts are grouped into events per pair of people, at most about 10 seconds each (`--max_event_seconds`). Run `python -m pytest tests` to check the rules on synthetic data.

## Safeguards
Flags are for human review only; no automatic verdicts or reports. Processing runs on this computer.
Cameras only in disclosed shared areas, never toilets or changing areas. Test with staged clips only.
