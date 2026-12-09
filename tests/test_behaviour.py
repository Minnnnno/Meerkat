"""Live behaviour alerts: movement rules on a rolling window, face down, leaving a zone."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle import live_ui as ui  # noqa: E402
from safecradle import wrist  # noqa: E402
from safecradle.behaviour import Behaviour  # noqa: E402
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.live import ZoneAlerts  # noqa: E402
from safecradle.rooms import clean_zones  # noqa: E402
from tests.test_analyze import DT, scenario_gentle_pats, scenario_strike  # noqa: E402


def feed(raw):
    behaviour, seen = Behaviour(dict(DEFAULTS)), []
    for k, f in enumerate(raw["frames"]):
        people = [{**p, "role": "adult" if p["id"] == 1 else "child", "zone": "Mat"} for p in f["people"]]
        seen += behaviour.update(people, k * DT, 1280, 720)
    return seen


def test_hit_seen_live_and_pats_are_not():
    assert any(e["kind"] in ("strike", "push") and e["id"] == 2 and e["actor"] == 1 for e in feed(scenario_strike()))
    assert feed(scenario_gentle_pats()) == []


def lying(face_conf):
    kp = [[0, 0, 0.0] for _ in range(17)]
    for i, x in ((0, 90), (1, 85), (2, 85)):
        kp[i] = [x, 500, face_conf]
    kp[5], kp[6], kp[11], kp[12] = [130, 490, .9], [130, 510, .9], [260, 495, .9], [260, 505, .9]
    return {"id": 3, "box": [60, 470, 380, 530], "kp": kp, "role": "child", "zone": "Mat"}


def run_lying(face_conf):
    behaviour, seen = Behaviour(dict(DEFAULTS)), []
    for n in range(70):
        seen += behaviour.update([lying(face_conf)], n * 0.1, 1000, 1000)
    return seen


def test_face_down_after_a_while_only_without_a_face():
    assert run_lying(0.0)[0]["kind"] == "facedown"
    assert run_lying(0.9) == []                                   # lying on their back


def test_event_reaches_banner_and_wristband():
    alerts = ZoneAlerts([])
    person = {"id": 3, "role": "child", "zone": None, "seconds": 0}
    active, new = alerts.update([person], 1.0, events=[{"kind": "strike", "id": 3, "zone": None}])
    assert "possible strike - review" in ui.banner_html(active) and ui.notify_message(new[0])
    assert wrist.message(active[0]) == "Possible strike"
    assert alerts.update([person], 5.0)[0] and not alerts.update([person], 8.0)[0]


def test_leaving_a_keep_inside_zone():
    zones = clean_zones([{"name": "Play area", "kind": "keep_in", "points": [[0, 0], [1, 0], [1, 1]]}])
    alerts = ZoneAlerts(zones)
    child = lambda zone: [{"id": 3, "role": "child", "zone": zone, "seconds": 1}]
    assert alerts.update(child(None), 0)[0] == []                 # never inside: nothing to leave
    assert alerts.update(child("Play area"), 1)[0] == []
    active, new = alerts.update(child(None), 2)
    assert new[0]["kind"] == "left" and wrist.message(active[0]) == "Left Play area"
    assert "left" in ui.banner_html(active)
    assert alerts.update(child("Play area"), 3)[0] == []          # back inside
