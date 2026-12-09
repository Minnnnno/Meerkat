"""Zone alerts for a recorded clip: the same rules as Live view's ZoneAlerts, applied to the whole recording.

Out of bounds (someone is in the zone), Watch (stays longer than the wait, shorter while a teacher is busy in a
Task area) and Keep inside (a child who was in the zone has moved out of it). Each alert becomes an event for the
review list. Pure Python apart from numpy: where(pid, k) -> (zone, sure) is given by analyze.py.
"""
import numpy as np

from .rooms import alert_settings

SAMPLE_EVERY = 0.2    # seconds between position checks: positions are not needed at every frame
END_GRACE = 2.0       # an alert ends once the person has been out of the zone (or unseen) this long
NONE = object()          # no zone being waited for (a plain None means "outside every zone")
ZONE_EVENTS = ("out_of_bounds", "watch", "left")


def _counts(role, s):
    return role != "ignored" and (s["alert_for"] == "anyone" or role in ("child", "unknown"))


def _timelines(pids, ks, t, tracks, where, hold):
    """pid -> {k: zone the person counts as being in} at the sample frames where they are seen. A new zone only
    counts once held for `hold` seconds; a position that cannot be told keeps the last zone."""
    out = {}
    for pid in pids:
        present, seq, cur, started, cand, since = tracks[pid]["present"], {}, None, False, NONE, None
        for k in ks:
            if not present[k]:
                continue
            zone, sure = where(pid, k)
            if zone is None and not sure:                    # feet hidden and nowhere to place them
                if started:
                    seq[k] = cur
                continue
            if not started:
                cur, started = zone, True
            elif zone != cur:
                if cand != zone:
                    cand, since = zone, t[k]
                if t[k] - since >= hold:
                    cur, cand = zone, NONE
            else:
                cand = NONE
            seq[k] = cur
        out[pid] = seq
    return out


def zone_events(t, tracks, roles, cfg, room_zones, where, frames):
    """Events for every Out of bounds / Watch / Keep inside zone in room_zones, as analyze() events with
    type "out_of_bounds", "watch" or "left", "target" None, and for Watch "cue_after" and "teacher_busy"."""
    settings = {z["name"]: alert_settings(z) for z in room_zones or []}
    rules = {n: s for n, s in settings.items() if s["kind"] in ("out_of_bounds", "watch", "keep_in")}
    if not rules or len(t) < 2:
        return []
    task = {n for n, s in settings.items() if s["kind"] == "task"}
    dt = float(np.median(np.diff(t)))
    ks = list(range(0, len(t), max(1, round(SAMPLE_EVERY / dt))))
    pids = [p for p, r in roles.items() if r["role"] != "ignored"]
    zones = _timelines(pids, ks, t, tracks, where, cfg["zone_hold"])

    busy, seen_busy = {}, None                               # teacher busy: every adult in view is in a Task area
    for k in ks:
        adults = [zones[p][k] for p in pids if roles[p]["role"] == "adult" and k in zones[p]]
        if adults and all(z in task for z in adults):
            seen_busy = t[k]
        busy[k] = bool(adults and all(z in task for z in adults)) or (
            not adults and seen_busy is not None and t[k] - seen_busy <= END_GRACE)

    out = []

    def add(kind, pid, zone, start_k, end_t, **extra):
        out.append({"id": 0, "start": round(float(t[start_k]), 2), "end": round(float(end_t), 2),
                    "peak_t": round(float(t[start_k]), 2), "risk": 70.0, "type": kind, "actor": pid, "target": None,
                    "frame": int(frames[start_k]["i"]), "zone": zone, "zone_sure": True, **extra})

    for pid in pids:
        seq = zones[pid]
        for name, s in rules.items():
            if not _counts(roles[pid]["role"], s):
                continue
            kind = s["kind"]
            if kind == "keep_in":
                was_in, left = False, None                   # left: (k of first sample outside, last seen outside)
                for k, z in seq.items():
                    if z == name:
                        if left:
                            add("left", pid, name, left[0], left[1])
                            left = None
                        was_in = True
                    elif was_in:
                        left = (left[0] if left else k, t[k])
                if left:                                     # never came back (or left the picture)
                    add("left", pid, name, left[0], left[1])
                continue
            since = last = fired = None                      # fired: (k, extra) once the alert has started
            for k, z in seq.items():
                if z == name:
                    since = t[k] if since is None else since
                    last = t[k]
                    if fired is None:
                        if kind == "out_of_bounds":
                            fired = (k, {})
                        else:
                            wait = min(s["busy_seconds"], s["watch_seconds"]) if busy[k] else s["watch_seconds"]
                            if t[k] - since >= wait:
                                fired = (k, {"cue_after": wait, "teacher_busy": busy[k]})
                elif since is not None and t[k] - last > END_GRACE:
                    if fired:
                        add(kind, pid, name, fired[0], last, **fired[1])
                    since = last = fired = None
            if fired:
                add(kind, pid, name, fired[0], last, **fired[1])
    return out
