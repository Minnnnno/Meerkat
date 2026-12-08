"""Zone outline editor shared by the Room setup and Live view pages (Streamlit only, not used by tests).

zone_panel(key, image, doc) draws the editor (picture + outlines) with a list of zone names beside it, and
keeps the zones in st.session_state[key]. st.session_state[key + "_dirty"] turns True on every change.
"""
import base64
import json

import cv2
import streamlit as st

from .rooms import (ALERT_FOR, OVERLAP_OFFSET, OVERLAP_STEP, OVERLAP_TOL, ZONE_KINDS, alert_settings, clean_zones,
                    coverage, find_overlaps)

COLOURS = ["#ff4b4b", "#ffa421", "#21c354", "#1c83e1", "#803df5", "#ff8700", "#00c0f2", "#e64c8a"]

# ---------------------------------------------------------------- zone outline editor (browser side)
EDITOR_HTML = '<div class="sc-root"></div>'
EDITOR_CSS = """
.sc-wrap polygon.furn { stroke: #ffd700; stroke-dasharray: 8 3; fill: color-mix(in srgb, #ffd700 22%, transparent); }
.sc-bar button.on { border-color: #ffd700; background: #ffd70033; font-weight: 600; }
.sc-wrap { position: relative; width: 100%; user-select: none; touch-action: none; outline: none; cursor: crosshair; }
.sc-img { display: block; width: 100%; height: auto; border-radius: 6px; pointer-events: none; }
.sc-svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; overflow: visible; }
.sc-poly { pointer-events: all; cursor: move; stroke: var(--c); stroke-width: 2; vector-effect: non-scaling-stroke;
           stroke-linejoin: round; fill: color-mix(in srgb, var(--c) 18%, transparent); }
.sc-poly.sel { stroke-width: 3; fill: color-mix(in srgb, var(--c) 30%, transparent); }
.sc-hl { position: absolute; inset: 0; pointer-events: none; }
.sc-label { position: absolute; transform: translate(-2px, calc(-100% - 3px)); padding: 1px 6px;
            font: 600 12px/18px sans-serif; color: #fff; background: var(--c); border-radius: 4px; white-space: nowrap; }
.sc-v { position: absolute; width: 14px; height: 14px; margin: -7px 0 0 -7px; box-sizing: border-box;
        background: #fff; border: 2px solid var(--c); border-radius: 50%; cursor: grab; pointer-events: auto; }
.sc-m { position: absolute; width: 10px; height: 10px; margin: -5px 0 0 -5px; box-sizing: border-box;
        background: var(--c); opacity: 0.6; border: 1.5px solid #fff; border-radius: 50%; cursor: copy;
        pointer-events: auto; }
.sc-m:hover { opacity: 1; }
.sc-poly.bad { stroke: #ff2b2b; stroke-width: 3; stroke-dasharray: 6 4;
               fill: color-mix(in srgb, #ff2b2b 35%, transparent); }
.sc-hint { font: 13px sans-serif; color: #888; margin-top: 6px; line-height: 1.5; }
.sc-msg { font: 600 13px sans-serif; color: #ff4b4b; margin-top: 6px; min-height: 18px; }
.sc-bar { display: flex; gap: 6px; margin-bottom: 6px; }
.sc-btn { font: 13px sans-serif; padding: 3px 10px; border-radius: 6px; border: 1px solid #8884;
          background: transparent; color: inherit; cursor: pointer; }
.sc-btn:disabled { opacity: 0.35; cursor: default; }
.sc-btn:not(:disabled):hover { border-color: #ff4b4b; color: #ff4b4b; }
"""
EDITOR_JS = """
const COLOURS = __COLOURS__;
const MIN_AREA = 0.0001;   // smaller outlines are slips (about 1% x 1% of the picture)
const NS = 'http://www.w3.org/2000/svg';
const SNAP_PX = 10;   // corners within this many pixels of another zone's corner/edge (or the picture edge) snap to it
// Overlap check: same grid and tolerance as overlap_area() in safecradle/rooms.py, so the page agrees with the editor.
const OVERLAP_TOL = __OVERLAP_TOL__, STEP = __STEP__, OFF = __OFF__;

function insideGrid(x, y, pts) {
  let inside = false;
  for (let i = 0, n = pts.length; i < n; i++) {
    const a = pts[i], b = pts[(i + 1) % n];
    if (a[1] === b[1]) continue;
    if ((a[1] > y) !== (b[1] > y) && x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])) inside = !inside;
  }
  return inside;
}

function bbox(pts) {
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

function overlapArea(a, b, step) {
  const A = bbox(a), B = bbox(b);
  const x1 = Math.max(A[0], B[0]), y1 = Math.max(A[1], B[1]), x2 = Math.min(A[2], B[2]), y2 = Math.min(A[3], B[3]);
  if (x2 <= x1 || y2 <= y1) return 0;
  let n = 0;
  const i1 = Math.floor((x2 - OFF) / step - 0.5), j0 = Math.ceil((y1 - OFF) / step - 0.5), j1 = Math.floor((y2 - OFF) / step - 0.5);
  for (let i = Math.ceil((x1 - OFF) / step - 0.5); i <= i1; i++) {
    const x = (i + 0.5) * step + OFF;
    for (let j = j0; j <= j1; j++) {
      const y = (j + 0.5) * step + OFF;
      if (insideGrid(x, y, a) && insideGrid(x, y, b)) n++;
    }
  }
  return n * step * step;
}

export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const root = parentElement.querySelector('.sc-root');
  root.innerHTML = '';
  if (!data || !data.image) return;

  // Rebuilt from Python's data on every render; selection survives re-renders on the parent element.
  const clone = pts => pts.map(p => p.slice());
  const zones = (data.zones || []).map(z => ({ id: z.id, name: z.name, points: clone(z.points), no_standing: !!z.no_standing }));
  let sent = JSON.stringify(zones);

  // Undo history lives on the parent element so it survives re-renders. It starts afresh when another
  // room is opened (data.doc changes). Changes made outside the picture (renamed or deleted in the zone
  // list) arrive as new data and are recorded too, so they can be undone as well.
  const pushPast = s => { parentElement.__scPast.push(s); if (parentElement.__scPast.length > 50) parentElement.__scPast.shift(); };
  if (parentElement.__scDoc !== data.doc || !parentElement.__scPast) {
    parentElement.__scDoc = data.doc;
    parentElement.__scPast = []; parentElement.__scFuture = []; parentElement.__scLast = sent;
  } else if (parentElement.__scLast !== sent) {
    pushPast(parentElement.__scLast); parentElement.__scFuture = []; parentElement.__scLast = sent;
  }
  const el = (tag, cls) => { const e = document.createElement(tag); if (cls) e.className = cls; return e; };
  const clamp = v => Math.min(1, Math.max(0, v));
  const area = pts => Math.abs(pts.reduce((s, p, i) => {
    const q = pts[(i + 1) % pts.length]; return s + p[0] * q[1] - q[0] * p[1]; }, 0)) / 2;
  const colourOf = z => COLOURS[zones.indexOf(z) % COLOURS.length];
  const pos = (node, p) => { node.style.left = p[0] * 100 + '%'; node.style.top = p[1] * 100 + '%'; };

  const wrap = el('div', 'sc-wrap'); wrap.tabIndex = 0;
  const img = el('img', 'sc-img'); img.src = data.image; img.alt = 'Camera view of the room';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('class', 'sc-svg'); svg.setAttribute('viewBox', '0 0 1 1');
  svg.setAttribute('preserveAspectRatio', 'none');
  const hl = el('div', 'sc-hl');
  wrap.append(img, svg, hl);
  const hint = el('div', 'sc-hint');
  hint.innerHTML = '<b>Draw:</b> drag on an empty part of the picture to make a box; start on the edge of a zone to draw ' +
    'its neighbour. <b>Reshape:</b> click a zone, then drag its corners to follow the floor; drag a small dot on an ' +
    'edge to add a corner; double-click a corner to remove it. <b>Move:</b> drag from the middle of a zone. ' +
    '<b>Delete:</b> select it and press Delete. <b>Undo:</b> Ctrl+Z (redo Ctrl+Y). Zones can touch but not overlap: corners snap onto nearby zones, ' +
    'so neighbours share one boundary. Outline the <b>floor</b> of each area: the system checks where people stand. ' +
    '<b>Furniture:</b> switch the button above to FURNITURE and outline only the <b>top</b> of each table nobody ' +
    'should stand on.';
  const msg = el('div', 'sc-msg');
  msg.textContent = parentElement.__scMsg || '';
  const bar = el('div', 'sc-bar');
  const undoBtn = el('button', 'sc-btn'); undoBtn.textContent = '↶ Undo'; undoBtn.title = 'Undo (Ctrl+Z)';
  const redoBtn = el('button', 'sc-btn'); redoBtn.textContent = '↷ Redo'; redoBtn.title = 'Redo (Ctrl+Y)';
  undoBtn.addEventListener('click', () => restore('__scPast', '__scFuture'));
  redoBtn.addEventListener('click', () => restore('__scFuture', '__scPast'));
  const modeBtn = el('button', 'sc-btn');
  const showMode = () => {
    modeBtn.textContent = parentElement.__scFurn ? 'Drawing: FURNITURE (no standing)' : 'Drawing: floor zones';
    modeBtn.classList.toggle('on', !!parentElement.__scFurn);
  };
  modeBtn.title = 'Switch between floor zones and furniture nobody should stand on';
  modeBtn.addEventListener('click', () => { parentElement.__scFurn = !parentElement.__scFurn; showMode(); });
  showMode();
  bar.append(modeBtn, undoBtn, redoBtn);
  // Everything goes in a fresh box each render: .sc-root itself persists, so listeners on it would pile up.
  const box = el('div', 'sc-box');
  box.append(bar, wrap, msg, hint);
  root.append(box);
  function updateBar() {
    undoBtn.disabled = !parentElement.__scPast.length;
    redoBtn.disabled = !parentElement.__scFuture.length;
  }

  function draw() {
    svg.innerHTML = ''; hl.innerHTML = '';
    updateBar();
    const sel = parentElement.__scSelected;
    const bad = overlapping(STEP);
    const order = zones.slice().sort((a, b) => area(b.points) - area(a.points));
    for (const z of order) {
      const c = colourOf(z);
      const poly = document.createElementNS(NS, 'polygon');
      poly.setAttribute('points', z.points.map(p => p.join(',')).join(' '));
      poly.setAttribute('class', 'sc-poly' + (z.id === sel ? ' sel' : '') + (bad.has(z) ? ' bad' : '') + (z.no_standing ? ' furn' : ''));
      poly.style.setProperty('--c', c);
      poly.dataset.id = z.id;
      svg.append(poly);
      const top = z.points.reduce((a, b) => (b[1] < a[1] || (b[1] === a[1] && b[0] < a[0])) ? b : a);
      const label = el('div', 'sc-label'); label.textContent = z.name;
      label.style.setProperty('--c', c); pos(label, top); hl.append(label);
    }
    const z = zones.find(q => q.id === sel);
    if (!z) return;
    const c = colourOf(z), n = z.points.length;
    z.points.forEach((p, i) => {
      const q = z.points[(i + 1) % n];
      const m = el('div', 'sc-m'); m.dataset.i = i; m.title = 'Drag to add a corner here';
      m.style.setProperty('--c', c); pos(m, [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2]); hl.append(m);
    });
    z.points.forEach((p, i) => {
      const v = el('div', 'sc-v'); v.dataset.i = i; v.title = 'Drag to move this corner, double-click to remove it';
      v.style.setProperty('--c', c); pos(v, p); hl.append(v);
    });
  }

  function overlapping(step, only) {   // zones that overlap another zone (only: just check this one)
    const out = new Set();
    for (const a of zones) for (const b of zones) {
      if (a === b || a.no_standing || b.no_standing || (only && a !== only) || (!only && zones.indexOf(a) > zones.indexOf(b))) continue;
      if (overlapArea(a.points, b.points, step) > OVERLAP_TOL) { out.add(a); out.add(b); }
    }
    return out;
  }

  function px() { const b = wrap.getBoundingClientRect(); return [b.width || 1, b.height || 1]; }
  function closestOnEdge(p, a, b) {   // nearest point to p on segment a-b, measured in screen pixels
    const [W, H] = px();
    const vx = (b[0] - a[0]) * W, vy = (b[1] - a[1]) * H, L = vx * vx + vy * vy;
    const t = L ? Math.min(1, Math.max(0, (((p[0] - a[0]) * W) * vx + ((p[1] - a[1]) * H) * vy) / L)) : 0;
    return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  }
  function dist(p, q) { const [W, H] = px(); return Math.hypot((p[0] - q[0]) * W, (p[1] - q[1]) * H); }
  function edgeDist(p, z) {
    let d = Infinity;
    z.points.forEach((a, i) => { d = Math.min(d, dist(p, closestOnEdge(p, a, z.points[(i + 1) % z.points.length]))); });
    return d;
  }
  function snap(p, skip) {   // pull p onto another zone's corner, else its edge, else the picture edge
    if (skip ? skip.no_standing : parentElement.__scFurn) return p.slice();
    let best = null, bd = SNAP_PX;
    for (const z of zones) if (z !== skip && !z.no_standing) for (const v of z.points) {
      const d = dist(p, v); if (d < bd) { bd = d; best = v.slice(); }
    }
    if (best) return best;
    for (const z of zones) if (z !== skip && !z.no_standing) z.points.forEach((a, i) => {
      const q = closestOnEdge(p, a, z.points[(i + 1) % z.points.length]), d = dist(p, q);
      if (d < bd) { bd = d; best = q; }
    });
    if (best) return best;
    const [W, H] = px(), out = p.slice();
    if (p[0] * W < SNAP_PX) out[0] = 0; else if ((1 - p[0]) * W < SNAP_PX) out[0] = 1;
    if (p[1] * H < SNAP_PX) out[1] = 0; else if ((1 - p[1]) * H < SNAP_PX) out[1] = 1;
    return out;
  }
  function say(text) { parentElement.__scMsg = text; msg.textContent = text; }

  function emit() {
    const out = zones.map(z => ({ id: z.id, name: z.name, no_standing: !!z.no_standing,
                                  points: z.points.map(p => p.map(v => Math.round(v * 10000) / 10000)) }));
    const s = JSON.stringify(out);
    if (s !== sent) {
      pushPast(sent); parentElement.__scFuture = [];
      sent = s; parentElement.__scLast = s;
      setStateValue('zones', out);
    }
  }

  function restore(from, to) {   // undo: from past to future; redo: the other way round
    const stack = parentElement[from];
    if (!stack.length) return;
    parentElement[to].push(sent);
    const s = stack.pop();
    zones.splice(0, zones.length, ...JSON.parse(s));
    sent = s; parentElement.__scLast = s;
    if (!zones.some(z => z.id === parentElement.__scSelected)) parentElement.__scSelected = null;
    say('');
    draw();
    setStateValue('zones', JSON.parse(s));
  }

  function newId() {
    let id;
    do { id = 'z' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6); }
    while (zones.some(z => z.id === id));
    return id;
  }

  function nextName() {
    const kind = parentElement.__scFurn ? 'Table ' : 'Zone ';
    let n = 1;
    while (zones.some(z => z.name === kind + n)) n++;
    return kind + n;
  }

  let drag = null;
  const point = e => { const b = wrap.getBoundingClientRect();
                       return [clamp((e.clientX - b.left) / b.width), clamp((e.clientY - b.top) / b.height)]; };

  wrap.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    const p = point(e), t = e.target;
    const selZ = zones.find(q => q.id === parentElement.__scSelected);
    const isCorner = t.classList && t.classList.contains('sc-v');
    const isEdge = t.classList && t.classList.contains('sc-m');
    const hitZ = t.dataset && t.dataset.id ? zones.find(q => q.id === t.dataset.id) : null;
    say('');
    if (isCorner && selZ) {
      const i = +t.dataset.i, now = Date.now(), last = parentElement.__scTap;
      if (last && last.id === selZ.id && last.i === i && now - last.t < 400) {   // double-click: remove corner
        parentElement.__scTap = null;
        if (selZ.points.length > 3) { selZ.points.splice(i, 1); draw(); emit(); }
        e.preventDefault();
        return;
      }
      drag = { mode: 'corner', z: selZ, i, p, orig: clone(selZ.points), tap: { id: selZ.id, i, t: now } };
    } else if (isEdge && selZ) {
      const i = +t.dataset.i, orig = clone(selZ.points);
      selZ.points.splice(i + 1, 0, p);
      drag = { mode: 'corner', z: selZ, i: i + 1, p, orig };
    } else if (hitZ && edgeDist(p, hitZ) >= SNAP_PX && !(parentElement.__scFurn && !hitZ.no_standing)) {   // middle of a zone: select it (drag moves it)
      drag = { mode: 'move', z: hitZ, p, orig: clone(hitZ.points) };
    } else {   // empty space, or right on a zone's edge: draw a new box (a plain click selects instead)
      const a = snap(p, null);
      const z = { id: newId(), name: nextName(), points: [a, a.slice(), a.slice(), a.slice()],
                  no_standing: !!parentElement.__scFurn };
      zones.push(z);
      drag = { mode: 'new', z, p: a, orig: null, under: hitZ ? hitZ.id : null };
    }
    drag.moved = false;
    parentElement.__scSelected = drag.z.id;
    wrap.setPointerCapture(e.pointerId);
    wrap.focus();
    draw();
    e.preventDefault();
  });

  wrap.addEventListener('pointermove', e => {
    if (!drag) return;
    const p = point(e), z = drag.z, a = drag.p;
    if (Math.hypot(p[0] - a[0], p[1] - a[1]) > 0.003) drag.moved = true;
    if (drag.mode === 'move') {
      const xs = drag.orig.map(q => q[0]), ys = drag.orig.map(q => q[1]);
      const dx = Math.min(Math.max(p[0] - a[0], -Math.min(...xs)), 1 - Math.max(...xs));
      const dy = Math.min(Math.max(p[1] - a[1], -Math.min(...ys)), 1 - Math.max(...ys));
      let moved = drag.orig.map(q => [q[0] + dx, q[1] + dy]);
      let shift = null, bd = Infinity;   // snap the corner that is closest to something
      for (const v of moved) {
        const s = snap(v, z), d = dist(v, s);
        if (d > 0 && d < bd) { bd = d; shift = [s[0] - v[0], s[1] - v[1]]; }
      }
      if (shift) moved = moved.map(q => [clamp(q[0] + shift[0]), clamp(q[1] + shift[1])]);
      z.points = moved;
    } else if (drag.mode === 'new') {
      const q = snap(p, z);
      z.points = [[a[0], a[1]], [q[0], a[1]], [q[0], q[1]], [a[0], q[1]]];
    } else {
      z.points[drag.i] = snap(p, z);
    }
    draw();
  });

  const finish = () => {
    if (!drag) return;
    const z = drag.z;
    parentElement.__scTap = drag.tap && !drag.moved ? drag.tap : null;   // only a still tap can start a double-click
    if (drag.mode === 'new' && area(z.points) < MIN_AREA) {   // a click, not a drag: select what was clicked
      zones.splice(zones.indexOf(z), 1);
      parentElement.__scSelected = drag.under;
    } else if (drag.orig && (!drag.moved || area(z.points) < MIN_AREA)) {
      z.points = drag.orig;                                    // clicked without dragging, or squashed flat: undo
    } else {
      // Refuse an edit only if it makes an overlap worse, so an old overlap can be fixed one corner at a time.
      const hit = zones.filter(q => {
        if (q === z || z.no_standing || q.no_standing) return false;
        const after = overlapArea(z.points, q.points, STEP);
        const before = drag.orig ? overlapArea(drag.orig, q.points, STEP) : 0;
        return after > OVERLAP_TOL && after > before + 1e-9;
      });
      if (hit.length) {                                        // would cover (more of) another zone: spring back
        if (drag.mode === 'new') { zones.splice(zones.indexOf(z), 1); parentElement.__scSelected = null; }
        else z.points = drag.orig;
        say('Zones cannot overlap: that would cover part of "' + hit[0].name + '". ' +
            'Bring the corner close to its edge and it will snap into place.');
      }
    }
    drag = null;
    draw();
    emit();
  };
  wrap.addEventListener('pointerup', finish);
  wrap.addEventListener('pointercancel', finish);

  box.addEventListener('keydown', e => {
    const k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && (k === 'z' || k === 'y')) {
      restore(k === 'y' || e.shiftKey ? '__scFuture' : '__scPast', k === 'y' || e.shiftKey ? '__scPast' : '__scFuture');
      e.preventDefault();
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && parentElement.__scSelected) {
      const i = zones.findIndex(z => z.id === parentElement.__scSelected);
      if (i >= 0) { zones.splice(i, 1); parentElement.__scSelected = null; draw(); emit(); e.preventDefault(); }
    } else if (e.key === 'Escape') {
      parentElement.__scSelected = null; draw();
    }
  });

  draw();
}
""".replace("__COLOURS__", json.dumps(COLOURS)).replace("__OVERLAP_TOL__", str(OVERLAP_TOL)) \
   .replace("__STEP__", str(OVERLAP_STEP)).replace("__OFF__", str(OVERLAP_OFFSET))

zone_editor = st.components.v2.component("safecradle_zone_editor", html=EDITOR_HTML, css=EDITOR_CSS, js=EDITOR_JS)


def to_data_url(frame, max_w=1280):
    h, w = frame.shape[:2]
    if w > max_w:
        frame = cv2.resize(frame, (max_w, round(h * max_w / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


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
            c_dot, c_name, c_kind, c_max, c_del = st.columns([0.25, 1.9, 1.5, 0.95, 0.55], vertical_alignment="bottom")
            c_dot.markdown(f"<div style='width:14px;height:14px;border-radius:3px;margin-bottom:12px;"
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
                                  "changing mat): a tagged teacher standing in it counts as busy.")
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
            if s["kind"] in ("out_of_bounds", "watch") or s["max_people"] is not None:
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
