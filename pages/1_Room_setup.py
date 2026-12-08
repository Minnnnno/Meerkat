"""Room setup: draw named zones on the camera view.

Run the app (streamlit run app.py) and open "Room setup" in the sidebar.
1. Get a picture of the room: live camera snapshot, a frame from a clip, or a photo.
2. Drag on the picture to draw a zone, then drag its corners to follow the floor (add or remove
   corners for odd shapes). Name it.
3. Save the room. On the main page, pick the room: every flagged event says which zone it happened in.
"""
import base64
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root, so safecradle imports work
from safecradle.rooms import (OVERLAP_OFFSET, OVERLAP_STEP, OVERLAP_TOL, clean_zones, coverage,  # noqa: E402
                              find_overlaps, grab_frame, list_rooms, load_room, load_snapshot, save_room,
                              shape_mismatch)

st.set_page_config(page_title="SafeCradle: room setup", layout="wide")
ss = st.session_state
VIDEOS = Path("videos")
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v"}
COLOURS = ["#ff4b4b", "#ffa421", "#21c354", "#1c83e1", "#803df5", "#ff8700", "#00c0f2", "#e64c8a"]

# ---------------------------------------------------------------- zone outline editor (browser side)
EDITOR_HTML = '<div class="sc-root"></div>'
EDITOR_CSS = """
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
.sc-poly.furn { stroke: #ffd700; stroke-dasharray: 8 3; fill: color-mix(in srgb, #ffd700 22%, transparent); }
.sc-btn.on { border-color: #ffd700; background: #ffd70033; font-weight: 600; }
.sc-poly.flash { animation: sc-flash 0.45s ease-in-out 3; }
@keyframes sc-flash { 50% { stroke-width: 9; fill: color-mix(in srgb, var(--c) 55%, transparent); } }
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
  let flashId = null;   // "Show" in the zone list: select that zone and flash it
  if (data.focus && data.focus.n !== parentElement.__scFocusN) {
    parentElement.__scFocusN = data.focus.n;
    if (zones.some(z => z.id === data.focus.id)) { parentElement.__scSelected = data.focus.id; flashId = data.focus.id; }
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
      poly.setAttribute('class', 'sc-poly' + (z.id === sel ? ' sel' : '') + (bad.has(z) ? ' bad' : '')
                                 + (z.no_standing ? ' furn' : '') + (z.id === flashId ? ' flash' : ''));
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
    flashId = null;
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


# ---------------------------------------------------------------- state helpers
def to_data_url(frame, max_w=1280):
    h, w = frame.shape[:2]
    if w > max_w:
        frame = cv2.resize(frame, (max_w, round(h * max_w / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


def on_zones_change():
    value = ss.zone_editor
    zones = value.get("zones") if hasattr(value, "get") else getattr(value, "zones", None)
    if zones is not None:
        ss.zones = clean_zones(zones)
        ss.dirty = True


def rename(zid):
    for z in ss.zones:
        if z["id"] == zid:
            z["name"] = ss[f"name_{zid}"].strip() or z["name"]
    ss.dirty = True


def delete(zid):
    ss.zones = [z for z in ss.zones if z["id"] != zid]
    ss.dirty = True


def use_frame(frame, source):
    """New picture; the zones are kept. Warn if its shape differs, since the zones may then not line up."""
    old = ss.snap
    ss.shape_warn = None
    if old is not None and ss.zones and shape_mismatch(old.shape, frame.shape):
        ss.shape_warn = (f"The new picture ({frame.shape[1]}×{frame.shape[0]}) has a different shape from the "
                         f"previous one ({old.shape[1]}×{old.shape[0]}), so the zones may not line up. Check them, "
                         "or use Undo / Start over and redraw.")
    ss.snap, ss.source = frame, source
    ss.dirty = True


def show(zid):
    ss.focus = {"id": zid, "n": (ss.focus or {}).get("n", 0) + 1}


def set_no_standing(zid):
    for z in ss.zones:
        if z["id"] == zid:
            if ss[f"furn_{zid}"]:
                z["no_standing"] = True
            else:
                z.pop("no_standing", None)
    ss.dirty = True


def start_over():
    ss.zones = []
    ss.dirty = True


ss.setdefault("zones", [])
ss.setdefault("snap", None)
ss.setdefault("source", None)
ss.setdefault("doc", 0)        # bumped when another room is opened: the editor starts a fresh undo history
ss.setdefault("focus", None)   # zone picked with "Show" in the zone list
ss.setdefault("shape_warn", None)
if ss.get("pending_room"):   # open a saved room before any widget is drawn
    name = ss.pop("pending_room")
    room = load_room(name)
    ss.zones, ss.source, ss.room_name = room["zones"], room.get("source"), room["name"]
    ss.snap = load_snapshot(name)
    ss.dirty, ss.shape_warn, ss.focus = False, None, None
    ss.doc += 1

# ---------------------------------------------------------------- page
st.title("Room setup: named zones")
st.caption("Draw the areas of the room on the camera view and name them. Flagged events then say which zone "
           "they happened in. Everything stays on this computer.")

with st.expander("1. Get a picture of the room, or open a saved room", expanded=ss.snap is None):
    if ss.zones:
        st.caption(f"Your {len(ss.zones)} zones are kept when you take a new picture: use this when the lighting "
                   "changed or the camera was re-aimed slightly. Opening a saved room replaces them.")
    live, clip, photo, saved = st.tabs(["Live camera", "Video clip", "Photo", "Saved rooms"])
    with live:
        src = st.text_input("Camera", "0", help="0 = this computer's webcam, or the camera's stream address, "
                                                "e.g. rtsp://user:pass@192.168.1.20/stream")
        if st.button("Take snapshot", type="primary"):
            try:
                with st.spinner("Connecting to the camera..."):
                    frame = grab_frame(src)
                label = f"webcam {src}" if src.strip().isdigit() else "network camera"   # never store passwords
                use_frame(frame, label)
            except ValueError as e:
                st.error(str(e))
    with clip:
        clips = sorted(p.name for p in VIDEOS.glob("*") if p.suffix.lower() in VIDEO_EXTS) if VIDEOS.exists() else []
        if clips:
            name = st.selectbox("Clip in videos/", clips, help="Use the clip you will analyse, so the zones match its view.")
            if st.button("Use first frame"):
                use_frame(grab_frame(VIDEOS / name), f"clip {name}")
        else:
            st.caption("No clips in videos/ yet.")
    with photo:
        up = st.file_uploader("Photo taken from the camera's position", type=["jpg", "jpeg", "png", "bmp", "webp"])
        if up is not None and st.button("Use this photo"):
            frame = cv2.imdecode(np.frombuffer(up.getvalue(), np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                st.error("Could not read that image.")
            else:
                use_frame(frame, "photo")
    with saved:
        rooms = list_rooms()
        if rooms:
            pick = st.selectbox("Saved rooms", rooms)
            if st.button("Open room"):
                ss.pending_room = pick
                st.rerun()
        else:
            st.caption("No saved rooms yet.")

if ss.snap is None:
    st.info("Start by taking a snapshot from the live camera, a clip or a photo.")
    st.stop()

st.subheader("2. Draw and name the zones")
if ss.shape_warn:
    st.warning(ss.shape_warn)
left, right = st.columns([3, 1.3], gap="large")
with left:
    zone_editor(key="zone_editor",
                data={"image": to_data_url(ss.snap), "zones": ss.zones, "doc": ss.doc, "focus": ss.focus},
                default={"zones": []}, on_zones_change=on_zones_change)
with right:
    if not ss.zones:
        st.caption("No zones yet. Drag on the picture to draw one, then shape it to the floor.")
    for i, z in enumerate(ss.zones):
        c_dot, c_name, c_show, c_del = st.columns([0.25, 3, 0.7, 0.7], vertical_alignment="bottom")
        c_dot.markdown(f"<div style='width:14px;height:14px;border-radius:3px;margin-bottom:12px;"
                       f"background:{COLOURS[i % len(COLOURS)]}'></div>", unsafe_allow_html=True)
        if ss.get(f"name_{z['id']}") != z["name"]:
            ss[f"name_{z['id']}"] = z["name"]   # keep the box in step with the picture
        c_name.text_input("Zone name", key=f"name_{z['id']}", on_change=rename, args=(z["id"],),
                          label_visibility="collapsed")
        c_show.button("📍", key=f"show_{z['id']}", help="Show this zone on the picture (selects it)",
                      on_click=show, args=(z["id"],))
        c_del.button("🗑", key=f"del_{z['id']}", help="Delete this zone (Undo brings it back)", on_click=delete,
                     args=(z["id"],))
        ss[f"furn_{z['id']}"] = bool(z.get("no_standing"))
        st.checkbox("No standing (furniture)", key=f"furn_{z['id']}", on_change=set_no_standing, args=(z["id"],))
    names = [z["name"] for z in ss.zones]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        st.warning(f"Two zones share a name: {', '.join(dupes)}. Give each a different name so alerts are clear.")
    if ss.zones:
        st.caption(f"Zones cover {coverage(ss.zones):.0%} of the picture. People standing anywhere else show as "
                   "'outside named zones'.")
        st.button("Start over", help="Remove all zones (Undo brings them back)", on_click=start_over)
    overlaps = find_overlaps(ss.zones)
    if overlaps:
        st.error("Zones can't overlap. Reshape these (shown in red) so they only touch: "
                 + "; ".join(f"**{a}** and **{b}**" for a, b in overlaps)
                 + ". Drag a corner close to the other zone's edge and it snaps onto it.")

st.subheader("3. Save the room")
s1, s2, s3 = st.columns([2, 1, 2], vertical_alignment="bottom")
s1.text_input("Room name", key="room_name", placeholder="e.g. Room 2 (K1)")
if s2.button("Save room", type="primary", width="stretch"):
    name = (ss.get("room_name") or "").strip()
    if not name:
        st.error("Give the room a name first.")
    elif not ss.zones:
        st.error("Draw at least one zone first.")
    elif find_overlaps(ss.zones):
        st.error("Some zones overlap (shown in red). Fix them before saving.")
    else:
        existed = name in list_rooms()
        save_room(name, ss.zones, ss.snap, ss.source)
        ss.dirty = False
        st.success(f"{'Updated' if existed else 'Saved'} '{name}' with {len(ss.zones)} zones. "
                   "Pick it under **Room zones** on the main page, or on **Live view**.")
s3.caption(":orange[Unsaved changes]" if ss.get("dirty") else "")
