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
                    })
            frames.append({"i": idx, "t": round(idx / info["fps"], 4), "people": people})
            if progress and total:
                progress(min(idx / total, 1.0), f"Pose tracking frame {idx}/{total}")
        idx += 1
    cap.release()
    if progress:
        progress(1.0, "Pose tracking done")
    return {"video": info, "stride": stride, "frames": frames}
