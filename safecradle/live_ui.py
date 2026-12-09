"""HTML pieces for the Live view page (status bar, alert banner, count tiles, zone cards, alert and people tables).

Pure functions returning strings, so they can be tested without Streamlit. The page shows them with st.html
and injects CSS once. Replacing an element restarts its CSS animations, so the page rewrites a piece only
when its HTML changes, and these pieces avoid text that ticks every second: they show clock times
("since 10:42:13") rather than running counters. Anything a user typed (zone names) is escaped.
"""
import json
import time
from html import escape

from .live import OUTSIDE, UNCLEAR, count_roles, zone_summary
from .rooms import ZONE_KINDS, alert_settings

ROLE_LABEL = {"adult": "Adult", "child": "Child", "unknown": "Unsure"}

CSS = """
<style>
.sc-ui { --adult: #2896eb; --child: #ffaa28; --unsure: #9aa0a6; --alert: #eb3232; --ok: #21c354;
         --card: rgba(128, 128, 128, 0.10); --line: rgba(128, 128, 128, 0.25); font-size: 14px; }
.sc-status { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 14px;
             border: 1px solid var(--line); border-radius: 10px; background: var(--card); }
.sc-status .sc-sep { opacity: .35; }
.sc-status .sc-muted { opacity: .7; }
.sc-live { display: inline-flex; align-items: center; gap: 7px; font-weight: 700; letter-spacing: .06em;
           color: var(--alert); }
.sc-live.sc-idle { color: inherit; opacity: .6; }
.sc-dot { width: 10px; height: 10px; border-radius: 50%; background: currentColor; display: inline-block; }
.sc-live:not(.sc-idle) .sc-dot { animation: sc-pulse 1.6s ease-out infinite; }
@keyframes sc-pulse { 0% { box-shadow: 0 0 0 0 rgba(235, 50, 50, .6); }
                      70% { box-shadow: 0 0 0 9px rgba(235, 50, 50, 0); } 100% { box-shadow: 0 0 0 0 rgba(235, 50, 50, 0); } }

.sc-banner { display: flex; flex-direction: column; gap: 6px; padding: 10px 14px; border-radius: 10px;
             color: #fff; background: linear-gradient(90deg, #c62828, #eb3232);
             animation: sc-slide .35s ease-out, sc-glow 2s ease-in-out .35s infinite; }
.sc-banner .sc-row { display: flex; align-items: center; gap: 10px; }
.sc-banner .sc-time { margin-left: auto; opacity: .85; font-size: 13px; white-space: nowrap; }
@keyframes sc-slide { from { opacity: .4; transform: translateY(-8px); } to { opacity: 1; transform: none; } }
@keyframes sc-glow { 0%, 100% { box-shadow: 0 0 0 0 rgba(235, 50, 50, .0); }
                     50% { box-shadow: 0 0 18px 2px rgba(235, 50, 50, .55); } }

.sc-tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 10px; }
.sc-tile { padding: 8px 10px; border-radius: 10px; background: var(--card); border-top: 3px solid var(--c); }
.sc-tile .sc-n { font-size: 26px; font-weight: 700; line-height: 1.1; color: var(--c); }
.sc-tile .sc-l { font-size: 12px; opacity: .75; }
.sc-ratio { font-size: 12px; opacity: .7; margin: -4px 0 10px; }

.sc-zones { display: flex; flex-direction: column; gap: 6px; }
.sc-zone { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 10px;
           background: var(--card); border: 1px solid var(--line); border-left: 4px solid var(--line);
           transition: background .3s; }
.sc-zone.sc-busy { border-left-color: #3cdce6; background: rgba(60, 220, 230, .10); }
.sc-zone.sc-empty { opacity: .6; }
.sc-zone.sc-alerting { border-color: var(--alert); border-left-color: var(--alert); background: rgba(235, 50, 50, .14);
                       animation: sc-zone-pulse 1.4s ease-in-out infinite; }
@keyframes sc-zone-pulse { 0%, 100% { box-shadow: 0 0 0 0 rgba(235, 50, 50, 0); }
                           50% { box-shadow: 0 0 0 4px rgba(235, 50, 50, .35); } }
.sc-zone .sc-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sc-zone .sc-count { margin-left: auto; font-size: 18px; font-weight: 700; min-width: 1.5em; text-align: right; }
.sc-who { display: flex; gap: 3px; }
.sc-zone .sc-limit { font-size: 12px; font-weight: 600; opacity: .6; }
.sc-pip { width: 8px; height: 8px; border-radius: 50%; background: var(--c); }
.sc-kind { font-size: 11px; font-weight: 600; padding: 1px 7px; border-radius: 99px; white-space: nowrap;
           color: var(--alert); border: 1px solid var(--alert); }
.sc-alerting .sc-kind { color: #fff; background: var(--alert); }

.sc-summary { margin: 2px 0 8px; opacity: .8; }
.sc-table { width: 100%; border-collapse: collapse; }
.sc-table th { text-align: left; font-size: 12px; font-weight: 600; opacity: .6; padding: 4px 8px;
               border-bottom: 1px solid var(--line); }
.sc-table td { padding: 6px 8px; border-bottom: 1px solid var(--line); }
.sc-table tr.sc-fresh td { animation: sc-flash 1.2s ease-out; }
@keyframes sc-flash { from { background: rgba(235, 50, 50, .30); } to { background: transparent; } }
.sc-chip { display: inline-block; font-size: 12px; font-weight: 600; padding: 1px 8px; border-radius: 99px;
           color: #111; background: var(--c); }
.sc-ongoing { color: var(--alert); font-weight: 600; display: inline-flex; align-items: center; gap: 6px; }
.sc-ongoing .sc-dot { width: 8px; height: 8px; animation: sc-pulse 1.6s ease-out infinite; }
.sc-est { opacity: .65; font-style: italic; }
.sc-none { opacity: .6; padding: 10px 0; }
.sc-tiles.sc-4 { grid-template-columns: repeat(4, 1fr); }
.sc-badge { font-weight: 700; letter-spacing: .06em; color: var(--adult); }
.sc-ev { display: flex; flex-direction: column; gap: 6px; }
.sc-ev .sc-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sc-ev .sc-id { opacity: .6; font-weight: 600; }
.sc-ev .sc-when { opacity: .75; font-size: 13px; }
.sc-type { display: inline-block; font-size: 12px; font-weight: 700; padding: 2px 9px; border-radius: 99px;
           color: #fff; background: var(--c); text-transform: uppercase; letter-spacing: .04em; }
.sc-meter { height: 6px; border-radius: 99px; background: var(--line); overflow: hidden; }
.sc-meter > div { height: 100%; width: var(--w); border-radius: 99px; background: var(--c);
                  animation: sc-grow .8s ease-out; }
@keyframes sc-grow { from { width: 0; } to { width: var(--w); } }
.sc-risk { font-size: 12px; opacity: .8; }
.sc-card { padding: 14px 16px; border-radius: 10px; border: 1px solid var(--line); background: var(--card); }
.sc-card.sc-good { border-left: 4px solid var(--ok); }
.sc-card ol { margin: 6px 0 0 18px; padding: 0; }
.sc-foot { font-size: 12px; opacity: .7; padding: 10px 14px; border-radius: 10px; border: 1px dashed var(--line); }
@media (prefers-reduced-motion: reduce) { .sc-ui * { animation: none !important; transition: none !important; } }
</style>
"""

ROLE_COLOUR = {"adult": "var(--adult)", "child": "var(--child)", "unknown": "var(--unsure)"}


def clock(wall):
    return time.strftime("%H:%M:%S", time.localtime(wall))


def fmt_secs(s):
    s = int(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s"


def role_label(p):
    """'Teacher' for someone tagged as the adult by hand, else Adult / Child / Unsure."""
    return "Teacher" if p.get("tagged") and p["role"] == "adult" else ROLE_LABEL.get(p["role"], "Unsure")


def who(p):
    """'Child 3' for a person or an alert; '4 children' / '1 person' for a people-limit alert."""
    if p.get("kind") == "crowd":
        n = p["count"]
        if p.get("alert_for") == "anyone":
            return f"{n} {'person' if n == 1 else 'people'}"
        return f"{n} {'child' if n == 1 else 'children'}"
    return f"{role_label(p)} {p['id']}"


CLIMB_LABEL = "Standing on furniture"
PREP = {"climb": "on", "left": "left"}   # "Child 3 on Table", "Child 3 left Play area"
ACTION_LABEL = {"strike": "Possible strike - review", "push": "Possible push - review",
               "yank": "Possible yank - review", "shake": "Possible shaking - review",
               "facedown": "Possible face down - check", "left": "Left the area"}


def kind_note(a):
    """'out of bounds' / 'watch' / 'limit 3' (too many people) / 'standing on furniture': the kind of an alert,
    in brackets after the zone."""
    if a["kind"] == "crowd":
        return f"limit {a['limit']}"
    if a["kind"] in ACTION_LABEL:
        return ACTION_LABEL[a["kind"]].lower()
    return CLIMB_LABEL.lower() if a["kind"] == "climb" else ZONE_KINDS[a["kind"]].lower()


def cue_note(a):
    """'cued after 3 s, teacher busy' for a Watch alert; '' for other alerts."""
    if a.get("cue_after") is None:
        return ""
    return f"cued after {a['cue_after']:g} s, teacher {'busy' if a['teacher_busy'] else 'free'}"


BUSY_BADGE = (' <span style="background:#e8710a;color:#fff;border-radius:4px;padding:1px 7px;font-weight:700;'
              'font-size:12px">Busy</span>')


def _ui(inner):
    return f'<div class="sc-ui">{inner}</div>'


def status_html(room, source_label, n_people=None, running=True):
    """● LIVE · Room · source · N in view. source_label must never be a stream address (it may hold a password)."""
    live = ('<span class="sc-live"><span class="sc-dot"></span>LIVE</span>' if running
            else '<span class="sc-live sc-idle"><span class="sc-dot"></span>READY</span>')
    parts = [live, f"<b>{escape(room)}</b>", f'<span class="sc-muted">{escape(source_label)}</span>']
    if n_people is not None:
        parts.append(f"{n_people} in view")
    return _ui('<div class="sc-status">' + '<span class="sc-sep">·</span>'.join(parts) + "</div>")


def source_label(source):
    """What to show for a camera source: never a stream address."""
    s = str(source).strip()
    if s.isdigit():
        return f"webcam {s}"
    if "://" in s:
        return "network camera"
    return s.replace("\\", "/").rsplit("/", 1)[-1]


def banner_html(active):
    """One row per alert going on now (oldest first); '' when there are none."""
    if not active:
        return ""
    rows = "".join(
        f'<div class="sc-row">🚨 <span><b>{escape(who(a))}</b> {PREP.get(a["kind"], "in")} <b>{escape(a["zone"])}</b> '
        f'({kind_note(a)}{", " + cue_note(a) if cue_note(a) else ""})</span><span class="sc-time">since {clock(a["wall"])}</span></div>'
        for a in sorted(active, key=lambda a: a["start"]))
    return _ui(f'<div class="sc-banner">{rows}</div>')


# ---------------------------------------------------------------- sound + browser notification
# The only JavaScript in the app (st.html(..., unsafe_allow_javascript=True)). NOTIFY_SETUP runs once per
# browser tab: on the next click anywhere (e.g. Start) it unlocks sound and asks for notification permission,
# since browsers allow both only after a user gesture. notify_html then plays a beep and shows a desktop
# notification per new alert. Notifications need localhost or https; elsewhere only the beep plays.
NOTIFY_SETUP = """<script>
(function () {
  if (window.__safecradle) return;
  var sc = window.__safecradle = {asked: false, audio: null};
  function unlock() {
    try { sc.audio = sc.audio || new (window.AudioContext || window.webkitAudioContext)(); sc.audio.resume(); } catch (e) {}
    try {
      if (!sc.asked && "Notification" in window && Notification.permission === "default") {
        sc.asked = true; Notification.requestPermission();
      }
    } catch (e) {}
  }
  document.addEventListener("pointerdown", unlock, true);
  document.addEventListener("keydown", unlock, true);
  sc.beep = function () {
    try {
      var a = sc.audio; if (!a) return; a.resume();
      [[880, 0], [660, 0.18]].forEach(function (n) {
        var o = a.createOscillator(), g = a.createGain(), t = a.currentTime + n[1];
        o.frequency.value = n[0]; o.connect(g); g.connect(a.destination);
        g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.16); o.start(t); o.stop(t + 0.17);
      });
    } catch (e) {}
  };
  sc.notify = function (title, body, tag) {
    try {
      if ("Notification" in window && Notification.permission === "granted")
        new Notification(title, {body: body, tag: tag});
    } catch (e) {}
  };
})();
</script>"""


def _js(value):
    """A value as a JavaScript literal that cannot end the <script> element (zone names are user text)."""
    return (json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def notify_message(a):
    """(title, body, tag) for one alert: 'Meerkat: Out of bounds', 'Child 3 in Kitchen'
    (too many people: 'Meerkat: Too many people', '4 children in Slide (limit 3)')."""
    if a["kind"] == "crowd":
        return ("Meerkat: Too many people", f"{who(a)} in {a['zone']} (limit {a['limit']})",
                f"crowd|{a['zone']}|{a['start']}")
    if a["kind"] in ACTION_LABEL:
        return (f"Meerkat: {ACTION_LABEL[a['kind']]}", f"{who(a)}, {a['zone']}",
                f"{a['kind']}|{a['id']}|{a['start']}")
    if a["kind"] == "climb":
        return f"Meerkat: {CLIMB_LABEL}", f"{who(a)} on {a['zone']}", f"climb|{a['id']}|{a['zone']}|{a['start']}"
    return f"Meerkat: {ZONE_KINDS[a['kind']]}", f"{who(a)} in {a['zone']}", f"{a['id']}|{a['zone']}|{a['start']}"


def notify_html(new_alerts, sound=True, notify=True):
    """Script for alerts that just started: one beep, one notification each. '' when there is nothing to do.
    Written only when alerts start, and each one's tag differs, so the same script is never rewritten."""
    if not new_alerts or not (sound or notify):
        return ""
    msgs = [notify_message(a) for a in new_alerts] if notify else []
    return (f"<script>(function () {{ var sc = window.__safecradle; if (!sc) return;"
            f"{' sc.beep();' if sound else ''}"
            f" {_js(msgs)}.forEach(function (m) {{ sc.notify(m[0], m[1], m[2]); }}); }})();</script>")


def tiles_html(people):
    c = count_roles(people)
    tiles = "".join(f'<div class="sc-tile" style="--c:{ROLE_COLOUR[k]}"><div class="sc-n">{c[k]}</div>'
                    f'<div class="sc-l">{label}</div></div>'
                    for k, label in (("adult", "adults"), ("child", "children"), ("unknown", "unsure"))
                    if k != "unknown" or c[k])   # nobody is unsure when roles are tagged by hand
    ratio = (f'<div class="sc-ratio">{c["child"] / c["adult"]:.1f} children per adult</div>'
             if c["adult"] and c["child"] else "")
    return _ui(f'<div class="sc-tiles">{tiles}</div>{ratio}')


def zone_cards_html(people, room_zones, alerting=()):
    """A card per zone (room order), then 'outside' / 'unclear' cards when anyone is there."""
    kinds = {z["name"]: alert_settings(z)["kind"] for z in room_zones}
    limits = {z["name"]: alert_settings(z)["max_people"] for z in room_zones}
    cards = []
    for zone, ppl in zone_summary(people, room_zones).items():
        if zone in (OUTSIDE, UNCLEAR) and not ppl:
            continue
        kind = kinds.get(zone, "normal")
        cls = "sc-alerting" if zone in alerting else "sc-busy" if ppl else "sc-empty"
        badge = f'<span class="sc-kind">{ZONE_KINDS[kind]}</span>' if kind != "normal" else ""
        pips = "".join(f'<span class="sc-pip" style="--c:{ROLE_COLOUR.get(p["role"], "var(--unsure)")}" '
                       f'title="{escape(who(p))}"></span>' for p in ppl[:12])
        limit = limits.get(zone)
        of = f'<span class="sc-limit"> / {limit}</span>' if limit is not None else ""   # people limit
        cards.append(f'<div class="sc-zone {cls}"><span class="sc-name">{escape(zone)}</span>{badge}'
                     f'<span class="sc-who">{pips}</span><span class="sc-count">{len(ppl)}{of}</span></div>')
    return _ui(f'<div class="sc-zones">{"".join(cards)}</div>')


def alerts_html(log, now_wall=None, limit=50):
    """Alert history, newest first. Ongoing alerts show 'ongoing since', ended ones how long they lasted."""
    if not log:
        return _ui('<div class="sc-none">No alerts yet. Alerts appear here when someone enters an '
                   'Out of bounds or Watch zone, stands on furniture marked No standing, or a zone has more people than its limit (set on Room setup or with Edit zones).</div>')
    now_wall = time.time() if now_wall is None else now_wall
    ongoing = sum(a["end"] is None for a in log)
    summary = f'{len(log)} alert{"s" if len(log) != 1 else ""}' + (f" · <b>{ongoing} ongoing</b>" if ongoing else "")
    rows = []
    for a in reversed(log[-limit:]):
        status = (f'<span class="sc-ongoing"><span class="sc-dot"></span>ongoing</span>' if a["end"] is None
                  else f"{fmt_secs(a['end'] - a['start'])}")
        fresh = " sc-fresh" if now_wall - a["wall"] < 5 else ""
        rows.append(f'<tr class="{fresh.strip()}"><td>{clock(a["wall"])}</td><td>{escape(who(a))}</td>'
                    f'<td>{escape(a["zone"])}</td><td>{escape(kind_note(a).capitalize())}</td><td>{cue_note(a)}</td><td>{status}</td></tr>')
    more = f'<div class="sc-summary">{len(log) - limit} older not shown</div>' if len(log) > limit else ""
    return _ui(f'<div class="sc-summary">{summary}</div><table class="sc-table"><tr><th>Time</th><th>Who</th>'
               f'<th>Zone</th><th>Kind</th><th>Timing</th><th>Status</th></tr>{"".join(rows)}</table>{more}')


def people_html(people, wall0):
    """Everyone in view: role, zone and since when. wall0 turns tracker times into clock times."""
    if not people:
        return _ui('<div class="sc-none">Nobody in view.</div>')
    rows = []
    for p in sorted(people, key=lambda p: p["id"]):
        zone = "zone unclear" if not p.get("known", True) else (p["zone"] or "outside zones")
        est = ' <span class="sc-est">feet hidden, estimated</span>' if not p.get("sure", True) else ""
        rows.append(f'<tr><td>{p["id"]}</td><td><span class="sc-chip" style="--c:{ROLE_COLOUR.get(p["role"], "var(--unsure)")}">'
                    f'{role_label(p)}</span>{BUSY_BADGE if p.get("busy") else ""}</td><td>{escape(zone)}{est}</td>'
                    f'<td>{clock(wall0 + p["since"])}</td></tr>')
    return _ui('<table class="sc-table"><tr><th>ID</th><th>Role</th><th>Zone</th><th>There since</th></tr>'
               + "".join(rows) + "</table>")


# ---------------------------------------------------------------- main page (clip review)
EVENT_COLOUR = {"strike": "#d32f2f", "push": "#ef6c00", "yank": "#8e24aa", "shake": "#c2185b", "climb": "#00897b"}
EVENT_LABEL = {"strike": "strike", "push": "push", "yank": "yank / drag", "shake": "shake", "climb": "climbing"}


def risk_colour(risk, threshold):
    """Same steps as the risk bar on the annotated video: red at the threshold, amber from 60% of it, else green."""
    return "var(--alert)" if risk >= threshold else "#fab428" if risk >= 0.6 * threshold else "var(--ok)"


def review_status_html(video_name, room, seconds, n_people, n_events):
    parts = ['<span class="sc-badge">REVIEW</span>', f"<b>{escape(video_name)}</b>",
             f'<span class="sc-muted">{escape(room) if room else "no room"}</span>',
             f"{seconds:.0f} s analysed", f"{n_people} people", f"{n_events} flagged"]
    return _ui('<div class="sc-status">' + '<span class="sc-sep">·</span>'.join(parts) + "</div>")


def review_tiles_html(n_events, max_risk, threshold, n_adults, n_children):
    tiles = [(n_events, "flagged for review", "var(--alert)" if n_events else "var(--ok)"),
             (f"{max_risk:.0f}", "highest risk", risk_colour(max_risk, threshold)),
             (n_adults, "adults", "var(--adult)"), (n_children, "children", "var(--child)")]
    return _ui('<div class="sc-tiles sc-4">' + "".join(
        f'<div class="sc-tile" style="--c:{c}"><div class="sc-n">{n}</div><div class="sc-l">{label}</div></div>'
        for n, label, c in tiles) + "</div>")


def event_where(e, has_room):
    """Where a flagged event happened, in words ('' when no room was chosen)."""
    if e.get("zone"):
        return f"in <b>{escape(e['zone'])}</b>" + ("" if e.get("zone_sure", True) else " (estimated)")
    if has_room:
        return "outside named zones" if e.get("zone_sure", True) else "zone unclear: feet hidden"
    return ""


ZONE_EVENT_LABEL = {"out_of_bounds": "Out of bounds", "watch": "Watch: stayed", "left": "Left the area"}


def event_head_html(e, roles, has_room, threshold):
    """Header of one flagged-event card: type chip, time, who, where, and a risk meter."""
    kind = e["type"]
    chips = " → ".join(
        f'<span class="sc-chip" style="--c:{ROLE_COLOUR.get(roles.get(str(i), {}).get("role"), "var(--unsure)")}">'
        f'{escape(roles.get(str(i), {}).get("role", "person"))} {i}</span>'
        for i in (e["actor"], e["target"]) if i is not None)
    where = event_where(e, has_room)
    risk = float(e["risk"])
    if kind in ZONE_EVENT_LABEL:                       # zone alert: no risk score, say how it was timed
        note = cue_note(e)
        return _ui(
            f'<div class="sc-ev"><div class="sc-top"><span class="sc-id">#{e["id"]}</span>'
            f'<span class="sc-type" style="--c:#0277bd">{ZONE_EVENT_LABEL[kind]}</span>'
            f'<span class="sc-when">{e["start"]:.1f} s – {e["end"]:.1f} s</span></div>'
            f'<div>{chips}{" · " + where if where else ""}</div>'
            f'<div class="sc-risk">zone alert{" · " + escape(note) if note else ""} · for review, not a verdict</div></div>')
    return _ui(
        f'<div class="sc-ev"><div class="sc-top"><span class="sc-id">#{e["id"]}</span>'
        f'<span class="sc-type" style="--c:{EVENT_COLOUR.get(kind, "#607d8b")}">possible {EVENT_LABEL.get(kind, escape(kind))}</span>'
        f'<span class="sc-when">{e["start"]:.1f} s – {e["end"]:.1f} s</span></div>'
        f'<div>{chips}{" · " + where if where else ""}</div>'
        f'<div class="sc-meter" style="--c:{risk_colour(risk, threshold)}"><div style="--w:{min(max(risk, 0), 100):.0f}%"></div></div>'
        f'<div class="sc-risk">risk {risk:.0f} / 100 · for review, not a verdict</div></div>')


def nothing_flagged_html():
    return _ui('<div class="sc-card sc-good"><b>Nothing above the alert threshold.</b><br>'
               '<span class="sc-muted">Lower the alert threshold or the speed settings in the sidebar to see weaker moments.</span></div>')


def empty_review_html():
    return _ui('<div class="sc-card"><span class="sc-badge">READY</span>'
               '<ol><li>Upload a video, or pick one from the <code>videos/</code> folder.</li>'
               '<li>Optionally pick the <b>room</b> it was filmed in, so events say which zone they happened in.</li>'
               '<li>Press <b>Analyse video</b>.</li></ol>'
               '<div class="sc-muted" style="margin-top:8px">Staged clips only: a teammate kneeling or sitting plays '
               'the child, and no real contact.</div></div>')


def safeguards_html():
    return _ui('<div class="sc-foot"><b>Safeguards:</b> flags are for human review only, never a verdict or automatic '
               'report. Video is processed on this computer and faces are blurred. Cameras only in areas the school has disclosed; never '
               'toilets or changing areas. Test only with staged clips.</div>')


def role_row_html(tid, r):
    """One row of the main page's 'People and roles' tab: the current role as a chip, then the details."""
    role = r["role"]
    colour = ROLE_COLOUR.get(role, "var(--unsure)")
    how = {"size": "seen whole", "body": "body size", "colour": "shirt colour"}.get(r.get("basis"), "height only")
    manual = " · <b>changed by hand</b>" if r.get("overridden") else ""
    return _ui(f'<div class="sc-top" style="display:flex;gap:8px;align-items:center;padding-top:6px">'
               f'<span class="sc-id">ID {escape(str(tid))}</span><span class="sc-chip" style="--c:{colour}">{escape(role)}</span>'
               f'<span class="sc-muted">size ratio {r["height_ratio"]} ({how}) · on screen {r["seconds"]} s · '
               f'auto: {escape(r["auto"])}{manual}</span></div>')
