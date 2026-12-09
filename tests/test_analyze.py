"""Synthetic tests for the detection rules (no YOLO needed).  Run: python -m pytest tests  or  python tests/test_analyze.py"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle.analyze import _events, analyze  # noqa: E402
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.rooms import clean_zones, find_overlaps  # noqa: E402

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


HORIZON = 100   # px: on a flat floor, height in the picture = size * (feet y - HORIZON)


def standing(pid, x, feet, size, ankles=True):
    """person() whose ankles are at y = feet px, with the height the floor's perspective gives it."""
    h = size * (feet - HORIZON)
    p = person(pid, x, feet - 0.48 * h, h)
    if not ankles:
        p["kp"][15] = p["kp"][16] = [0, 0, 0]
    return p


def scenario_far_adult():
    """Adult 1 walks up to the camera; adult 3 stays far back; child 2 is in between."""
    def fn(k, t):
        return [standing(1, 300, 300 + 390 * min(k, 59) / 59, 0.8), standing(2, 600, 600, 0.45),
                standing(3, 900, 300, 0.8)]
    return make(100, fn)


def test_far_adult_is_not_child():
    r = run(scenario_far_adult())
    roles = {k: v["role"] for k, v in r["roles"].items()}
    assert roles == {"1": "adult", "2": "child", "3": "adult"}   # 3 is only 160 px tall vs 1's 472 px near the camera
    assert abs(r["horizon"] - HORIZON / 720) < 0.01
    assert all(v["basis"] == "size" for v in r["roles"].values())


def test_role_without_whole_body_falls_back_to_height():
    raw = make(60, lambda k, t: [person(1, **ADULT), standing(2, 600, 600, 0.45, ankles=False)])
    r = run(raw)
    assert r["roles"]["2"]["role"] == "child" and r["roles"]["2"]["basis"] == "height"
    assert r["roles"]["1"]["basis"] == "size"


def test_real_mode_finds_seated_adult():
    # children get bigger towards the camera; the adult (9) sits at the back, so is short on screen
    def fn(k, t):
        people = [person(i, 100 + 150 * i, 250 + 50 * i, 160 + 20 * i) for i in range(1, 8)]
        adult = person(9, 150, 250, 300)
        adult["box"] = [90, 130, 210, 340]
        return people + [adult]
    raw = make(45, fn)
    staged = analyze(raw, {**DEFAULTS, "role_min_frames": 10 ** 6})["roles"]   # plain on-screen height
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


def test_two_climbers_get_separate_events():
    raw = make(45, lambda k, t: [person(1, 100, 300, 400), person(2, 430, 330, 200), person(3, 580, 330, 200)])
    events = analyze(raw, {**DEFAULTS, "child_child": 0}, zones=TABLE)["events"]
    assert sorted(e["actor"] for e in events) == [2, 3], events


def test_standing_on_floor_near_table_not_flagged():
    r = analyze(scenario_child_at_height(450), dict(DEFAULTS), zones=TABLE)   # feet y 546: floor
    assert r["events"] == [], r["events"]


def test_no_marked_table_no_climb():
    assert run(scenario_child_at_height(330))["events"] == []


def jolt_swing(jolt, child_hand=None, start=(300, 250), samples=3):
    """Adult wrist swings from start to the child in `samples` steps and stops."""
    def fn(k, t):
        f = min(max(k - 19, 0), samples) / samples
        rw = (start[0] + f * (475 - start[0]), start[1] + f * (340 - start[1]))
        child = person(2, 520 + min(max(k - 19 - samples, 0), 3) * jolt, 400, 200, lw=child_hand)
        return [person(1, **ADULT, rw=rw), child]
    return make(45, fn)


def strikes(raw):
    return [e for e in run(raw)["events"] if e["type"] == "strike"]


def test_swing_with_jolt_flagged():
    assert run(jolt_swing(jolt=20))["events"]


def test_short_pat_not_flagged():
    # just as fast, but only 0.7 shoulder widths of wind-up
    assert not strikes(jolt_swing(jolt=20, start=(420, 300), samples=1))


def test_wide_swing_flagged_without_reaction():
    assert strikes(jolt_swing(jolt=0, start=(75, 200)))


def coloured(raw, colours):
    for f in raw["frames"]:
        for p in f["people"]:
            p["col"] = colours[p["id"]]
    return raw


NAVY, WHITE = [60, 130, 110], [200, 128, 130]


def test_staff_colour_overrides_height():
    # same height, so the height rule would call both adults
    raw = coloured(make(45, lambda k, t: [person(1, 100, 300, 400), person(2, 500, 300, 400)]), {1: NAVY, 2: WHITE})
    roles = analyze(raw, dict(DEFAULTS), staff=[NAVY])["roles"]
    assert (roles["1"]["role"], roles["2"]["role"]) == ("adult", "child"), roles


def test_staff_colour_works_with_no_staff_in_view():
    raw = coloured(make(45, lambda k, t: [person(1, 100, 300, 400)]), {1: WHITE})
    assert analyze(raw, dict(DEFAULTS), staff=[NAVY])["roles"]["1"]["role"] == "child"


# ---------------------------------------------------------------- named room zones
# child's feet: x 512..610 px of 1280 (0.40..0.48), y 496 px of 720 (0.69)
READING = {"id": "z1", "name": "Reading corner", "rect": [0.35, 0.60, 0.55, 0.75]}
DOOR = {"id": "z2", "name": "Main door", "rect": [0.0, 0.0, 0.2, 0.3]}
WHOLE = {"id": "z3", "name": "Whole room", "rect": [0.0, 0.0, 1.0, 1.0]}


def test_event_reports_named_zone():
    r = analyze(scenario_strike(), dict(DEFAULTS), room_zones=[DOOR, READING])
    assert r["events"] and all(e["zone"] == "Reading corner" for e in r["events"]), r["events"]
    flagged = [z for z, p in zip(r["zone"], r["pair"]) if p]
    assert "Reading corner" in flagged                     # per-frame zone for the video overlay


def test_event_outside_zones_has_no_zone():
    r = analyze(scenario_strike(), dict(DEFAULTS), room_zones=[DOOR])
    assert r["events"] and all(e["zone"] is None for e in r["events"])


def test_smallest_overlapping_zone_wins():
    r = analyze(scenario_strike(), dict(DEFAULTS), room_zones=[WHOLE, READING])
    assert all(e["zone"] == "Reading corner" for e in r["events"])


def test_climb_event_uses_the_climbers_zone():
    r = analyze(scenario_child_at_height(330), dict(DEFAULTS), zones=TABLE,
                room_zones=[{"id": "z", "name": "Art table", "rect": [0.3, 0.5, 0.5, 0.7]}])
    assert [(e["type"], e["zone"]) for e in r["events"]] == [("climb", "Art table")], r["events"]


def hide(raw, pid, joints, frames=None):
    """Mark joints of person pid as not seen (confidence 0), e.g. ankles behind a table."""
    for k, f in enumerate(raw["frames"]):
        if frames is None or k in frames:
            for p in f["people"]:
                if p["id"] == pid:
                    for j in joints:
                        p["kp"][j] = [p["kp"][j][0], p["kp"][j][1], 0.0]
    return raw


def test_event_zone_sure_when_ankles_seen():
    r = analyze(scenario_strike(), dict(DEFAULTS), room_zones=[DOOR, READING])
    assert r["events"] and all(e["zone_sure"] for e in r["events"])


def test_hidden_ankles_estimated_from_knees():
    raw = hide(scenario_strike(), 2, [15, 16])                       # child's ankles never seen
    r = analyze(raw, dict(DEFAULTS), room_zones=[DOOR, READING])
    assert r["events"] and all(e["zone"] == "Reading corner" and not e["zone_sure"] for e in r["events"])


def test_hidden_hips_and_legs_use_the_shoulders():
    raw = scenario_strike()
    peak = analyze(raw, dict(DEFAULTS))["events"][0]["frame"] // STRIDE
    hide(raw, 2, [11, 12, 13, 14, 15, 16], frames=range(peak - 3, peak + 3))   # hips, knees, ankles hidden
    e = analyze(raw, dict(DEFAULTS), room_zones=[DOOR, READING])["events"][0]
    assert e["zone"] == "Reading corner" and not e["zone_sure"]      # shoulders + remembered torso


def test_legs_never_seen_use_the_hips():
    raw = hide(scenario_strike(), 2, [13, 14, 15, 16])               # child's legs hidden the whole clip
    r = analyze(raw, dict(DEFAULTS), room_zones=[DOOR, READING])
    assert r["events"] and all(e["zone"] == "Reading corner" and not e["zone_sure"] for e in r["events"])


def test_hips_and_legs_never_seen_use_the_box_line():
    raw = hide(scenario_strike(), 2, [11, 12, 13, 14, 15, 16])       # no feet estimate at all
    r = analyze(raw, dict(DEFAULTS), room_zones=[DOOR, READING])     # ...but the box sits over the corner
    assert r["events"] and all(e["zone"] == "Reading corner" and not e["zone_sure"] for e in r["events"])
    far = [{"id": "x", "name": "Far", "points": [[0.9, 0.0], [1.0, 0.0], [1.0, 0.1], [0.9, 0.1]]}]
    r = analyze(raw, dict(DEFAULTS), room_zones=far)                 # box nowhere near a zone: no zone
    assert r["events"] and all(e["zone"] is None for e in r["events"])


def test_hidden_ankles_use_feet_seen_moments_later():
    raw = scenario_strike()
    peak = analyze(raw, dict(DEFAULTS))["events"][0]["frame"] // STRIDE
    hide(raw, 2, [13, 14, 15, 16], frames=range(peak - 3, peak + 3))  # hidden only around the event
    e = analyze(raw, dict(DEFAULTS), room_zones=[DOOR, READING])["events"][0]
    assert e["zone"] == "Reading corner" and e["zone_sure"]            # feet seen 0.2 s away: still sure


# a slanted table top: x 0.30..0.50 of the frame, higher on the left than on the right
SLANTED = {"id": "t", "name": "Table 1", "no_standing": True,
           "points": [[0.30, 0.52], [0.50, 0.60], [0.50, 0.68], [0.30, 0.60]]}


def test_standing_on_furniture_outline_flagged():
    r = analyze(scenario_child_at_height(318), dict(DEFAULTS), room_zones=[SLANTED])   # feet y 414 = 0.575
    assert [(e["type"], e["zone"]) for e in r["events"]] == [("climb", "Table 1")], r["events"]


def test_floor_under_slanted_table_not_flagged():
    # inside the outline's bounding box, but below the slanted edge
    r = analyze(scenario_child_at_height(381), dict(DEFAULTS), room_zones=[SLANTED])   # feet y 477 = 0.66
    assert r["events"] == [], r["events"]


def test_floor_zone_does_not_flag_climbing():
    floor = {k: v for k, v in SLANTED.items() if k != "no_standing"}
    assert analyze(scenario_child_at_height(318), dict(DEFAULTS), room_zones=[floor])["events"] == []


def test_furniture_may_overlap_floor_zones():
    assert find_overlaps(clean_zones([WHOLE, SLANTED])) == []
    assert clean_zones([SLANTED])[0]["no_standing"] is True


def test_no_room_keeps_events_unchanged():
    r = run(scenario_strike())
    assert r["events"] and all(e["zone"] is None for e in r["events"])


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            try:
                f(); print("PASS", name)
            except AssertionError as e:
                print("FAIL", name, e)


def test_main_page_shows_a_result(tmp_path, monkeypatch):
    """Smoke test of app.py's result view with a made-up result (no model, no video decoding)."""
    import json
    from streamlit.testing.v1 import AppTest
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "runs" / "r"
    (out / "events").mkdir(parents=True)
    (out / "annotated.mp4").write_bytes(b"0")
    (out / "result.json").write_text("{}")
    roles = {"1": {"role": "adult", "auto": "adult", "height_ratio": 1.0, "basis": "size", "seconds": 5.0, "overridden": False},
             "2": {"role": "child", "auto": "child", "height_ratio": 0.5, "basis": "size", "seconds": 5.0, "overridden": False}}
    ev = {"id": 1, "type": "strike", "start": 2.0, "end": 3.0, "peak_t": 2.5, "risk": 80.0, "actor": 1, "target": 2,
          "zone": "Mat", "zone_sure": True, "frame": 30}
    result = {"t": [0.0, 1.0, 2.0, 3.0], "risk": [0, 10, 80, 5], "type": ["", "", "strike", ""], "events": [ev],
              "roles": roles, "notes": [], "wrist_speed": {"1": [0.1, 1.0, 9.0, 0.5]}, "room": "Room 2",
              "room_zones": [{"id": "m", "name": "Mat", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}
    app = str(Path(__file__).resolve().parents[1] / "app.py")
    at = AppTest.from_file(app, default_timeout=30)
    at.session_state["result"], at.session_state["out"] = result, str(out)
    at.session_state["cfg"], at.session_state["video"] = dict(DEFAULTS), "clip.mp4"
    at.run()
    assert not at.exception
    assert [c.label for c in at.sidebar.checkbox][:5] == ["Strike", "Push", "Yank", "Shake", "Climbing"]   # What to flag
    assert all(c.value for c in at.sidebar.checkbox[:5])
    assert [t.label for t in at.tabs] == ["Tuning", "People and roles", "Accuracy", "Downloads"]
    bodies = " ".join(h.proto.body for h in at.get("html"))
    assert "REVIEW" in bodies and "possible strike" in bodies and "in <b>Mat</b>" in bodies
    [b for b in at.button if b.label == "Jump to clip"][0].click().run()
    assert at.session_state["start"] == 0.0                          # 2 s before the event, not below 0
    at.selectbox(key="role2").select("adult").run()
    [b for b in at.button if b.label == "Apply roles"][0].click().run()
    assert at.session_state["overrides"] == {"2": "adult"}
