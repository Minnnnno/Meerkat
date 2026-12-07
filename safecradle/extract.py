"""Step 1 (slow): run YOLOv8-pose with tracking and store every person's keypoints.

Output is a plain dict so it can be saved as JSON and re-analysed instantly
with different thresholds, without running the model again.
"""
import cv2
import numpy as np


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


def torso_colour(frame, kp, kp_conf=0.3):
    """Median shirt colour (OpenCV Lab) between shoulders and hips, or None if hidden."""
    kp = np.asarray(kp, float)
    if (kp[[5, 6], 2] < kp_conf).any():
        return None
    sh = kp[[5, 6], :2]
    width = np.linalg.norm(sh[0] - sh[1])
    hips = kp[[11, 12], :2] if (kp[[11, 12], 2] >= kp_conf).all() else sh + [0, 1.2 * width]
    quad = np.array([sh[0], sh[1], hips[1], hips[0]])
    quad = quad.mean(0) + 0.7 * (quad - quad.mean(0))          # stay inside the shirt
    x1, y1 = np.maximum(quad.min(0).astype(int), 0)
    x2, y2 = np.minimum(quad.max(0).astype(int) + 1, [frame.shape[1], frame.shape[0]])
    if x2 - x1 < 3 or y2 - y1 < 3:
        return None
    lab = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return [int(v) for v in np.median(lab, axis=0)]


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
            res = model.track(
                frame, persist=True, tracker="bytetrack.yaml", conf=cfg["conf"],
                imgsz=cfg["imgsz"], classes=[0], verbose=False,
            )[0]
            people = []
            if res.boxes is not None and len(res.boxes) and res.keypoints is not None:
                boxes = res.boxes.xyxy.cpu().numpy()
                ids = res.boxes.id.cpu().numpy().astype(int) if res.boxes.id is not None else None
                kps = res.keypoints.data.cpu().numpy()  # (n, 17, 3)
                for j in range(len(boxes)):
                    if ids is None:
                        continue  # tracker not yet confirmed this person
                    people.append({
                        "id": int(ids[j]),
                        "box": [round(float(v), 1) for v in boxes[j]],
                        "kp": np.round(kps[j], 2).tolist(),
                        "col": torso_colour(frame, kps[j]),
                    })
            frames.append({"i": idx, "t": round(idx / info["fps"], 4), "people": people})
            if progress and total:
                progress(min(idx / total, 1.0), f"Pose tracking frame {idx}/{total}")
        idx += 1
    cap.release()
    if progress:
        progress(1.0, "Pose tracking done")
    return {"video": info, "stride": stride, "frames": frames, "has_colour": True}
