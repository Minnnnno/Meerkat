"""The online demo's per-visitor workspaces (meerkat/hosting.py)."""
import os
import time

from meerkat import hosting, pipeline, rooms


def test_local_run_uses_the_usual_folders(monkeypatch):
    monkeypatch.delenv("MEERKAT_HOSTED", raising=False)
    w = hosting.workspace({})
    assert (str(w.uploads), str(w.runs), w.rooms, w.staff) == ("uploads", "runs", rooms.ROOMS_DIR, pipeline.STAFF_FILE)


def test_online_visitors_do_not_share_rooms(monkeypatch, tmp_path):
    monkeypatch.setenv("MEERKAT_HOSTED", "1")
    monkeypatch.setattr(hosting, "BASE", tmp_path / "demo")
    monkeypatch.setattr(rooms, "ROOMS_DIR", tmp_path / "shipped")
    zones = [{"name": "Door", "points": [[0, 0], [0.5, 0], [0.5, 0.5]]}]
    rooms.save_room("Shipped", zones, root=tmp_path / "shipped")
    a, b = hosting.workspace({}), hosting.workspace({})
    assert a.uploads != b.uploads and a.runs != b.runs and a.staff != b.staff
    rooms.save_room("Mine", zones, root=a.rooms)
    assert rooms.list_rooms(a.rooms) == ["Mine", "Shipped"]
    assert rooms.list_rooms(b.rooms) == ["Shipped"]
    assert rooms.list_rooms(tmp_path / "shipped") == ["Shipped"]


def test_old_workspaces_are_deleted(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir(), new.mkdir()
    then = time.time() - 7 * 3600
    os.utime(old, (then, then))
    hosting.clear_old(tmp_path)
    assert not old.exists() and new.exists()
