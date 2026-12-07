"""Step 3: draw skeletons, roles, the flagged pair and a risk bar onto the video."""
from pathlib import Path
import cv2
import numpy as np

EDGES = [(5, 7), (7, 9), (6, 8), (8, 10), (5, 6), (5, 11), (6, 12), (11, 12),
         (11, 13), (13, 15), (12, 14), (14, 16), (0, 5), (0, 6)]
COL = {"adult": (235, 150, 40), "child": (40, 170, 255), "ignored": (150, 150, 150)}  # BGR
RED = (50, 50, 235)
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

    cap = cv2.VideoCapture(str(video_path))
    idx, last = 0, max(by_frame) if by_frame else 0
    while idx <= last:
        ok, frame = cap.read()
        if not ok:
            break
        if idx in by_frame:
            k, f = by_frame[idx]
            img = cv2.resize(frame, (W, H)) if scale != 1.0 else frame.copy()
            for z in result.get("zones", []):
                cv2.rectangle(img, (int(z[0] * W), int(z[1] * H)), (int(z[2] * W), int(z[3] * H)), (0, 215, 255), 2)
            for p in f["people"]:
                role = roles.get(str(p["id"]), {}).get("role", "ignored")
                col = RED if p["id"] in flagged[k] else COL.get(role, COL["ignored"])
                kp = np.asarray(p["kp"], float)
                pts = kp[:, :2] * scale
                for a, b in EDGES:
                    if kp[a, 2] > cfg["kp_conf"] and kp[b, 2] > cfg["kp_conf"]:
                        cv2.line(img, tuple(map(int, pts[a])), tuple(map(int, pts[b])), col, 2, cv2.LINE_AA)
                for j in range(17):
                    if kp[j, 2] > cfg["kp_conf"]:
                        cv2.circle(img, tuple(map(int, pts[j])), 3, col, -1, cv2.LINE_AA)
                x1, y1, x2, y2 = [int(v * scale) for v in p["box"]]
                cv2.rectangle(img, (x1, y1), (x2, y2), col, 1)
                cv2.putText(img, f"{role.upper()} {p['id']}", (x1, max(y1 - 6, 50)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 2, cv2.LINE_AA)
            # risk bar
            r = result["risk"][k]
            cv2.rectangle(img, (0, 0), (W, 40), (30, 30, 30), -1)
            cv2.rectangle(img, (0, 0), (int(W * r / 100), 40), _risk_color(r, thr), -1)
            txt = f"t={f['t']:.1f}s  risk {r:.0f}"
            if r >= thr * 0.6 and result["type"][k]:
                a, c = result["pair"][k]
                who = " -> ".join(f"{roles[str(i)]['role']} {i}" for i in (a, c) if i is not None)
                txt += f"  {LABEL.get(result['type'][k], result['type'][k])}  ({who})"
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
