"""Zone outline editor shared by the Room setup and Live view pages (Streamlit only, not used by tests).

zone_panel(key, image, doc) draws the editor (picture + outlines) with a list of zone names beside it, and
keeps the zones in st.session_state[key]. st.session_state[key + "_dirty"] turns True on every change.
"""
import streamlit as st

from .rooms import ALERT_FOR, ZONE_KINDS, alert_settings, clean_zones, coverage, find_overlaps
from .zone_editor_assets import COLOURS, EDITOR_CSS, EDITOR_HTML, EDITOR_JS, to_data_url  # noqa: F401

zone_editor = st.components.v2.component("safecradle_zone_editor", html=EDITOR_HTML, css=EDITOR_CSS, js=EDITOR_JS)


# ---------------------------------------------------------------- editor + zone list
def _changed(key):
    st.session_state[key + "_dirty"] = True


def _on_zones_change(key):
    value = st.session_state[key + "_editor"]
    zones = value.get("zones") if hasattr(value, "get") else getattr(value, "zones", None)
    if zones is not None:
        # The editor only knows outlines and names: bring each zone's alert settings over by its id.
        old = {z["id"]: alert_settings(z) for z in st.session_state.get(key, [])}
        st.session_state[key] = clean_zones([{**old.get(z.get("id"), {}), **z} for z in zones])
        _changed(key)


def _set(key, zid, field, widget_key):
    """A zone setting changed in the list: kind, alert_for, watch_seconds or max_people."""
    for i, z in enumerate(st.session_state[key]):
        if z["id"] == zid:
            st.session_state[key][i] = clean_zones([{**alert_settings(z), **z,
                                                    field: st.session_state[widget_key]}])[0]
    _changed(key)


def _set_furniture(key, zid, widget_key):
    for z in st.session_state[key]:
        if z["id"] == zid:
            if st.session_state[widget_key]:
                z["no_standing"] = True
            else:
                z.pop("no_standing", None)
    _changed(key)


def _rename(key, zid):
    for z in st.session_state[key]:
        if z["id"] == zid:
            z["name"] = st.session_state[f"{key}_name_{zid}"].strip() or z["name"]
    _changed(key)


def _delete(key, zid):
    st.session_state[key] = [z for z in st.session_state[key] if z["id"] != zid]
    _changed(key)


def _start_over(key):
    st.session_state[key] = []
    _changed(key)


def zone_panel(key, image, doc):
    """The editor on the picture (BGR array) with the zone names beside it. Zones live in session_state[key].
    doc: change it when another room or picture set is opened, so undo starts afresh."""
    ss = st.session_state
    ss.setdefault(key, [])
    left, right = st.columns([3, 1.3], gap="large")
    with left:
        zone_editor(key=key + "_editor", data={"image": to_data_url(image), "zones": ss[key], "doc": doc},
                    default={"zones": []}, on_zones_change=lambda: _on_zones_change(key))
    with right:
        if not ss[key]:
            st.caption("No zones yet. Drag on the picture to draw one, then shape it to the floor.")
        for i, z in enumerate(ss[key]):
            # Two rows so nothing is cut short in the narrow panel: colour, name, delete; then kind and people limit.
            c_dot, c_name, c_del = st.columns([0.25, 2.6, 0.6], vertical_alignment="center")
            _, c_kind, c_max = st.columns([0.25, 1.8, 1.4], vertical_alignment="center")
            c_dot.markdown(f"<div style='width:14px;height:14px;border-radius:3px;"
                           f"background:{COLOURS[i % len(COLOURS)]}'></div>", unsafe_allow_html=True)
            s = alert_settings(z)
            wk = {f: f"{key}_{f}_{z['id']}" for f in ("name", "kind", "alert_for", "watch_seconds", "max_people", "busy_seconds")}
            for f, v in (("name", z["name"]), *s.items()):
                if wk[f] not in ss or ss[wk[f]] != v:   # (set even when None: an empty limit box)
                    ss[wk[f]] = v              # keep the widgets in step with the zone (undo, picture edits)
            c_name.text_input("Zone name", key=wk["name"], on_change=_rename, args=(key, z["id"]),
                              label_visibility="collapsed")
            c_kind.selectbox("Kind", list(ZONE_KINDS), format_func=ZONE_KINDS.get, key=wk["kind"],
                             on_change=_set, args=(key, z["id"], "kind", wk["kind"]), label_visibility="collapsed",
                             help="Normal: only shows who is there. Out of bounds: alerts as soon as someone "
                                  "is in it. Watch: alerts when someone stays in it longer than a set time. Task area (e.g. "
                                  "changing mat): a tagged teacher standing in it counts as busy. Keep inside: alerts when a "
                                  "child who was in it moves out.")
            c_max.number_input("Max people", value=None, min_value=0, max_value=50, step=1, key=wk["max_people"],
                               # value=None: the box may be empty (no limit); without it, clearing brings 0 back
                               placeholder="Max", label_visibility="collapsed",
                               on_change=_set, args=(key, z["id"], "max_people", wk["max_people"]),
                               help="People limit: alert the teacher when more than this many people are in this "
                                    "zone for 2 seconds (children and unsure people, or anyone if Alert for is "
                                    "Anyone). Leave empty for no limit.")
            c_del.button("🗑", key=f"{key}_del_{z['id']}", help="Delete this zone (Undo brings it back)",
                         on_click=_delete, args=(key, z["id"]))
            furn_key = f"{key}_furn_{z['id']}"
            ss[furn_key] = bool(z.get("no_standing"))
            st.checkbox("No standing (furniture)", key=furn_key, on_change=_set_furniture,
                        args=(key, z["id"], furn_key))
            if s["kind"] in ("out_of_bounds", "watch", "keep_in") or s["max_people"] is not None:
                _, c_who, c_secs = st.columns([0.25, 2.2, 2.2], vertical_alignment="bottom")
                c_who.selectbox("Alert for", list(ALERT_FOR), format_func=ALERT_FOR.get, key=wk["alert_for"],
                                on_change=_set, args=(key, z["id"], "alert_for", wk["alert_for"]),
                                help="Who sets off this zone's alerts and counts toward its people limit. "
                                     "Children: children, and people not yet known to be adults (so a child "
                                     "seen only partly is not missed). Anyone: everybody.")
                if s["kind"] == "watch":
                    c_secs.number_input("Teacher free: after (s)", min_value=0.0, max_value=600.0, step=1.0,
                                        key=wk["watch_seconds"],
                                        on_change=_set, args=(key, z["id"], "watch_seconds", wk["watch_seconds"]),
                                        help="Alert when someone has been in this zone this long.")
                    _, c_busy, _ = st.columns([0.25, 2.2, 2.2])
                    c_busy.number_input("Teacher busy: after (s)", min_value=0.0, max_value=600.0, step=1.0,
                                        key=wk["busy_seconds"],
                                        on_change=_set, args=(key, z["id"], "busy_seconds", wk["busy_seconds"]),
                                        help="The shorter wait used while the tagged teacher is in a Task area.")
        names = [z["name"] for z in ss[key]]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            st.warning(f"Two zones share a name: {', '.join(dupes)}. Give each a different name so alerts are clear.")
        if ss[key]:
            st.caption(f"Zones cover {coverage(ss[key]):.0%} of the picture. People standing anywhere else show as "
                       "'outside named zones'.")
            st.button("Start over", key=key + "_start_over", help="Remove all zones (Undo brings them back)",
                      on_click=_start_over, args=(key,))
        overlaps = find_overlaps(ss[key])
        if overlaps:
            st.error("Zones can't overlap. Reshape these (shown in red) so they only touch: "
                     + "; ".join(f"**{a}** and **{b}**" for a, b in overlaps)
                     + ". Drag a corner close to the other zone's edge and it snaps onto it.")
