"""Default settings. Every value can be changed from the app sidebar or the CLI."""
import os

DEFAULTS = {
    # --- Pose model ---
    "model": "yolov8n-pose.pt",   # yolov8s-pose.pt is more accurate but slower
    "conf": 0.35,                  # person detection confidence
    "imgsz": 960,                  # 640 misses small or distant people (e.g. someone up on a table)
    "frame_stride": 1,             # analyse every Nth frame (2 = twice as fast, but misses quick strikes)
    "max_seconds": 300,            # stop after this much video (keeps tests quick)
    "kp_conf": 0.3,                # ignore keypoints below this confidence
    "ankle_conf": 0.5,             # ...but knees and ankles need this much (the model guesses hidden legs at 0.3-0.5)
    "smooth": 0,                   # 1 = light smoothing of keypoints (reduces jitter, weakens shake detection)

    # --- Adult / child roles ---
    "role_mode": "staged",         # "staged" = shorter is the child, allowing for distance when seen whole
                                   # "real" = compare body size with others at the same distance (real classrooms)
    "adult_size": 1.2,             # real mode: ADULT if body is 1.2x the typical person at that spot
    "child_ratio": 0.75,           # staged mode: CHILD if height < 75% of the tallest person
    "staff_colour_tol": 30.0,      # if a staff uniform colour is set: how close a shirt must be to count as staff
    "min_track_seconds": 0.5,      # ignore tracks shorter than this (flicker)

    # --- What to look for (leave a type out to switch it off; see DETECTIONS) ---
    "detect": ["strike", "push", "yank", "shake", "climb", "facedown"],

    # --- Interaction ---
    "contact_margin": 0.35,       # wrist counts as touching a child if within 0.35 shoulder-widths of the child's box

    # --- Strike (hit / slap) ---
    "strike_speed": 8.0,           # wrist speed in shoulder-widths per second
    "stop_window": 0.3,            # seconds after the peak to look for a sudden stop
    "stop_drop": 0.6,              # speed must fall by 60% within stop_window

    "strike_margin": 1.0,          # wrist must get within 1 shoulder-width of the child's head or body
    "strike_travel": 1.0,          # wind-up: hand must travel this many shoulder widths first (filters pats)
    "wind_window": 0.4,            # seconds before the peak in which that travel is measured
    "hand_meet": 0.5,              # hands this close (shoulder widths) at the stop = high five / hand game

    # --- Push / yank (slower than a strike; confirmed by the child being jolted) ---
    "push_speed": 4.0,             # wrist speed towards the child, shoulder-widths per second
    "yank_speed": 3.0,             # wrist speed away from the child while holding them

    # --- Child reaction (push / yank) ---
    "disp_window": 0.5,            # seconds after contact
    "disp_speed": 1.2,             # child moves faster than 1.2 body-heights per second

    # --- Shake ---
    "shake_window": 1.5,
    "shake_min_hz": 2.0,
    "shake_max_hz": 7.0,
    "shake_amp": 0.03,             # oscillation size relative to child height
    "shake_contact_frac": 0.6,     # adult must be touching the child for 60% of the window

    # --- Child to child ---
    "child_child": 1,              # 1 = also check one child's movements towards another child
    "child_child_factor": 2.0,     # a child's movements must be 2x stronger than an adult's to be flagged

    # --- Standing on furniture (only inside zones marked for that video) ---
    "climb_seconds": 0.7,          # feet must stay on the marked surface this long

    # --- Alerts ---
    "telegram_alerts": 1,          # 1 = ask for a floater on Telegram when high-risk alerts pile up (see telegram.py)
    "alert_threshold": 60,         # risk score (0-100) that creates an event
    "merge_gap": 1.0,              # merge alerts for the same two people closer than this many seconds
    "max_event_seconds": 10.0,     # split contact events longer than this, so each is a short clip

    # --- Live view ---
    "zone_hold": 0.5,              # a person must stay this many seconds in a new zone before it counts
    "forget_seconds": 2.0,         # forget a tracked person after this long unseen
    "point_smooth": 0.6,           # zone is decided from the median position over this many seconds
    "zone_margin": 0.03,           # stay in the current zone while within this share of the picture of its edge
    "role_min_frames": 10,         # whole-body frames needed before a person is called adult or child ("unsure" until then)
    "role_margin": 0.07,           # once decided, the role only changes when this far past child_ratio on the other side
    "crowd_hold": 2.0,             # a zone with a people limit alerts once it has been over it for this many seconds
    "live_roles": "tagged",        # "tagged": everyone is a child unless tagged as teacher; "auto": guess from body size
    "tracker": "botsort_reid.yaml",  # tracker settings: a file in meerkat/ (BoT-SORT, long buffer, re-ID) or an
                                   # ultralytics one such as "bytetrack.yaml" (the old tracker; IDs switch more)

    # --- Where people stand when their ankles are hidden (see live.estimate_feet) ---
    "feet_memory": 10.0,           # reuse the last seen feet position for this many seconds
    "zone_hold_weak": 2.0,         # an estimated position must hold this long before it moves someone to a new zone
    "shin_ratio": 0.8,             # feet are about this many torso lengths below the knees
    "hip_drop": 1.5,               # ...and this many below the hips when standing (try ~1.0 for a seated room)
    "box_complete": 0.85,          # trust the box bottom only if the box is at least this share of the usual height
    "body_min": 0.15,              # estimate outside every zone: use the zone the leg line mostly crosses (>= this share)

    # --- Live behaviour checks (see behaviour.py) ---
    "facedown_seconds": 5.0,       # lying with no face seen this long = "possible face down - review"
    "face_conf": 0.5,              # nose or eyes seen with this confidence = face visible

    # --- Privacy (see privacy.py) ---
    "blur_faces": 1,               # pixelate every detected person's head on the video and pictures (0 = off)
    "blur_pad": 1.0,               # make the blurred head area this much bigger (try 1.3 if hair or chins show)
    "blur_box_top": 0.25,          # no face or shoulders seen: blur this top share of the person's box
    "blur_hold": 1.0,              # keep blurring where a head was for this many seconds after the person is missed
    "blur_snap_conf": 0.15,        # still pictures (room snapshots): look harder for people, since a missed one is
    "blur_snap_imgsz": 1280,       # ...not blurred; on the sample classroom this found 21 people instead of 9

    # --- Output ---
    "render_width": 960,
}

# The types "detect" can switch on or off, with their labels. Face down is only checked in Live view.
DETECTIONS = {"strike": "Strike", "push": "Push", "yank": "Yank", "shake": "Shake", "climb": "Climbing",
              "facedown": "Face down"}


def hosted():
    """True in the online demo (cloud.py), where visitors share a server and there is no camera."""
    return os.environ.get("MEERKAT_HOSTED") == "1"
