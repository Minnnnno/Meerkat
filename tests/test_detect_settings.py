"""The "What to flag" / "Flag these" settings (cfg["detect"]): a type left out is never flagged."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle.analyze import analyze  # noqa: E402
from safecradle.behaviour import Behaviour  # noqa: E402
from safecradle.config import DEFAULTS, DETECTIONS  # noqa: E402
from tests.test_analyze import DT, TABLE, scenario_child_at_height, scenario_shake, scenario_strike  # noqa: E402
from tests.test_behaviour import lying  # noqa: E402
from safecradle.live import ZoneAlerts, ZoneTracker  # noqa: E402
from tests.test_furniture_live import ZONES, person  # noqa: E402


def without(*kinds):
    return {**DEFAULTS, "detect": [k for k in DETECTIONS if k not in kinds]}


def test_everything_is_looked_for_by_default():
    assert DEFAULTS["detect"] == list(DETECTIONS)


def test_strike_and_push_switched_off():
    on = analyze(scenario_strike(), dict(DEFAULTS))
    assert {e["type"] for e in on["events"]} & {"strike", "push"}
    off = analyze(scenario_strike(), without("strike", "push"))
    assert not {e["type"] for e in off["events"]} & {"strike", "push"}, off["events"]
    assert not {"strike", "push"} & set(off["type"])                  # nor on the risk line


def test_shake_switched_off():
    assert not any(e["type"] == "shake" for e in analyze(scenario_shake(), without("shake"))["events"])


def test_climbing_switched_off():
    raw = scenario_child_at_height(330)                              # standing on the table top
    assert analyze(raw, dict(DEFAULTS), zones=TABLE)["events"]
    assert analyze(raw, without("climb"), zones=TABLE)["events"] == []


def test_live_movements_and_face_down_follow_the_setting_while_running():
    cfg, seen = dict(DEFAULTS), []
    behaviour = Behaviour(cfg)
    cfg["detect"] = [k for k in DETECTIONS if k not in ("strike", "push", "yank", "facedown")]
    for k, f in enumerate(scenario_strike()["frames"]):
        people = [{**p, "role": "adult" if p["id"] == 1 else "child", "zone": "Mat"} for p in f["people"]]
        seen += behaviour.update(people, k * DT, 1280, 720)
    for n in range(70):
        seen += behaviour.update([lying(0.0)], 10 + n * 0.1, 1000, 1000)
    assert not [e for e in seen if e["kind"] in ("strike", "push", "yank", "facedown")], seen


def test_live_climbing_switched_off():
    def climb_alerts(climb):
        tracker, alerts = ZoneTracker(ZONES, dict(DEFAULTS)), ZoneAlerts(ZONES)
        alerts.climb = climb                                         # what Live view sets from "Flag these"
        for k in range(12):                                          # on the table for 1.2 s
            alerts.update(tracker.update([person(1, 75, 40)], k / 10, 100, 100), k / 10)
        return alerts.log
    assert climb_alerts(True) and climb_alerts(False) == []
