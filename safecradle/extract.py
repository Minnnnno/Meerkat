"""Step 1 (slow): run YOLOv8-pose with tracking and store every person's keypoints.

Output is a plain dict so it can be saved as JSON and re-analysed instantly
with different thresholds, without running the model again.
"""
import cv2

from .live import detect_people, torso_colour


def video_info(path):
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if fps <= 1 or fps > 240:
        fps = 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    return {"fps": fps, "frames": n, "width": w, "height": h}


def add_colours(path, raw):
    """Fill in shirt colours for pose results cached before colours were stored."""
    wanted = {f["i"]: f for f in raw["frames"]}
    cap = cv2.VideoCapture(str(path))
    for idx in range(max(wanted, default=-1) + 1):
        ok, frame = cap.read()
        if not ok:
            break
        for p in wanted.get(idx, {}).get("people", []):
            p["col"] = torso_colour(frame, p["kp"])
    cap.release()
    raw["has_colour"] = True
    return raw


def extract(path, cfg, progress=None):
    """Run pose + tracking. progress(fraction, message) is called as it goes."""
    from ultralytics import YOLO  # imported here so tests run without ultralytics

    info = video_info(path)
    model = YOLO(cfg["model"])
    stride = max(1, int(cfg["frame_stride"]))
    max_frames = int(cfg["max_seconds"] * info["fps"])
    total = min(info["frames"] or max_frames, max_frames)

    cap = cv2.VideoCapture(str(path))
    frames = []
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok or idx >= max_frames:
            break
        if idx % stride == 0:
            people = detect_people(model, frame, cfg)
            frames.append({"i": idx, "t": round(idx / info["fps"], 4), "people": people})
            if progress and total:
                progress(min(idx / total, 1.0), f"Pose tracking frame {idx}/{total}")
        idx += 1
    cap.release()
    if progress:
        progress(1.0, "Pose tracking done")
    return {"video": info, "stride": stride, "frames": frames, "has_colour": True}
