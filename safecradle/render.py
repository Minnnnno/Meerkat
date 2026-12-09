"""Step 3: draw skeletons, roles, the flagged pair and a risk bar onto the video."""
from pathlib import Path
import cv2
import numpy as np

from .privacy import HeadMemory, blur_faces
from .rooms import ZONE_KINDS, alert_settings, zone_points

EDGES = [(5, 7), (7, 9), (6, 8), (8, 10), (5, 6), (5, 11), (6, 12), (11, 12),
         (11, 13), (13, 15), (12, 14), (14, 16), (0, 5), (0, 6)]
COL = {"adult": (235, 150, 40), "child": (40, 170, 255), "ignored": (150, 150, 150),
       "unknown": (150, 150, 150)}  # BGR
RED = (50, 50, 235)
BUSY_COL = (10, 113, 232)   # BGR amber: task areas and the busy badge
ZONE_COL = (230, 220, 60)   # BGR cyan: named room zones
FURNITURE_COL = (0, 215, 255)   # BGR yellow: "no standing" outlines
LABEL = {"strike": "possible strike", "push": "possible push", "yank": "possible yank/drag",
         "shake": "possible shake", "climb": "possible climbing on furniture"}


def _writer(path, fps, size):
    try:
        import imageio.v2 as imageio
        w = imageio.get_writer(str(path), fps=fps, codec="libx264", quality=7,
                               macro_block_size=1, pixelformat="yuv420p")
        return "imageio", w
    except Exception:
        w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
        return "cv2", w


def _risk_color(r, thr):
    if r >= thr:
        return RED
    if r >= thr * 0.6:
        return (40, 190, 250)
    return (90, 190, 90)


def _zone_col(z):
    return FURNITURE_COL if z.get("no_standing") else ZONE_COL


def draw_room_zones(img, zones, W, H, top=0, active=(), alerting=()):
    """Teacher's named zones: thin outline + name, cyan for normal zones and red for alert zones (out of
    bounds / watch, named with their kind). Zones named in `active` get a light fill; in `alerting`, a red
    fill and a thick outline."""
    polys = [(z, np.array([[x * W, y * H] for x, y in zone_points(z)], np.int32)) for z in zones]
    filled = [(z, pts) for z, pts in polys if z["name"] in active or z["name"] in alerting]
    if filled:
        tint = img.copy()
        for z, pts in filled:
            cv2.fillPoly(tint, [pts], RED if z["name"] in alerting else ZONE_COL, cv2.LINE_AA)
        cv2.addWeighted(tint, 0.18, img, 0.82, 0, dst=img)
        for z, pts in filled:               # alerting zones: a second, stronger red tint
            if z["name"] in alerting:
                tint = img.copy()
                cv2.fillPoly(tint, [pts], RED, cv2.LINE_AA)
                cv2.addWeighted(tint, 0.22, img, 0.78, 0, dst=img)
    for z, pts in polys:
        kind = alert_settings(z)["kind"]
        furniture = z.get("no_standing")
        col = RED if kind not in ("normal", "task", "keep_in") else (FURNITURE_COL if furniture else
                                                           BUSY_COL if kind == "task" else ZONE_COL)
        width = 4 if z["name"] in alerting else 2 if z["name"] in active else 1
        cv2.polylines(img, [pts], True, col, width, cv2.LINE_AA)
        notes = (["no standing"] if furniture else []) + ([] if kind == "normal" else [ZONE_KINDS[kind].lower()])
        if alert_settings(z)["max_people"] is not None:
            notes.append(f"max {alert_settings(z)['max_people']}")
        label = z["name"] + (f" ({', '.join(notes)})" if notes else "")
        x, y = min(pts.tolist(), key=lambda p: (p[1], p[0]))   # label on the top-most corner
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        x = min(max(x, 0), max(W - tw - 6, 0))
        ty = max(y, top + th + 4)   # clear of any bar along the top
        cv2.rectangle(img, (x, ty - th - 4), (x + tw + 6, ty + 2), RED if z["name"] in alerting else (40, 40, 40), -1)
        cv2.putText(img, label, (x + 3, ty - 1), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                    (255, 255, 255) if z["name"] in alerting else col, 1, cv2.LINE_AA)


def draw_person(img, p, col, label, scale, kp_conf, min_y=14):
    kp = np.asarray(p["kp"], float)
    pts = kp[:, :2] * scale
    for a, b in EDGES:
        if kp[a, 2] > kp_conf and kp[b, 2] > kp_conf:
            cv2.line(img, tuple(map(int, pts[a])), tuple(map(int, pts[b])), col, 2, cv2.LINE_AA)
    for j in range(17):
        if kp[j, 2] > kp_conf:
            cv2.circle(img, tuple(map(int, pts[j])), 3, col, -1, cv2.LINE_AA)
    x1, y1, x2, y2 = [int(v * scale) for v in p["box"]]
    cv2.rectangle(img, (x1, y1), (x2, y2), col, 1)
    cv2.putText(img, label, (x1, max(y1 - 6, min_y)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 2, cv2.LINE_AA)


FEET_TAG = {"ankles": "A", "carried": "M", "knees": "K", "hips": "H", "shoulders": "S", "box": "B", "line": "L"}


def role_tag(p):
    """Label on the live video: TEACHER (tagged adult), ADULT, CHILD or UNSURE."""
    if p.get("tagged") and p["role"] == "adult":
        return "TEACHER"
    return "UNSURE" if p["role"] == "unknown" else p["role"].upper()


def draw_live(frame, people, room_zones, cfg, show_feet=False, alerting=()):
    """One live frame: zones (occupied ones lightly filled, alerting ones red), each person with role and zone.
    show_feet: also mark where each person is taken to stand, tagged with how (FEET_TAG)."""
    h, w = frame.shape[:2]
    scale = min(1.0, cfg["render_width"] / max(w, 1))
    W, H = int(w * scale), int(h * scale)
    img = cv2.resize(frame, (W, H)) if scale != 1.0 else frame.copy()
    draw_room_zones(img, room_zones, W, H, active={p["zone"] for p in people if p["zone"]}, alerting=alerting)
    for p in people:
        if not p.get("known", True):
            where = "zone unclear"                     # legs hidden since first seen, no estimate possible
        else:
            where = (p["zone"] or "outside zones") + ("" if p.get("sure", True) else "?")   # ? = estimated
        draw_person(img, p, COL.get(p["role"], COL["ignored"]),
                    f"{role_tag(p)} {p['id']} - {where}", scale, cfg["kp_conf"])
        if p.get("busy"):                               # badge above the teacher's label
            x, y = int(p["box"][0] * scale), max(int(p["box"][1] * scale) - 22, 22)
            cv2.rectangle(img, (x, y - 19), (x + 62, y + 3), BUSY_COL, -1)
            cv2.putText(img, "BUSY", (x + 6, y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2, cv2.LINE_AA)
        if show_feet and p.get("point"):
            x, y = int(p["point"][0] * W), int(p["point"][1] * H)
            col = (0, 220, 0) if p.get("sure") else (0, 200, 255)
            cv2.circle(img, (x, y), 7, (0, 0, 0), -1)
            cv2.circle(img, (x, y), 5, col, -1)
            cv2.putText(img, FEET_TAG.get(p.get("source"), "?"), (x + 9, y + 5), cv2.FONT_HERSHEY_SIMPLEX,
                        0.55, (0, 0, 0), 3, cv2.LINE_AA)
            cv2.putText(img, FEET_TAG.get(p.get("source"), "?"), (x + 9, y + 5), cv2.FONT_HERSHEY_SIMPLEX,
                        0.55, col, 1, cv2.LINE_AA)
    return img


def render(video_path, raw, result, cfg, out_dir, progress=None):
    out_dir = Path(out_dir)
    (out_dir / "events").mkdir(parents=True, exist_ok=True)
    info = raw["video"]
    scale = min(1.0, cfg["render_width"] / max(info["width"], 1))
    W = int(info["width"] * scale) // 2 * 2
    H = int(info["height"] * scale) // 2 * 2
    fps_out = info["fps"] / raw["stride"]
    kind, writer = _writer(out_dir / "annotated.mp4", fps_out, (W, H))

    by_frame = {f["i"]: (k, f) for k, f in enumerate(raw["frames"])}
    roles = result["roles"]
    thr = cfg["alert_threshold"]
    peaks = {}
    for e in result["events"]:
        peaks.setdefault(e["frame"], []).append(e)
    flagged = [set() for _ in raw["frames"]]   # people to draw red on each frame
    t = np.array(result["t"])
    for e in result["events"]:
        for k in np.where((t >= e["start"] - 0.5) & (t <= e["end"] + 0.5))[0]:
            flagged[k] |= {e["actor"], e["target"]}

    heads = HeadMemory(cfg.get("blur_hold", 1.0)) if cfg.get("blur_faces", 1) else None

    cap = cv2.VideoCapture(str(video_path))
    idx, last = 0, max(by_frame) if by_frame else 0
    while idx <= last:
        ok, frame = cap.read()
        if not ok:
            break
        if idx in by_frame:
            k, f = by_frame[idx]
            img = cv2.resize(frame, (W, H)) if scale != 1.0 else frame.copy()
            if heads is not None:                     # before any drawing, so labels stay sharp
                blur_faces(img, f["people"], cfg, scale=scale, memory=heads, t=f["t"])
            for z in result.get("zones", []):
                cv2.rectangle(img, (int(z[0] * W), int(z[1] * H)), (int(z[2] * W), int(z[3] * H)), (0, 215, 255), 2)
            draw_room_zones(img, result.get("room_zones", []), W, H, top=44)
            for p in f["people"]:
                role = roles.get(str(p["id"]), {}).get("role", "ignored")
                col = RED if p["id"] in flagged[k] else COL.get(role, COL["ignored"])
                draw_person(img, p, col, f"{role.upper()} {p['id']}", scale, cfg["kp_conf"], min_y=50)
            # risk bar
            r = result["risk"][k]
            cv2.rectangle(img, (0, 0), (W, 40), (30, 30, 30), -1)
            cv2.rectangle(img, (0, 0), (int(W * r / 100), 40), _risk_color(r, thr), -1)
            txt = f"t={f['t']:.1f}s  risk {r:.0f}"
            if r >= thr * 0.6 and result["type"][k]:
                a, c = result["pair"][k]
                who = " -> ".join(f"{roles[str(i)]['role']} {i}" for i in (a, c) if i is not None)
                txt += f"  {LABEL.get(result['type'][k], result['type'][k])}  ({who})"
                zone = (result.get("zone") or [None] * (k + 1))[k]
                if zone:
                    sure = (result.get("zone_sure") or [True] * (k + 1))[k]
                    txt += f"  in {zone}" + ("" if sure else "?")
            if r >= thr:
                txt += "  REVIEW"
            cv2.putText(img, txt, (10, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2, cv2.LINE_AA)
            for e in peaks.get(idx, []):
                cv2.imwrite(str(out_dir / "events" / f"event_{e['id']}.jpg"), img)
            if kind == "imageio":
                writer.append_data(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
            else:
                writer.write(img)
            if progress and last:
                progress(idx / last, f"Drawing frame {idx}/{last}")
        idx += 1
    cap.release()
    writer.close() if kind == "imageio" else writer.release()
    return out_dir / "annotated.mp4"
