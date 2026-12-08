import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle.rooms import (clean_zones, coverage, distance_to_zone, find_overlaps, grab_frame, list_rooms,  # noqa: E402
                              load_room, load_snapshot, overlap_area, point_in_zone, polygon_area, rect_points,
                              safe_name, save_room, shape_mismatch, zone_at)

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
