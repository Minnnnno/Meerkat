"""Zone alerts on a recorded clip: out of bounds, watch (busy-aware) and keep inside."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle import live_ui as ui  # noqa: E402
from safecradle.analyze import analyze  # noqa: E402
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.rooms import clean_zones  # noqa: E402
from tests.test_analyze import ADULT, DT, make, person  # noqa: E402


def box(x1, x2):
    return [[x1, 0.5], [x2, 0.5], [x2, 0.95], [x1, 0.95]]


DOOR = {"id": "d", "name": "Door", "kind": "watch", "watch_seconds": 10, "busy_seconds": 3, "points": box(0.7, 1.0)}
MAT = {"id": "m", "name": "Mat", "kind": "task", "points": box(0.1, 0.35)}
PLAY = {"id": "p", "name": "Play area", "kind": "keep_in", "points": box(0.38, 0.65)}


def clip(zones, seconds, adult_x=300, child_x=lambda t: 1000 if t > 1.0 else 520):
    """An adult standing at adult_x and a child who walks to the right (towards the door) at 1 s."""
    def fn(k, t):
        return [person(1, adult_x, ADULT["y"], ADULT["h"]), person(2, child_x(t), 400, 200)]
    result = analyze(make(int(seconds / DT), fn), dict(DEFAULTS), room_zones=clean_zones(zones))
    return result, [e for e in result["events"] if e["type"] in ("out_of_bounds", "watch", "left")]


def test_out_of_bounds_alerts_as_soon_as_a_child_is_in_it():
    _, events = clip([{**DOOR, "kind": "out_of_bounds"}], 6)
    assert [(e["type"], e["zone"], e["actor"]) for e in events] == [("out_of_bounds", "Door", 2)]
    assert 1.0 <= events[0]["start"] <= 2.5


def test_adult_in_a_children_only_zone_is_ignored():
    _, events = clip([{**DOOR, "kind": "out_of_bounds"}], 6, adult_x=1000)
    assert [e["actor"] for e in events] == [2]


def test_watch_waits_3_s_when_teacher_busy_and_10_s_when_free():
    _, busy = clip([DOOR, MAT], 9)                       # adult stands on the mat: busy
    assert [e["type"] for e in busy] == ["watch"] and busy[0]["teacher_busy"] and busy[0]["cue_after"] == 3
    assert 3.5 <= busy[0]["start"] <= 5.5
    _, free = clip([DOOR, MAT], 9, adult_x=640)          # adult off the mat: free, so not yet at 9 s
    assert free == []
    result, free = clip([DOOR, MAT], 14, adult_x=640)
    assert free[0]["cue_after"] == 10 and not free[0]["teacher_busy"] and 10.5 <= free[0]["start"] <= 12.5
    assert ui.cue_note(free[0]) == "cued after 10 s, teacher free"
    assert "Watch: stayed" in ui.event_head_html(free[0], result["roles"], True, 60)


def test_watch_not_alerted_if_child_leaves_before_the_wait():
    _, events = clip([DOOR], 14, child_x=lambda t: 1000 if 1.0 < t < 6.0 else 520)
    assert events == []


def test_leaving_a_keep_inside_zone():
    _, events = clip([PLAY], 6)
    assert [(e["type"], e["zone"], e["actor"]) for e in events] == [("left", "Play area", 2)]
    assert events[0]["start"] >= 1.0
    _, never_left = clip([PLAY], 6, child_x=lambda t: 520)
    assert never_left == []


def test_no_zone_kinds_means_no_zone_events():
    _, events = clip([{**DOOR, "kind": "normal"}], 6)
    assert events == []
