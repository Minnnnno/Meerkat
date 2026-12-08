"""Send cues from the camera side (live view) to the Meerkat dashboard.

Standard library only. Copy this file or import it from the repo root:

    from dashboard.cue_client import cue_start, cue_clear

    # child entered a watch zone while the teacher is busy
    cid = cue_start("k1", "door", busy_reason="at the changing table")
    ...
    # child left the zone, or an adult reached it
    cue_clear(cid, "child moved away")        # or "adult arrived"

Rooms and zones can be given by id ("k1", "door") or by the names drawn in Room setup
("Kindergarten 1", "Main door"); unknown zone names are added to the room automatically. If the dashboard is not running,
these calls print a warning and return None instead of crashing the live view.
"""
import json
import urllib.request

DASHBOARD = "http://127.0.0.1:8780"


def _post(path, payload, timeout=1.5):
    req = urllib.request.Request(DASHBOARD + path, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except OSError as e:
        print(f"[meerkat] dashboard not reachable at {DASHBOARD}: {e}")
        return None


def cue_start(room, zone, busy_reason=None, teacher_busy=True, tier=2, cue_id=None):
    """Tell the dashboard a cue started. Returns the cue id (or None if the dashboard is down)."""
    r = _post("/api/cues/start", {"room": room, "zone": zone, "busy_reason": busy_reason,
                                  "teacher_busy": teacher_busy, "tier": tier, "id": cue_id})
    return r and r.get("id")


def cue_clear(cue_id, cleared_by="child moved away"):
    """Tell the dashboard the cue ended."""
    if cue_id:
        _post(f"/api/cues/{cue_id}/clear", {"cleared_by": cleared_by})


def zone_wait_seconds(room):
    """How long each zone should wait before buzzing, after teachers' feedback. {zone_id: seconds}"""
    try:
        with urllib.request.urlopen(f"{DASHBOARD}/api/zone_settings?room={room}", timeout=1.5) as r:
            return {z["zone"]: z["wait_s"] for z in json.loads(r.read().decode("utf-8"))}
    except OSError:
        return {}
