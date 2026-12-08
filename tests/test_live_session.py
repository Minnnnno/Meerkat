"""The camera loop without Streamlit (safecradle/live_session.py) and the dashboard's Camera tab behind it
(dashboard/camera.py), with a fake camera and fake detections: no YOLO, no webcam, no dashboard database."""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import camera  # noqa: E402
from safecradle.live_session import LiveSession  # noqa: E402
from safecradle.rooms import load_room, save_room  # noqa: E402


def box(x1, y1, x2, y2):
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


ZONES = [{"id": "a", "name": "Store room", "kind": "out_of_bounds", "points": box(0.0, 0.5, 0.4, 1.0)},
         {"id": "b", "name": "Rug", "points": box(0.5, 0.5, 1.0, 1.0)}]


def person(pid, x, y, height=40):
    kp = [[0.0, 0.0, 0.0] for _ in range(17)]
    kp[15], kp[16] = [x - 2, y, 0.9], [x + 2, y, 0.9]
    return {"id": pid, "box": [x - 5, y - height, x + 5, y], "kp": kp}


class FakeSource:
    live = True

    def __init__(self, n=40):
        self.k, self.n, self.closed = 0, n, False

    def read(self):
        if self.closed or self.k >= self.n:
            return None, None
        self.k += 1
        time.sleep(0.002)
        return np.zeros((100, 100, 3), np.uint8), self.k * 0.1

    def close(self):
        self.closed = True


def fakes(n=40):
    return {"load_model": lambda cfg: None, "open_source": lambda s: FakeSource(n),
            "detect": lambda model, frame, cfg: [person(3, 20, 90)]}


def wait(pred, secs=10):
    end = time.monotonic() + secs
    while not pred() and time.monotonic() < end:
        time.sleep(0.01)
    return pred()


def test_session_tracks_zones_alerts_and_ends_with_the_feed():
    frames = []
    sess = LiveSession({"name": "K1", "zones": ZONES}, "0", on_frame=lambda *a: frames.append(a), **fakes()).start()
    assert wait(lambda: sess.status == "stopped")
    assert sess.message == "The camera stopped sending pictures."
    assert sess.frames == 40 and len(frames) == 40
    assert sess.people[0]["zone"] == "Store room"
    assert sess.notices and "Store room" in sess.notices[0][1]       # one alert: (title, body, tag)
    st = sess.state(since=0)
    assert st["notice_count"] == len(sess.notices) and st["notices"][0]["body"].endswith("Store room")
    assert "Store room" in st["panels"]["zones"] and "Store room" in st["panels"]["alerts"]
    assert sess.frame is not None                                     # newest picture kept for Edit zones


def test_session_tags_and_options_apply_while_running():
    sess = LiveSession({"name": "K1", "zones": ZONES}, "0", **fakes(n=10 ** 6)).start()
    try:
        assert wait(lambda: sess.frames > 2)
        sess.tag(3, "adult")
        assert wait(lambda: sess.people and sess.people[0]["tagged"])
        assert sess.people[0]["role"] == "adult"
        sess.set_options(guess_roles=True, show_zones=False)
        assert sess.cfg["live_roles"] == "auto" and sess.options["show_zones"] is False
        sess.tag(None, "clear")
        assert not sess.tracker.tags
    finally:
        sess.stop()
    assert sess.status == "stopped"


def test_session_reports_a_camera_that_will_not_open():
    def broken(source):
        raise ValueError("Cannot open camera or video: 7")
    stopped = []
    sess = LiveSession({"name": "K1", "zones": ZONES}, "7", load_model=lambda cfg: None, open_source=broken,
                       on_stop=stopped.append).start()
    assert wait(lambda: sess.status == "error")
    assert "Cannot open camera" in sess.message and stopped == [sess]


class FakeStore:
    def __init__(self):
        self.calls = []

    def heartbeat(self, room, label):
        self.calls.append(("beat", room))

    def cue_start(self, room, zone, tier, teacher_busy, busy_reason):
        self.calls.append(("start", room, zone))
        return "cue1"

    def cue_clear(self, cid, cleared_by):
        self.calls.append(("clear", cid))


class FakeFrames:
    def __init__(self):
        self.names, self.vision, self.vision_at = [], {}, 0

    def put(self, name, data):
        self.names.append(name)


def make_camera(tmp_path, monkeypatch, n=40):
    monkeypatch.setattr(camera, "ROOMS_DIR", tmp_path)
    store, frames = FakeStore(), FakeFrames()
    cam = camera.Camera(frames, store, session_factory=lambda room, source, **kw: LiveSession(room, source, **fakes(n), **kw))
    return cam, store, frames


def test_camera_tab_runs_the_room_and_records_cues_in_process(tmp_path, monkeypatch):
    save_room("K1", ZONES, np.zeros((100, 100, 3), np.uint8), "webcam 0", root=tmp_path)
    cam, store, frames = make_camera(tmp_path, monkeypatch)
    assert cam.rooms()["rooms"] == [{"name": "K1", "source": "0", "zones": 2, "adult_sizes": 0}]
    cam.start("K1", "0")
    assert wait(lambda: not cam.session.running)
    assert wait(lambda: ("clear", "cue1") in store.calls)
    assert ("start", "K1", "Store room") in store.calls                # the alert became a dashboard cue
    assert wait(lambda: {"camera", "model"} <= set(frames.names))     # pictures for the Camera tab's streams
    st = cam.state("K1")
    assert st["running"] is False and st["message"] == "The camera stopped sending pictures."
    assert "Store room" in st["panels"]["alerts"]                     # the alert history outlives the session
    cam.clear_alerts()
    assert "Store room" not in cam.state("K1")["panels"]["alerts"]


def test_camera_tab_edits_zones_and_makes_new_rooms(tmp_path, monkeypatch):
    save_room("K1", ZONES, np.zeros((100, 100, 3), np.uint8), "webcam 0", root=tmp_path)
    cam, _, _ = make_camera(tmp_path, monkeypatch)
    ed = cam.edit_begin("K1")                                         # camera off: the saved snapshot
    assert ed["image"].startswith("data:image/jpeg") and [z["name"] for z in ed["zones"]] == ["Store room", "Rug"]
    assert ed["kinds"]["task"] == "Task area"
    try:
        cam.start("K1", "0")
        raise AssertionError("starting while editing should be refused")
    except ValueError:
        pass
    changed = [dict(ZONES[0], kind="watch", watch_seconds=5, busy_seconds=2), dict(ZONES[1], max_people=3)]
    out = cam.edit_save(changed)
    assert out["message"] == "Saved 2 zones for 'K1'."
    zones = load_room("K1", tmp_path)["zones"]
    assert zones[0]["kind"] == "watch" and zones[0]["watch_seconds"] == 5 and zones[0]["busy_seconds"] == 2
    assert zones[1]["max_people"] == 3

    pic = tmp_path / "room.png"
    cv2.imwrite(str(pic), np.full((60, 80, 3), 128, np.uint8))
    ed = cam.edit_begin(new_name="Hall", source=str(pic))            # new room from a picture (faces blurred)
    assert ed["new"] and ed["zones"] == []
    overlapping = [{"id": "x", "name": "A", "points": box(0, 0, 0.6, 0.6)},
                   {"id": "y", "name": "B", "points": box(0.4, 0.4, 1, 1)}]
    assert camera.zone_check(overlapping)["overlaps"] == [["A", "B"]]
    try:
        cam.edit_save(overlapping)
        raise AssertionError("overlapping zones should be refused")
    except ValueError as e:
        assert "overlap" in str(e)
    cam.edit_save([overlapping[0]])
    hall = load_room("Hall", tmp_path)
    assert hall["source"] == "photo" and [z["name"] for z in hall["zones"]] == ["A"]


def test_sources_are_resolved_and_never_saved_as_addresses():
    assert camera.label_for_room("0") == "webcam 0"
    assert camera.label_for_room("rtsp://user:pw@cam/stream") is None
    assert camera.label_for_room("videos/a.mp4") == "clip a.mp4"
    assert camera.source_from_label("clip a.mp4") == "videos/a.mp4"
    assert camera.resolve_source("rtsp://cam") == "rtsp://cam"


def test_each_session_has_its_own_id_for_the_alert_count():
    a = LiveSession({"name": "K1", "zones": ZONES}, "0", **fakes())
    b = LiveSession({"name": "K1", "zones": ZONES}, "0", **fakes())
    assert a.id != b.id and a.state()["session"] == a.id
