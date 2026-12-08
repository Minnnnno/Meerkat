import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.live import (OUTSIDE, UNCLEAR, ZoneTracker, body_zone, estimate_feet, parse_source,  # noqa: E402
                             person_feet, visible_kp, zone_summary)

W = H = 100
ZONES = [{"id": "a", "name": "Whole room", "rect": [0, 0, 1, 1]},
         {"id": "b", "name": "Reading corner", "rect": [0.0, 0.5, 0.4, 1.0]},
         {"id": "c", "name": "Door", "rect": [0.7, 0.0, 1.0, 0.4]}]


def person(pid, x, y, height=40, ankles=True):
    """A detection standing with its feet at (x, y) pixels."""
    kp = [[0.0, 0.0, 0.0] for _ in range(17)]
    if ankles:
        kp[15] = [x - 2, y, 0.9]
        kp[16] = [x + 2, y, 0.9]
    return {"id": pid, "box": [x - 5, y - height, x + 5, y], "kp": kp}


def run(tracker, frames, fps=10):
    out = None
    for k, people in enumerate(frames):
        out = tracker.update(people, k / fps, W, H)
    return out


def test_feet_point_ankles_and_box_fallback():
    assert person_feet(person(1, 20, 80), 0.3, W, H) == (0.2, 0.8)
    assert person_feet(person(1, 30, 60, ankles=False), 0.3, W, H) == (0.3, 0.6)   # bottom of the box


def test_zone_and_overlap():
    tr = ZoneTracker(ZONES, DEFAULTS)
    out = tr.update([person(1, 20, 80), person(2, 50, 50)], 0.0, W, H)
    assert out[0]["zone"] == "Reading corner"     # inside Whole room too: the smaller wins
    assert out[1]["zone"] == "Whole room"
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    assert tr.update([person(3, 50, 50)], 0.0, W, H)[0]["zone"] is None


def test_brief_step_does_not_switch_zone():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    frames = [[person(1, 20, 80)]] * 5 + [[person(1, 50, 80)]] * 3 + [[person(1, 20, 80)]] * 5
    out = run(tr, frames)                  # 0.3 s outside, under zone_hold (0.5 s)
    assert out[0]["zone"] == "Reading corner"
    assert out[0]["since"] == 0.0


def test_held_move_switches_zone_and_resets_time():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    frames = [[person(1, 20, 80)]] * 10 + [[person(1, 85, 30)]] * 11
    out = run(tr, frames)
    assert out[0]["zone"] == "Door"
    # stepped in at 1.0; the 0.6 s running median moves over half-way through it, at 1.3. "since" is that
    # moment, not when the move was confirmed 0.5 s later.
    assert abs(out[0]["since"] - 1.3) < 1e-9
    assert abs(out[0]["seconds"] - 0.7) < 1e-9


def roles_of(out):
    return {p["id"]: p["role"] for p in out}


def test_roles_unsure_then_settle():
    pair = [person(1, 20, 90, height=80), person(2, 60, 90, height=40)]
    tr = ZoneTracker(ZONES, DEFAULTS)
    assert roles_of(run(tr, [pair] * 6)) == {1: "unknown", 2: "unknown"}    # too few whole-body frames yet
    tr = ZoneTracker(ZONES, DEFAULTS)
    assert roles_of(run(tr, [pair] * 15)) == {1: "adult", 2: "child"}


def test_far_adult_not_child_after_near_adult():
    """Flat floor with the horizon at y = 0.1: height in the picture = size * (feet y - horizon)."""
    def at(pid, x, y, size):
        return person(pid, x, y, height=size * (y - 10))
    tr = ZoneTracker(ZONES, DEFAULTS)
    walk = [[at(1, 30, 40 + 55 * k / 39, 0.9), at(2, 70, 50 + 40 * k / 39, 0.5)] for k in range(40)]
    run(tr, walk)                                        # adult 1 walks right up to the camera, child 2 too
    out = run(tr, [[at(1, 30, 95, 0.9), at(3, 50, 45, 0.9)]] * 25)    # a second adult stands far back
    assert abs(tr.horizon - 0.1) < 0.01
    assert roles_of(out) == {1: "adult", 3: "adult"}     # was "child": 31 px tall vs the near adult's 76 px
    tr.update([at(2, 70, 90, 0.5)], 10.0, W, H)
    assert tr._role(tr.state[2]) == "child"


def test_role_does_not_flip_near_threshold():
    tr = ZoneTracker(ZONES, DEFAULTS)
    adult = person(1, 20, 90, height=80)
    frames = [[adult, person(2, 60, 90, height=56)]] * 20           # 0.70 of the adult: child
    frames += [[adult, person(2, 60, 90, height=62)]] * 100         # 0.775: over 0.75 but within the margin
    assert roles_of(run(tr, frames))[2] == "child"
    out = run(tr, [[adult, person(2, 60, 90, height=70)]] * 100)    # 0.875: clearly past it
    assert roles_of(out)[2] == "adult"


def test_role_survives_renumbering():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    adult = body(2, 70, 90, h=75)
    run(tr, [[body(1, 20, 80), adult]] * 15)
    behind_table = body(7, 21, 80, show=("shoulders", "hips"), box_bottom=65)   # legs hidden, new number
    out = tr.update([behind_table, adult], 1.5, W, H)
    assert roles_of(out) == {7: "child", 2: "adult"}


def test_forgets_people_after_timeout():
    tr = ZoneTracker(ZONES, DEFAULTS)
    tr.update([person(1, 20, 80), person(2, 50, 50)], 0.0, W, H)
    tr.update([person(2, 50, 50)], 1.0, W, H)
    assert set(tr.state) == {1, 2}
    tr.update([person(2, 50, 50)], 2.5, W, H)   # person 1 unseen for 2.5 s > forget_seconds
    assert set(tr.state) == {2}


def body(pid, x, y, h=40, show=("shoulders", "hips", "knees", "ankles"), box_bottom=None):
    """Standing person with feet at (x, y) px and height h; parts not in `show` are hidden."""
    kp = [[0.0, 0.0, 0.0] for _ in range(17)]
    parts = {"shoulders": ([5, 6], y - 0.8 * h), "hips": ([11, 12], y - 0.5 * h),
             "knees": ([13, 14], y - 0.25 * h), "ankles": ([15, 16], y)}
    for name, (idx, py) in parts.items():
        if name in show:
            kp[idx[0]], kp[idx[1]] = [x - 2, py, 0.9], [x + 2, py, 0.9]
    bottom = y if box_bottom is None else box_bottom
    return {"id": pid, "box": [x - 5, y - h, x + 5, bottom], "kp": kp}


def test_estimate_feet_chain():
    cfg = DEFAULTS
    kp = visible_kp(body(1, 50, 80), 0.3)
    assert estimate_feet(kp, body(1, 50, 80)["box"], {}, cfg, 0, W, H)[1:] == ("high", "ankles")
    # ankles hidden, seen 1 s ago when the hips were 5 px further left: carried sideways, same height
    p = body(1, 55, 80, show=("shoulders", "hips", "knees"))
    hist = {"last_feet": [50.0, 80.0], "last_hips": [50.0, 60.0], "last_t": 0.0}
    pt, level, src = estimate_feet(visible_kp(p, 0.3), p["box"], hist, cfg, 1.0, W, H)
    assert (pt, level, src) == ((0.55, 0.8), "high", "carried")
    assert estimate_feet(visible_kp(p, 0.3), p["box"], hist, cfg, 5.0, W, H)[1] == "medium"
    assert estimate_feet(visible_kp(p, 0.3), p["box"], hist, cfg, 11.0, W, H)[2] == "knees"   # memory expired
    # knees only: 0.8 torso lengths below the knees (torso = 0.3 h = 12 px)
    pt, level, src = estimate_feet(visible_kp(p, 0.3), p["box"], {}, cfg, 0, W, H)
    assert src == "knees" and level == "medium" and abs(pt[1] - (70 + 0.8 * 12) / H) < 1e-9
    # legs hidden, hips + shoulders seen: hip_drop (1.5) torso lengths below the hips - no history needed
    p = body(1, 50, 80, show=("shoulders", "hips"), box_bottom=65)
    pt, level, src = estimate_feet(visible_kp(p, 0.3), p["box"], {}, cfg, 0, W, H)
    assert (src, level) == ("hips", "medium") and abs(pt[1] - (60 + 1.5 * 12) / H) < 1e-9
    # only the shoulders: needs a remembered torso, else the box (if not cut short), else nothing
    p = body(1, 50, 80, show=("shoulders",))
    pt, level, src = estimate_feet(visible_kp(p, 0.3), p["box"], {"torso": 12.0, "torso_t": 0.0}, cfg, 0, W, H)
    assert (src, level) == ("shoulders", "low") and abs(pt[1] - (48 + 2.5 * 12) / H) < 1e-9
    assert estimate_feet(visible_kp(p, 0.3), p["box"], {"usual_height": 40}, cfg, 0, W, H)[1:] == ("low", "box")
    p = body(1, 50, 80, show=("shoulders",), box_bottom=60)
    assert estimate_feet(visible_kp(p, 0.3), p["box"], {"usual_height": 40}, cfg, 0, W, H) == (None, None, None)


def test_hidden_feet_keep_the_last_zone():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)            # Reading corner x<0.4, y>0.5; Door top right
    out = run(tr, [[body(1, 20, 80)]] * 5)
    assert out[0]["zone"] == "Reading corner" and out[0]["sure"]
    # walks behind a table: legs hidden and the box cut off at the table edge (which is outside the corner)
    hidden = body(1, 20, 80, show=("shoulders",), box_bottom=45)
    for k in range(5, 40):
        out = tr.update([hidden], k / 10, W, H)
    assert out[0]["zone"] == "Reading corner" and not out[0]["sure"]   # old behaviour: jumped out of the zone


def test_legs_hidden_from_the_start_still_get_a_zone():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    behind_table = body(1, 20, 80, show=("shoulders", "hips"), box_bottom=65)   # never seen whole
    out = run(tr, [[behind_table]] * 5)
    assert out[0]["zone"] == "Reading corner" and out[0]["known"] and not out[0]["sure"]


def test_only_head_and_shoulders_never_seen_is_unclear():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    out = run(tr, [[body(1, 20, 80, show=("shoulders",), box_bottom=50)]] * 5)
    assert out[0]["known"] is False and out[0]["zone"] is None
    summary = zone_summary(out, ZONES[1:])
    assert [p["id"] for p in summary[UNCLEAR]] == [1] and summary[OUTSIDE] == []
    out = tr.update([body(1, 20, 80)], 1.0, W, H)                     # legs come into view
    assert out[0]["zone"] == "Reading corner" and out[0]["known"] and not out[0]["sure"]   # one frame: not yet
    for k in range(1, 3):
        out = tr.update([body(1, 20, 80)], 1.0 + k / 10, W, H)
    assert out[0]["sure"]                                             # ankles seen 3 frames running


def test_weak_estimate_needs_longer_to_move_someone():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    run(tr, [[body(1, 20, 80)]] * 5)                                   # Reading corner, feet seen
    knees_only = body(1, 85, 30, show=("shoulders", "hips", "knees"))   # estimate says Door
    t = 0.5 + DEFAULTS["feet_memory"] + 1                               # remembered feet too old to use
    for k in range(16):                                                 # 1.5 s of weak evidence
        out = tr.update([knees_only], t + k / 10, W, H)
    assert out[0]["zone"] == "Reading corner"
    for k in range(16, 26):                                             # 2.5 s
        out = tr.update([knees_only], t + k / 10, W, H)
    assert out[0]["zone"] == "Door" and not out[0]["sure"]


def test_zone_summary_groups_people():
    people = [{"id": 2, "zone": "Door"}, {"id": 1, "zone": None}, {"id": 3, "zone": "Door"}]
    s = zone_summary(people, ZONES)
    assert list(s) == ["Whole room", "Reading corner", "Door", OUTSIDE]
    assert [p["id"] for p in s["Door"]] == [2, 3]
    assert [p["id"] for p in s[OUTSIDE]] == [1]
    assert s["Reading corner"] == []


def test_parse_source(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    assert parse_source("0") == (0, True)
    assert parse_source(str(clip)) == (str(clip), False)
    assert parse_source("rtsp://cam/stream") == ("rtsp://cam/stream", True)


# ---------------------------------------------------------------- Live view page (no camera started)
PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "2_Live_view.py")


def test_page_without_rooms(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(PAGE).run()
    assert not at.exception
    assert "No saved rooms yet" in at.info[0].value


def test_page_prefills_source_from_room(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from safecradle.rooms import save_room
    monkeypatch.chdir(tmp_path)
    save_room("Room 2", [{"name": "Mat", "rect": [0, 0, 0.5, 0.5]}], source="webcam 1")
    save_room("Room 3", [], source="clip a.mp4")
    at = AppTest.from_file(PAGE).run()
    assert not at.exception
    assert at.text_input[0].value == "1"
    assert "Mat" in at.caption[-1].value
    at.selectbox[0].select("Room 3").run()
    assert at.text_input[0].value == str(Path("videos") / "a.mp4")
    assert "no zones" in at.warning[0].value


# ---------------------------------------------------------------- Room setup page
SETUP = str(Path(__file__).resolve().parents[1] / "pages" / "1_Room_setup.py")


def test_setup_page_blocks_saving_overlapping_zones(tmp_path, monkeypatch):
    import numpy as np
    from streamlit.testing.v1 import AppTest
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(SETUP)
    at.session_state["snap"] = np.zeros((60, 80, 3), np.uint8)
    at.session_state["zones"] = [{"id": "a", "name": "Door", "points": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]]},
                                 {"id": "b", "name": "Mat", "points": [[0.4, 0.4], [0.6, 0.4], [0.6, 0.6], [0.4, 0.6]]}]
    at.session_state["room_name"] = "Room 2"
    at.run()
    assert not at.exception
    assert "Door" in at.error[0].value and "Mat" in at.error[0].value
    [b for b in at.button if b.label == "Save room"][0].click().run()
    assert any("Fix them before saving" in e.value for e in at.error)
    assert not (tmp_path / "rooms").exists()
    at.session_state["zones"] = at.session_state["zones"][:1]          # overlap removed: saves
    at.run()
    [b for b in at.button if b.label == "Save room"][0].click().run()
    assert (tmp_path / "rooms" / "Room_2.json").exists()


def _setup_page(tmp_path, monkeypatch, zones):
    import numpy as np
    from streamlit.testing.v1 import AppTest
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(SETUP)
    at.session_state["snap"] = np.zeros((72, 128, 3), np.uint8)
    at.session_state["zones"] = zones
    return at.run()


DOOR = {"id": "a", "name": "Door", "points": [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]}
MAT = {"id": "b", "name": "Mat", "points": [[0.5, 0.5], [1, 0.5], [1, 1], [0.5, 1]]}


def test_setup_page_coverage_show_and_start_over(tmp_path, monkeypatch):
    at = _setup_page(tmp_path, monkeypatch, [DOOR, MAT])
    assert not at.exception
    assert any("Zones cover 50% of the picture" in c.value for c in at.caption)
    assert any("Your 2 zones are kept" in c.value for c in at.caption)
    at.button(key="show_b").click().run()
    assert at.session_state["focus"] == {"id": "b", "n": 1}
    at.button(key="show_b").click().run()
    assert at.session_state["focus"]["n"] == 2                        # clicking again flashes it again
    [b for b in at.button if b.label == "Start over"][0].click().run()
    assert at.session_state["zones"] == []


def test_setup_page_warns_when_new_picture_has_another_shape(tmp_path, monkeypatch):
    import cv2
    import numpy as np
    (tmp_path / "videos").mkdir()
    w = cv2.VideoWriter(str(tmp_path / "videos" / "square.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 5, (96, 96))
    for _ in range(3):
        w.write(np.zeros((96, 96, 3), np.uint8))
    w.release()
    at = _setup_page(tmp_path, monkeypatch, [DOOR])                    # zones drawn on a 128x72 (16:9) picture
    assert not at.warning
    [b for b in at.button if b.label == "Use first frame"][0].click().run()
    assert at.session_state["zones"] == [DOOR]                         # zones kept
    assert any("different shape" in w.value for w in at.warning)


# ---------------------------------------------------------------- steadiness (hidden legs, take 3)
LEFT = {"id": "l", "name": "Left", "points": [[0, 0], [0.5, 0], [0.5, 1], [0, 1]]}
RIGHT = {"id": "r", "name": "Right", "points": [[0.5, 0], [1, 0], [1, 1], [0.5, 1]]}


def with_conf(p, idx, conf):
    for i in idx:
        p["kp"][i][2] = conf
    return p


def test_guessed_ankles_are_not_trusted():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    p = with_conf(body(1, 20, 80), [13, 14, 15, 16], 0.4)      # legs guessed at 0.4 (< ankle_conf)
    out = run(tr, [[p]] * 5)
    assert out[0]["source"] == "hips" and not out[0]["sure"]
    assert out[0]["zone"] == "Reading corner"


def test_ankle_up_at_the_hips_is_ignored():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    p = body(1, 20, 80, show=("shoulders", "hips", "ankles"))
    p["kp"][15][1] = p["kp"][16][1] = 60 + 2                   # "ankles" 2 px under the hips (torso 12 px)
    out = run(tr, [[p]] * 5)
    assert out[0]["source"] == "hips"


def test_jitter_on_a_border_keeps_one_zone():
    tr = ZoneTracker([LEFT, RIGHT], DEFAULTS)
    frames = [[person(1, 48, 80)]] * 5 + [[person(1, 48 + (4 if k % 2 else 0), 80)] for k in range(40)]
    seen = set()
    for k, people in enumerate(frames):
        seen.add(tr.update(people, k / 10, W, H)[0]["zone"])
    assert seen == {"Left"}


def test_one_wild_guess_does_not_move_anyone():
    tr = ZoneTracker([LEFT, RIGHT], DEFAULTS)
    hips_only = body(1, 20, 80, show=("shoulders", "hips"), box_bottom=65)
    wild = body(1, 20, 80, show=("shoulders", "hips"), box_bottom=65)
    wild["kp"][15], wild["kp"][16] = [88, 95, 0.6], [92, 95, 0.6]  # one frame: ankles "seen" far to the right
    out = run(tr, [[hips_only]] * 10 + [[wild]] + [[hips_only]] * 10)
    assert out[0]["zone"] == "Left"


def test_new_id_in_the_same_spot_keeps_the_zone():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    run(tr, [[body(1, 20, 80)]] * 10)
    behind_table = body(7, 21, 80, show=("shoulders", "hips"), box_bottom=65)   # renumbered as legs hide
    out = tr.update([behind_table], 1.5, W, H)
    assert out[0]["id"] == 7 and out[0]["known"] and out[0]["zone"] == "Reading corner"
    assert set(tr.state) == {7}                                 # the old ID was taken over, not kept
    assert tr.state[7]["hist"].get("torso")                     # body memory came along


def test_new_person_elsewhere_does_not_take_over():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    run(tr, [[body(1, 20, 80)]] * 10)
    tr.update([body(7, 85, 30, show=("shoulders",), box_bottom=10)], 1.5, W, H)
    assert 1 in tr.state and 7 in tr.state                     # far away: a new person, nothing taken over
    tr2 = ZoneTracker(ZONES[1:], DEFAULTS)
    run(tr2, [[body(1, 20, 80)]] * 10)
    big = body(8, 20, 80); big["box"] = [0, 40, 40, 80]          # 4x wider: someone else
    tr2.update([big], 1.5, W, H)
    assert 1 in tr2.state and 8 in tr2.state


# ---------------------------------------------------------------- leg-line fallback (thin zones behind furniture)
# room1's Blindspot: a thin strip of floor between the wardrobe and the bed (y 0.33-0.43 at x = 0.15).
STRIP = {"id": "s", "name": "Blindspot", "points": [[0, 0.5423], [0.2511, 0.3536], [0.2378, 0.2646], [0, 0.4407]]}


def behind_bed(pid=1):
    """Measured from the user's screenshot: hips at (0.15, 0.22), torso 0.15, legs hidden by the bed.
    The hips estimate (hips + 1.5 torso = 0.445) lands just below the strip, on the bed."""
    return body(pid, 15, 47, h=50, show=("shoulders", "hips"), box_bottom=36)


def test_feet_estimate_just_off_a_thin_zone_uses_the_leg_line():
    tr = ZoneTracker([STRIP], DEFAULTS)
    out = run(tr, [[behind_bed()]] * 5)
    assert out[0]["zone"] == "Blindspot" and not out[0]["sure"] and out[0]["source"] == "line"
    assert out[0]["point"][1] > 0.43                           # the estimate itself is still off the strip


def test_seen_feet_are_never_overridden():
    tr = ZoneTracker([STRIP], DEFAULTS)
    out = run(tr, [[body(1, 15, 48, h=50)]] * 5)               # feet in view, just below the strip
    assert out[0]["sure"] and out[0]["zone"] is None


def test_leg_line_missing_every_zone_stays_outside():
    tr = ZoneTracker(ZONES[2:], DEFAULTS)                      # only the Door, far top right
    out = run(tr, [[behind_bed()]] * 5)
    assert out[0]["known"] and out[0]["zone"] is None


def test_no_estimate_but_box_over_a_zone():
    tr = ZoneTracker(ZONES[1:], DEFAULTS)
    out = run(tr, [[body(1, 20, 90, show=("shoulders",), box_bottom=90)]])        # box over the Reading corner
    assert out[0]["known"] and out[0]["zone"] == "Reading corner" and out[0]["source"] == "line"


def test_body_zone_needs_a_real_share():
    kp = visible_kp(behind_bed(), 0.3)
    assert body_zone(kp, behind_bed()["box"], (0.15, 0.445), [STRIP], W, H, DEFAULTS) == "Blindspot"
    tiny = dict(DEFAULTS, body_min=0.9)
    assert body_zone(kp, behind_bed()["box"], (0.15, 0.445), [STRIP], W, H, tiny) is None
