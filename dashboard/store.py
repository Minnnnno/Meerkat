"""Meerkat dashboard data layer: SQLite storage + the analysis behind each screen.

Everything is room-level. Nothing here identifies or scores an individual teacher.
"""
import json
import os
import sqlite3
import threading
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "rooms.json").read_text(encoding="utf-8"))
DB_PATH = Path(os.environ.get("MEERKAT_DB") or HERE / "data" / "meerkat.db")   # tests point this at a temp file
ROOMS_DIR = HERE.parent / "rooms"      # the rooms drawn in Room setup / the Camera tab (safecradle.rooms)
SAMPLE_ROOMS = CONFIG["rooms"]          # rooms.json: the rooms the sample history is about

ROOMS = {r["id"]: r for r in CONFIG["rooms"]}
ZONES = {(r["id"], z["id"]): z for r in CONFIG["rooms"] for z in r["zones"]}
ESCALATE_S = CONFIG.get("escalate_after_s", 10)

SLOT_MIN = 30
DAY_START = 7 * 60          # 07:00
DAY_END = 18 * 60 + 30      # 18:30
N_SLOTS = (DAY_END - DAY_START) // SLOT_MIN

# Seconds a child must stay in a zone before the wristband buzzes, before feedback tuning.
BASE_WAIT = {"exit": 0, "window": 2, "climb": 3, "corner": 5}
TUNE_STEP = 3

FMT = "%Y-%m-%dT%H:%M:%S"
_lock = threading.RLock()
_REV = [0]            # bumped on every write, so screens know when to refresh
_CAMERA = {"at": None, "room": None, "label": None}   # last heartbeat from the live view
CAMERA_STALE_S = 8


# ------------------------------------------------------------------ helpers
def now():
    return datetime.now().replace(microsecond=0)


def ts(dt):
    return dt.strftime(FMT)


def parse(s):
    return datetime.strptime(s, FMT)


def hm_to_min(hm):
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def min_to_hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def slot_of(dt):
    m = dt.hour * 60 + dt.minute
    if m < DAY_START or m >= DAY_END:
        return None
    return (m - DAY_START) // SLOT_MIN


def slot_label(i):
    return min_to_hm(DAY_START + i * SLOT_MIN)


def state_at(dt):
    m = dt.hour * 60 + dt.minute
    for t in CONFIG["timetable"]:
        if hm_to_min(t["start"]) <= m < hm_to_min(t["end"]):
            return t["state"]
    return "Closed"


def zone_name(room, zone):
    z = ZONES.get((room, zone))
    return z["name"] if z else zone.title()


def zone_kind(room, zone):
    z = ZONES.get((room, zone))
    return z["kind"] if z else "corner"


# ------------------------------------------------------------------ connection
def connect():
    DB_PATH.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS cues (
            id TEXT PRIMARY KEY,
            room TEXT NOT NULL,
            zone TEXT NOT NULL,
            tier INTEGER NOT NULL DEFAULT 2,
            teacher_busy INTEGER NOT NULL DEFAULT 1,
            busy_reason TEXT,
            class_state TEXT,
            started_at TEXT NOT NULL,
            cleared_at TEXT,
            cleared_by TEXT,
            escalated INTEGER NOT NULL DEFAULT 0,
            responded_at TEXT,
            feedback TEXT,
            feedback_reason TEXT,
            source TEXT NOT NULL DEFAULT 'live'
        );
        CREATE INDEX IF NOT EXISTS cues_started ON cues(started_at);
        CREATE TABLE IF NOT EXISTS missed (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room TEXT NOT NULL, zone TEXT, at TEXT, note TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ideas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room TEXT NOT NULL, zone TEXT NOT NULL,
            start_slot INTEGER NOT NULL, end_slot INTEGER NOT NULL,
            action TEXT NOT NULL, started_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'running',
            baseline_min_week REAL NOT NULL DEFAULT 0
        );
        """
    )
    return con


DB = connect()


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in DB.execute(sql, args).fetchall()]


def run(sql, args=()):
    with _lock:
        cur = DB.execute(sql, args)
        DB.commit()
        _REV[0] += 1
        return cur.lastrowid


def bump():
    _REV[0] += 1


def heartbeat(room=None, label=None):
    rid = resolve_room(room) if room else None
    _CAMERA.update(at=now(), room=rid, label=label or room)


def camera_status():
    at = _CAMERA["at"]
    live = at is not None and (now() - at).total_seconds() <= CAMERA_STALE_S
    return {"live": live, "room": _CAMERA["room"], "room_name": ROOMS.get(_CAMERA["room"], {}).get("name"),
            "label": _CAMERA["label"]}


def is_empty():
    return q("SELECT COUNT(*) AS n FROM cues")[0]["n"] == 0


# ------------------------------------------------------------------ matching camera names to the dashboard
def _norm(x):
    return "".join(ch for ch in str(x or "").lower() if ch.isalnum())


def _find_room(rooms, name):
    n = _norm(name)
    return next((r for r in rooms if n and n in (_norm(r["id"]), _norm(r["name"]))), None)


def resolve_room(room):
    """Dashboard room id for a camera room name ("K1", "Kindergarten 1", "k1", "video1"). Rooms come from Room setup
    (refresh_rooms); one the dashboard doesn't know yet is added as a room of its own, in memory."""
    refresh_rooms()
    if room in ROOMS:
        return room
    found = _find_room(CONFIG["rooms"], room)
    if found:
        return found["id"]
    rid = _norm(room)
    if not rid:
        return CONFIG["rooms"][0]["id"]
    with _lock:
        new = {"id": rid, "name": str(room).strip(), "zones": []}
        _EXTRA[rid] = new                       # kept when refresh_rooms rebuilds the list
        CONFIG["rooms"] = CONFIG["rooms"] + [new]
        ROOMS[rid] = new
    return rid


def room_name(rid):
    """A room's name; its id if it is no longer listed (renamed or deleted in Room setup since its cues)."""
    return ROOMS.get(rid, {}).get("name", rid)


KIND_WORDS = [("exit", ("door", "exit", "gate", "corridor", "entrance")), ("window", ("window",)),
              ("climb", ("shelf", "table", "chair", "cabinet", "climb", "slide", "furniture"))]


def guess_kind(name):
    n = str(name).lower()
    for kind, words in KIND_WORDS:
        if any(w in n for w in words):
            return kind
    return "corner"


def _match_zone(zones, name):
    """The zone in `zones` a camera zone name means: same id or name, or "Main door" -> the exit zone "Door"."""
    n = _norm(name)
    for z in zones:
        if n and n in (_norm(z["id"]), _norm(z["name"])):
            return z
    kind = guess_kind(name)
    for z in zones:
        if n and z["kind"] == kind and (_norm(z["name"]) in n or _norm(z["id"]) in n):
            return z
    return None


def resolve_zone(room, zone):
    """Dashboard zone id for a camera zone name. Zones come from Room setup (refresh_rooms); one the dashboard
    doesn't know (renamed mid-session) is added to the room in memory only, kind guessed from its name."""
    if room not in ROOMS:                       # listed when resolve_room ran, gone after a refresh since
        room = resolve_room(room)
    zones = ROOMS[room]["zones"]
    z = _match_zone(zones, zone)
    if z:
        return z["id"]
    zid = _norm(zone) or "zone"
    with _lock:
        new = {"id": zid, "name": str(zone).strip() or "Zone", "kind": guess_kind(zone)}
        zones.append(new)
        ZONES[(room, zid)] = new
    return zid


# ------------------------------------------------------------------ rooms from Room setup
def _cue_zone(z):
    """True for a Room setup zone that can raise a cue: Out of bounds, Watch, a people limit, or furniture marked
    No standing (standing on it alerts)."""
    from safecradle.rooms import alert_settings
    s = alert_settings(z)
    return s["kind"] in ("out_of_bounds", "watch") or s["max_people"] is not None or bool(z.get("no_standing"))


def merge_rooms(sample_rooms, room_docs):
    """The dashboard's rooms: the sample rooms (their history needs them) plus the rooms saved in Room setup or the
    Camera tab. A saved room named like a sample room ("K1" -> Kindergarten 1) is merged into it: its cue zones come
    first, under the names drawn, and one that means a sample zone ("Main door" -> Door) keeps that zone's id and
    history. Other saved rooms with a cue zone are added. Pure: works on copies."""
    rooms = [{**r, "zones": [dict(z) for z in r["zones"]]} for r in sample_rooms]
    for doc in room_docs:
        name = str(doc.get("name") or "").strip()
        cue_zones = [z for z in doc.get("zones") or [] if _norm(z.get("name")) and _cue_zone(z)]
        if not _norm(name):
            continue
        room = _find_room(rooms, name)
        if room is None:
            if not cue_zones:
                continue                 # only Normal / Task zones: it can never raise a cue
            room = {"id": _norm(name), "name": name, "zones": []}
            rooms.append(room)
        camera = []
        for cz in cue_zones:
            zname = str(cz["name"]).strip()
            z = _match_zone(room["zones"], zname)
            if z is None:
                z = {"id": _norm(zname), "kind": guess_kind(zname)}
            elif any(z is c for c in camera):
                continue
            z["name"] = zname
            camera.append(z)
        room["zones"] = camera + [z for z in room["zones"] if not any(z is c for c in camera)]
    return rooms


_ROOMS_SIG = [None]
_EXTRA = {}       # rooms added in memory by resolve_room (a camera room with no saved file yet)


def refresh_rooms(root=None):
    """Re-read Room setup's rooms when their files have changed (cheap otherwise)."""
    global ROOMS, ZONES
    root = Path(root or ROOMS_DIR)
    try:
        files = sorted(root.glob("*.json")) if root.exists() else []
        sig = (str(root), tuple((p.name, p.stat().st_mtime_ns) for p in files))
    except OSError:
        return
    if sig == _ROOMS_SIG[0]:
        return
    try:
        from safecradle import rooms as rm
        docs = [d for d in (rm.load_room(n, root) for n in rm.list_rooms(root)) if d]
    except (ImportError, OSError, ValueError):
        docs = []
    with _lock:
        rooms = merge_rooms(SAMPLE_ROOMS, docs)
        listed = {r["id"] for r in rooms}
        rooms += [r for rid, r in _EXTRA.items() if rid not in listed]
        CONFIG["rooms"] = rooms
        ROOMS = {r["id"]: r for r in rooms}
        ZONES = {(r["id"], z["id"]): z for r in rooms for z in r["zones"]}
        _ROOMS_SIG[0] = sig
        _REV[0] += 1


# ------------------------------------------------------------------ cue lifecycle (camera side)
def cue_start(room, zone, tier=2, teacher_busy=True, busy_reason=None, cue_id=None, at=None):
    room = resolve_room(room)
    zone = resolve_zone(room, zone)
    at = at or now()
    cue_id = cue_id or uuid.uuid4().hex[:12]
    existing = q("SELECT id FROM cues WHERE id=?", (cue_id,))
    if existing:
        return cue_id
    run(
        "INSERT INTO cues (id, room, zone, tier, teacher_busy, busy_reason, class_state, started_at, source)"
        " VALUES (?,?,?,?,?,?,?,?, 'live')",
        (cue_id, room, zone, int(tier), int(bool(teacher_busy)), busy_reason, state_at(at), ts(at)),
    )
    return cue_id


def cue_clear(cue_id, cleared_by="child moved away"):
    run(
        "UPDATE cues SET cleared_at=?, cleared_by=COALESCE(cleared_by, ?) WHERE id=? AND cleared_at IS NULL",
        (ts(now()), cleared_by, cue_id),
    )


def cue_ack(cue_id):
    run("UPDATE cues SET responded_at=?, escalated=1, cleared_by='backup' WHERE id=? AND responded_at IS NULL",
        (ts(now()), cue_id))


def cue_feedback(cue_id, feedback, reason=None):
    if feedback not in ("useful", "not_needed", None):
        raise ValueError("feedback must be 'useful' or 'not_needed'")
    run("UPDATE cues SET feedback=?, feedback_reason=? WHERE id=?", (feedback, reason, cue_id))


def duration_s(c, at=None):
    end = parse(c["cleared_at"]) if c.get("cleared_at") else (at or now())
    return max(0, int((end - parse(c["started_at"])).total_seconds()))


# ------------------------------------------------------------------ queries
def cues_between(start, end, room=None):
    sql = "SELECT * FROM cues WHERE started_at >= ? AND started_at < ?"
    args = [ts(start), ts(end)]
    if room:
        sql += " AND room=?"
        args.append(room)
    return q(sql + " ORDER BY started_at", args)


def uncovered_min(cues):
    return sum(duration_s(c) for c in cues if c["teacher_busy"]) / 60.0


def week_bounds(t=None, weeks_back=0):
    t = t or now()
    end = (t + timedelta(days=1)).replace(hour=0, minute=0, second=0) - timedelta(days=7 * weeks_back)
    return end - timedelta(days=7), end


# ------------------------------------------------------------------ NOW screen
def now_view():
    refresh_rooms()
    t = now()
    rows = q("SELECT * FROM cues WHERE cleared_at IS NULL AND responded_at IS NULL ORDER BY started_at")
    responded = q("SELECT * FROM cues WHERE cleared_at IS NULL AND responded_at IS NOT NULL")
    by_room = defaultdict(list)
    for c in rows:
        age = duration_s(c, t)
        if age >= ESCALATE_S:          # shown as "needs backup", but only recorded if someone responds
            c["escalated"] = 1
        by_room[c["room"]].append({
            "id": c["id"], "zone": zone_name(c["room"], c["zone"]), "age_s": age,
            "escalated": bool(c["escalated"]), "busy_reason": c["busy_reason"], "tier": c["tier"],
        })
    on_way = defaultdict(list)
    for c in responded:
        on_way[c["room"]].append({"id": c["id"], "zone": zone_name(c["room"], c["zone"])})

    rooms = []
    for r in CONFIG["rooms"]:
        active = by_room.get(r["id"], [])
        status = "calm"
        if active:
            status = "backup" if any(a["escalated"] for a in active) else "cue"
        elif on_way.get(r["id"]):
            status = "on_way"
        rooms.append({"id": r["id"], "name": r["name"], "state": state_at(t), "status": status,
                      "active": active, "on_way": on_way.get(r["id"], [])})

    day_start = t.replace(hour=0, minute=0, second=0)
    today = cues_between(day_start, day_start + timedelta(days=1))
    done = [c for c in today if c["cleared_at"] or c["responded_at"]]
    return {
        "now": ts(t),
        "rev": _REV[0],
        "camera": camera_status(),
        "state": state_at(t),
        "rooms": rooms,
        "today": {
            "cues": len(today),
            "handled_in_room": sum(1 for c in done if not c["escalated"]),
            "backup_calls": sum(1 for c in today if c["escalated"]),
            "live": sum(1 for c in today if c["source"] == "live"),
        },
        "live_recent": [{
            "id": c["id"], "time": parse(c["started_at"]).strftime("%H:%M"), "room": c["room"],
            "room_name": ROOMS.get(c["room"], {}).get("name", c["room"]), "zone": zone_name(c["room"], c["zone"]),
            "seconds": duration_s(c, t), "busy_reason": c["busy_reason"], "teacher_busy": bool(c["teacher_busy"]),
            "active": not c["cleared_at"] and not c["responded_at"],
        } for c in reversed([c for c in today if c["source"] == "live"][-5:])],
        "headsup": headsup(t),
    }


def headsup(t):
    """The window to cover today, based on the past two weeks."""
    sugg = suggestions(limit=3, days=14)
    upcoming = []
    m_now = t.hour * 60 + t.minute
    for s in sugg:
        end_m = DAY_START + (s["end_slot"] + 1) * SLOT_MIN
        upcoming.append({**s, "past": end_m <= m_now})
    upcoming.sort(key=lambda s: (s["past"], -s["minutes_week"]))
    return upcoming[:2]


# ------------------------------------------------------------------ WEEK screen
def week_view():
    refresh_rooms()
    t = now()
    start, end = week_bounds(t)
    pstart, pend = week_bounds(t, 1)
    this_w = cues_between(start, end)
    prev_w = cues_between(pstart, pend)
    this_min, prev_min = uncovered_min(this_w), uncovered_min(prev_w)

    trend = []
    for wb in (3, 2, 1, 0):
        s, e = week_bounds(t, wb)
        trend.append({"label": f"{s.day} {s.strftime('%b')}", "minutes": round(uncovered_min(cues_between(s, e)), 1),
                      "current": wb == 0})

    grid = {r["id"]: [0.0] * N_SLOTS for r in CONFIG["rooms"]}
    counts = {r["id"]: [0] * N_SLOTS for r in CONFIG["rooms"]}
    for c in this_w:
        if not c["teacher_busy"]:
            continue
        sl = slot_of(parse(c["started_at"]))
        if sl is None or c["room"] not in grid:
            continue
        grid[c["room"]][sl] += duration_s(c) / 60.0
        counts[c["room"]][sl] += 1

    with_fb = [c for c in cues_between(t - timedelta(days=14), end) if c["feedback"]]
    useful = sum(1 for c in with_fb if c["feedback"] == "useful")

    return {
        "range": f"{start.day} {start.strftime('%b')} to {(end - timedelta(days=1)).day} {(end - timedelta(days=1)).strftime('%b')}",
        "uncovered_min": round(this_min, 1),
        "prev_min": round(prev_min, 1),
        "change_pct": round((this_min - prev_min) / prev_min * 100) if prev_min else None,
        "cues": len(this_w),
        "live_cues": sum(1 for c in this_w if c["source"] == "live"),
        "backup_calls": sum(1 for c in this_w if c["escalated"]),
        "trend": trend,
        "heatmap": {
            "slots": [slot_label(i) for i in range(N_SLOTS)],
            "rows": [{"room": r["id"], "name": r["name"],
                      "minutes": [round(v, 1) for v in grid[r["id"]]],
                      "cues": counts[r["id"]]} for r in CONFIG["rooms"]],
            "bands": timetable_bands(),
        },
        "suggestions": suggestions(limit=3, days=7),
        "trials": trials_view(),
        "voices": {
            "ideas": q("SELECT * FROM ideas ORDER BY created_at DESC LIMIT 6"),
            "missed": [{**m, "room_name": ROOMS.get(m["room"], {}).get("name", m["room"]),
                        "zone_name": zone_name(m["room"], m["zone"]) if m["zone"] else None}
                       for m in q("SELECT * FROM missed ORDER BY created_at DESC LIMIT 6")],
        },
        "feedback": {"useful_pct": round(useful / len(with_fb) * 100) if with_fb else None, "n": len(with_fb)},
    }


def timetable_bands():
    out = []
    for tt in CONFIG["timetable"]:
        s = max(0, (hm_to_min(tt["start"]) - DAY_START) // SLOT_MIN)
        e = min(N_SLOTS, (hm_to_min(tt["end"]) - DAY_START) // SLOT_MIN)
        if e > s:
            out.append({"state": tt["state"], "short": tt.get("short", tt["state"]), "start": s, "end": e})
    return out


# (short label for the button, full wording)
OPTIONS = {
    ("exit", "Lunch to nap"): [
        ("Add a floater", "Floater in {room} from {start} to {end}"),
        ("Half-gate", "Close the half-gate while cots are set out"),
        ("Cots before lunch", "Set out cots before lunch ends, so one adult stays free"),
    ],
    ("exit", "Pick-up"): [
        ("Parents wait at gate", "Parents wait at the gate, so one adult can stay inside"),
        ("Add a floater", "Floater covers the {room} door from {start} to {end}"),
    ],
    ("exit", None): [
        ("Add a floater", "Floater in {room} from {start} to {end}"),
        ("Half-gate", "Close the half-gate during {state}"),
    ],
    ("window", None): [
        ("Move furniture", "Move climbable furniture away from the window"),
        ("Close off window bay", "Keep the window bay closed off during {state}"),
    ],
    ("climb", None): [
        ("Anchor the shelf", "Anchor the shelf, or swap it for a low one"),
        ("Lower the toys", "Move the toys children reach for to the lower shelves"),
    ],
    ("corner", None): [
        ("Change where adults stand", "Change where adults stand during {state}, so the corner stays in view"),
        ("Move the nook", "Move the reading nook into view of the changing area"),
    ],
}


def options_for(kind, state, room_name, start, end):
    opts = OPTIONS.get((kind, state)) or OPTIONS.get((kind, None)) or []
    return [{"short": sh, "long": lo.format(room=room_name, start=start, end=end, state=state.lower())} for sh, lo in opts]


def suggestions(limit=3, days=7):
    """Find the room + zone + time windows with the most uncovered minutes, and turn each into options."""
    t = now()
    end = (t + timedelta(days=1)).replace(hour=0, minute=0, second=0)
    start = end - timedelta(days=days)
    cues = [c for c in cues_between(start, end) if c["teacher_busy"]]
    scale = 7.0 / days

    running = {(tr["room"], tr["zone"]) for tr in q("SELECT room, zone FROM trials WHERE status IN ('running','kept')")}
    by_zone = defaultdict(lambda: [0.0] * N_SLOTS)
    members = defaultdict(list)
    for c in cues:
        sl = slot_of(parse(c["started_at"]))
        if sl is None:
            continue
        by_zone[(c["room"], c["zone"])][sl] += duration_s(c) / 60.0
        members[(c["room"], c["zone"])].append((sl, c))

    out = []
    for key, mins in by_zone.items():
        if key in running:
            continue
        peak = max(range(N_SLOTS), key=lambda i: mins[i])
        if mins[peak] <= 0:
            continue
        lo = hi = peak
        thresh = mins[peak] * 0.4
        while lo - 1 >= 0 and mins[lo - 1] >= thresh:
            lo -= 1
        while hi + 1 < N_SLOTS and mins[hi + 1] >= thresh:
            hi += 1
        win = [c for sl, c in members[key] if lo <= sl <= hi]
        total = sum(mins[lo:hi + 1])
        room, zone = key
        reasons = Counter(c["busy_reason"] for c in win if c["busy_reason"])
        states = Counter(c["class_state"] for c in win if c["class_state"])
        state = states.most_common(1)[0][0] if states else state_at(t)
        days_with = len({c["started_at"][:10] for c in win})
        school_days = len({c["started_at"][:10] for c in cues}) or 1
        s_hm, e_hm = slot_label(lo), min_to_hm(DAY_START + (hi + 1) * SLOT_MIN)
        top_reason, top_n = reasons.most_common(1)[0] if reasons else (None, 0)
        out.append({
            "room": room, "room_name": room_name(room), "zone": zone, "zone_name": zone_name(room, zone),
            "kind": zone_kind(room, zone), "start_slot": lo, "end_slot": hi, "start": s_hm, "end": e_hm,
            "state": state, "minutes_week": round(total * scale, 1), "cues": len(win),
            "days_with": days_with, "school_days": school_days,
            "backup_calls": sum(1 for c in win if c["escalated"]),
            "top_reason": top_reason, "top_reason_n": top_n,
            "options": options_for(zone_kind(room, zone), state, room_name(room), s_hm, e_hm),
            "ideas": related_ideas(room, zone),
        })
    out.sort(key=lambda s: -s["minutes_week"])
    return out[:limit]


IDEA_WORDS = {"exit": ("door", "gate", "pick-up", "corridor"), "window": ("window",),
              "climb": ("shelf", "climb"), "corner": ("nook", "corner")}


def related_ideas(room, zone):
    words = IDEA_WORDS.get(zone_kind(room, zone), ()) + (zone_name(room, zone).lower(),)
    rows = q("SELECT text FROM ideas WHERE room=? ORDER BY created_at DESC", (room,))
    return [r["text"] for r in rows if any(w in r["text"].lower() for w in words)][:2]


# ------------------------------------------------------------------ trials
def window_minutes(room, zone, lo, hi, start, end):
    cues = [c for c in cues_between(start, end, room) if c["zone"] == zone and c["teacher_busy"]]
    tot = 0.0
    for c in cues:
        sl = slot_of(parse(c["started_at"]))
        if sl is not None and lo <= sl <= hi:
            tot += duration_s(c) / 60.0
    return tot


def start_trial(room, zone, start_slot, end_slot, action):
    t = now()
    base = window_minutes(room, zone, start_slot, end_slot, t - timedelta(days=14), t) / 2.0
    return run(
        "INSERT INTO trials (room, zone, start_slot, end_slot, action, started_at, baseline_min_week)"
        " VALUES (?,?,?,?,?,?,?)",
        (room, zone, int(start_slot), int(end_slot), action, ts(t), round(base, 1)),
    )


def set_trial_status(trial_id, status):
    if status not in ("running", "kept", "stopped"):
        raise ValueError("status must be running, kept or stopped")
    run("UPDATE trials SET status=? WHERE id=?", (status, trial_id))


def trials_view():
    t = now()
    out = []
    for tr in q("SELECT * FROM trials WHERE status != 'stopped' ORDER BY started_at DESC"):
        started = parse(tr["started_at"])
        days = max(0.0, (t - started).total_seconds() / 86400)
        after_tot = window_minutes(tr["room"], tr["zone"], tr["start_slot"], tr["end_slot"], started, t)
        after_week = after_tot / (days / 7.0) if days >= 1 else None
        base = tr["baseline_min_week"]
        change = round((after_week - base) / base * 100) if (after_week is not None and base) else None
        ready = days >= 14
        if not ready:
            verdict = "running"
        elif change is not None and change <= -30:
            verdict = "working"
        else:
            verdict = "unclear"
        out.append({
            **tr, "room_name": room_name(tr["room"]), "zone_name": zone_name(tr["room"], tr["zone"]),
            "start": slot_label(tr["start_slot"]), "end": min_to_hm(DAY_START + (tr["end_slot"] + 1) * SLOT_MIN),
            "days": int(days), "after_min_week": round(after_week, 1) if after_week is not None else None,
            "change_pct": change, "verdict": verdict, "started_label": f"{started.day} {started.strftime('%b')}",
        })
    return out


# ------------------------------------------------------------------ END OF DAY screen
def zone_settings(room):
    refresh_rooms()
    t = now()
    recent = [c for c in cues_between(t - timedelta(days=14), t + timedelta(days=1), room) if c["feedback"]]
    out = []
    for z in ROOMS.get(room, {}).get("zones", []):
        fb = [c for c in recent if c["zone"] == z["id"]]
        nn = sum(1 for c in fb if c["feedback"] == "not_needed")
        base = BASE_WAIT.get(z["kind"], 3)
        tuned = len(fb) >= 5 and nn / len(fb) >= 0.4 and z["kind"] != "exit"
        out.append({
            "zone": z["id"], "zone_name": z["name"], "kind": z["kind"],
            "base_wait_s": base, "wait_s": base + (TUNE_STEP if tuned else 0), "tuned": tuned,
            "not_needed": nn, "rated": len(fb),
        })
    return out


def day_view(room, date=None):
    room = resolve_room(room)
    d = datetime.strptime(date, "%Y-%m-%d") if date else now().replace(hour=0, minute=0, second=0)
    cues = cues_between(d, d + timedelta(days=1), room)
    items = []
    for c in reversed(cues):
        items.append({
            "id": c["id"], "time": parse(c["started_at"]).strftime("%H:%M"),
            "zone": zone_name(room, c["zone"]), "kind": zone_kind(room, c["zone"]),
            "seconds": duration_s(c), "busy_reason": c["busy_reason"], "state": c["class_state"],
            "cleared_by": c["cleared_by"], "escalated": bool(c["escalated"]),
            "active": not c["cleared_at"] and not c["responded_at"],
            "feedback": c["feedback"], "feedback_reason": c["feedback_reason"],
            "live": c["source"] == "live",
        })
    return {
        "room": room, "room_name": ROOMS[room]["name"], "date": d.strftime("%Y-%m-%d"),
        "date_label": d.strftime("%A, ") + f"{d.day} {d.strftime('%B')}",
        "cues": items, "rated": sum(1 for i in items if i["feedback"]),
        "tuning": zone_settings(room),
        "zones": [{"id": z["id"], "name": z["name"]} for z in ROOMS[room]["zones"]],
    }


def add_missed(room, zone, at, note):
    if not note.strip():
        raise ValueError("Describe what happened")
    return run("INSERT INTO missed (room, zone, at, note, created_at) VALUES (?,?,?,?,?)",
               (room, zone or None, at or None, note.strip(), ts(now())))


def add_idea(room, text):
    if not text.strip():
        raise ValueError("Write your idea first")
    return run("INSERT INTO ideas (room, text, created_at) VALUES (?,?,?)", (room, text.strip(), ts(now())))


def reset_all():
    with _lock:
        DB.executescript("DELETE FROM cues; DELETE FROM missed; DELETE FROM ideas; DELETE FROM trials;")
        DB.commit()
        _REV[0] += 1
