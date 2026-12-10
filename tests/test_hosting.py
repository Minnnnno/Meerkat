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


def test_only_committed_demo_clips_are_deployed():
    """A local videos/ folder may hold other footage: only the listed demo clips may reach the public app."""
    import shutil
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    lines = (root / ".vercelignore").read_text(encoding="utf-8").splitlines()
    assert "videos/*" in lines
    allowed = {l[1:] for l in lines if l.startswith("!videos/")}
    assert allowed and all((root / name).is_file() for name in allowed)
    if shutil.which("git"):
        tracked = subprocess.run(["git", "ls-files", "videos/*.mp4"], cwd=root, capture_output=True, text=True).stdout
        assert set(tracked.split("\n")) - {""} <= allowed, "add new demo clips to .vercelignore"
    docker = (root / ".dockerignore").read_text(encoding="utf-8").split()
    assert ".env" in docker and ".env*" in docker


def test_inline_media_puts_the_file_in_the_address(monkeypatch):
    from streamlit.runtime.media_file_storage import MediaFileKind
    from streamlit.runtime.memory_media_file_storage import MemoryMediaFileStorage
    monkeypatch.setattr(MemoryMediaFileStorage, "get_url", MemoryMediaFileStorage.get_url)   # restored afterwards
    hosting.inline_media()
    store = MemoryMediaFileStorage("/media")
    file_id = store.load_and_get_id(b"abc", "video/mp4", MediaFileKind.MEDIA)
    assert store.get_url(file_id) == "data:video/mp4;base64,YWJj"
    file_id = store.load_and_get_id(b"abc", "text/csv", MediaFileKind.DOWNLOADABLE, "events.csv")
    assert store.get_url(file_id) == "data:text/csv;filename=events.csv;base64,YWJj"
