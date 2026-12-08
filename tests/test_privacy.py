import numpy as np

from safecradle.config import DEFAULTS
from safecradle.privacy import HeadMemory, blur_faces, blur_snapshot, head_box

CFG = dict(DEFAULTS)


def kp_of(points):
    """17 keypoints, all unseen except {index: (x, y)} given."""
    kp = [[0.0, 0.0, 0.0] for _ in range(17)]
    for i, (x, y) in points.items():
        kp[i] = [float(x), float(y), 0.9]
    return kp


BOX = [100, 50, 160, 250]                                    # a person 60 px wide, 200 px tall
FACE = {0: (130, 70), 1: (126, 66), 2: (134, 66), 3: (122, 68), 4: (138, 68)}
SHOULDERS = {5: (115, 95), 6: (145, 95)}


def inside(box, x, y):
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def test_head_box_from_face_points():
    b = head_box(kp_of({**FACE, **SHOULDERS}), BOX, CFG)
    assert all(inside(b, *p) for p in FACE.values())           # every face point covered
    assert b[1] < 66 - 10                                       # forehead / hair above the eyes too
    assert b[3] < 95 + 5                                        # but not down over the body


def test_head_box_facing_away_uses_shoulders():
    b = head_box(kp_of(SHOULDERS), BOX, CFG)
    assert b[3] == 95 and b[1] < 95 - 20                        # the area above the shoulders
    assert inside(b, 130, 70)                                   # where the head is


def test_head_box_with_nothing_seen_uses_top_of_box():
    assert head_box(kp_of({}), BOX, CFG) == (100, 50, 160, 100)  # top 25% of the box


def test_low_confidence_face_points_are_ignored():
    kp = kp_of(SHOULDERS)
    kp[0] = [20.0, 240.0, 0.1]                                  # a wild, unsure "nose" far down
    assert head_box(kp, BOX, CFG) == head_box(kp_of(SHOULDERS), BOX, CFG)


def test_head_box_never_leaves_the_person():
    b = head_box(kp_of({0: (100, 52)}), BOX, CFG)               # face at the box's top-left corner
    assert b[0] >= 100 - 3 and b[1] >= 50 - 3 and b[2] <= 163 and b[3] <= 250


def noisy(h=300, w=300):
    rng = np.random.default_rng(0)
    return rng.integers(0, 255, (h, w, 3), dtype=np.uint8)


def test_blur_changes_only_the_head():
    img = noisy()
    before = img.copy()
    p = {"id": 1, "box": BOX, "kp": kp_of({**FACE, **SHOULDERS})}
    blur_faces(img, [p], CFG)
    x1, y1, x2, y2 = [int(v) for v in head_box(p["kp"], BOX, CFG)]
    changed = np.argwhere((img != before).any(axis=2))
    assert len(changed) > 0.5 * (x2 - x1) * (y2 - y1)          # the head area is replaced
    ys, xs = changed[:, 0], changed[:, 1]
    assert xs.min() >= x1 and xs.max() <= x2 and ys.min() >= y1 and ys.max() <= y2   # nothing else touched
    assert (blur_faces(noisy(), [], CFG) == noisy()).all()      # nobody: picture untouched


def test_blur_on_a_resized_picture():
    p = {"id": 1, "box": BOX, "kp": kp_of({**FACE, **SHOULDERS})}
    img = noisy(150, 150)
    before = img.copy()
    blur_faces(img, [p], CFG, scale=0.5)
    ys, xs = np.nonzero((img != before).any(axis=2))
    x1, y1, x2, y2 = head_box(p["kp"], BOX, CFG)
    assert xs.min() >= int(x1 * 0.5) and xs.max() <= x2 * 0.5 + 1 and ys.max() <= y2 * 0.5 + 1


def test_missed_person_stays_blurred_for_a_moment():
    mem = HeadMemory(hold=1.0)
    p = {"id": 7, "box": BOX, "kp": kp_of(FACE)}
    blur_faces(noisy(), [p], CFG, memory=mem, t=0.0)
    img = noisy()
    blur_faces(img, [], CFG, memory=mem, t=0.5)                 # detector missed them: still blurred
    assert (img != noisy()).any()
    img = noisy()
    blur_faces(img, [], CFG, memory=mem, t=1.6)                 # gone for longer than blur_hold
    assert (img == noisy()).all()


def test_blur_snapshot_with_a_model():
    class Arr:
        def __init__(self, a):
            self.a = np.asarray(a, float)

        def cpu(self):
            return self

        def numpy(self):
            return self.a

    class Boxes:
        xyxy = Arr([BOX])

        def __len__(self):
            return 1

    class Kps:
        data = Arr([kp_of({**FACE, **SHOULDERS})])

    class Result:
        boxes, keypoints = Boxes(), Kps()

    class Model:
        def predict(self, frame, **kw):
            return [Result()]

    frame = noisy()
    out = blur_snapshot(frame, CFG, model=Model())
    assert (frame == noisy()).all()                             # the original is left as it was
    assert (out != frame).any() and (out[260:, :] == frame[260:, :]).all()
