"""The replay site (replay/build.py): page files and the room, without running the pose model."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _build():
    spec = importlib.util.spec_from_file_location("replay_build", ROOT / "replay" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_site_page_loads_the_replay_before_the_app(tmp_path):
    b = _build()
    b.build_site(tmp_path)
    index = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert index.index("replay.js") < index.index("app.js")
    assert b.LABEL in index
    for name in ("app.js", "style.css", "live-ui.css", "replay.css", "wrist.html", "brand/meerkat-icon.svg"):
        assert (tmp_path / name).is_file(), name
    wrist = (tmp_path / "wrist.html").read_text(encoding="utf-8")
    assert "MEERKAT_REPLAY" in wrist and "/app/static/fonts/" not in wrist


def test_demo_room_zones_are_valid():
    from meerkat.rooms import alert_settings, clean_zones
    room = json.loads((ROOT / "replay" / "demo_room.json").read_text(encoding="utf-8"))
    zones = clean_zones(room["zones"])
    assert len(zones) == len(room["zones"])
    kinds = {z["name"]: alert_settings(z)["kind"] for z in zones}
    assert kinds["Craft table"] == "task" and kinds["Chair stack"] == "watch"
    assert any(z.get("no_standing") for z in zones)


def test_only_the_site_is_deployed():
    ignore = (ROOT / ".vercelignore").read_text(encoding="utf-8").split()
    assert "/*" in ignore and "!site" in ignore
    assert json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["outputDirectory"] == "site"
