"""The dashboard's rooms come from Room setup / the Camera tab (dashboard/store.py: merge_rooms, refresh_rooms).
conftest.py points the store at a throwaway database."""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import store  # noqa: E402  (same module name the dashboard server uses)
from safecradle.rooms import save_room  # noqa: E402


def box(x1, y1, x2, y2):
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


K1_ZONES = [
    {"id": "a", "name": "Main door", "kind": "watch", "points": box(0.0, 0.0, 0.2, 0.2)},
    {"id": "b", "name": "Store room", "kind": "out_of_bounds", "points": box(0.3, 0.0, 0.5, 0.2)},
    {"id": "c", "name": "Changing mat", "kind": "task", "points": box(0.6, 0.0, 0.8, 0.2)},
    {"id": "d", "name": "Rug", "points": box(0.0, 0.5, 0.2, 0.7)},
    {"id": "e", "name": "Slide", "max_people": 3, "points": box(0.3, 0.5, 0.5, 0.7)},
]


def test_merge_rooms_joins_sample_rooms_and_adds_new_ones():
    sample = copy.deepcopy(store.SAMPLE_ROOMS)
    rooms = store.merge_rooms(sample, [{"name": "K1", "zones": K1_ZONES},
                                       {"name": "Room 2", "zones": [K1_ZONES[1]]},
                                       {"name": "Hall", "zones": [K1_ZONES[3], K1_ZONES[2]]}])
    assert sample == store.SAMPLE_ROOMS                          # pure: the sample rooms are not edited
    by_id = {r["id"]: r for r in rooms}
    k1 = by_id["k1"]                                             # "K1" is the sample room Kindergarten 1
    names = [z["name"] for z in k1["zones"]]
    assert names[:3] == ["Main door", "Store room", "Slide"]     # cue zones first, under the names drawn
    assert "Changing mat" not in names and "Rug" not in names    # Task and Normal zones never raise a cue
    assert k1["zones"][0]["id"] == "door"                        # "Main door" keeps the sample door's history
    assert {"window", "nook", "table"} <= {z["id"] for z in k1["zones"]}
    assert by_id["room2"]["name"] == "Room 2" and [z["name"] for z in by_id["room2"]["zones"]] == ["Store room"]
    assert "hall" not in by_id                                   # no zone that can raise a cue: not listed


def test_refresh_rooms_reads_room_setup_and_never_writes_rooms_json(tmp_path, monkeypatch):
    rooms_json = (store.HERE / "rooms.json").read_text(encoding="utf-8")
    monkeypatch.setattr(store, "ROOMS_DIR", tmp_path)
    store.refresh_rooms()
    assert "room2" not in store.ROOMS
    save_room("Room 2", K1_ZONES[:2], root=tmp_path)
    assert store.resolve_room("Room 2") == "room2"               # picked up from the saved file
    assert [z["name"] for z in store.ROOMS["room2"]["zones"]] == ["Main door", "Store room"]
    assert store.resolve_zone("room2", "Store room") == "storeroom"
    assert store.resolve_zone("room2", "Renamed corner") == "renamedcorner"   # unknown: added in memory only
    assert store.ROOMS["k1"]["name"] == "Kindergarten 1"         # sample rooms are still there
    assert store.resolve_room("Video 9") == "video9"             # not saved yet: its own room, not Kindergarten 1
    assert (store.HERE / "rooms.json").read_text(encoding="utf-8") == rooms_json
    day = store.day_view("room2")
    assert day["room_name"] == "Room 2" and [z["name"] for z in day["zones"]][:2] == ["Main door", "Store room"]


def test_furniture_outlines_count_as_cue_zones():
    table = {"id": "t", "name": "Table 1", "no_standing": True, "points": box(0.6, 0.2, 0.9, 0.5)}
    rooms = {r["id"]: r for r in store.merge_rooms(store.SAMPLE_ROOMS, [{"name": "Art room", "zones": [table]}])}
    assert [(z["name"], z["kind"]) for z in rooms["artroom"]["zones"]] == [("Table 1", "climb")]


def test_this_week_survives_cues_from_a_room_that_is_no_longer_listed(tmp_path, monkeypatch):
    from datetime import timedelta
    monkeypatch.setattr(store, "ROOMS_DIR", tmp_path)
    store.refresh_rooms()
    at = store.now().replace(hour=10, minute=0) - timedelta(days=1)
    cid = store.cue_start("Video 9", "Door", teacher_busy=True, busy_reason="at the mat", at=at)  # no saved file
    store.cue_clear(cid)
    (tmp_path / "x.json").write_text('{"name": "x", "zones": []}')   # a room file changes: rooms are rebuilt
    store.refresh_rooms()
    assert store.ROOMS["video9"]["name"] == "Video 9"            # rooms added in memory are kept
    store._EXTRA.pop("video9")                                   # ...and even if it were gone (renamed, deleted):
    (tmp_path / "x.json").write_text('{"name": "x", "zones": [], "v": 2}')
    store.refresh_rooms()
    week = store.week_view()                                     # used to fail with KeyError 'video9'
    assert any(s["room"] == "video9" and s["room_name"] == "video9" for s in week["suggestions"])


def test_only_this_computers_pages_may_use_the_api():
    import http.client
    import threading
    from http.server import ThreadingHTTPServer
    import server
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def call(method, path, headers):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request(method, path, body="{}" if method == "POST" else None, headers=headers)
        r = c.getresponse()
        return r.status, r.getheader("Access-Control-Allow-Origin")
    try:
        own = f"localhost:{port}"
        assert call("GET", "/api/live/rooms", {"Host": own}) == (200, None)           # no CORS header for anyone
        assert call("POST", "/api/live/stop", {"Host": own, "Origin": f"http://{own}"})[0] == 200
        assert call("POST", "/api/live/stop", {"Host": own, "Origin": "https://evil.example"})[0] == 403
        assert call("GET", "/api/live/rooms", {"Host": "evil.example"})[0] == 403      # DNS rebinding
        assert call("POST", "/api/live/stop", {"Host": f"127.0.0.1:{port}"})[0] == 200  # Python callers: no Origin
        assert call("GET", "/api/zone_settings?room=nope", {"Host": own})[0] == 200    # unknown room: no crash
    finally:
        srv.shutdown()
