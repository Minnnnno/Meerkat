import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle.config import DEFAULTS  # noqa: E402
from safecradle.live import OUTSIDE, ZoneTracker, parse_source, person_feet, zone_summary  # noqa: E402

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
    frames = [[person(1, 20, 80)]] * 10 + [[person(1, 85, 30)]] * 8
    out = run(tr, frames)
    assert out[0]["zone"] == "Door"
    assert out[0]["since"] == 1.0          # the moment they stepped in, not when it was confirmed
    assert abs(out[0]["seconds"] - 0.7) < 1e-9


def test_roles_from_height():
    tr = ZoneTracker(ZONES, DEFAULTS)
    out = run(tr, [[person(1, 20, 90, height=80), person(2, 60, 90, height=40)]] * 6)
    roles = {p["id"]: p["role"] for p in out}
    assert roles == {1: "adult", 2: "child"}


def test_forgets_people_after_timeout():
    tr = ZoneTracker(ZONES, DEFAULTS)
    tr.update([person(1, 20, 80), person(2, 50, 50)], 0.0, W, H)
    tr.update([person(2, 50, 50)], 1.0, W, H)
    assert set(tr.state) == {1, 2}
    tr.update([person(2, 50, 50)], 2.5, W, H)   # person 1 unseen for 2.5 s > forget_seconds
    assert set(tr.state) == {2}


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
