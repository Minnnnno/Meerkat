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
    for name in ("app.js", "style.css", "live-ui.css", "replay.css", "wrist.html", "brand/meerkat-icon.svg",
                 "zone-editor.js", "worker.js", "py/engine.py", "py/meerkat/live.py"):
        assert (tmp_path / name).is_file(), name
    wrist = (tmp_path / "wrist.html").read_text(encoding="utf-8")
    assert "MEERKAT_REPLAY" in wrist and "/app/static/fonts/" not in wrist


def _engine():
    spec = importlib.util.spec_from_file_location("replay_engine", ROOT / "replay" / "engine.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _standing(pid, x, y, w=1000, h=1000):
    """A person whose feet are at (x, y), as frame fractions."""
    px, py = x * w, y * h
    kp = [[px, py - 200 + 12 * i, 0.9] for i in range(15)] + [[px - 5, py, 0.9], [px + 5, py, 0.9]]
    return {"id": pid, "box": [px - 30, py - 210, px + 30, py], "kp": kp, "col": None}


def test_engine_follows_edited_zones_and_tags():
    engine = _engine()
    clip = {"fps": 10, "width": 1000, "height": 1000, "frames": [[_standing(1, 0.5, 0.5)] for _ in range(30)]}
    zone = {"id": "z1", "name": "Door", "kind": "out_of_bounds", "points": [[0.4, 0.4], [0.6, 0.4], [0.6, 0.6], [0.4, 0.6]]}
    inside = engine.compute(clip, {"name": "R", "zones": [zone]}, {})
    assert [a["kind"] for a in inside["log"]] == ["out_of_bounds"] and inside["notices"]
    assert len(inside["frames"]) == 30 and "CHILD 1 - Door" in inside["drawings"][inside["frames"][-1]]["people"][0]["label"]
    elsewhere = {**zone, "points": [[0.0, 0.0], [0.1, 0.0], [0.1, 0.1]]}
    assert not engine.compute(clip, {"name": "R", "zones": [elsewhere]}, {})["log"]
    assert not engine.compute(clip, {"name": "R", "zones": [zone]}, {"1": "adult"})["log"]


def test_clip_alerts_become_the_dashboards_cues():
    tl = {"log": [{"kind": "watch", "zone": "Door", "start": 1.0, "end": 1.5},
                  {"kind": "left", "zone": "Mat", "start": 1.0, "end": 2.0}],
          "frames": [0] * 10 + [1] * 30 + [0] * 5,
          "drawings": [{"alerting": [], "people": []},
                       {"alerting": ["Door"], "people": [{"busy": True, "zone": "Desk"}]}]}
    assert _build().clip_cues(tl, 10) == [{"zone": "Door", "start": 1.0, "seconds": 3, "tier": 2, "busy": True,
                                           "busy_reason": "at the desk"}]


def test_every_demo_teacher_belongs_to_a_room():
    rooms = {p.stem for p in (ROOT / "rooms").glob("*.json")}
    teachers = json.loads((ROOT / "replay" / "teachers.json").read_text(encoding="utf-8"))
    assert set(teachers) <= rooms


def test_vercel_runs_the_app_without_live_view_or_secrets():
    ignore = (ROOT / ".vercelignore").read_text(encoding="utf-8").split()
    assert ignore[ignore.index("/*") + 1:].count("!.env") == 0 and "pages/2_Live_view.py" in ignore
    assert json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["framework"] == "container"
    assert "streamlit run cloud.py" in (ROOT / "Dockerfile.vercel").read_text(encoding="utf-8")
