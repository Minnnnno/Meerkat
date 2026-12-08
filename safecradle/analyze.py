"""Step 2 (fast): turn stored keypoints into adult/child roles, risk scores and events.

All distances are measured in the adult's shoulder widths and all child movement in the
child's body heights, so results don't depend on camera distance or video resolution.
Nothing here declares abuse: it only flags moments for a human to review.
"""
import math
import numpy as np

from .live import (ANKLES, HIPS, body_zone, clean_kp, clear_of_edge, estimate_feet, fit_horizon, kp_mid,
                   person_size, torso_len)
from .rooms import point_in_zone, rect_points, zone_at, zone_points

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
            tracks[tid]["kp"][k] = clean_kp(p["kp"], cfg)   # legs need ankle_conf (hidden legs get guessed)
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
        tr["good"] = _good_samples(tr, raw["video"]["width"], raw["video"]["height"])
    return t, tracks


def colour_distance(a, b):
    """Lab colour difference, with brightness counted half so shadows matter less."""
    d = np.subtract(a, b, dtype=float)
    return float(np.sqrt((0.5 * d[0]) ** 2 + d[1] ** 2 + d[2] ** 2))


def _good_samples(tr, W, H):
    """(feet y, box height) in frame fractions from frames where the whole body is in view, as in Live view:
    ankles seen in at least 3 of the 5 frames around it, and the box clear of the picture edge."""
    seen = ~np.isnan(tr["kp"][:, ANKLES, 0]).all(axis=1)
    steady = seen & (np.convolve(seen.astype(int), np.ones(5, int), "same") >= 3)
    good = []
    for k in np.where(steady)[0]:
        box = tr["box"][k]
        if clear_of_edge(box, W, H):
            good.append((float(kp_mid(tr["kp"][k], ANKLES)[1] / H), float((box[3] - box[1]) / H)))
    return good


def assign_roles(tracks, cfg, overrides=None, staff=None):
    """Adult / child per track, and the horizon. A staff uniform colour, if set, decides. Otherwise tracks seen
    whole often enough are compared by size corrected for distance (live.person_size, with a horizon learnt from
    the whole clip); others by plain median box height."""
    overrides = overrides or {}
    valid = {k: v for k, v in tracks.items() if v["seconds"] >= cfg["min_track_seconds"]}
    horizon = fit_horizon([v["good"] for v in valid.values()], cfg["role_min_frames"])
    sizes = {k: person_size(v["good"], horizon, cfg["role_min_frames"]) for k, v in valid.items()}
    ref_size = max((s for s in sizes.values() if s is not None), default=None)
    ref_height = max((v["height"] for v in valid.values()), default=1.0)
    roles = {}
    for tid, tr in tracks.items():
        basis = "size" if sizes.get(tid) is not None else "height"
        ratio = sizes[tid] / ref_size if basis == "size" else tr["height"] / ref_height
        role = "ignored" if tid not in valid else ("child" if ratio < cfg["child_ratio"] else "adult")
        if staff and tr.get("col") and tid in valid:       # staff uniform set: colour decides
            near = min(colour_distance(tr["col"], s) for s in staff)
            role, basis = ("adult" if near <= cfg["staff_colour_tol"] else "child"), "colour"
        auto = role
        if str(tid) in overrides or tid in overrides:
            role = overrides.get(str(tid), overrides.get(tid))
        roles[tid] = {"role": role, "auto": auto, "height_ratio": round(ratio, 2), "basis": basis,
                      "seconds": round(tr["seconds"], 1), "overridden": role != auto}
    return roles, horizon


# ---------------------------------------------------------------- furniture
def _on_surface(tr, surfaces, info):
    """True where every visible ankle of this person is inside a "no standing" outline.

    surfaces: outlines (lists of [x, y] frame fractions) drawn around table tops etc.
    """
    feet = tr["kp"][:, ANKLES] / np.array([info["width"], info["height"]], float)   # (K,2,2)
    on = np.zeros(len(feet), bool)
    for k, pair in enumerate(feet):
        seen = pair[~np.isnan(pair[:, 0])]
        on[k] = len(seen) > 0 and any(all(point_in_zone(x, y, pts) for x, y in seen) for pts in surfaces)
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
def _feet_point(tr, k, t, info, cfg):
    """(point, level, source): where this person stands at frame k (frame fractions), see live.estimate_feet.

    A recording can look both ways: if the ankles are hidden at k, the nearest frame (before or after,
    within feet_memory) where they were visible is used as the remembered feet position.
    """
    if "ankle_frames" not in tr:
        tr["ankle_frames"] = np.where(~np.isnan(tr["kp"][:, ANKLES, 0]).any(axis=1))[0]   # frames with an ankle seen
    seen = tr["ankle_frames"]
    full = tr["box"][seen, 3] - tr["box"][seen, 1]                          # heights with the whole body in view
    hist = {"usual_height": float(np.median(full)) if len(full) else None}
    if len(seen):
        j = int(seen[np.argmin(np.abs(t[seen] - t[k]))])
        hist.update(last_feet=kp_mid(tr["kp"][j], ANKLES), last_hips=kp_mid(tr["kp"][j], HIPS), last_t=float(t[j]))
        torsos = [x for x in (torso_len(tr["kp"][i]) for i in seen) if x]
        if torsos:                                   # torso length when the whole body was in view
            hist.update(torso=float(np.median(torsos)), torso_t=float(t[k]))
    return estimate_feet(tr["kp"][k], tr["box"][k], hist, cfg, float(t[k]), info["width"], info["height"])


def _zone_of(tracks, pair, k, t, info, cfg, room_zones):
    """(zone, sure) of the person an alert is about: the child (target), or the actor if there is none.
    zone is None outside every zone or when there is no reliable position; sure is False for estimates."""
    if not room_zones or not pair:
        return None, False
    pid = pair[1] if pair[1] is not None else pair[0]
    if pid not in tracks:
        return None, False
    pt, level, source = _feet_point(tracks[pid], k, t, info, cfg)
    zone = zone_at(*pt, room_zones) if pt else None
    if zone is None and source not in ("ankles", "carried"):   # feet hidden, just off every zone: leg line
        zone = body_zone(tracks[pid]["kp"][k], tracks[pid]["box"][k], pt, room_zones,
                         info["width"], info["height"], cfg)
    return zone, level == "high"


# ---------------------------------------------------------------- scoring
def analyze(raw, cfg, overrides=None, zones=None, staff=None, room_zones=None):
    """staff: uniform colours that mark adults.
    zones: furniture tops for climbing ([x1, y1, x2, y2] fractions).
    room_zones: named zones from rooms.py; every event gets e["zone"] = where it happened.
    """
    t, tracks = build_tracks(raw, cfg)
    K = len(t)
    roles, horizon = assign_roles(tracks, cfg, overrides, staff)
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
    surfaces = [rect_points(z) for z in zones or []]
    surfaces += [zone_points(z) for z in room_zones or [] if z.get("no_standing")]
    for p, r in roles.items():
        if not surfaces or r["role"] == "ignored":
            continue
        on = _on_surface(tracks[p], surfaces, raw["video"])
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
        e["zone"], e["zone_sure"] = _zone_of(tracks, (e["actor"], e["target"]), k, t, info, cfg, room_zones)
    where = [_zone_of(tracks, rpair[k], k, t, info, cfg, room_zones) if rpair[k] else (None, False) for k in range(K)]
    zone, zone_sure = [w[0] for w in where], [w[1] for w in where]
    notes = []
    if not adults:
        notes.append("No adult found. Check the roles table and correct them if needed.")
    if not children:
        notes.append("No child found. If someone is playing the child, mark them as child in the roles table.")
    return {
        "t": t.tolist(), "risk": risk.round(1).tolist(), "type": rtype,
        "pair": [list(p) if p else None for p in rpair], "zone": zone, "zone_sure": zone_sure,
        "roles": {str(k): v for k, v in roles.items()}, "horizon": horizon,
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
