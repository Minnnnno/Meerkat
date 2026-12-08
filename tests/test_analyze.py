"""Synthetic tests for the detection rules (no YOLO needed).  Run: python -m pytest tests  or  python tests/test_analyze.py"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle.analyze import _events, analyze  # noqa: E402
from safecradle.config import DEFAULTS  # noqa: E402

FPS, STRIDE = 30, 2
DT = STRIDE / FPS


def person(pid, x, y, h, lw=None, rw=None):
    """Simple standing skeleton centred at hip (x, y) with height h."""
    kp = [[0, 0, 0.9] for _ in range(17)]
    def s(i, px, py): kp[i] = [px, py, 0.9]
    s(0, x, y - 0.42 * h)
    s(1, x - 0.02 * h, y - 0.44 * h); s(2, x + 0.02 * h, y - 0.44 * h)
    s(3, x - 0.04 * h, y - 0.43 * h); s(4, x + 0.04 * h, y - 0.43 * h)
    s(5, x - 0.12 * h, y - 0.3 * h); s(6, x + 0.12 * h, y - 0.3 * h)
    lw = lw or (x - 0.15 * h, y - 0.05 * h); rw = rw or (x + 0.15 * h, y - 0.05 * h)
    s(7, (x - 0.12 * h + lw[0]) / 2, (y - 0.3 * h + lw[1]) / 2)
    s(8, (x + 0.12 * h + rw[0]) / 2, (y - 0.3 * h + rw[1]) / 2)
    s(9, *lw); s(10, *rw)
    s(11, x - 0.08 * h, y); s(12, x + 0.08 * h, y)
    s(13, x - 0.08 * h, y + 0.25 * h); s(14, x + 0.08 * h, y + 0.25 * h)
    s(15, x - 0.08 * h, y + 0.48 * h); s(16, x + 0.08 * h, y + 0.48 * h)
    box = [x - 0.2 * h, y - 0.5 * h, x + 0.2 * h, y + 0.5 * h]
    return {"id": pid, "box": box, "kp": kp}


def make(n, fn):
    frames = []
    for k in range(n):
        frames.append({"i": k * STRIDE, "t": k * DT, "people": fn(k, k * DT)})
    return {"video": {"fps": FPS, "frames": n * STRIDE, "width": 1280, "height": 720}, "stride": STRIDE, "frames": frames}


ADULT = dict(x=300, y=300, h=400)   # box y 100..500
CHILD = dict(x=520, y=400, h=200)   # box x 480..560, y 300..500 -> ratio 0.5


def child_at(cx=520, cy=400):
    return person(2, cx, cy, CHILD["h"])


def scenario_still():
    return make(60, lambda k, t: [person(1, **ADULT), child_at()])


def scenario_slow_guiding():
    # right wrist drifts slowly to the child's shoulder and rests there
    def fn(k, t):
        x = 360 + min(t, 2.0) * 50          # 50 px/s ~ 0.5 shoulder widths / s
        return [person(1, **ADULT, rw=(x, 340)), child_at()]
    return make(60, fn)


def scenario_strike():
    def fn(k, t):
        if k < 20:
            rw = (380, 250)
        elif k < 23:                         # 3 fast samples towards child
            f = (k - 19) / 3
            rw = (380 + f * 95, 250 + f * 90)
        else:
            rw = (475, 340)                  # stops at the child
        cx = 520 + (min(max(k - 22, 0), 3) * 30)   # child jolts away
        return [person(1, **ADULT, rw=rw), child_at(cx)]
    return make(45, fn)


def scenario_shake():
    def fn(k, t):
        dx = 0.08 * CHILD["h"] * math.sin(2 * math.pi * 4 * t) if t > 1 else 0
        cx = 520 + dx
        return [person(1, **ADULT, rw=(cx - 40, 340)), child_at(cx)]
    return make(60, fn)


def scenario_child_child(step=60):
    # two children, one swinging hard at the other over 3 samples; the only adult is far away
    def fn(k, t):
        rw = (560 + min(max(k - 19, 0), 3) * step, 360)
        return [person(1, 100, 300, 400), person(3, 650, 400, 200, rw=rw), person(2, 760, 400, 200)]
    return make(45, fn)


def scenario_gentle_pats():
    # hand resting on child, patting up/down 3 times a second by ~15 px
    def fn(k, t):
        return [person(1, **ADULT, rw=(500, 340 + 7.5 * math.sin(2 * math.pi * 3 * t))), child_at()]
    return make(60, fn)


def scenario_push():
    # wrist drives fast into the child, child is shoved away and keeps moving
    def fn(k, t):
        if k < 20:
            rw = (400, 340)
        elif k < 24:
            rw = (400 + (k - 19) * 30, 340)
        else:
            rw = (520, 340)
        cx = 520 + max(0, min(k - 21, 6)) * 35
        return [person(1, **ADULT, rw=rw), child_at(cx)]
    return make(45, fn)


def test_gentle_pats_no_events():
    r = run(scenario_gentle_pats())
    assert r["events"] == [], (max(r["risk"]), r["events"])


def test_push_flagged():
    r = run(scenario_push())
    assert r["events"], max(r["risk"])


def run(raw):
    return analyze(raw, dict(DEFAULTS))


def test_roles():
    r = run(scenario_still())
    assert r["roles"]["1"]["role"] == "adult" and r["roles"]["2"]["role"] == "child"


def test_real_mode_finds_seated_adult():
    # children get bigger towards the camera; the adult (9) sits at the back, so is short on screen
    def fn(k, t):
        people = [person(i, 100 + 150 * i, 250 + 50 * i, 160 + 20 * i) for i in range(1, 8)]
        adult = person(9, 150, 250, 300)
        adult["box"] = [90, 130, 210, 340]
        return people + [adult]
    raw = make(45, fn)
    staged = run(raw)["roles"]
    real = analyze(raw, {**DEFAULTS, "role_mode": "real"})["roles"]
    assert staged["9"]["role"] == "child"
    assert {i for i, r in real.items() if r["role"] == "adult"} == {"9"}, real


def test_real_mode_falls_back_with_few_people():
    r = analyze(scenario_still(), {**DEFAULTS, "role_mode": "real"})["roles"]
    assert r["1"]["role"] == "adult" and r["2"]["role"] == "child"


def test_flickering_shoulder_is_not_a_jolt():
    # adult's hand moves quickly towards a still child whose shoulder drops out of view now and then
    def fn(k, t):
        c = child_at()
        if k % 5 == 0:
            c["kp"][5][2] = 0.0
        return [person(1, **ADULT, rw=(400 + 35 * (k % 3), 340)), c]
    assert not any(e["type"] in ("push", "yank") for e in run(make(60, fn))["events"])


def test_still_no_events():
    assert run(scenario_still())["events"] == []


def test_slow_guiding_no_events():
    r = run(scenario_slow_guiding())
    assert r["events"] == [], r["events"]


def test_strike_flagged():
    r = run(scenario_strike())
    assert r["events"], max(r["risk"])
    assert r["events"][0]["type"] in ("strike", "push"), r["events"]
    assert r["events"][0]["actor"] == 1 and r["events"][0]["target"] == 2


def test_shake_flagged():
    r = run(scenario_shake())
    assert any(e["type"] == "shake" for e in r["events"]), (max(r["risk"]), r["events"])


def test_child_child_flagged():
    events = run(scenario_child_child())["events"]
    assert any(e["actor"] == 3 and e["target"] == 2 for e in events), events


def test_child_child_needs_stronger_movement():
    raw = scenario_child_child(step=45)          # about 14 shoulder widths / s: enough for an adult, not a child
    assert run(raw)["events"] == []
    assert analyze(raw, {**DEFAULTS, "child_child_factor": 1.0})["events"]


def swing(path, child_hand=None):
    """Adult's right wrist follows path from sample 20, then stays at the last point."""
    def fn(k, t):
        return [person(1, **ADULT, rw=path[min(max(k - 19, 0), len(path) - 1)]),
                person(2, CHILD["x"], CHILD["y"], CHILD["h"], lw=child_hand)]
    return make(45, fn)


def test_high_five_not_flagged():
    path = [(260, 240), (320, 260), (380, 280), (440, 300)]      # 56 px from the child's shoulder
    assert run(swing(path))["events"], "same swing without a raised hand should be flagged"
    assert run(swing(path, child_hand=(445, 300)))["events"] == []


def test_blocked_strike_still_flagged():
    path = [(300, 250), (360, 280), (420, 310), (480, 340)]      # reaches the body, child's hand in the way
    assert run(swing(path, child_hand=(485, 340)))["events"]


def test_hand_pulled_away_not_flagged():
    assert run(swing([(480, 340), (420, 310), (360, 280), (300, 250)]))["events"] == []


def test_one_sample_jump_not_flagged():
    assert run(swing([(380, 250), (475, 340), (380, 250)]))["events"] == []


def test_events_split_by_pair_and_length():
    t = np.arange(0, 30, DT)
    raw = {"frames": [{"i": k} for k in range(len(t))]}
    hits = [(k, 80.0, "strike", a, c) for k in range(len(t)) for a, c in ((1, 2), (3, 4))]
    roles = {1: {"role": "adult"}, 2: {"role": "child"}, 3: {"role": "adult"}, 4: {"role": "child"}}
    events = _events(t, hits, raw, DEFAULTS, roles, 10.0)
    assert {(e["actor"], e["target"]) for e in events} == {(1, 2), (3, 4)}
    assert len(events) >= 6 and all(e["end"] - e["start"] <= 10.01 for e in events)


def test_child_child_can_be_switched_off():
    assert analyze(scenario_child_child(), {**DEFAULTS, "child_child": 0})["events"] == []


TABLE = [[0.30, 0.55, 0.50, 0.65]]          # table top: x 384..640 px, y 396..468 px


def scenario_child_at_height(hip_y):
    # ankles sit 0.48 * 200 = 96 px below the hip
    return make(45, lambda k, t: [person(1, 100, 300, 400), person(2, 500, hip_y, 200)])


def test_standing_on_table_flagged():
    r = analyze(scenario_child_at_height(330), dict(DEFAULTS), zones=TABLE)   # feet y 426: on top
    assert [(e["type"], e["actor"], e["target"]) for e in r["events"]] == [("climb", 2, None)], r["events"]


def test_standing_on_floor_near_table_not_flagged():
    r = analyze(scenario_child_at_height(450), dict(DEFAULTS), zones=TABLE)   # feet y 546: floor
    assert r["events"] == [], r["events"]


def test_no_marked_table_no_climb():
    assert run(scenario_child_at_height(330))["events"] == []


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            try:
                f(); print("PASS", name)
            except AssertionError as e:
                print("FAIL", name, e)
