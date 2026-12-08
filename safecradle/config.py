"""Default settings. Every value can be changed from the app sidebar or the CLI."""

DEFAULTS = {
    # --- Pose model ---
    "model": "yolov8n-pose.pt",   # yolov8s-pose.pt is more accurate but slower
    "conf": 0.35,                  # person detection confidence
    "imgsz": 640,
    "frame_stride": 1,             # analyse every Nth frame (2 = twice as fast, but misses quick strikes)
    "max_seconds": 300,            # stop after this much video (keeps tests quick)
    "kp_conf": 0.3,                # ignore keypoints below this confidence
    "smooth": 0,                   # 1 = light smoothing of keypoints (reduces jitter, weakens shake detection)

    # --- Adult / child roles ---
    "role_mode": "staged",         # "staged" = shorter on screen is the child (teammate sitting or kneeling)
                                   # "real" = compare body size with others at the same distance (real classrooms)
    "adult_size": 1.2,             # real mode: ADULT if body is 1.2x the typical person at that spot
    "child_ratio": 0.75,           # staged mode: CHILD if height < 75% of the tallest person
    "min_track_seconds": 0.5,      # ignore tracks shorter than this (flicker)

    # --- Interaction ---
    "contact_margin": 0.35,        # wrist counts as touching a child if within 0.35 shoulder-widths of the child's box

    # --- Strike (hit / slap) ---
    "strike_speed": 8.0,           # wrist speed in shoulder-widths per second
    "stop_window": 0.3,            # seconds after the peak to look for a sudden stop
    "stop_drop": 0.6,              # speed must fall by 60% within stop_window

    "strike_margin": 1.0,          # wrist must get within 1 shoulder-width of the child's head or body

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
    "alert_threshold": 60,         # risk score (0-100) that creates an event
    "merge_gap": 1.0,              # merge alerts for the same two people closer than this many seconds
    "max_event_seconds": 10.0,     # split contact events longer than this, so each is a short clip

    # --- Output ---
    "render_width": 960,
}
