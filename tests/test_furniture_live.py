"""Live "standing on furniture" alerts: a "No standing" outline (table top) alerts once someone's seen ankles have
stayed inside it for climb_seconds, as the offline review flags climbing."""
from safecradle import live_ui as ui
from safecradle.config import DEFAULTS
from safecradle.live import ZoneAlerts, ZoneTracker

W = H = 100
ZONES = [{"id": "f", "name": "Floor", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]},
         {"id": "t", "name": "Table 1", "no_standing": True, "points": [[0.6, 0.2], [0.9, 0.2], [0.9, 0.5], [0.6, 0.5]]}]


def person(pid, x, y, ankles=True, height=40):
    kp = [[0.0, 0.0, 0.0] for _ in range(17)]
    if ankles:
        kp[15], kp[16] = [x - 2, y, 0.9], [x + 2, y, 0.9]
    return {"id": pid, "box": [x - 5, y - height, x + 5, y], "kp": kp}


def run(frames, fps=10, climb_seconds=0.7, tags=None):
    tracker, alerts = ZoneTracker(ZONES, dict(DEFAULTS)), ZoneAlerts(ZONES, climb_seconds=climb_seconds)
    for pid, role in (tags or {}).items():
        tracker.tag(pid, role)
    out = []
    for k, dets in enumerate(frames):
        t = k / fps
        people = tracker.update(dets, t, W, H)
        active, new = alerts.update(people, t, wall=1000 + t)
        out.append((people, active, new))
    return out, alerts


def test_tracker_marks_ankles_on_the_table():
    out, _ = run([[person(1, 75, 40)], [person(2, 30, 80)], [person(3, 75, 40, ankles=False)]])
    assert out[0][0][0]["furniture"] == "Table 1"
    assert out[1][0][0]["furniture"] is None                     # on the floor
    assert out[2][0][0]["furniture"] is None                     # ankles not seen: never a guess


def test_standing_on_the_table_alerts_after_climb_seconds_and_ends():
    frames = [[person(1, 75, 40)]] * 12 + [[person(1, 30, 80)]] * 40
    out, alerts = run(frames)
    first = next(k for k, (_, _, new) in enumerate(out) if new)
    assert first == 7                                            # on it for 0.7 s at 10 fps
    a = out[first][2][0]
    assert a["kind"] == "climb" and a["zone"] == "Table 1" and a["id"] == 1 and a["start"] == 0.0
    assert out[-1][1] == [] and alerts.log[0]["end"] is not None # off the table: it ends after end_grace
    assert len(alerts.log) == 1


def test_a_brief_step_up_does_not_alert_and_a_missed_ankle_does_not_restart():
    out, _ = run([[person(1, 75, 40)]] * 4 + [[person(1, 30, 80)]] * 10)
    assert not any(new for _, _, new in out)                     # 0.4 s on the table
    frames = [[person(1, 75, 40)]] * 4 + [[person(1, 75, 40, ankles=False)]] * 2 + [[person(1, 75, 40)]] * 4
    out, _ = run(frames)
    assert any(new for _, _, new in out)                         # a 0.2 s gap keeps the clock running


def test_the_tagged_teacher_on_the_table_does_not_alert():
    out, _ = run([[person(1, 75, 40)]] * 15, tags={1: "adult"})
    assert not any(new for _, _, new in out)


def test_alert_wording():
    a = {"id": 1, "role": "child", "zone": "Table 1", "kind": "climb", "start": 0.0, "end": None, "wall": 1000.0}
    assert ui.kind_note(a) == "standing on furniture"
    title, body, _ = ui.notify_message(a)
    assert title == "Meerkat: Standing on furniture" and body == "Child 1 on Table 1"
    assert "on <b>Table 1</b>" in ui.banner_html([a])
