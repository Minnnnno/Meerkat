"""Step 1 (slow): run YOLOv8-pose with tracking and store every person's keypoints.

Output is a plain dict so it can be saved as JSON and re-analysed instantly
with different thresholds, without running the model again.
"""
import os
import tempfile

import cv2
import numpy as np

from .live import torso_colour

LOW_CONF = 0.1        # weaker detections only keep an existing person tracked, they never start a new one
KEEP_SECONDS = 2.0    # remember someone hidden from view for this long
CUT_DIFF = 25         # average brightness change (0-255) between frames that means a scene cut


def _tracker_file(cfg, fps):
    """BoT-SORT settings: follows people by movement and appearance."""
    settings = {
        "tracker_type": "botsort", "track_high_thresh": cfg["conf"], "track_low_thresh": LOW_CONF,
        "new_track_thresh": min(cfg["conf"] + 0.1, 0.95), "track_buffer": max(5, round(KEEP_SECONDS * fps)),
        "match_thresh": 0.8, "fuse_score": True, "gmc_method": "sparseOptFlow",
        "proximity_thresh": 0.5, "appearance_thresh": 0.8, "with_reid": True, "model": "auto",
    }
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(f"{k}: {v}" for k, v in settings.items()))
    return path


def _thumb(frame):
    return cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36), interpolation=cv2.INTER_AREA).astype(float)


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

    tracker = _tracker_file(cfg, info["fps"] / stride)
    cap = cv2.VideoCapture(str(path))
    frames = []
    idx = shot = id_base = top_id = 0
    prev = None
    while True:
        ok, frame = cap.read()
        if not ok or idx >= max_frames:
            break
        if idx % stride == 0:
            thumb = _thumb(frame)
            if prev is not None and np.abs(thumb - prev).mean() > CUT_DIFF:
                shot += 1                      # scene cut: nobody carries over, so start new IDs
                id_base = top_id
                model.predictor.trackers[0].reset()
            prev = thumb
            res = model.track(
                frame, persist=True, tracker=tracker, conf=LOW_CONF,
                imgsz=cfg["imgsz"], classes=[0], verbose=False,
            )[0]
            people = []
            if res.boxes is not None and len(res.boxes) and res.keypoints is not None:
                boxes = res.boxes.xyxy.cpu().numpy()
                confs = res.boxes.conf.cpu().numpy()
                ids = res.boxes.id.cpu().numpy().astype(int) if res.boxes.id is not None else None
                kps = res.keypoints.data.cpu().numpy()  # (n, 17, 3)
                for j in range(len(boxes)):
                    if ids is None:
                        continue  # tracker not yet confirmed this person
                    pid = id_base + int(ids[j])
                    top_id = max(top_id, pid)
                    people.append({
                        "id": pid,
                        "conf": round(float(confs[j]), 2),
                        "box": [round(float(v), 1) for v in boxes[j]],
                        "kp": np.round(kps[j], 2).tolist(),
                        "col": torso_colour(frame, kps[j]),
                    })
            frames.append({"i": idx, "t": round(idx / info["fps"], 4), "shot": shot, "people": people})
            if progress and total:
                progress(min(idx / total, 1.0), f"Pose tracking frame {idx}/{total}")
        idx += 1
    cap.release()
    os.remove(tracker)
    if progress:
        progress(1.0, "Pose tracking done")
    return {"video": info, "stride": stride, "frames": frames, "has_colour": True}
