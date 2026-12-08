import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def no_pose_model(request, monkeypatch):
    """Pages blur faces on new pictures with the pose model (privacy.blur_snapshot); tests use a stand-in that
    records the call, so they need no YOLO. test_privacy.py tests the real one with a fake model."""
    if request.module.__name__.endswith("test_privacy"):
        yield None
        return
    from safecradle import privacy
    calls = []

    def fake(frame, cfg, model=None):
        calls.append(frame.shape)
        return frame.copy()
    monkeypatch.setattr(privacy, "blur_snapshot", fake)
    yield calls
