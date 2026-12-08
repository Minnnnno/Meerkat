"""Live view panels (safecradle/live_ui.py): plain HTML strings, no Streamlit needed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from safecradle import live_ui as ui  # noqa: E402

SQ = [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]
ZONES = [{"id": "r", "name": "Reading <b>corner</b>", "points": SQ},
         {"id": "s", "name": "Store", "points": SQ, "kind": "out_of_bounds", "alert_for": "children", "watch_seconds": 10.0},
         {"id": "d", "name": "Door", "points": SQ}]


def person(pid, role, zone, since=0.0, sure=True, known=True):
    return {"id": pid, "role": role, "zone": zone, "since": since, "seconds": 1.0, "sure": sure, "known": known}


def alert(pid, zone, start, end=None, wall=1000.0):
    return {"id": pid, "role": "child", "zone": zone, "kind": "out_of_bounds", "start": start, "end": end, "wall": wall}


def test_user_text_is_escaped():
    html = ui.zone_cards_html([], ZONES) + ui.status_html("<script>", "webcam 0")
    assert "<b>corner</b>" not in html and "Reading &lt;b&gt;corner&lt;/b&gt;" in html
    assert "<script>" not in html


def test_status_never_shows_a_stream_address():
    assert ui.source_label("rtsp://user:secret@10.0.0.5/stream") == "network camera"
    assert ui.source_label("0") == "webcam 0"
    assert ui.source_label("videos\\test1.mp4") == "test1.mp4"
    assert "LIVE" in ui.status_html("Room 2", "webcam 0", 3) and "3 in view" in ui.status_html("Room 2", "webcam 0", 3)
    assert "READY" in ui.status_html("Room 2", "webcam 0", running=False)


def test_tiles_count_roles():
    html = ui.tiles_html([person(1, "adult", None), person(2, "child", None), person(3, "child", None),
                          person(4, "unknown", None)])
    assert '<div class="sc-n">1</div><div class="sc-l">adults' in html
    assert '<div class="sc-n">2</div><div class="sc-l">children' in html
    assert "2.0 children per adult" in html


def test_unsure_tile_only_when_someone_is_unsure_and_teacher_label():
    assert "unsure" in ui.tiles_html([person(4, "unknown", None)])
    assert "unsure" not in ui.tiles_html([person(1, "adult", None), person(2, "child", None)])
    teacher = dict(person(1, "adult", None), tagged=True)
    assert ui.who(teacher) == "Teacher 1" and ui.who(person(2, "adult", None)) == "Adult 2"
    assert ">Teacher</span>" in ui.people_html([dict(teacher, since=0.0)], 0.0)


def test_zone_cards_show_busy_alerting_and_kind():
    people = [person(1, "child", "Store"), person(2, "adult", "Door")]
    html = ui.zone_cards_html(people, ZONES, alerting={"Store"})
    cards = html.split('<div class="sc-zone ')[1:]
    assert cards[0].startswith("sc-empty")                        # Reading corner, nobody
    assert cards[1].startswith("sc-alerting") and "Out of bounds" in cards[1]
    assert cards[2].startswith("sc-busy")
    assert "Outside named zones" not in html                       # only shown when someone is outside
    assert "Outside named zones" in ui.zone_cards_html([person(3, "child", None)], ZONES)


def test_banner_only_while_alerting():
    assert ui.banner_html([]) == ""
    html = ui.banner_html([alert(3, "Store", 5.0)])
    assert "Child 3" in html and "Store" in html and "out of bounds" in html and "since" in html


def test_alerts_table_newest_first_with_status():
    log = [alert(1, "Store", 0.0, end=65.0, wall=1000.0), alert(2, "Store", 70.0, wall=1070.0)]
    html = ui.alerts_html(log, now_wall=2000.0)
    assert html.index("Child 2") < html.index("Child 1")          # newest first
    assert "ongoing" in html and "1 min 05 s" in html and "2 alerts" in html
    assert "sc-fresh" not in html                                 # nothing started in the last few seconds
    assert "sc-fresh" in ui.alerts_html(log, now_wall=1071.0)
    assert "No alerts yet" in ui.alerts_html([])


def test_people_table_is_stable_between_frames():
    """Same people in the same places give the same HTML, so the page does not rewrite it every frame."""
    people = [person(2, "child", "Door", since=4.0, sure=False), person(1, "adult", None, since=1.0)]
    a, b = ui.people_html(people, wall0=1000.0), ui.people_html(people, wall0=1000.0)
    assert a == b and a.index(">1<") < a.index(">2<")
    assert "feet hidden, estimated" in a and "outside zones" in a


def test_pages_have_no_expressions_streamlit_would_print():
    """Streamlit "magic" shows any bare expression in a page script on the page, inside functions too (only plain
    calls and docstrings are left alone). One such line once put a DeltaGenerator's help text under the tabs."""
    import ast
    root = Path(__file__).resolve().parents[1]
    bad = []
    for f in [root / "app.py", *sorted((root / "pages").glob("*.py"))]:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if not isinstance(body, list):
                continue
            for i, stmt in enumerate(body):
                if not isinstance(stmt, ast.Expr) or isinstance(stmt.value, (ast.Call, ast.Await, ast.Yield)):
                    continue
                if i == 0 and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    continue                                       # docstring
                bad.append(f"{f.name}:{stmt.lineno}: {ast.unparse(stmt)[:60]}")
    assert not bad, "Streamlit would print these on the page: " + "; ".join(bad)


# ---------------------------------------------------------------- main page (clip review)
ROLES = {"1": {"role": "adult", "auto": "adult", "height_ratio": 1.0, "basis": "size", "seconds": 10.0, "overridden": False},
         "2": {"role": "child", "auto": "adult", "height_ratio": 0.5, "basis": "height", "seconds": 9.0, "overridden": True}}


def event(**kw):
    e = {"id": 1, "type": "push", "start": 3.0, "end": 4.5, "risk": 72.0, "actor": 1, "target": 2, "zone": None,
         "zone_sure": True}
    return {**e, **kw}


def test_review_status_and_tiles():
    html = ui.review_status_html("clip <1>.mp4", None, 61.2, 3, 2)
    assert "REVIEW" in html and "clip &lt;1&gt;.mp4" in html and "no room" in html and "61 s analysed" in html
    tiles = ui.review_tiles_html(2, 72.0, 60, 1, 2)
    assert "sc-tiles sc-4" in tiles and "--c:var(--alert)" in tiles.split("flagged")[0]       # flagged > 0: red
    assert "--c:var(--ok)" in ui.review_tiles_html(0, 10.0, 60, 1, 2).split("flagged")[0]     # none: green


def test_event_head_wording_and_meter():
    html = ui.event_head_html(event(zone="Reading <corner>"), ROLES, True, 60)
    assert "possible push" in html and "#1" in html and "3.0 s – 4.5 s" in html
    assert "adult 1</span> → " in html and "child 2" in html
    assert "in <b>Reading &lt;corner&gt;</b>" in html
    assert "--w:72%" in html and "--c:var(--alert)" in html.split("sc-meter")[1]             # at/over threshold: red
    assert "(estimated)" in ui.event_head_html(event(zone="Mat", zone_sure=False), ROLES, True, 60)
    assert "outside named zones" in ui.event_head_html(event(), ROLES, True, 60)
    assert "zone unclear" in ui.event_head_html(event(zone_sure=False), ROLES, True, 60)
    assert "zone" not in ui.event_head_html(event(), ROLES, False, 60).split("sc-meter")[0].split("child 2")[1]
    assert "possible climbing" in ui.event_head_html(event(type="climb", target=None), ROLES, False, 60)
    assert "#fab428" in ui.event_head_html(event(risk=40.0), ROLES, False, 60)               # 60-100% of threshold: amber


def test_empty_state_roles_and_footer():
    assert "Staged clips only" in ui.empty_review_html() and "Analyse video" in ui.empty_review_html()
    assert "never a verdict" in ui.safeguards_html()
    row = ui.role_row_html("2", ROLES["2"])
    assert "changed by hand" in row and "height only" in row and ">child<" in row


def _alert(zone="Kitchen", role="child", kind="out_of_bounds", pid=3, start=12.5):
    return {"id": pid, "role": role, "zone": zone, "kind": kind, "start": start, "end": None, "wall": 0, "seen": start}


def test_notify_html_nothing_new_is_empty():
    assert ui.notify_html([]) == ""
    assert ui.notify_html([_alert()], sound=False, notify=False) == ""


def test_notify_html_beeps_and_names_the_alert():
    html = ui.notify_html([_alert(), _alert(zone="Door", kind="watch", role="unknown", pid=5)])
    assert html.startswith("<script>") and html.count("sc.beep()") == 1   # one beep, however many alerts
    assert "SafeCradle: Out of bounds" in html and "Child 3 in Kitchen" in html
    assert "SafeCradle: Watch" in html and "Unsure 5 in Door" in html
    assert html == ui.notify_html([_alert(), _alert(zone="Door", kind="watch", role="unknown", pid=5)])
    assert html != ui.notify_html([_alert(start=40.0)])   # a later alert gets a new tag, so it is written again


def test_notify_html_sound_only():
    html = ui.notify_html([_alert()], notify=False)
    assert "sc.beep()" in html and "Kitchen" not in html


def test_notify_html_zone_name_cannot_break_out_of_the_script():
    html = ui.notify_html([_alert(zone='</script><img src=x onerror=alert(1)>"&')])
    body = html[len("<script>"):-len("</script>")]
    assert "<" not in body and ">" not in body and "&" not in body



def test_crowd_alert_wording():
    a = {"id": None, "role": None, "zone": "Slide <2>", "kind": "crowd", "count": 4, "most": 4, "limit": 3,
         "alert_for": "children", "start": 1.0, "end": None, "wall": 1000.0}
    assert ui.who(a) == "4 children" and ui.who(dict(a, count=1)) == "1 child"
    assert ui.who(dict(a, alert_for="anyone")) == "4 people" and ui.who(dict(a, alert_for="anyone", count=1)) == "1 person"
    banner = ui.banner_html([a])
    assert "<b>4 children</b> in <b>Slide &lt;2&gt;</b> (limit 3)" in banner
    assert ui.notify_message(a) == ("SafeCradle: Too many people", "4 children in Slide <2> (limit 3)",
                                    "crowd|Slide <2>|1.0")
    assert "<2>" not in ui.notify_html([a])                                     # zone name cannot end the script
    assert "Limit 3" in ui.alerts_html([a], now_wall=1000.0)


def test_zone_card_shows_people_limit():
    zones = [{"name": "Slide", "points": [], "max_people": 2}, {"name": "Mat", "points": []}]
    html = ui.zone_cards_html([person(1, "child", "Slide")], zones)
    cards = html.split('<div class="sc-zone ')[1:]
    assert '1<span class="sc-limit"> / 2</span>' in cards[0] and "sc-limit" not in cards[1]
