import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from meerkat.rooms import (clean_zones, coverage, distance_to_zone, find_overlaps, grab_frame, list_rooms,  # noqa: E402
                              load_room, load_snapshot, overlap_area, point_in_zone, polygon_area, rect_points,
                              room_for_clip, safe_name, save_room, shape_mismatch, zone_at)

ZONES = [{"id": "a", "name": "Whole room", "rect": [0, 0, 1, 1]},
         {"id": "b", "name": "Reading corner", "rect": [0.1, 0.5, 0.3, 0.9]},
         {"id": "c", "name": "Main door", "rect": [0.8, 0.2, 0.95, 0.6]}]


def test_zone_at():
    assert zone_at(0.2, 0.7, ZONES) == "Reading corner"     # inside two: the smaller wins
    assert zone_at(0.5, 0.5, ZONES) == "Whole room"
    assert zone_at(0.5, 0.5, ZONES[1:]) is None
    assert zone_at(0.8, 0.2, ZONES[2:]) == "Main door"       # edges count as inside


def test_clean_zones():
    z = clean_zones([{"name": "  Mat ", "rect": [0.6, 0.9, 0.2, 0.4]},   # dragged right-to-left
                     {"name": "Off screen", "rect": [-0.5, 1.2, 1.5, 2.0]},  # clamps to a zero-height strip
                     {"name": "Bad", "rect": "nope"},
                     {"rect": [0.1, 0.1, 0.2, 0.2]}])                       # no name
    assert z[0] == {"id": "z1", "name": "Mat", "points": [[0.2, 0.4], [0.6, 0.4], [0.6, 0.9], [0.2, 0.9]]}
    assert [x["name"] for x in z] == ["Mat", "Zone 4"]


def test_clean_zones_outlines():
    z = clean_zones([{"id": "a", "name": "Rug", "points": [[0.1, 0.5], [0.6, 0.5], [0.8, 0.9], [-0.2, 0.9], [-0.2, 0.9]]},
                     {"name": "Line", "points": [[0.1, 0.1], [0.5, 0.5], [0.1, 0.1]]},     # no area
                     {"name": "Two", "points": [[0.1, 0.1], [0.5, 0.5]]},
                     {"name": "Junk", "points": [["a", 1], [2]]}])
    assert z == [{"id": "a", "name": "Rug", "points": [[0.1, 0.5], [0.6, 0.5], [0.8, 0.9], [0.0, 0.9]]}]


# The floor of a corner seen by a high camera: a slanted shape, not a box.
SLANTED = {"id": "s", "name": "Block area", "points": [[0.4, 0.5], [0.6, 0.5], [0.8, 0.9], [0.2, 0.9]]}
NEXT_DOOR = {"id": "n", "name": "Sand tray", "points": [[0.6, 0.5], [0.9, 0.5], [0.9, 0.7], [0.7, 0.7]]}


def test_zone_at_outline():
    assert zone_at(0.5, 0.7, [SLANTED]) == "Block area"
    assert zone_at(0.25, 0.55, [SLANTED]) is None          # inside its bounding box, but not on its floor
    assert zone_at(0.3, 0.7, [SLANTED]) == "Block area"    # on the slanted edge counts as inside
    assert zone_at(0.65, 0.55, [SLANTED, NEXT_DOOR]) == "Sand tray"   # a box around Block area would claim this


def test_overlap_uses_outline_area():
    whole = {"id": "w", "name": "Whole room", "rect": [0, 0, 1, 1]}    # old-style zone still works
    assert zone_at(0.5, 0.7, [whole, SLANTED]) == "Block area"
    assert abs(polygon_area(SLANTED["points"]) - 0.16) < 1e-9
    assert point_in_zone(0.5, 0.5, rect_points([0.2, 0.2, 0.8, 0.8]))


def test_touching_zones_do_not_overlap():
    a, b = rect_points([0.1, 0.1, 0.4, 0.5]), rect_points([0.4, 0.2, 0.7, 0.45])     # share the edge x = 0.4
    assert overlap_area(a, b) == 0
    left = [[0.2, 0.5], [0.5, 0.5], [0.4, 0.9], [0.0, 0.9]]                           # floor split along a slant
    right = [[0.5, 0.5], [0.8, 0.5], [0.9, 0.9], [0.4, 0.9]]
    assert overlap_area(left, right) == 0
    assert overlap_area(rect_points([0, 0, 0.2, 0.2]), rect_points([0.5, 0.5, 1, 1])) == 0


def test_overlap_area_and_find_overlaps():
    a, c = rect_points([0.1, 0.1, 0.5, 0.5]), rect_points([0.4, 0.4, 0.6, 0.6])
    assert abs(overlap_area(a, c) - 0.01) < 0.0005
    assert abs(overlap_area(a, a) - 0.16) < 0.001                                     # same outline twice
    zones = [{"name": "Door", "points": a}, {"name": "Mat", "points": c},
             {"name": "Bed", "points": rect_points([0.5, 0.0, 0.9, 0.1])}]            # only touches Door's corner
    assert find_overlaps(zones) == [("Door", "Mat")]
    sliver = rect_points([0.5 - 0.0004, 0.1, 0.9, 0.5])                                # 1-pixel overlap: ignored
    assert find_overlaps([{"name": "A", "points": a}, {"name": "B", "points": sliver}]) == []


def test_coverage():
    assert coverage([]) == 0
    zones = [{"name": "A", "points": rect_points([0, 0, 0.5, 0.5])}, {"name": "B", "rect": [0.5, 0, 1, 0.5]}]
    assert abs(coverage(zones) - 0.5) < 1e-9


def test_shape_mismatch():
    assert not shape_mismatch((720, 1280, 3), (1080, 1920, 3))      # same 16:9, different size
    assert shape_mismatch((720, 1280, 3), (480, 640, 3))            # 16:9 vs 4:3
    assert not shape_mismatch((720, 1280), (730, 1280))             # within 5%


def test_safe_name():
    assert safe_name("Room 2 / K1") == "Room_2_K1"
    assert safe_name("../../etc") == "etc"
    assert safe_name("  ") == "room"


def test_save_load_round_trip(tmp_path):
    snap = np.full((60, 80, 3), 120, np.uint8)
    save_room("Room 2", ZONES[1:], snap, source="webcam 0", root=tmp_path)
    assert list_rooms(tmp_path) == ["Room 2"]
    room = load_room("Room 2", tmp_path)
    assert room["source"] == "webcam 0" and [z["name"] for z in room["zones"]] == ["Reading corner", "Main door"]
    assert load_snapshot("Room 2", tmp_path).shape == snap.shape
    assert load_room("Nope", tmp_path) is None
    assert list_rooms(tmp_path / "missing") == []


def test_room_for_clip(tmp_path):
    save_room("Distracted", ZONES, source="clip Child Walking out Demo.mp4", root=tmp_path)
    save_room("walking out looking", ZONES, source="webcam 0", root=tmp_path)
    assert room_for_clip("Child Walking out Demo.mp4", tmp_path) == "Distracted"            # by saved source
    assert room_for_clip("videos/Child Walking out Demo.mp4", tmp_path) == "Distracted"
    assert room_for_clip("Walking Out Looking.mp4", tmp_path) == "walking out looking"     # by name
    save_room("Child on desk demo.mp4", ZONES, root=tmp_path)
    assert room_for_clip("Child on desk demo.mp4", tmp_path) == "Child on desk demo.mp4"    # named like the file
    assert room_for_clip("other.mp4", tmp_path) is None


def test_similar_names_do_not_overwrite(tmp_path):
    for i, name in enumerate(["Room 2", "Room_2", "教室", "幼儿园"]):
        save_room(name, [{"name": f"Z{i}", "rect": [0, 0, 0.5, 0.5]}], root=tmp_path)
    assert list_rooms(tmp_path) == sorted(["Room 2", "Room_2", "教室", "幼儿园"])
    assert [load_room(n, tmp_path)["zones"][0]["name"] for n in ["Room 2", "Room_2", "教室", "幼儿园"]] ==         ["Z0", "Z1", "Z2", "Z3"]
    save_room("Room_2", [{"name": "New", "rect": [0, 0, 0.5, 0.5]}], root=tmp_path)    # same name: updated in place
    assert load_room("Room_2", tmp_path)["zones"][0]["name"] == "New"
    assert len(list(tmp_path.glob("*.json"))) == 4


def test_damaged_room_file_is_skipped(tmp_path):
    save_room("Good", [{"name": "Mat", "rect": [0, 0, 0.5, 0.5]}], root=tmp_path)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "noname.json").write_text("{}", encoding="utf-8")
    assert list_rooms(tmp_path) == ["Good"]


def test_grab_frame_from_image(tmp_path):
    import cv2
    p = tmp_path / "room.png"
    cv2.imwrite(str(p), np.zeros((30, 40, 3), np.uint8))
    assert grab_frame(p).shape == (30, 40, 3)


def test_distance_to_zone():
    sq = {"name": "Mat", "points": [[0.2, 0.2], [0.4, 0.2], [0.4, 0.4], [0.2, 0.4]]}
    assert distance_to_zone(0.3, 0.3, sq) == 0.0             # inside
    assert distance_to_zone(0.4, 0.3, sq) == 0.0             # on the edge
    assert abs(distance_to_zone(0.5, 0.3, sq) - 0.1) < 1e-9  # beside an edge
    assert abs(distance_to_zone(0.5, 0.5, sq) - 0.1 * 2 ** 0.5) < 1e-9   # off a corner
    assert abs(distance_to_zone(0.3, 0.45, {"name": "Old", "rect": [0.2, 0.2, 0.4, 0.4]}) - 0.05) < 1e-9


# ---------------------------------------------------------------- alert zones
def test_alert_settings_kept_through_clean_and_save(tmp_path):
    from meerkat.rooms import alert_settings, load_room, save_room
    pts = [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]
    door = {"id": "d", "name": "Door", "points": pts, "kind": "watch", "alert_for": "anyone", "watch_seconds": 5}
    mat = {"id": "m", "name": "Mat", "points": pts, "kind": "normal", "alert_for": "anyone"}
    junk = {"id": "j", "name": "Junk", "points": pts, "kind": "lava", "watch_seconds": "soon"}
    slide = {"id": "s", "name": "Slide", "points": pts, "max_people": "2"}            # a limit on a normal zone
    out = clean_zones([door, mat, junk, slide])
    assert out[0] == {**door, "watch_seconds": 5.0, "busy_seconds": 3.0}                # no limit: no max_people
    assert out[1] == {"id": "m", "name": "Mat", "points": pts}           # normal zones carry no settings
    assert out[2] == {"id": "j", "name": "Junk", "points": pts}          # unknown kind: normal
    assert out[3] == {"id": "s", "name": "Slide", "points": pts, "max_people": 2, "alert_for": "children"}
    assert alert_settings({"name": "old"}) == {"kind": "normal", "alert_for": "children", "watch_seconds": 10.0,
                                               "max_people": None}
    assert alert_settings({"max_people": "lots"})["max_people"] is None                # junk: no limit
    assert alert_settings({"max_people": -2})["max_people"] == 0
    save_room("R", [door], root=tmp_path)
    assert load_room("R", root=tmp_path)["zones"][0]["kind"] == "watch"


def test_role_ref_saved_kept_by_zone_edits_and_forgotten(tmp_path):
    from meerkat.rooms import ROLE_REF_KEEP, load_room, save_role_ref, save_room
    zones = [{"name": "Mat", "rect": [0, 0, 0.5, 0.5]}]
    assert not save_role_ref("Nowhere", {"horizon": None, "adult_sizes": [0.8]}, root=tmp_path)
    save_room("Room 1", zones, root=tmp_path)
    assert "role_ref" not in load_room("Room 1", root=tmp_path)
    assert save_role_ref("Room 1", {"horizon": 0.1, "adult_sizes": [0.5 + i / 100 for i in range(30)]}, root=tmp_path)
    ref = load_room("Room 1", root=tmp_path)["role_ref"]
    assert ref["horizon"] == 0.1 and len(ref["adult_sizes"]) == ROLE_REF_KEEP and ref["adult_sizes"][-1] == 0.79
    save_room("Room 1", zones + [{"name": "Door", "rect": [0.6, 0, 1, 0.5]}], root=tmp_path)   # zones edited
    assert load_room("Room 1", root=tmp_path)["role_ref"] == ref
    save_role_ref("Room 1", None, root=tmp_path)
    assert "role_ref" not in load_room("Room 1", root=tmp_path)


def test_role_ref_dropped_when_the_camera_changes(tmp_path):
    import numpy as np
    from meerkat.rooms import load_room, save_role_ref, save_room
    zones = [{"name": "Mat", "rect": [0, 0, 0.5, 0.5]}]
    save_room("Room 1", zones, np.zeros((72, 128, 3), np.uint8), root=tmp_path)
    save_role_ref("Room 1", {"horizon": None, "adult_sizes": [0.8]}, root=tmp_path)
    save_room("Room 1", zones, np.zeros((144, 256, 3), np.uint8), root=tmp_path)     # same shape, bigger
    assert "role_ref" in load_room("Room 1", root=tmp_path)
    save_room("Room 1", zones, np.zeros((120, 120, 3), np.uint8), root=tmp_path)     # another camera
    assert "role_ref" not in load_room("Room 1", root=tmp_path)
