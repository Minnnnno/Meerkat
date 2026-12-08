"""Sample data for the demo: four weeks of cues in three rooms.

The patterns follow what educators told us (r/ECEProfessionals, Dec 2026): supervision breaks
most at the lunch-to-nap rush and around diaper changes, then at pick-up.
Everything this file writes is marked source='sample' and the UI labels it as sample data.

    python seed.py          # fill an empty database
    python seed.py --reset  # wipe and refill
"""
import random
import sys
import uuid
from datetime import datetime, timedelta

import store

# room, zone, class state, cues per school day, seconds (min, max), why the adults were busy, share with an adult free
PATTERNS = [
    ("k1", "door", "Lunch to nap", 1.7, (25, 75), {"at the changing table": 0.6, "setting out cots": 0.4}, 0.05),
    ("k1", "door", "Pick-up", 0.45, (15, 40), {"talking with a parent": 1}, 0.1),
    ("k1", "window", "Free play", 0.3, (8, 25), {"comforting a child": 0.6, "helping with shoes": 0.4}, 0),
    ("k1", "nook", "Free play", 0.35, (20, 60), {"comforting a child": 0.5, "at the changing table": 0.5}, 0),
    ("n2", "door", "Pick-up", 1.0, (15, 50), {"talking with a parent": 1}, 0.1),
    ("n2", "door", "Lunch to nap", 0.45, (15, 45), {"setting out cots": 0.6, "at the changing table": 0.4}, 0.05),
    ("n2", "shelf", "Free play", 1.4, (8, 30), {"comforting a child": 0.5, "helping with shoes": 0.5}, 0),
    ("n2", "window", "Free play", 0.7, (6, 20), {"comforting a child": 1}, 0),
    ("infant", "window", "Wake-up", 0.8, (10, 40), {"at the changing table": 1}, 0),
    ("infant", "door", "Drop-off", 0.45, (10, 35), {"talking with a parent": 1}, 0.1),
    ("infant", "door", "Lunch to nap", 0.4, (15, 45), {"at the changing table": 1}, 0),
    ("infant", "shelf", "Free play", 0.25, (6, 20), {"feeding a child": 1}, 0),
]

WEEK_FACTOR = {3: 1.15, 2: 1.05, 1: 1.0, 0: 0.8}
RATE = 1.8  # overall busyness of the sample centre
SHELF_TRIAL_DAYS_AGO = 16
NOT_NEEDED_REASONS = ["I could already see", "Normal play", "Wrong spot"]

IDEAS = [
    ("k1", "Could we have a half-gate at the door while we set out cots?", 3),
    ("k1", "The floater usually comes at 1pm. 12pm would help more.", 6),
    ("n2", "Ask parents to wait at the gate at pick-up so we're not stuck at the door.", 4),
    ("infant", "The cot by the window is the first one they climb out of.", 9),
]
MISSED = [
    ("n2", "door", "17:40", "A child slipped into the corridor during pick-up. No buzz.", 2),
    ("infant", "shelf", "10:05", "Baby pulled herself up on the low shelf. Fine, but worth knowing.", 5),
]


def poisson(rng, lam):
    # Knuth; lam is small
    import math
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= l:
            return k - 1


def intervals_for(state):
    return [(store.hm_to_min(t["start"]), store.hm_to_min(t["end"]))
            for t in store.CONFIG["timetable"] if t["state"] == state]


def pick(rng, weights):
    r, acc = rng.random() * sum(weights.values()), 0
    for k, w in weights.items():
        acc += w
        if r <= acc:
            return k
    return k


def seed(reset=False, rng_seed=3):
    if reset:
        store.reset_all()
    elif not store.is_empty():
        return False
    rng = random.Random(rng_seed)
    t = store.now()
    today = t.replace(hour=0, minute=0, second=0)
    rows = []
    for days_ago in range(27, -1, -1):
        day = today - timedelta(days=days_ago)
        if day.weekday() >= 5:
            continue
        wf = WEEK_FACTOR.get(days_ago // 7, 1.0)
        for room, zone, state, lam, (dlo, dhi), reasons, free_p in PATTERNS:
            if (room, zone) == ("n2", "shelf") and days_ago < SHELF_TRIAL_DAYS_AGO:
                lam = 0.3
            for _ in range(poisson(rng, lam * wf * RATE)):
                lo, hi = rng.choice(intervals_for(state))
                minute = rng.randrange(lo, hi)
                start = day + timedelta(minutes=minute, seconds=rng.randrange(60))
                dur = rng.randint(dlo, dhi)
                end = start + timedelta(seconds=dur)
                if end > t:
                    continue
                busy = rng.random() >= free_p
                escalated = busy and dur > 40 and rng.random() < 0.6
                cleared_by = "backup" if escalated else ("adult arrived" if rng.random() < 0.6 else "child moved away")
                feedback = reason = None
                if days_ago > 0 and busy and rng.random() < 0.75:
                    p_useful = 0.3 if (room, zone) == ("n2", "window") else 0.85
                    if rng.random() < p_useful:
                        feedback = "useful"
                    else:
                        feedback, reason = "not_needed", rng.choice(NOT_NEEDED_REASONS)
                kind = store.zone_kind(room, zone)
                rows.append((
                    uuid.uuid4().hex[:12], room, zone, 1 if kind in ("exit", "window") else 2, int(busy),
                    pick(rng, reasons) if busy else None, state, store.ts(start), store.ts(end), cleared_by,
                    int(escalated), store.ts(end) if escalated else None, feedback, reason,
                ))
    with store._lock:
        store.DB.executemany(
            "INSERT INTO cues (id, room, zone, tier, teacher_busy, busy_reason, class_state, started_at, cleared_at,"
            " cleared_by, escalated, responded_at, feedback, feedback_reason, source)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'sample')", rows)
        store.DB.commit()

    for room, text, d in IDEAS:
        store.run("INSERT INTO ideas (room, text, created_at) VALUES (?,?,?)",
                  (room, text, store.ts(t - timedelta(days=d, hours=3))))
    for room, zone, at, note, d in MISSED:
        store.run("INSERT INTO missed (room, zone, at, note, created_at) VALUES (?,?,?,?,?)",
                  (room, zone, at, note, store.ts(t - timedelta(days=d, hours=1))))

    # A fix the centre already tried: anchoring the Nursery 2 shelf.
    started = today - timedelta(days=SHELF_TRIAL_DAYS_AGO) + timedelta(hours=8)
    lo = (store.hm_to_min("09:30") - store.DAY_START) // store.SLOT_MIN
    hi = (store.hm_to_min("16:30") - store.DAY_START) // store.SLOT_MIN - 1
    base = store.window_minutes("n2", "shelf", lo, hi, started - timedelta(days=14), started) / 2.0
    store.run("INSERT INTO trials (room, zone, start_slot, end_slot, action, started_at, status, baseline_min_week)"
              " VALUES (?,?,?,?,?,?, 'running', ?)",
              ("n2", "shelf", lo, hi, "Anchor the shelf", store.ts(started),
               round(base, 1)))
    store.bump()
    return True


def fast_forward(trial_id, keep_share=0.25, rng_seed=11):
    """Demo only: pretend a new trial started two weeks ago and the fix worked.

    Moves the trial's start back 14 days, re-measures its baseline from the two weeks before that,
    and thins the matching sample cues since then to `keep_share`.
    """
    tr = store.q("SELECT * FROM trials WHERE id=?", (trial_id,))
    if not tr:
        raise ValueError("No such trial")
    tr = tr[0]
    rng = random.Random(rng_seed)
    t = store.now()
    new_start = t - timedelta(days=14)
    base = store.window_minutes(tr["room"], tr["zone"], tr["start_slot"], tr["end_slot"],
                                new_start - timedelta(days=14), new_start) / 2.0
    for c in store.cues_between(new_start, t, tr["room"]):
        sl = store.slot_of(store.parse(c["started_at"]))
        if c["zone"] == tr["zone"] and sl is not None and tr["start_slot"] <= sl <= tr["end_slot"] \
                and c["source"] == "sample" and rng.random() > keep_share:
            store.run("DELETE FROM cues WHERE id=?", (c["id"],))
    store.run("UPDATE trials SET started_at=?, baseline_min_week=? WHERE id=?",
              (store.ts(new_start), round(base, 1), trial_id))


if __name__ == "__main__":
    done = seed(reset="--reset" in sys.argv)
    n = store.q("SELECT COUNT(*) AS n FROM cues")[0]["n"]
    print(("Seeded" if done else "Database already has data;") + f" {n} cues in {store.DB_PATH}")
