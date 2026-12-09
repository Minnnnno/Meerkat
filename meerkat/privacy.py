"""Face blurring for privacy, from the pose keypoints the app already has.

Only the head of each detected person is blurred, so nothing else in the picture (posters, toys, patterned walls)
is ever blurred by mistake. The head is found from, best first: the face points (nose, eyes, ears), the shoulders
(someone facing away), or the top of the person's box. HeadMemory keeps blurring where a head was for a moment
after the detector misses a person, so a face does not flash into view. Pure Python apart from blur_snapshot,
which runs the pose model on a still picture (ultralytics imported only there).
"""
import numpy as np
import cv2

FACE = [0, 1, 2, 3, 4]        # nose, eyes, ears
SHOULDERS = [5, 6]


def head_box(kp, box, cfg):
    """(x1, y1, x2, y2) of a person's head in frame pixels, clamped to their box (plus a small margin)."""
    kp = np.asarray(kp, float)
    x1, y1, x2, y2 = [float(v) for v in box]
    bw, bh = max(x2 - x1, 1.0), max(y2 - y1, 1.0)
    conf, pad = cfg["kp_conf"], cfg.get("blur_pad", 1.0)
    face = kp[FACE][kp[FACE, 2] > conf, :2]
    sh = kp[SHOULDERS][kp[SHOULDERS, 2] > conf, :2]
    sh_w = float(abs(sh[0, 0] - sh[1, 0])) if len(sh) == 2 else 0.0
    if len(face):
        cx, cy = face.mean(axis=0)
        spread = float(max(np.ptp(face[:, 0]), np.ptp(face[:, 1]))) if len(face) > 1 else 0.0
        size = max(spread, 0.5 * sh_w, 0.10 * bh) * pad
        hx1, hx2, hy1, hy2 = cx - size, cx + size, cy - 1.2 * size, cy + 1.0 * size   # more above: hair, forehead
    elif len(sh) == 2 and sh_w > 0:
        cx, sy = sh.mean(axis=0)
        size = 0.6 * sh_w * pad
        hx1, hx2, hy1, hy2 = cx - size, cx + size, sy - 2.2 * size, sy
    else:
        top = cfg.get("blur_box_top", 0.25) * bh * pad
        hx1, hx2, hy1, hy2 = x1, x2, y1, y1 + top
    m = 0.05 * bw   # never far from the person
    return (max(hx1, x1 - m), max(hy1, y1 - m), min(hx2, x2 + m), min(hy2, y2))


class HeadMemory:
    """Last head box of each person, so a person missed for up to `hold` seconds stays blurred."""

    def __init__(self, hold=1.0):
        self.hold = hold
        self.last = {}   # id -> (t, box)

    def boxes(self, current, t):
        """current: {id: box} seen now. Returns those plus the boxes of people missed for <= hold seconds."""
        for pid, b in current.items():
            self.last[pid] = (t, b)
        for pid in [p for p, (seen, _) in self.last.items() if t - seen > self.hold]:
            del self.last[pid]
        return [b for _, b in self.last.values()]


def pixelate(img, x1, y1, x2, y2, blocks=6):
    """Replace a region with a coarse mosaic (about `blocks` cells across), slightly smoothed: not reversible."""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = max(int(x1), 0), max(int(y1), 0), min(int(np.ceil(x2)), w), min(int(np.ceil(y2)), h)
    if x2 - x1 < 2 or y2 - y1 < 2:
        return img
    roi = img[y1:y2, x1:x2]
    small = cv2.resize(roi, (max(1, min(blocks, x2 - x1)), max(1, min(blocks, y2 - y1))), interpolation=cv2.INTER_AREA)
    mosaic = cv2.resize(small, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
    img[y1:y2, x1:x2] = cv2.blur(mosaic, (3, 3))
    return img


def blur_faces(img, people, cfg, scale=1.0, memory=None, t=None):
    """Pixelate every person's head in img (changed in place and returned). people: [{"id", "box", "kp"}] in frame
    pixels; scale maps them onto img if it was resized. memory (HeadMemory) + t keep briefly missed heads blurred."""
    boxes = {p.get("id", n): head_box(p["kp"], p["box"], cfg) for n, p in enumerate(people)}
    heads = memory.boxes(boxes, t) if memory is not None else list(boxes.values())
    for x1, y1, x2, y2 in heads:
        pixelate(img, x1 * scale, y1 * scale, x2 * scale, y2 * scale)
    return img


def detect_still(model, frame, cfg):
    """People on a single picture (no tracking): [{"box", "kp"}]. Looks harder than the video does (blur_snap_conf,
    blur_snap_imgsz): it runs once per picture, and a person it misses is not blurred."""
    res = model.predict(frame, conf=cfg.get("blur_snap_conf", cfg["conf"]),
                        imgsz=cfg.get("blur_snap_imgsz", cfg["imgsz"]), classes=[0], verbose=False)[0]
    if res.boxes is None or not len(res.boxes) or res.keypoints is None:
        return []
    boxes = res.boxes.xyxy.cpu().numpy()
    kps = res.keypoints.data.cpu().numpy()
    return [{"id": j, "box": boxes[j].tolist(), "kp": kps[j].tolist()} for j in range(len(boxes))]


_MODELS = {}   # pose models loaded for still pictures, by name (loaded once per app run)


def blur_snapshot(frame, cfg, model=None):
    """A copy of a still picture (room snapshot, clip frame, photo) with every detected person's head blurred."""
    if model is None:
        if cfg["model"] not in _MODELS:
            from ultralytics import YOLO   # here, so tests run without ultralytics
            _MODELS[cfg["model"]] = YOLO(cfg["model"])
        model = _MODELS[cfg["model"]]
    return blur_faces(frame.copy(), detect_still(model, frame, cfg), cfg)
