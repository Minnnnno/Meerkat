"""Step 2 (fast): turn stored keypoints into adult/child roles, risk scores and events.

All distances are measured in the adult's shoulder widths and all child movement in the
child's body heights, so results don't depend on camera distance or video resolution.
Nothing here declares abuse: it only flags moments for a human to review.
"""
import math
import numpy as np

from .live import ANKLES, feet_point
from .rooms import zone_at

L_SH, R_SH, L_WR, R_WR = 5, 6, 9, 10
WRISTS = (L_WR, R_WR)


# ---------------------------------------------------------------- helpers
def _smooth(a):
    """NaN-aware 3-point moving average along axis 0."""
    out = a.copy()
    for k in range(1, len(a) - 1):
        win = a[k - 1:k + 2]
        with np.errstate(all="ignore"):
            m = np.nanmean(win, axis=0)
        mask = ~np.isnan(a[k])
        out[k][mask] = m[mask]
    return out


def _velocity(pos, t):
    """pos (K,2) -> velocity (K,2) per second, NaN where not computable."""
    v = np.full_like(pos, np.nan)
    dt = np.diff(t)
    dt[dt <= 0] = np.nan
    v[1:] = (pos[1:] - pos[:-1]) / dt[:, None]
    return v


def _box_dist(px, py, box):
    """Distance from points to boxes (all arrays length K)."""
    dx = np.maximum.reduce([box[:, 0] - px, np.zeros_like(px), px - box[:, 2]])
    dy = np.maximum.reduce([box[:, 1] - py, np.zeros_like(py), py - box[:, 3]])
    return np.hypot(dx, dy)


def _nanmed(x, default=np.nan):
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    return float(np.median(x)) if len(x) else default


# ---------------------------------------------------------------- tracks
def build_tracks(raw, cfg):
    frames = raw["frames"]
    K = len(frames)
    t = np.array([f["t"] for f in frames], float)
    tracks = {}
    for k, f in enumerate(frames):
        for p in f["people"]:
            tid = p["id"]
            if tid not in tracks:
                tracks[tid] = {"kp": np.full((K, 17, 2), np.nan), "box": np.full((K, 4), np.nan), "cols": []}
            if p.get("col"):
                tracks[tid]["cols"].append(p["col"])
            kp = np.asarray(p["kp"], float)
            xy = kp[:, :2].copy()
            xy[kp[:, 2] < cfg["kp_conf"]] = np.nan
            tracks[tid]["kp"][k] = xy
            tracks[tid]["box"][k] = p["box"]
    for tr in tracks.values():
        tr["col"] = np.median(tr["cols"], axis=0).tolist() if tr["cols"] else None
        if cfg.get("smooth"):
            tr["kp"] = _smooth(tr["kp"])  # off by default: it averages away fast shakes
        tr["present"] = ~np.isnan(tr["box"][:, 0])
        h = tr["box"][:, 3] - tr["box"][:, 1]
        tr["height"] = _nanmed(h, 1.0)
        sw = np.hypot(*(tr["kp"][:, L_SH] - tr["kp"][:, R_SH]).T)
        tr["sw"] = _nanmed(sw, 0.0) or 0.25 * tr["height"]
        tr["sw"] = max(tr["sw"], 0.15 * tr["height"], 1.0)
        mid = (tr["kp"][:, L_SH] + tr["kp"][:, R_SH]) / 2
        bc = np.stack([(tr["box"][:, 0] + tr["box"][:, 2]) / 2, (tr["box"][:, 1] + tr["box"][:, 3]) / 2], 1)
        tr["center"] = np.where(np.isnan(mid), bc, mid)
        dt = np.median(np.diff(t)) if K > 1 else 0.033
        tr["seconds"] = float(tr["present"].sum() * dt)
    return t, tracks


def colour_distance(a, b):
    """Lab colour difference, with brightness counted half so shadows matter less."""
    d = np.subtract(a, b, dtype=float)
    return float(np.sqrt((0.5 * d[0]) ** 2 + d[1] ** 2 + d[2] ** 2))


def assign_roles(tracks, cfg, overrides=None, staff=None):
    overrides = overrides or {}
    valid = {k: v for k, v in tracks.items() if v["seconds"] >= cfg["min_track_seconds"]}
    ref = max((v["height"] for v in valid.values()), default=1.0)
    roles = {}
    for tid, tr in tracks.items():
        if tid not in valid:
            role = "ignored"
        elif staff and tr.get("col"):                      # staff uniform set: colour decides
            near = min(colour_distance(tr["col"], s) for s in staff)
            role = "adult" if near <= cfg["staff_colour_tol"] else "child"
        else:                                              # otherwise (or shirt hidden): height
            role = "child" if tr["height"] < cfg["child_ratio"] * ref else "adult"
        auto = role
        if str(tid) in overrides or tid in overrides:
            role = overrides.get(str(tid), overrides.get(tid))
        roles[tid] = {"role": role, "auto": auto, "height_ratio": round(tr["height"] / ref, 2),
                      "seconds": round(tr["seconds"], 1), "overridden": role != auto}
    return roles


# ---------------------------------------------------------------- furniture
def _on_surface(tr, zones, info):
    """True where every visible ankle of this person is inside a marked surface.

    zones: [x1, y1, x2, y2] as fractions of the frame, drawn around a table top etc.
    """
    feet = tr["kp"][:, ANKLES] / np.array([info["width"], info["height"]], float)   # (K,2,2)
    seen = ~np.isnan(feet[..., 0])
    on = np.zeros(len(feet), bool)
    for x1, y1, x2, y2 in zones:
        inside = (feet[..., 0] >= x1) & (feet[..., 0] <= x2) & (feet[..., 1] >= y1) & (feet[..., 1] <= y2)
        on |= seen.any(axis=1) & (inside | ~seen).all(axis=1)
    return on


def _hand_to_hand(wrist, child, k, sw, c_after, cfg):
    """High five or hand game: the child's hand meets the moving hand and the child isn't thrown."""
    hands = child["kp"][k:k + 3][:, list(WRISTS)]
    gaps = np.linalg.norm(hands - wrist[k:k + 3][:, None], axis=2) / sw
    return bool(np.any(gaps <= cfg["hand_meet"])) and c_after < 2 * cfg["disp_speed"]


def _real_strike(wrist, child, k, speed, sw, c_after, n_wind, cfg):
    """Separate a swing from a pat, a high five or a tracking jump."""
    before = np.linalg.norm(wrist[max(0, k - n_wind):k] - wrist[k], axis=1)
    if not np.any(before >= cfg["strike_travel"] * sw):          # no wind-up: pat or fidget
        return False
    if _hand_to_hand(wrist, child, k, sw, c_after, cfg):
        return False
    if c_after >= cfg["disp_speed"]:
        return True
    return cfg["hard_speed"] <= speed <= cfg["glitch_speed"]


# ---------------------------------------------------------------- named room zones
def _feet_point(tr, k, info):
    """Where this person stands at frame k, as frame fractions (see live.feet_point)."""
    return feet_point(tr["kp"][k, ANKLES], tr["box"][k], info["width"], info["height"])


def _zone_of(tracks, pair, k, info, room_zones):
    """Named zone of the person an alert is about: the child (target), or the actor if there is none."""
    if not room_zones or not pair:
        return None
    pid = pair[1] if pair[1] is not None else pair[0]
    pt = _feet_point(tracks[pid], k, info) if pid in tracks else None
    return zone_at(*pt, room_zones) if pt else None


# ---------------------------------------------------------------- scoring
def analyze(raw, cfg, overrides=None, zones=None, staff=None, room_zones=None):
    """staff: uniform colours that mark adults.
    zones: furniture tops for climbing ([x1, y1, x2, y2] fractions).
    room_zones: named zones from rooms.py; every event gets e["zone"] = where it happened.
    """
    t, tracks = build_tracks(raw, cfg)
    K = len(t)
    roles = assign_roles(tracks, cfg, overrides, staff)
    adults = [i for i, r in roles.items() if r["role"] == "adult"]
    children = [i for i, r in roles.items() if r["role"] == "child"]

    dt = float(np.median(np.diff(t))) if K > 1 else 1 / 15
    n_stop = max(1, math.ceil(cfg["stop_window"] / dt))
    n_disp = max(1, math.ceil(cfg["disp_window"] / dt))
    n_wind = max(1, math.ceil(cfg["wind_window"] / dt))
    n_shake = max(4, math.ceil(cfg["shake_window"] / dt))

    risk = np.zeros(K)
    rtype = [""] * K
    rpair = [None] * K
    wrist_speed = {}

    def bump(k, score, kind, a, c):
        score = float(min(100, score))
        if score > risk[k]:
            risk[k], rtype[k], rpair[k] = score, kind, (int(a), int(c))

    for a in adults + (children if cfg["child_child"] else []):
        A = tracks[a]
        sw = A["sw"]
        wpos = {w: A["kp"][:, w] for w in WRISTS}
        wvel = {w: _velocity(wpos[w], t) / sw for w in WRISTS}
        wspd = {w: np.hypot(*wvel[w].T) for w in WRISTS}
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                wrist_speed[a] = np.nanmax(np.stack([wspd[w] for w in WRISTS]), axis=0).tolist() if K else []

        for c in children:
            if c == a:
                continue
            C = tracks[c]
            ch = max(C["height"], 1.0)
            both = A["present"] & C["present"]
            if not both.any():
                continue
            cvel = _velocity(C["center"], t) / ch            # child body-heights / s
            cspd = np.hypot(*cvel.T)
            dist = {w: _box_dist(wpos[w][:, 0], wpos[w][:, 1], C["box"]) / sw for w in WRISTS}
            dmin = np.fmin(dist[L_WR], dist[R_WR])
            contact = (dmin <= cfg["contact_margin"]) & both
            away = C["center"] - A["center"]                  # direction adult -> child
            away_n = away / (np.linalg.norm(away, axis=1, keepdims=True) + 1e-6)

            for k in range(1, K):
                if not both[k]:
                    continue
                nxt = slice(k + 1, min(K, k + 1 + n_disp))
                c_after = np.nanmax(cspd[nxt]) if nxt.start < nxt.stop and not np.all(np.isnan(cspd[nxt])) else 0.0
                c_dir = 0.0
                if nxt.start < nxt.stop:
                    cv = np.nanmean(cvel[nxt], axis=0) if not np.all(np.isnan(cvel[nxt])) else np.zeros(2)
                    c_dir = float(np.dot(cv, away_n[k]))      # >0 child moves away from adult

                for w in WRISTS:
                    s = wspd[w][k]
                    if np.isnan(s):
                        continue
                    near = np.nanmin([dist[w][k], dist[w][k + 1] if k + 1 < K else np.nan])
                    if np.isnan(near) or near > cfg["contact_margin"] + 0.5:
                        continue
                    to_child = C["center"][k] - wpos[w][k]
                    to_child_n = to_child / (np.linalg.norm(to_child) + 1e-6)
                    v_dir = float(np.dot(wvel[w][k], to_child_n)) if not np.isnan(wvel[w][k]).any() else 0.0

                    # Strike: fast wrist that stops suddenly at the child
                    if s >= cfg["strike_speed"]:
                        after = wspd[w][k + 1:k + 1 + n_stop]
                        after = after[~np.isnan(after)]
                        if len(after) and after.min() <= s * (1 - cfg["stop_drop"]) \
                                and _real_strike(wpos[w], C, k, s, sw, c_after, n_wind, cfg):
                            sc = 50 + 30 * np.clip((s - cfg["strike_speed"]) / cfg["strike_speed"], 0, 1)
                            if c_after >= cfg["disp_speed"]:
                                sc += 20
                            bump(k, sc, "strike", a, c)

                    # Push: wrist moving towards child, child then moves away fast
                    if v_dir >= cfg["push_speed"] and c_after >= cfg["disp_speed"] and c_dir > 0 \
                            and not _hand_to_hand(wpos[w], C, k, sw, c_after, cfg):
                        sc = 55 + 25 * np.clip(c_after / cfg["disp_speed"] - 1, 0, 1) \
                            + 20 * np.clip(v_dir / cfg["push_speed"] - 1, 0, 1)
                        bump(k, sc, "push", a, c)

                    # Yank / drag: hand on child, wrist moves away, child pulled towards adult fast
                    if contact[k] and -v_dir >= cfg["yank_speed"] and c_after >= cfg["disp_speed"] and c_dir < 0:
                        sc = 55 + 25 * np.clip(c_after / cfg["disp_speed"] - 1, 0, 1) \
                            + 20 * np.clip(-v_dir / cfg["yank_speed"] - 1, 0, 1)
                        bump(k, sc, "yank", a, c)

                # Shake: adult holding child while child's upper body oscillates 2-7 Hz
                if k >= n_shake:
                    win = slice(k - n_shake + 1, k + 1)
                    if contact[win].mean() >= cfg["shake_contact_frac"]:
                        sig = C["center"][win]
                        good = ~np.isnan(sig[:, 0])
                        if good.mean() >= 0.7:
                            tt = t[win][good]
                            best = (0.0, 0.0)
                            for ax in (0, 1):
                                y = sig[good, ax]
                                y = y - np.polyval(np.polyfit(tt, y, 1), tt)
                                amp = float(np.std(y)) / ch
                                band = 0.3 * cfg["shake_amp"] * ch
                                sgn = np.sign(np.where(np.abs(y) < band, 0, y))
                                sgn = sgn[sgn != 0]
                                cross = int(np.sum(sgn[1:] != sgn[:-1])) if len(sgn) > 1 else 0
                                dur = max(tt[-1] - tt[0], 1e-3)
                                hz = cross / (2 * dur)
                                if amp > best[1] and cfg["shake_min_hz"] <= hz <= cfg["shake_max_hz"]:
                                    best = (hz, amp)
                            if best[1] >= cfg["shake_amp"]:
                                sc = 60 + 40 * np.clip((best[1] / cfg["shake_amp"] - 1) / 2, 0, 1)
                                bump(k, sc, "shake", a, c)

    # Standing on furniture: kept separate so it cannot swallow a contact event
    c_risk = np.zeros(K)
    c_type = [""] * K
    c_pair = [None] * K
    n_climb = max(1, math.ceil(cfg["climb_seconds"] / dt))
    climb_events = []                           # one set per person, so climbers don't hide each other
    for p, r in roles.items():
        if not zones or r["role"] == "ignored":
            continue
        on = _on_surface(tracks[p], zones, raw["video"])
        mine = np.zeros(K)
        for k in range(n_climb - 1, K):
            win = slice(k - n_climb + 1, k + 1)
            if on[k] and on[win].mean() >= 0.8:
                for j in np.arange(win.start, win.stop)[on[win]]:
                    mine[j] = c_risk[j] = 75.0
                    c_type[j], c_pair[j] = "climb", (int(p), None)
        climb_events += _events(t, mine, ["climb"] * K, [(int(p), None)] * K, raw, cfg)

    events = _events(t, risk, rtype, rpair, raw, cfg) + climb_events
    events.sort(key=lambda e: e["start"])
    for n, e in enumerate(events, 1):
        e["id"] = n
    for k in np.where(c_risk > risk)[0]:
        risk[k], rtype[k], rpair[k] = c_risk[k], c_type[k], c_pair[k]
    info = raw["video"]
    for e in events:
        k = int(np.argmin(np.abs(t - e["peak_t"])))
        e["zone"] = _zone_of(tracks, (e["actor"], e["target"]), k, info, room_zones)
    zone = [_zone_of(tracks, rpair[k], k, info, room_zones) if rpair[k] else None for k in range(K)]
    notes = []
    if not adults:
        notes.append("No adult found. Check the roles table and correct them if needed.")
    if not children:
        notes.append("No child found. If someone is playing the child, mark them as child in the roles table.")
    return {
        "t": t.tolist(), "risk": risk.round(1).tolist(), "type": rtype,
        "pair": [list(p) if p else None for p in rpair], "zone": zone,
        "roles": {str(k): v for k, v in roles.items()},
        "wrist_speed": {str(k): [None if (v is None or np.isnan(v)) else round(v, 2) for v in vals]
                        for k, vals in wrist_speed.items()},
        "events": events, "notes": notes,
    }


def _events(t, risk, rtype, rpair, raw, cfg):
    hot = np.where(risk >= cfg["alert_threshold"])[0]
    if not len(hot):
        return []
    groups, cur = [], [hot[0]]
    for k in hot[1:]:
        if t[k] - t[cur[-1]] <= cfg["merge_gap"]:
            cur.append(k)
        else:
            groups.append(cur)
            cur = [k]
    groups.append(cur)
    out = []
    for n, g in enumerate(groups, 1):
        peak = max(g, key=lambda k: risk[k])
        out.append({
            "id": n, "start": round(float(t[g[0]]), 2), "end": round(float(t[g[-1]]), 2),
            "peak_t": round(float(t[peak]), 2), "risk": round(float(risk[peak]), 1),
            "type": rtype[peak], "actor": rpair[peak][0], "target": rpair[peak][1],
            "frame": int(raw["frames"][peak]["i"]),
        })
    return out
