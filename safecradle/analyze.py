"""Step 2 (fast): turn stored keypoints into adult/child roles, risk scores and events.

All distances are measured in the adult's shoulder widths and all child movement in the
child's body heights, so results don't depend on camera distance or video resolution.
Nothing here declares abuse: it only flags moments for a human to review.
"""
import math
import numpy as np

L_SH, R_SH, L_WR, R_WR = 5, 6, 9, 10
WRISTS = (L_WR, R_WR)
ANKLES = [15, 16]
HIPS = [11, 12]
CORE = [0, 1, 2, 3, 4, L_SH, R_SH, *HIPS]   # head, shoulders, hips
MIN_GROUP = 5            # real mode needs this many people in a shot, else it falls back to height
HAND_TO_HAND = 0.4       # wrists this close (shoulder widths) = hands touching
BODY_CLOSE = 0.5         # hand this close to the head or body is never excused as hand-to-hand
HEADING_COS = 0.5        # within 60 degrees of the target counts as "towards"
VEL_SECONDS = 1 / 15     # measure speed over this long, so thresholds mean the same at any frame stride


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


def _velocity(pos, t, lag=1):
    """pos (K,2) -> velocity (K,2) per second over the last `lag` samples, NaN where not computable."""
    v = np.full_like(pos, np.nan)
    if len(pos) <= lag:
        return v
    dt = t[lag:] - t[:-lag]
    dt[dt <= 0] = np.nan
    v[lag:] = (pos[lag:] - pos[:-lag]) / dt[:, None]
    return v


def _core_box(tr):
    """Box around head, shoulders and hips (K,4): where a strike would land, without arms and legs.

    Falls back to the person box on frames where shoulders or hips are not visible.
    """
    pts = tr["kp"][:, CORE]
    ok = ~np.isnan(tr["kp"][:, [L_SH, R_SH], 0]).all(axis=1) & ~np.isnan(tr["kp"][:, HIPS, 0]).all(axis=1)
    box = np.concatenate([np.fmin.reduce(pts, axis=1), np.fmax.reduce(pts, axis=1)], axis=1)
    return np.where(ok[:, None], box, tr["box"])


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
                tracks[tid] = {"kp": np.full((K, 17, 2), np.nan), "box": np.full((K, 4), np.nan)}
            kp = np.asarray(p["kp"], float)
            xy = kp[:, :2].copy()
            xy[kp[:, 2] < cfg["kp_conf"]] = np.nan
            if p.get("conf", 1.0) < cfg["conf"]:
                xy[:] = np.nan            # weak detection: keeps the ID going, but its pose is not evidence
            tracks[tid]["kp"][k] = xy
            tracks[tid]["box"][k] = p["box"]
    for tr in tracks.values():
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
        # For measuring movement, never mix the two: switching between them looks like a violent jolt
        seen = ~np.isnan(mid[:, 0])
        tr["motion"] = mid if seen.sum() >= 0.5 * tr["present"].sum() else bc
        dt = np.median(np.diff(t)) if K > 1 else 0.033
        tr["seconds"] = float(tr["present"].sum() * dt)
    return t, tracks


def _body_sizes(tracks, frames):
    """Each person's body size relative to a typical person at the same place in the picture.

    Uses torso, arm and leg lengths as well as height, so sitting down does not make an adult
    look small, and allows for people further away (higher in the picture) looking smaller.
    Each camera shot is measured separately. Assumes most people in view are children.
    """
    shot = np.array([f.get("shot", 0) for f in frames])
    groups = {}
    for tid, tr in tracks.items():
        kp = tr["kp"]
        def d(a, b): return np.linalg.norm(kp[:, a] - kp[:, b], axis=1)
        torso = np.linalg.norm((kp[:, L_SH] + kp[:, R_SH] - kp[:, 11] - kp[:, 12]) / 2, axis=1)
        parts = [torso, np.fmax(d(5, 7), d(6, 8)), np.fmax(d(5, 7) + d(7, 9), d(6, 8) + d(8, 10)),
                 np.fmax(d(11, 13) + d(13, 15), d(12, 14) + d(14, 16))]
        # 75th percentile: limbs look shorter when they point at the camera, never longer
        lengths = [np.nanpercentile(p, 75) if np.isfinite(p).sum() > 5 else np.nan for p in parts]
        s = shot[np.argmax(tr["present"])]
        groups.setdefault(s, []).append((tid, _nanmed(tr["box"][:, 3]), lengths + [tr["height"]]))
    out = {}
    for people in groups.values():
        ids, foot, parts = zip(*people)
        if len(ids) < MIN_GROUP:
            continue
        foot, parts = np.array(foot), np.array(parts)
        typical = np.array([_nanmed(col) for col in parts.T])
        size = np.array([_nanmed(row) for row in parts / typical])
        i, j = np.triu_indices(len(ids), 1)
        far = np.abs(foot[i] - foot[j]) > 0.1 * np.median(parts[:, -1])
        slope = max(0.0, _nanmed((size[i] - size[j])[far] / (foot[i] - foot[j])[far], 0.0))
        expected = np.maximum(slope * foot + np.median(size - slope * foot), 0.3)
        out.update(zip(ids, (size / expected).tolist()))
    return out


def assign_roles(tracks, cfg, overrides=None, frames=()):
    overrides = overrides or {}
    valid = {k: v for k, v in tracks.items() if v["seconds"] >= cfg["min_track_seconds"]}
    ref = max((v["height"] for v in valid.values()), default=1.0)
    sizes = _body_sizes(valid, frames) if cfg["role_mode"] == "real" else {}
    roles = {}
    for tid, tr in tracks.items():
        if tid not in valid:
            role = "ignored"
        elif tid in sizes:
            role = "adult" if sizes[tid] >= cfg["adult_size"] else "child"
        else:
            role = "child" if tr["height"] < cfg["child_ratio"] * ref else "adult"
        auto = role
        if str(tid) in overrides or tid in overrides:
            role = overrides.get(str(tid), overrides.get(tid))
        roles[tid] = {"role": role, "auto": auto, "height_ratio": round(tr["height"] / ref, 2),
                      "size_ratio": round(sizes[tid], 2) if tid in sizes else None,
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


# ---------------------------------------------------------------- scoring
def _heading_to(pos, step, target, k, lag):
    """True if the wrist moved mostly towards the target on at least two samples in a row.

    One-sample jumps are usually keypoint jitter, and a hand moving away is not a strike.
    """
    n = max(2, lag)
    if k < n:
        return False
    start, move = pos[k - n], pos[k] - pos[k - n]
    aim = target[k] - start
    if np.isnan(move).any() or np.dot(move, aim) < HEADING_COS * np.linalg.norm(move) * np.linalg.norm(aim):
        return False
    return bool((step[k - 1:k + 1] @ aim > 0).all())      # NaN compares False


def analyze(raw, cfg, overrides=None, zones=None):
    t, tracks = build_tracks(raw, cfg)
    K = len(t)
    roles = assign_roles(tracks, cfg, overrides, raw["frames"])
    adults = [i for i, r in roles.items() if r["role"] == "adult"]
    children = [i for i, r in roles.items() if r["role"] == "child"]

    dt = float(np.median(np.diff(t))) if K > 1 else 1 / 15
    n_stop = max(1, math.ceil(cfg["stop_window"] / dt))
    n_disp = max(1, math.ceil(cfg["disp_window"] / dt))
    n_shake = max(4, math.ceil(cfg["shake_window"] / dt))

    lag = max(1, round(VEL_SECONDS / dt))

    hits = []                                             # (k, score, kind, actor, target)
    risk = np.zeros(K)
    rtype = [""] * K
    rpair = [None] * K
    wrist_speed = {}

    def bump(k, score, kind, a, c):
        score = float(min(100, score))
        hits.append((k, score, kind, int(a), int(c)))
        if score > risk[k]:
            risk[k], rtype[k], rpair[k] = score, kind, (int(a), int(c))

    for a in adults + (children if cfg["child_child"] else []):
        A = tracks[a]
        # Children play fast and close together, so their movements must be clearly stronger to count
        strict = cfg["child_child_factor"] if roles[a]["role"] == "child" else 1.0
        strike_speed, push_speed, yank_speed = (cfg[n] * strict for n in ("strike_speed", "push_speed", "yank_speed"))
        shake_amp = cfg["shake_amp"] * strict
        sw = A["sw"]
        wpos = {w: A["kp"][:, w] for w in WRISTS}
        wvel = {w: _velocity(wpos[w], t, lag) / sw for w in WRISTS}
        wstep = {w: _velocity(wpos[w], t) for w in WRISTS}    # single-sample movement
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
            cvel = _velocity(C["motion"], t, lag) / ch            # child body-heights / s
            cspd = np.hypot(*cvel.T)
            dist = {w: _box_dist(wpos[w][:, 0], wpos[w][:, 1], C["box"]) / sw for w in WRISTS}
            core = _core_box(C)
            core_mid = (core[:, :2] + core[:, 2:]) / 2
            cdist = {w: _box_dist(wpos[w][:, 0], wpos[w][:, 1], core) / sw for w in WRISTS}
            hands = {w: np.fmin(*(np.linalg.norm(wpos[w] - C["kp"][:, cw], axis=1) for cw in WRISTS)) / sw
                     for w in WRISTS}                     # adult wrist to nearest child wrist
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

                    # Strike: fast wrist, heading for the head or body, that stops suddenly there
                    if s >= strike_speed and _heading_to(wpos[w], wstep[w], core_mid, k, lag):
                        end = k + 1 + n_stop
                        after = wspd[w][k + 1:end]
                        after = after[~np.isnan(after)]
                        reach = np.fmin.reduce(cdist[w][k:end])
                        # Palm to palm, away from the body: high five, clap or handshake. A hand that also
                        # gets close to the body still counts, so a child shielding themselves is not ignored.
                        greeting = np.fmin.reduce(hands[w][k:end]) <= HAND_TO_HAND and reach > BODY_CLOSE
                        if len(after) and after.min() <= s * (1 - cfg["stop_drop"]) \
                                and reach <= cfg["strike_margin"] and not greeting:
                            sc = 60 + 20 * np.clip((s - strike_speed) / strike_speed, 0, 1)
                            if c_after >= cfg["disp_speed"]:
                                sc += 20
                            bump(k, sc, "strike", a, c)

                    # Push: wrist moving towards child, child then moves away fast
                    if v_dir >= push_speed and c_after >= cfg["disp_speed"] and c_dir > 0:
                        sc = 55 + 25 * np.clip(c_after / cfg["disp_speed"] - 1, 0, 1) \
                            + 20 * np.clip(v_dir / push_speed - 1, 0, 1)
                        bump(k, sc, "push", a, c)

                    # Yank / drag: hand on child, wrist moves away, child pulled towards adult fast
                    if contact[k] and -v_dir >= yank_speed and c_after >= cfg["disp_speed"] and c_dir < 0:
                        sc = 55 + 25 * np.clip(c_after / cfg["disp_speed"] - 1, 0, 1) \
                            + 20 * np.clip(-v_dir / yank_speed - 1, 0, 1)
                        bump(k, sc, "yank", a, c)

                # Shake: adult holding child while child's upper body oscillates 2-7 Hz
                if k >= n_shake:
                    win = slice(k - n_shake + 1, k + 1)
                    if contact[win].mean() >= cfg["shake_contact_frac"]:
                        sig = C["motion"][win]
                        good = ~np.isnan(sig[:, 0])
                        if good.mean() >= 0.7:
                            tt = t[win][good]
                            best = (0.0, 0.0)
                            for ax in (0, 1):
                                y = sig[good, ax]
                                y = y - np.polyval(np.polyfit(tt, y, 1), tt)
                                amp = float(np.std(y)) / ch
                                band = 0.3 * shake_amp * ch
                                sgn = np.sign(np.where(np.abs(y) < band, 0, y))
                                sgn = sgn[sgn != 0]
                                cross = int(np.sum(sgn[1:] != sgn[:-1])) if len(sgn) > 1 else 0
                                dur = max(tt[-1] - tt[0], 1e-3)
                                hz = cross / (2 * dur)
                                if amp > best[1] and cfg["shake_min_hz"] <= hz <= cfg["shake_max_hz"]:
                                    best = (hz, amp)
                            if best[1] >= shake_amp:
                                sc = 60 + 40 * np.clip((best[1] / shake_amp - 1) / 2, 0, 1)
                                bump(k, sc, "shake", a, c)

    # Standing on furniture: kept separate so it cannot swallow a contact event
    c_hits = []
    n_climb = max(1, math.ceil(cfg["climb_seconds"] / dt))
    for p, r in roles.items():
        if not zones or r["role"] == "ignored":
            continue
        on = _on_surface(tracks[p], zones, raw["video"])
        for k in range(n_climb - 1, K):
            win = slice(k - n_climb + 1, k + 1)
            if on[k] and on[win].mean() >= 0.8:
                for j in np.arange(win.start, win.stop)[on[win]]:
                    c_hits.append((int(j), 75.0, "climb", int(p), None))

    events = _events(t, hits, raw, cfg, roles, cfg["max_event_seconds"]) + _events(t, c_hits, raw, cfg, roles)
    events.sort(key=lambda e: e["start"])
    for n, e in enumerate(events, 1):
        e["id"] = n
    for k, score, kind, p, _ in c_hits:
        if score > risk[k]:
            risk[k], rtype[k], rpair[k] = score, kind, (p, None)
    notes = []
    if not adults:
        notes.append("No adult found. Check the roles table and correct them if needed.")
    if not children:
        notes.append("No child found. If someone is playing the child, mark them as child in the roles table.")
    return {
        "t": t.tolist(), "risk": risk.round(1).tolist(), "type": rtype,
        "pair": [list(p) if p else None for p in rpair],
        "roles": {str(k): v for k, v in roles.items()},
        "wrist_speed": {str(k): [None if (v is None or np.isnan(v)) else round(v, 2) for v in vals]
                        for k, vals in wrist_speed.items()},
        "events": events, "notes": notes,
    }


def _events(t, hits, raw, cfg, roles, max_seconds=math.inf):
    """Group alerts into events, separately for each pair of people.

    One movement counts once, against its most likely target. Two children fighting are one
    event, whoever moves; an adult and a child are kept by direction. No event runs longer
    than max_seconds, so every event is a short clip a person can actually review.
    """
    moves = {}                                            # (frame, actor) -> strongest alert
    for k, score, kind, a, c in hits:
        if score >= cfg["alert_threshold"] and score > moves.get((k, a), (0,))[0]:
            moves[k, a] = (score, kind, a, c)
    pairs = {}
    for (k, a), hit in moves.items():
        c = hit[3]
        mutual = c is not None and roles[a]["role"] == roles[c]["role"] == "child"
        best = pairs.setdefault((min(a, c), max(a, c)) if mutual else (a, c), {})
        if k not in best or hit[0] > best[k][0]:
            best[k] = hit
    out = []
    for best in pairs.values():
        groups = []
        for k in sorted(best):
            if groups and t[k] - t[groups[-1][-1]] <= cfg["merge_gap"] and t[k] - t[groups[-1][0]] <= max_seconds:
                groups[-1].append(k)
            else:
                groups.append([k])
        for g in groups:
            peak = max(g, key=lambda k: best[k][0])
            score, kind, a, c = best[peak]
            out.append({
                "id": 0, "start": round(float(t[g[0]]), 2), "end": round(float(t[g[-1]]), 2),
                "peak_t": round(float(t[peak]), 2), "risk": round(score, 1),
                "type": kind, "actor": a, "target": c, "frame": int(raw["frames"][peak]["i"]),
            })
    return out
