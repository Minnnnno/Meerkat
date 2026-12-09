"""Teacher busy (Task area), busy-aware Watch timing and the wrist mockup."""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle import live_ui as ui  # noqa: E402
from safecradle import wrist  # noqa: E402
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.live import ZoneAlerts, ZoneTracker  # noqa: E402
from safecradle.rooms import alert_settings, clean_zones  # noqa: E402

BOX = [[0.0, 0.0], [0.2, 0.0], [0.2, 0.2], [0.0, 0.2]]
ZONES = clean_zones([
    {"name": "Door", "kind": "watch", "watch_seconds": 10, "busy_seconds": 3, "points": BOX},
    {"name": "Mat", "kind": "task", "points": [[0.5, 0.5], [0.9, 0.5], [0.9, 0.9], [0.5, 0.9]]},
])


def child(seconds):
    return {"id": 3, "role": "child", "tagged": False, "busy": False, "zone": "Door", "seconds": seconds}


def teacher(busy):
    return {"id": 1, "role": "adult", "tagged": True, "busy": busy, "zone": "Mat" if busy else None, "seconds": 0}


def test_settings_survive_saving():
    door, mat = ZONES
    assert (door["watch_seconds"], door["busy_seconds"], mat["kind"]) == (10, 3, "task")
    assert alert_settings({"kind": "watch"})["busy_seconds"] == 3


def test_busy_teacher_gets_the_short_wait():
    alerts = ZoneAlerts(ZONES)
    assert alerts.update([child(2), teacher(True)], 2)[1] == []
    new = alerts.update([child(3), teacher(True)], 3)[1]
    assert len(new) == 1 and ui.cue_note(new[0]) == "cued after 3 s, teacher busy"


def test_free_teacher_gets_the_long_wait():
    alerts = ZoneAlerts(ZONES)
    assert alerts.update([child(9), teacher(False)], 9)[1] == []
    new = alerts.update([child(10), teacher(False)], 10)[1]
    assert len(new) == 1 and ui.cue_note(new[0]) == "cued after 10 s, teacher free"


def test_cue_stays_when_teacher_becomes_free():
    alerts = ZoneAlerts(ZONES)
    alerts.update([child(3), teacher(True)], 3)
    active, _ = alerts.update([child(7), teacher(False)], 7)
    assert len(active) == 1 and active[0]["end"] is None


def test_teacher_briefly_missed_stays_busy():
    alerts = ZoneAlerts(ZONES)
    alerts.update([teacher(True)], 0)
    alerts.update([], 1)
    assert alerts.teacher_busy
    alerts.update([], 5)
    assert not alerts.teacher_busy


def test_task_area_itself_never_alerts():
    alerts = ZoneAlerts(ZONES)
    in_mat = {**child(60), "zone": "Mat"}
    assert alerts.update([in_mat], 60)[0] == []


def test_tracker_marks_only_the_tagged_teacher_in_a_task_area():
    tracker = ZoneTracker(ZONES, dict(DEFAULTS, live_roles="tagged"))
    kp = [[0, 0, 0.0] for _ in range(17)]
    kp[15], kp[16] = [690, 700, 0.9], [710, 700, 0.9]                 # feet at (0.7, 0.7): on the mat
    person = {"id": 1, "box": [650, 300, 750, 700], "kp": kp}
    assert tracker.update([person], 0.0, 1000, 1000)[0]["busy"] is False   # not tagged yet
    tracker.tag(1)
    out = tracker.update([person], 0.1, 1000, 1000)[0]
    assert out["busy"] is True and "Busy" in ui.people_html([out], 0.0)


def test_wrist_page_shows_zone_names_only():
    url = wrist.serve(port=0)
    wrist.publish([{"zone": "Door", "start": 1.0, "id": 3, "role": "child"}])
    assert json.loads(urllib.request.urlopen(url + "/state").read()) == {
        "zones": ["Door"], "cards": [{"title": "Door", "detail": ""}]}
    assert b"Meerkat" in urllib.request.urlopen(url).read()
    assert urllib.request.urlopen(url + "/app/static/fonts/inter-600-normal.woff2").read()[:4] == b"wOF2"
    wrist.publish([])
    assert json.loads(urllib.request.urlopen(url + "/state").read()) == {"zones": [], "cards": []}


def test_watch_face_shows_where_then_what():
    assert wrist.card({"zone": "Shelf 1", "kind": "climb"}) == {"title": "Shelf 1", "detail": "Possible climbing"}
    assert wrist.card({"zone": "outside zones", "kind": "push"}) == {"title": "Check now", "detail": "Possible push"}
    assert wrist.card({"zone": "Slide", "kind": "crowd", "count": 4, "limit": 3})["detail"] == "Too many: 4 / 3"
    assert wrist.card({"zone": "Store room", "kind": "out_of_bounds"})["detail"] == "Out of bounds"


def test_watch_for_a_recording_skips_events_marked_looks_fine():
    events = [{"id": 1, "type": "strike", "start": 3.0, "end": 3.2, "zone": "Mat"},
              {"id": 2, "type": "out_of_bounds", "start": 8.0, "end": 9.0, "zone": "Door"}]
    assert [i["text"] for i in wrist.items(events)] == ["Possible strike - Mat", "Door"]
    assert [i["text"] for i in wrist.items(events, dismissed={1})] == ["Door"]
    assert wrist.items(events)[0]["end"] == 7.0        # a brief event stays up for SHOW_FOR seconds
