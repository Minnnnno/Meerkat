# Meerkat (HackRift 2026 prototype)

Preschool CCTV review assistant. YOLOv8-pose and BoT-SORT track everyone; the app tells adults from children by size,
and flags moments where an adult's or child's movement towards a child looks like a **strike, push,
yank or shake**, or where someone is **standing on marked furniture**, so the principal can review a short clip. Flags are for human review only, never a verdict.

**Test only with staged clips:** a teammate kneeling or sitting plays the child, with no real contact.

## Quick start
Needs Python 3.11 and a webcam or a video clip.

1. Install (once). Windows PowerShell, in this folder:
   ```
   py -3.11 -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
   On a Mac use `python3.11 -m venv .venv` and `source .venv/bin/activate`.
2. Start the app: `streamlit run app.py`
3. **Room setup** (sidebar): press **Start preview**, aim the camera and press **Take picture** (or use a clip in `videos/`). Draw the floor by the door and set its **Kind** to **Watch**. Draw the changing mat and set it to **Task area**. Name the zones and save the room.
4. **Live view** (sidebar): pick the room and press **Start**. Type the teacher's number and press **Tag as teacher**. Press **Open wrist view** and put that window beside Live view.

**Or without Streamlit:** `python dashboard/server.py` and open http://localhost:8780 → **Camera**. It does the same as steps 3 and 4 in one place: pick or create a room, Start the camera, tag the teacher, and **Edit zones** (kinds, people limits, waits) on the camera's picture, with the week's patterns in the other tabs. See dashboard/README.md.

Live view is what Meerkat sees behind the scenes. The wrist view is all the teacher sees: it lights up with the zone's name when an alert starts and clears when it ends. While the teacher is in a Task area they show as **Busy**, and a child at the door is cued sooner (3 s instead of 10 s, both adjustable).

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
- **Summary bar and tiles**: the clip, room, seconds analysed, and tiles for flagged events, highest risk (green / amber / red, as on the video's risk bar), adults and children
- **Annotated video**: blue = adult, orange = child, red = the pair being flagged, risk bar on top
- **Flagged for review**: a card per event with its snapshot, a coloured type tag (strike, push, yank, shake, climbing), time, who (role tags), where, a risk meter, "Jump to clip", and Looks fine / Concerning
- **Risk timeline** with the alert threshold
- Tabs below it:
  - **Tuning**: adult wrist speed vs the strike threshold
  - **People and roles**: fix wrong adult/child labels, press *Apply roles*, then *Re-run detection*
  - **Accuracy**: type the real incident times (e.g. `12-14, 31-33`) to see caught / missed / false alarms
  - **Downloads**: annotated video, events CSV, full results JSON

Pose tracking is cached, so changing detection sliders and re-running is quick.

**What to flag** (top of the sidebar): untick Strike, Push, Yank, Shake or Climbing to stop flagging that type, then press *Re-run detection*. A type that is off is left out of the events and the risk timeline. Zone alerts are set per zone on Room setup instead. CLI: `--detect strike shake climb` (default: all).

## 2b. Name the areas of the room (Room setup page)
Open **Room setup** in the sidebar:
1. Press **Start preview** (`0` = webcam, or the camera's `rtsp://` address), aim the camera and press **Take picture**, use the first frame of a clip in `videos/`, or upload a photo taken from the camera's position.
2. Drag on the picture to draw a zone as a box. Then shape it to the **floor** of that area as the camera sees it: click the zone, drag its corners (a square floor area seen from a high camera looks slanted), drag a small dot on an edge to add a corner for L-shapes, and double-click a corner to remove it. To move a zone, click it and drag inside it. Name each zone (e.g. "Reading corner", "Main door"). Select a zone and press Delete to remove it.
   - Outline the floor, not the furniture: a person's zone is decided by where their feet are.
   - Zones can touch but not overlap, so every spot on the floor belongs to at most one zone. Corners snap onto a nearby zone's corner or edge (and onto the picture edge), so neighbours share one exact boundary. To draw a neighbour, start the drag on the other zone's edge. A drag that would cover another zone springs back, overlapping zones show in red, and the room can't be saved until they are fixed.
   - Rooms saved before outlines were added open as 4-corner boxes, ready to reshape.
   - **Undo / redo:** Ctrl+Z / Ctrl+Y or the buttons above the picture. This also covers renames, 🗑 deletes and **Start over**.
   - **New picture, same zones:** taking a new snapshot (or clip frame / photo) keeps your zones, for when the lighting changed or the camera was re-aimed slightly. You get a warning if the new picture has a different shape, because the zones may then not line up.
   - The zone list shows how much of the picture the zones cover. People standing anywhere else show as "outside named zones".
   - **Kind** (next to each zone's name): **Normal** only shows who is there. **Out of bounds** gives an alert as soon as someone is in it. **Watch** gives an alert when someone stays longer than **After (seconds)** (default 10). **Task area** (e.g. a changing mat) never alerts: a tagged teacher standing in it counts as **Busy**. A Watch zone has a second, shorter wait, **Teacher busy: after** (default 3 s), used while the teacher is busy. For Out of bounds and Watch, **Alert for** is **Children** (children, and people not yet known to be adults, so a child seen only partly is not missed) or **Anyone**. Alert zones are outlined in red on the video.
   - **People limit** (the small box at the end of each zone's row, any kind): leave it empty for no limit, or type a number to alert the teacher when more than that many people are in the zone for 2 s (`crowd_hold`), e.g. too many children on the slide. It is one alert for the zone, ending once the count has been back at or under the limit for 2 s. Who counts follows **Alert for**, which shows for any zone with a limit (default Children: everyone but tagged teachers in Live view). The limit shows on the video ("Slide (max 3)") and on the zone's card in Live view ("4 / 3").
3. Save the room. On the main page pick it under **Room zones**: every flagged event then says where it happened, e.g. "possible push **in Reading corner**".

Rooms are saved in `rooms/` as `<name>.json` plus a `<name>.jpg` snapshot. The demo rooms listed in section 2b-i are committed, so everyone has them after a pull. Rooms you make yourself are not ignored by git either, so check the snapshot shows no one's face before you commit it.

## 2b-i. Demo clips and their rooms
Each clip in `videos/` has a room in `rooms/` with the same name (a room remembers its clip, so **Clip review** picks it for you). On **Live view**, pick the room and the clip is filled in as the camera source. In every Live view run, **tag the teacher** (their number is drawn on the video) before you look for alerts. Children are the default.

| Clip (`videos/`) | Room (`rooms/`) | What the room sets up | What you should see |
|---|---|---|---|
| `Child Walking out Demo.mp4` | Child Walking out Demo | **Door** is **Out of bounds** (children). Shelf 1, Shelf 2, Table 1 are **No standing**. "play mat" is a plain zone. | A child goes through the door: an Out of bounds alert straight away, whatever the teacher is doing. |
| `Child Jumping on Shelf Demo.mp4` | Child Jumping on Shelf Demo | **Door** is **Watch** (10 s, 3 s when the teacher is busy). Zone 1 is **Keep inside**. Shelf 1, Shelf 2, Table 1 to 3 are **No standing**. | A child climbs onto a shelf or table: a No standing alert. |
| `Child on desk demo.mp4` | Child on desk demo | Table 1 and Table 2 are **No standing**. Zone 1 and Zone 2 are plain zones. | A child stands on a desk: a No standing alert. |
| `walking out without looking.mp4` | walking out without looking | **Door** is **Watch** (10 s, 0.5 s when the teacher is busy). **Desk** is a **Task area**. | The teacher is busy at the desk, so the child at the door is cued after 0.5 s and the wristband lights up. |
| `walking out while looking.mp4` | walking out while looking | The same **Door** Watch, with **no Task area**. | The teacher counts as free (watching), so the door wait is 10 s and a quick pass does not alert. |

Both "walking out" clips use the same camera picture. **Meerkat does not see where someone is looking.** The pair works because one room has a Task area ("busy") and the other does not ("free"). Run the same clip in both rooms to show the difference.

Two older rooms have no clip in the repository: `k1` (made for `classroom_loop.mp4`: a **Watch** table and a **Task** shoe corner) and `main_room` (made for a HeyGen clip: tables set to **No standing**). Use them as examples only.

## 2c. Live view: see which zone each person is in
Open **Live view** in the sidebar, pick a saved room and press **Start**.
- **Camera source** is filled in from the room: `0` for a webcam, or a clip such as `videos/test1.mp4` to try it without a camera. A network camera's `rtsp://` address has to be typed each time, because it is never saved.
- Each person is labelled with their role and zone (e.g. "CHILD 3 - Reading corner"), and occupied zones are lightly shaded.
- **Adult or child:** by default **everyone counts as a child unless tagged as the teacher**. Under the video, type the person's number (shown on the video and in the People tab) and press **Tag as teacher**; they then show as **TEACHER** and do not set off alerts in zones that alert for children only. **Untag** and **Clear tags** undo it. This needs no waiting and works behind tables: a child who drops out of view and comes back with a new number is still a child, so their zone alerts keep working. Only the teacher's tag belongs to a number: it follows them when the tracker renumbers them on the spot, and is kept if the same number comes back, but if they come back with a new number they show as a child until tagged again.
- **Keeping the same number:** people are tracked with BoT-SORT (`tracker`: `meerkat/botsort_reid.yaml`), which keeps a lost person for 90 frames and recognises them by appearance when they reappear, so a brief miss or a short trip out of the picture keeps their number more often than the old tracker (`bytetrack.yaml`, still selectable). On our sample clip it gave fewer new numbers at the same frame rate. If the frame rate drops, set `with_reid: False` in that file.
- **Guess adult/child from body size** (switch above the video) turns on the size-based guess instead; tags still win, and in this mode there is also **Tag as child**. It works from height, but only from frames where the whole body is seen (feet steadily visible, not cut off at the picture edge):
  - A new person shows as **UNSURE** until there are 10 such frames (`role_min_frames`). Someone who is never seen whole (e.g. always behind a table) stays unsure.
  - Height is adjusted for distance: people further back look shorter, so the view learns where the horizon is from anyone walking towards or away from the camera, and compares people's sizes, not their pixel heights. An adult walking right up to the camera no longer makes the adults further back look like children. Until someone has walked far enough (about 15% of the picture's height), plain heights are used as before.
  - Once decided, the role only changes when the person is clearly on the other side of the child threshold (`child_ratio` ± `role_margin`), so it no longer flips back and forth.
  - **Remembered adult size:** when a session ends (Stop, clip end, Edit zones, or coming back after leaving the page), the sizes of the people who were clearly adult-sized are saved with the room (`role_ref` in `rooms/<room>.json`: numbers only, the newest 20). The next session compares everyone with their median from the start, so a child alone in view is no longer called an adult. This is only done once a horizon has been learnt (someone walked towards or away from the camera), since plain heights mostly say how near someone stood. It is not saved from a feed whose shape differs from the room's snapshot, and saving the room with a picture of another shape drops it. **Forget adult size** (on Live view before Start) clears it, e.g. if a child was alone in view the first time. It does not make roles come sooner: that still needs whole-body frames.
  - The main page uses the same distance-corrected sizes for the whole clip (no "unsure" there: people never seen whole are compared by plain height). *People and roles* shows "seen whole" or "height only" for each.
  - Limits: it assumes a flat floor; the horizon is guessed from how people's heights change, and crouching, bending or sitting make that guess rough; without a remembered adult size, the tallest person seen sets the adult size (with no adult in view, the tallest child looks like an adult); head-to-body proportions were tried as a quicker cue but did not tell adults from children on our test clips (a high camera and head tilt change them more than age does); a tall child or short adult can still be mislabelled.
- **Layout:** a status bar on top (● LIVE, room, camera, people in view; a stream address is never shown), the video with the frame rate under it, and beside it count tiles (adults in blue, children in orange, and unsure in grey when anyone is unsure, as on the video, plus children per adult) and a card per zone with how many are in it. Occupied zones are highlighted; alert zones carry an *Out of bounds* or *Watch* badge. Under the video, the **Alerts** and **People** tabs: alert history, and everyone in view with role, zone and the time they got there.
- **Show zones** and **Show estimated feet** (switches above the video) can be changed while the view runs: it carries on where it was.
- **Alerts** (zones set to Out of bounds or Watch, or with a people limit): while someone counts as in an alert zone, a red banner slides in above the video saying who, where and since when (e.g. "Child 3 in Store room (out of bounds) · since 10:42:13", or for a zone over its people limit "4 children in Slide (limit 3) · since 10:42:13"), the zone is filled red on the video (even with Show zones off) and its card pulses red. Someone counts as in a zone after the usual 0.5 s (2 s if their feet are hidden), and an alert ends once they have been out of it for 2 s. The **Alerts** tab keeps every alert since the page was opened (newest first, new ones flash, ongoing ones show a pulsing dot); it is in memory only and **Clear alerts** empties it. With **Sound & notifications** on (the default), each new alert also plays a short beep and shows a desktop notification (e.g. "Meerkat: Out of bounds: Child 3 in Store room"), once per alert, so it is noticed even when the page is not being watched. Browsers allow sound and notifications only after you have clicked on the page (pressing Start is enough); the browser asks once for notification permission. Desktop notifications only work when the app is opened as localhost or over https; opened from another computer over plain http (e.g. http://192.168.x.x:8501) only the beep plays. A real wristband comes later (the wrist view stands in for it), and the main page does not use zone kinds yet. Animations are switched off if your system asks for reduced motion.
- **Standing on furniture:** an outline marked **No standing** (a table top, drawn in FURNITURE mode or ticked in the zone list) also alerts live: once a child's ankles, clearly seen, have stayed inside it for 0.7 s (`climb_seconds`, the same as the main page's review), e.g. "Child 3 on Table 1 (standing on furniture)". A missed ankle for under 0.5 s doesn't restart the clock; hidden feet never count, so someone behind the table isn't flagged. Tagged teachers don't count. It goes to the banner, sound & notifications, the wrist view and the dashboard like any other alert.
- **Possible hits and face-down sleeping** (**Flag these**, under the other switches: Strike, Push, Yank, Shake, Climbing and Face down, all on by default; click one to switch it off, also while the view runs): the upload page's strike (including punches), push, yank and shake rules run on the last 4 s of the live feed, and someone lying with no face visible for 5 s (`facedown_seconds`) is flagged "possible face down - check". These are prompts to look, never a verdict. The live frame rate is low, so quick movements are often missed.
- **Keep inside** (zone Kind): alerts when a child who was in the zone moves out of it, until they are back (or 30 s after they go out of sight). A child who disappears without being seen outside is not flagged.
- **Busy-aware timing:** the teacher is **Busy** when every tagged teacher in view is in a Task area (a badge on the video and in the People tab). With a free teacher in view, or no tagged teacher seen for 2 s, the normal wait applies. Each Watch alert says which was used, e.g. "cued after 3 s, teacher busy". An alert already cued stays until the child leaves.
- **Wrist view:** a stand-in for the teacher's wristband at http://localhost:8765, on this computer only. It shows the zone in large type with what the alert is under it (e.g. "Shelf 1: Possible climbing"), and stays black when all is clear. It receives zone names and alert types only, never pictures or people, and goes quiet within a few seconds if Live view stops.
- **Edit zones** pauses on the camera's current picture and opens the same zone editor as Room setup, with the room's zones. **Save and resume** updates the room (and its snapshot, now this camera picture) and carries on with the new zones; **Cancel** leaves the room as it was. With the view stopped, it takes a fresh picture from the camera source.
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
- **Show estimated feet** (switch above the video) draws a dot where each person is taken to stand. The letter says how it was worked out: A ankles, M remembered, K knees, H hips, S shoulders, B box, L leg line. Green means sure, orange means estimated. Use it to see why a zone looks wrong.
- **Seated children:** the hips sit lower when sitting, so the hips estimate lands a little in front of the child (toward the camera). For classrooms where children mostly sit, lower `hip_drop` to about 1.0, and draw table zones to include the chairs and a little floor in front.
- **Best fix, no code:** mount the camera high in a corner or overhead, looking down. Furniture then hides far fewer legs.
- If the feed's shape differs from the room's snapshot, it shows a warning, because the zones may not line up. Use **Edit zones** to redraw them on that camera's picture.

Nothing is recorded: frames are kept in memory only while the view runs. If you leave the page while it runs, the camera is closed after 5 s.

## 2d. Privacy: face blurring
Faces are blurred (pixelated) by default, everywhere the app shows or saves a picture: the Live view video, the main page's annotated video and event snapshots, the furniture-marking preview, and room snapshots (Room setup, and Live view's Edit zones).
- **How:** the pose model already finds every person's nose, eyes and ears, so only each detected person's head is blurred. Nothing else in the picture (posters, toys, patterned walls) is ever blurred by mistake, and it costs no extra model or time. When the face points are not seen, the head is taken to be above the shoulders (someone facing away), or the top quarter of the person's box (`blur_box_top`). The area includes hair and forehead (`blur_pad`: raise it, e.g. 1.3, if edges of faces show). If the detector misses someone for a moment, the place where their head was stays blurred for 1 s (`blur_hold`).
- **Still pictures** (room snapshots, clip frames, photos) are checked more thoroughly, at a lower confidence and higher resolution (`blur_snap_conf`, `blur_snap_imgsz`), because a missed person is not blurred. On the sample classroom this found 21 people instead of 9. The first picture takes a few seconds while the model loads.
- **Switching it off:** **Blur faces** above the Live view video, or in the main page's sidebar (then press *Re-run detection*; the pose model does not run again), e.g. when the principal needs to identify someone in a flagged moment. Room snapshots are always blurred, because they are saved to `rooms/`. CLI: `--blur_faces 0`.
- **Limits:** a person the model does not detect at all (very small, mostly hidden, unusual pose) is not blurred; in the video this is the same person who would also get no box or role. Room snapshots saved before blurring was added are not blurred: take the picture again on Room setup and save.

## 2e. Telegram alerts
Live view and the dashboard's Camera tab can ask for a floater (spare staff) in a Telegram chat. Not every alert is
sent: only a high-risk one (out of bounds, climbing, possible strike / push / yank / shake, face down) that has gone
on for **2 minutes** without being resolved, or **more than 10** high-risk alerts going on at once:
```
Meerkat: floater needed
Out of bounds · Child 3 in Kitchen
Going on for 2 min
Room K1 · 14:02
```
Watch zones and people limits never send one; they show on the wrist view and in Live view. Change the timings with
`STUCK_AFTER` and `TOO_MANY` in `meerkat/telegram.py`. No pictures are sent. Until the steps below are done, nothing is sent and the app works as before.

**1. Create the bot** (on your phone or desktop Telegram)
1. Search for **@BotFather** (it has a blue tick) and open the chat.
2. Send `/newbot`.
3. Give it a display name, e.g. `Meerkat Alerts`.
4. Give it a username ending in `bot`, e.g. `meerkat_k1_bot`. It must not already be taken.
5. BotFather replies with a **token** like `1234567890:AAH...`. Treat it like a password: anyone with it can send
   messages as your bot. If it leaks, send `/revoke` to BotFather to get a new one.

**2. Save the token** in a file called `.env` in this folder (next to `app.py`). `.env` is in `.gitignore`, so it is
never uploaded to GitHub. In PowerShell, in this folder:
```
Set-Content .env "TELEGRAM_BOT_TOKEN=1234567890:AAH..." -Encoding utf8
```
On a Mac: `echo "TELEGRAM_BOT_TOKEN=1234567890:AAH..." > .env`

**3. Choose where alerts go**
- **Just you:** open your bot in Telegram (search its username), press **Start** and send it any message.
- **A staff group:** add the bot to the group, then send `/start@your_bot_username` in the group. (Bots in groups only
  see commands, so a plain "hi" is not enough.)

**4. Find the chat ID.** With the virtual environment active (`.venv\Scripts\activate`):
```
python -m meerkat.telegram --find-chat
```
It prints a line such as `TELEGRAM_CHAT_ID=123456789    (Ms Tan)`. Group IDs start with a minus sign. Add that line to
`.env`, so it has both lines:
```
TELEGRAM_BOT_TOKEN=1234567890:AAH...
TELEGRAM_CHAT_ID=123456789
```

**5. Test it**
```
python -m meerkat.telegram --test
```
You should get "Meerkat: test message" in Telegram. Then restart the app (and `python dashboard/server.py`, if it was
running). Live view's **Telegram alerts** switch is now on; switch it off to pause messages.

**If it does not work**
- *No TELEGRAM_BOT_TOKEN:* `.env` is missing, in the wrong folder or misspelt. It must be named exactly `.env`
  (not `.env.txt`).
- *No messages yet* from `--find-chat`: send the bot a message (step 3) and run it again within a day.
- *HTTP 401 Unauthorized:* the token is wrong or was revoked. Copy it again from BotFather.
- *HTTP 400 chat not found* or *HTTP 403:* the chat ID is wrong, or the bot was never started in that chat (a bot cannot
  message someone first) or was removed from the group.
- *Test passed but nothing comes during Live view:* that is expected until a high-risk alert has gone on for 2 minutes
  (see above). A burst of floater requests arrives as one message, so Telegram does not slow the bot down.

Anything sent is stored on Telegram's servers. Use a private chat or a staff-only group.

## 2f. Demo day: a public link to this laptop
A free Cloudflare quick tunnel gives the running app a public https link, e.g. for judges' phones. No account is
needed. Everything still runs on this laptop, so the link only works while the laptop, the app and the tunnel are
all running.

**1. Install cloudflared** (once)
- Windows: `winget install Cloudflare.cloudflared`, then **close and reopen** the terminal so it is found.
- Mac: `brew install cloudflared`

Check with `cloudflared --version`.

**2. Start the app** in a terminal, in this folder:
```
.venv\Scripts\activate
streamlit run app.py --server.address 127.0.0.1
```
(Mac: `source .venv/bin/activate`.) `--server.address 127.0.0.1` keeps the app off the local Wi-Fi, so the tunnel is
the only way in from another device. Leave this terminal open.

**3. Start the tunnel** in a second terminal:
```
cloudflared tunnel --url http://localhost:8501
```
After a few seconds it prints a box with a link ending in `trycloudflare.com`. That is the public link. Leave this
terminal open too.

**4. Check it** on your phone using mobile data (not the laptop's Wi-Fi), so you see what judges will see. The first
analysis takes a while because the pose model loads.

**5. Share it** only with the judges, e.g. as a QR code. The link is new every time you start the tunnel, so create
it just before you present.

**6. Stop it** after the demo: press **Ctrl+C** in the tunnel terminal. The link stops working straight away.
Press Ctrl+C in the app terminal to stop the app.

**Keep in mind**
- **Anyone with the link can use the whole app,** including Live view, which can open this laptop's webcam. Use
  staged clips only, keep face blur on, and stop the tunnel when you are done.
- The wrist view and the dashboard stay on this laptop (`localhost`). Show those from the laptop's screen.
- If the laptop sleeps, the link stops working. Keep it plugged in and set to stay awake.

**If it does not work**
- *cloudflared is not recognized:* open a new terminal after installing. Or run it by its full path:
  `& "C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://localhost:8501`
- *The link shows a Cloudflare error page (502 or 1033):* the app is not running, or not on port 8501. Check the app
  terminal says `URL: http://127.0.0.1:8501`.
- *No link appears, or it never loads:* the network may block tunnels (common on venue and school Wi-Fi). Try your
  phone's hotspot, and keep the app open on the laptop as a backup.
- *Port 8501 is already in use:* another copy of the app is running. Close it, or start with `--server.port 8502` and
  tunnel to `http://localhost:8502`.

## 3. Command line (handy with Claude Code)
```
python analyze_video.py videos/test1.mp4
python analyze_video.py videos/test1.mp4 --strike_speed 10 --child 3
python analyze_video.py videos/test1.mp4 --room "Room 2"     # report the named zone of each event
```
Prints people, roles and flagged events. Saves `annotated.mp4`, `events.csv`, `result.json` and
event snapshots under `runs/`.

## 3b. Online demo: the app on Vercel

`cloud.py` is the same app without Live view and the webcam: Clip review (with upload), Room setup (from a clip, a photo or a saved room) and End of day. Each visitor gets their own temporary uploads, rooms and staff colour, started from the rooms in `rooms/`. Try it here with `streamlit run cloud.py`. Upload staged clips only.

Vercel runs it as a container (`Dockerfile.vercel`, a beta feature). **Deploy** from this folder: `npx vercel login`, then `npx vercel --prod`. `.vercelignore` limits the upload to what the app needs.

Limits on Vercel's free plan:
- Uploads are limited to **4 MB** (the demo clips can be picked from the list, whatever their size).
- The connection is cut after **5 minutes**: the page then starts over, so analyse and review within that time.
- A download or video can occasionally fail to load; press **Analyse video** again.
- Analysing a 15 second clip takes about a minute and a half.

Without these limits: Streamlit Community Cloud (share.streamlit.io, **Create app**, main file `cloud.py`, Python 3.12).

## 3c. Backup: the replay site (any static host)
If the app can't be hosted, there is also a **replay** of the demo
clips: detection runs once on this computer, and the website plays each clip with what Live view shows at each
moment. The page says so at the top: *"Replay of a recorded classroom session. Live mode runs on the centre's
computer, see README."* Live mode is everything above (sections 2–2d, or `python dashboard/server.py`).

- **Rooms and clips:** every room in `rooms/` whose clip is in `videos/` (the five in section 2b-i), with the zones
  as saved. The teacher in each clip is listed in `replay/teachers.json`.
- **What works:** alerts, the teacher's **Busy** badge, the wristband, **Edit zones**, **New room**, tagging a
  teacher, running a room on another clip, and the dashboard's This week / End of day tabs (sample history). After a
  change, the same zone code as `meerkat/` runs in the visitor's browser (Pyodide, downloaded from jsDelivr the
  first time; allow a few seconds). Changes stay in that browser; **Reset demo** puts the saved rooms back.
- **End of day:** Nursery 2, Kindergarten 1 and Infant care show today's cues from the clips' alerts
  (`CLIP_DAY` in `replay/build.py` says which clip stands for which room, and at what time). Ratings are kept in the
  visitor's browser. Earlier days are sample history.
- **Not here:** anything that needs a camera (webcam source, new picture), and **Clear alerts**.
- **Possible hits & face down** is a switch, off by default: no demo clip has hitting, and these checks misfire on
  quick movements.

**Rebuild it** (a few minutes, CPU is fine), after changing the clips, rooms, detection or the dashboard's page:
```
python replay/build.py
python -m http.server -d site 8090        # check it: http://localhost:8090
```
It writes `site/`: the dashboard's page files, `replay.js` (answers the page's `/api/...` calls), the zone code the
browser runs (`site/py/`), and for each clip the video with **faces blurred**, the detections and the alerts.
Only blurred video is written: **watch each clip through before publishing** and check every face is pixelated.
To change only zones, teachers, the page or sample data, without re-running detection:
`python replay/build.py --site-only`.

The `site/` folder works on any static host (Netlify drop, GitHub Pages, a Hugging Face Space set to "Static").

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
- Real classroom footage: switch **Adult / child detection** to *real* (`--role_mode real`). It judges body size, so a
  seated teacher is not taken for a child. It needs 5 or more people in view, mostly children. Keep *staged* for clips
  where a teammate plays the child.
- Fast strikes look blurry: use model **yolov8s-pose**.
- Analysis too slow: set **Analyse every Nth frame = 2**. It takes about half the time but can miss quick strikes.

## 6. How the detection works
| Type | Rule |
|---|---|
| Strike | After a wind-up, the wrist moves towards the child's head or body faster than *strike speed*, stopping suddenly within *strike reach*. Extra points if the child jolts. High fives and handshakes (hands meeting away from the body) are ignored. |
| Push | Wrist moving towards the child faster than *push speed*, then the child jolts away. |
| Yank | Hand on child, wrist moving away faster than *yank speed*, child pulled towards adult. |
| Shake | Adult touching the child while the child's upper body moves back and forth 2–7 times a second. |
| Climbing | Feet stay inside a marked table top for *climb seconds*. Mark table tops on the **Room setup** page (drawing mode *Furniture*), then pick that room (`--room`). |
| Zone alerts | With a room chosen, the same zone kinds as Live view: **Out of bounds** (a child is in the zone), **Watch** (stays longer than the wait, shorter while a teacher is in a Task area) and **Keep inside** (a child who was in it moves out). Teachers are the people found to be adults: no tagging on this page. They are listed as events, with "cued after 3 s, teacher busy" for Watch. |

Speeds are measured in the adult's shoulder widths per second, so they work at any camera distance.
Child-to-child contact uses the same rules, but the movement must be twice as strong (`--child_child_factor 2`). Switch it off with `--child_child 0`.
Alerts are grouped into events per pair of people, at most about 10 seconds each (`--max_event_seconds`). Run `python -m pytest tests` to check the rules on synthetic data.

## Safeguards
Flags are for human review only; no automatic verdicts or reports. Processing runs on this computer. Faces are blurred by default (section 2d).
Cameras only in disclosed shared areas, never toilets or changing areas. Test with staged clips only.
