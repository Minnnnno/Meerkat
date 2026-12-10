"""Live view's zone logic over saved detections, for the replay site.

replay/build.py runs it on this computer for each room as saved, and the website runs this same file in the
browser (Pyodide, see worker.js) after a visitor edits zones or tags a teacher. So it must not need OpenCV or the
pose model: only numpy and the parts of meerkat/ that work out zones, alerts and panels.
"""
import json
import sys
import types
from datetime import datetime

try:
    import cv2  # noqa: F401
except ImportError:                      # in the browser: meerkat.live imports it, but nothing used here calls it
    sys.modules["cv2"] = types.ModuleType("cv2")

from meerkat import live_ui as ui, wrist
from meerkat.config import DEFAULTS
from meerkat.live_session import LiveSession
from meerkat.render import FEET_TAG, role_tag
from meerkat.rooms import ZONE_KINDS, alert_settings, clean_zones, coverage, find_overlaps

SOURCE = "Recorded clip"


def zone_check(zones):
    """As dashboard/camera.zone_check: the zones cleaned, plus what's wrong with them."""
    clean = clean_zones(zones or [])
    names = [z["name"] for z in clean]
    return {"zones": clean, "overlaps": [list(p) for p in find_overlaps(clean)], "coverage": coverage(clean),
            "dupes": sorted({n for n in names if names.count(n) > 1})}


def zone_styles(zones):
    """How render.draw_room_zones labels each zone, for the page to draw them over the video."""
    out = []
    for z in zones:
        s = alert_settings(z)
        notes = (["no standing"] if z.get("no_standing") else []) + (
            [] if s["kind"] == "normal" else [ZONE_KINDS[s["kind"]].lower()])
        if s["max_people"] is not None:
            notes.append(f"max {s['max_people']}")
        out.append({"name": z["name"], "points": z["points"], "kind": s["kind"],
                    "furniture": bool(z.get("no_standing")),
                    "label": z["name"] + (f" ({', '.join(notes)})" if notes else "")})
    return out


def _idle(room, zones):
    return {"panels": {"status": ui.status_html(room["name"], SOURCE, None, running=False),
                       "banner": ui.banner_html([]), "tiles": ui.tiles_html([]),
                       "zones": ui.zone_cards_html([], zones, set()), "alerts": ui.alerts_html([]),
                       "people": ui.people_html([], None)},
            "busy": False, "wrist": {"zones": [], "cards": []}}


def _index(item, items, seen):
    key = json.dumps(item, sort_keys=True)
    if key not in seen:
        seen[key] = len(items)
        items.append(item)
    return seen[key]


def compute(clip, room, tags, behaviour=False):
    """clip: {"fps", "width", "height", "frames": [detections of frame 0, 1, ...]}; room: {"name", "zones",
    "role_ref"}; tags: {track id: "adult" / "child"}. Returns everything the page shows at each moment.
    behaviour=True adds the movement and face-down checks (Live view's "Flag these"). Off by default here: none of
    the demo clips has any hitting, and the checks misfire on children getting up or reaching quickly."""
    zones = clean_zones(room.get("zones") or [])
    room = {**room, "zones": zones}
    cfg = dict(DEFAULTS)
    if not behaviour:                                    # climbing onto furniture is a zone rule, not one of these
        cfg["detect"] = ["climb"]
    sess = LiveSession(room, SOURCE, cfg=cfg)
    for pid, role in (tags or {}).items():
        sess.tag(int(pid), role)
    fps, w, h = clip["fps"], clip["width"], clip["height"]
    wall0 = datetime.now().replace(hour=10, minute=15, second=0, microsecond=0).timestamp()
    sess.status, sess.fps, sess.wall0 = "running", round(fps, 1), wall0

    states, state_ids, samples = [], {}, []
    drawings, drawing_ids, frames, notices = [], {}, [], []
    for k, found in enumerate(clip["frames"]):
        t = k / fps
        people = sess.tracker.update([dict(p) for p in found], t, w, h)
        active, new = sess.alerts.update(people, t, wall=wall0 + t,
                                         events=sess.behaviour.update(people, t, w, h))
        sess.people, sess.active = people, active
        for a in new:
            title, body, _tag = ui.notify_message(a)
            notices.append({"t": round(t, 3), "title": title, "body": body})
        st = sess.state()
        wrist.publish(active)
        shown = {"panels": st["panels"], "busy": st["teacher_busy"],
                 "wrist": {"zones": list(wrist._state["zones"]), "cards": list(wrist._state["cards"])}}
        i = _index(shown, states, state_ids)
        if not samples or samples[-1][1] != i:
            samples.append([round(t, 3), i])

        drawn = []
        for p in people:
            if not p.get("known", True):
                where = "zone unclear"
            else:
                where = (p["zone"] or "outside zones") + ("" if p.get("sure", True) else "?")
            point = p.get("point")
            drawn.append({"id": p["id"], "role": p["role"], "label": f"{role_tag(p)} {p['id']} - {where}",
                          "zone": p["zone"], "busy": bool(p.get("busy")), "sure": bool(p.get("sure")),
                          "point": [round(float(point[0]), 3), round(float(point[1]), 3)] if point else None,
                          "feet": FEET_TAG.get(p.get("source"), "?")})
        frames.append(_index({"people": drawn, "alerting": sorted({a["zone"] for a in active})},
                             drawings, drawing_ids))

    return {"room": room["name"], "tags": {str(k): v for k, v in sorted(sess.tracker.tags.items())},
            "zones": zone_styles(zones), "idle": _idle(room, zones), "states": states, "samples": samples,
            "drawings": drawings, "frames": frames, "notices": notices,
            "log": [{"kind": a["kind"], "zone": a["zone"], "start": round(a["start"], 2),
                     "end": None if a["end"] is None else round(a["end"], 2)} for a in sess.alerts.log]}


def idle(room):
    """The panels and zone outlines of a room that isn't playing."""
    zones = clean_zones(room.get("zones") or [])
    return {"zones": zone_styles(zones), "idle": _idle(room, zones)}
