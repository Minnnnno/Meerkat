"""Command line: python analyze_video.py videos/test.mp4 [--strike_speed 10] [--child 3 --adult 1] [--room "Room 2"]
                                                     [--detect strike shake climb]

Prints roles and flagged events, and saves annotated.mp4, result.json, events.csv and
event snapshots in runs/<video>_<id>/. Handy for Claude Code to test videos for you.
"""
import argparse
import json

from safecradle.config import DEFAULTS, DETECTIONS
from safecradle.pipeline import clear_staff, run
from safecradle.rooms import list_rooms


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    for k, v in DEFAULTS.items():
        if isinstance(v, list):                    # "detect": its own option below
            continue
        ap.add_argument(f"--{k}", type=type(v), default=v)
    ap.add_argument("--detect", nargs="*", choices=list(DETECTIONS), default=DEFAULTS["detect"], metavar="TYPE",
                    help="what to flag (default: all): " + " ".join(DETECTIONS))
    ap.add_argument("--child", type=int, nargs="*", default=[], help="track IDs to force as child")
    ap.add_argument("--adult", type=int, nargs="*", default=[], help="track IDs to force as adult")
    ap.add_argument("--staff", type=int, help="track ID of a staff member: their shirt colour = adult, others = child")
    ap.add_argument("--clear-staff", action="store_true", help="forget the staff colour, judge by height again")
    ap.add_argument("--room", help="saved room (Room setup page) whose named zones each event is reported in")
    ap.add_argument("--no-draw", action="store_true")
    a = ap.parse_args()
    cfg = {k: getattr(a, k) for k in DEFAULTS}
    overrides = {**{str(i): "child" for i in a.child}, **{str(i): "adult" for i in a.adult}}

    if a.clear_staff:
        clear_staff()

    def prog(frac, msg):
        print(f"\r{msg} ({frac:.0%})   ", end="", flush=True)

    if a.room and a.room not in list_rooms():
        ap.error(f"no room called {a.room!r}; saved rooms: {', '.join(list_rooms()) or 'none'}")
    out, raw, res = run(a.video, cfg, overrides, progress=prog, draw=not a.no_draw, staff_id=a.staff, room=a.room)
    print("\n\nPeople found:")
    for tid, r in res["roles"].items():
        flag = " (manual)" if r["overridden"] else ""
        how = {"size": "seen whole", "colour": "shirt colour"}.get(r["basis"], "height only")
        print(f"  ID {tid}: {r['role']}{flag}  size ratio {r['height_ratio']} ({how})  seen {r['seconds']}s")
    for n in res["notes"]:
        print("  NOTE:", n)
    print(f"\nFlagged events (risk >= {cfg['alert_threshold']}):")
    if not res["events"]:
        print("  none")
    for e in res["events"]:
        zone_kind = {"out_of_bounds": "zone alert: out of bounds", "watch": "zone alert: stayed in watch zone",
                     "left": "zone alert: left the area"}.get(e["type"])
        print(f"  #{e['id']}  {e['start']}-{e['end']}s  peak {e['peak_t']}s  risk {e['risk']}  "
              f"{zone_kind or 'possible ' + e['type']} - review  person {e['actor']}"
              + (f" -> {e['target']}" if e['target'] is not None else "")
              + (f"  in {e['zone']}" + ("" if e.get("zone_sure", True) else " (estimated)") if e.get("zone")
                 else (("  (outside named zones)" if e.get("zone_sure", True) else "  (zone unclear: feet hidden)")
                       if a.room else "")))
    peak = max(res["risk"]) if res["risk"] else 0
    print(f"\nHighest risk anywhere: {peak}")
    print(f"Output folder: {out}")


if __name__ == "__main__":
    main()
