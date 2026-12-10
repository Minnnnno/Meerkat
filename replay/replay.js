/* Meerkat replay: stands in for the dashboard's server, so the same page (app.js) runs as static files.

   Loaded before app.js. It answers the page's /api/ calls itself:
     - This week / End of day: the sample history exported by replay/build.py (data/*.json)
     - Live view (/api/live/*): the demo clips and their rooms (replay/index.json), and for each moment of a clip
       what Live view showed. The saved rooms are worked out beforehand (<clip>.default.json); after a visitor
       edits zones, tags someone or picks another clip, worker.js works it out again in the browser.
   Zone edits are kept in this browser only (localStorage). The camera picture is the clip (faces blurred); the
   model's view is the same frame with zones and people drawn on it, as meerkat/render.py draws them.
   Nothing is sent anywhere: there is no server behind this page. */
(() => {
  "use strict";

  const realFetch = window.fetch.bind(window);
  const json = (url) => realFetch(url, { cache: "no-cache" }).then((r) => { if (!r.ok) throw new Error(r.statusText); return r.json(); });
  const cache = {};
  const once = (url) => (cache[url] = cache[url] || json(url).catch((e) => { delete cache[url]; throw e; }));
  const data = (name) => once(`data/${name}.json`);
  const NOT_HERE = "This is a replay of recorded clips, so this isn't available here. On the centre's computer it is (see README).";
  const STORE = "meerkat.replay.rooms";
  const RATINGS = "meerkat.replay.ratings";
  const ratings = () => { try { return JSON.parse(localStorage.getItem(RATINGS)) || {}; } catch (e) { return {}; } };

  /* ------------------------------------------------------------------ the python worker */
  let worker = null, seq = 0;
  const waiting = new Map(), sentClips = new Set();
  function py(fn, arg) {
    if (!worker) {
      worker = new Worker("worker.js");
      worker.onmessage = (e) => {
        const w = waiting.get(e.data.id); if (!w) return;
        waiting.delete(e.data.id);
        e.data.ok ? w.resolve(e.data.out) : w.reject(new Error(e.data.error));
      };
      worker.onerror = () => {
        waiting.forEach((w) => w.reject(new Error("Couldn't start the zone engine. Check the connection and reload.")));
        waiting.clear(); sentClips.clear(); worker = null;
      };
    }
    return new Promise((resolve, reject) => {
      seq += 1; waiting.set(seq, { resolve, reject });
      worker.postMessage({ id: seq, fn, arg });
    });
  }

  /* ------------------------------------------------------------------ rooms: the saved ones plus this browser's edits */
  const stored = () => { try { return JSON.parse(localStorage.getItem(STORE)) || {}; } catch (e) { return {}; } };
  const keep = (rooms) => { try { localStorage.setItem(STORE, JSON.stringify(rooms)); } catch (e) { /* private mode */ } };

  const R = {
    index: null, video: null, started: false, ended: false, runs: 1, session: "replay-1", floor: 0,
    tl: null, det: null, clip: null, room: null, tags: {}, edit: null, doc: 0, message: null,
    options: { show_zones: true, show_feet: false, blur_faces: true, guess_roles: false },
    behaviour: false,                           // "possible hits & face down" checks
    ready: once("replay/index.json").then((i) => { R.index = i; return i; }),
    t() { return R.video ? R.video.currentTime : 0; },
    running() { return R.started && !R.ended; },
    shown() {                                   // what Live view showed at the current playback time
      const tl = R.tl; if (!tl || !R.started) return null;
      const t = R.t(), s = tl.samples;
      let lo = 0, hi = s.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (s[mid][0] <= t + 1e-3) lo = mid; else hi = mid - 1; }
      return tl.states[s[lo][1]];
    },
    noticesUpTo(t) { return R.tl ? R.tl.notices.filter((n) => n.t <= t + 1e-3).length : 0; },
    wrist() { const s = R.running() ? R.shown() : null; return s ? s.wrist : { zones: [], cards: [] }; },
  };
  window.MEERKAT_REPLAY = R;

  const original = (name) => R.index.rooms.find((r) => r.name === name);
  function roomNames() {
    const names = R.index.rooms.map((r) => r.name);
    return names.concat(Object.keys(stored()).filter((n) => !names.includes(n)));
  }
  function getRoom(name) {
    const base = original(name), mine = stored()[name];
    if (!base && !mine) return null;
    const room = { tags: {}, ...(base || {}), ...(mine || {}), name };
    room.edited = !!(mine && mine.zones);
    return room;
  }
  const clipOf = (source) => R.index.clips.find((c) => c.file === source);

  /** Everything the page shows for one room on one clip: precomputed when nothing was changed. */
  const computed = new Map();
  async function timeline(room, clip, tags) {
    const base = original(room.name);
    const behaviour = R.behaviour;
    const unchanged = base && !room.edited && clip.file === base.source
      && JSON.stringify(tags) === JSON.stringify(base.tags);
    if (unchanged) return once(`replay/${clip.slug}.${behaviour ? "checks" : "default"}.json`);
    const key = JSON.stringify([room.name, room.zones, clip.slug, tags, behaviour]);
    if (!computed.has(key)) {
      const arg = { clip: clip.slug, tags, behaviour, room: { name: room.name, zones: room.zones, role_ref: room.role_ref } };
      if (!sentClips.has(clip.slug)) arg.data = await once(`replay/${clip.slug}.det.json`);
      if (behaviour) say("Working out the alerts with the movement checks. This can take half a minute…");
      const out = await py("compute", arg);
      sentClips.add(clip.slug);
      computed.set(key, out);
    }
    return computed.get(key);
  }
  const savedTags = (room, clip) => (clip.file === room.source ? { ...room.tags } : {});   // numbers belong to a clip

  /* ------------------------------------------------------------------ playback */
  function makeVideo() {
    if (R.video) return R.video;
    const v = document.createElement("video");
    v.muted = true; v.playsInline = true; v.preload = "auto";
    v.setAttribute("playsinline", ""); v.hidden = true;
    v.addEventListener("ended", () => { R.ended = true; syncControls(); });
    v.addEventListener("seeked", () => { R.floor = R.noticesUpTo(R.t()); syncControls(); drawFrame(); });   // no alerts replayed on a seek
    v.addEventListener("loadeddata", drawFrame);
    ["timeupdate", "play", "pause"].forEach((n) => v.addEventListener(n, syncControls));
    document.body.appendChild(v);
    R.video = v;
    return v;
  }

  const say = (text, bad) => {
    const m = document.querySelector("#c-msg"); if (!m) return;
    m.textContent = text || ""; m.classList.toggle("bad", !!bad);
  };

  async function start(roomName, source, at = 0) {
    const room = getRoom(roomName);
    if (!room) throw new Error("Pick a room first");
    const clip = clipOf(source) || clipOf(room.source);
    if (!clip) throw new Error("Pick a clip first");
    const sameRun = R.room === roomName && R.clip === clip;
    const tags = sameRun && at ? R.tags : savedTags(room, clip);
    say("Working out the alerts for these zones…");
    const [tl, det] = await Promise.all([timeline(room, clip, tags), once(`replay/${clip.slug}.det.json`)]);
    const v = makeVideo();
    if (v.dataset.slug !== clip.slug) { v.dataset.slug = clip.slug; v.src = `replay/${clip.slug}.mp4`; }
    Object.assign(R, { tl, det, clip, room: roomName, tags, started: true, ended: false });
    R.runs += 1; R.session = `replay-${R.runs}`;
    const seek = () => { try { v.currentTime = at; } catch (e) { /* not loaded yet */ } };
    if (v.readyState >= 1) seek(); else v.addEventListener("loadedmetadata", seek, { once: true });
    R.floor = R.noticesUpTo(at);
    v.play().catch(() => {});
    say("");
    drawLoop();
  }

  function stop() {
    R.started = false; R.ended = false;
    if (R.video) { R.video.pause(); try { R.video.currentTime = 0; } catch (e) { /* not loaded */ } }
    syncControls();
  }

  /** Work the run out again (tags or checks changed) and carry on from the same moment. */
  async function redo(tags) {
    const at = R.t(), paused = R.video.paused;
    say("Working out the alerts again…");
    const tl = await timeline(getRoom(R.room), R.clip, tags);
    Object.assign(R, { tl, tags, session: `replay-${R.runs += 1}` });
    R.floor = R.noticesUpTo(at);
    say("");
    if (paused) drawFrame();
  }

  async function tag(pid, role) {
    if (!R.running()) throw new Error("Press Start first");
    const tags = { ...R.tags };
    if (role === "clear") Object.keys(tags).forEach((k) => delete tags[k]);
    else if (role === null) delete tags[pid];
    else tags[pid] = role;
    await redo(tags);
    return { tags };
  }

  function liveState(roomName, since) {
    const running = R.running(), s = running ? R.shown() : null;
    const room = getRoom(running ? R.room : roomName) || getRoom(roomNames()[0]);
    const idle = !running && R.ended && R.room === room.name ? R.tl.idle : room.idle;
    const panels = { ...(s ? s.panels : idle.panels) };
    if (!s && R.ended && R.room === room.name) panels.alerts = R.tl.states[R.tl.samples[R.tl.samples.length - 1][1]].panels.alerts;
    panels.status = (panels.status || "").replace("</span>LIVE</span>", "</span>REPLAY</span>");
    const n = R.started ? R.noticesUpTo(R.t()) : 0;
    const message = R.message || (R.ended ? "The clip has ended. Press Start to watch it again." : null);
    R.message = null;
    return {
      session: R.session, status: running ? "running" : "stopped", running, message, warn: null,
      room: running ? R.room : room.name, fps: running ? Math.round(R.det.fps) : 0, options: R.options,
      tags: running ? R.tags : {}, teacher_busy: !!(s && s.busy), editing: false,
      notices: running ? R.tl.notices.slice(Math.max(since, R.floor), n).map((x) => ({ title: x.title, body: x.body, tag: "" })) : [],
      notice_count: n, panels,
    };
  }

  /* ------------------------------------------------------------------ zone editing */
  async function editBegin(body) {
    const isNew = body.new_name !== undefined;
    const name = isNew ? String(body.new_name).trim() : body.room;
    if (isNew && !name) throw new Error("Give the new room a name");
    if (isNew && getRoom(name)) throw new Error(`There is already a room called '${name}'. Pick it and press Edit zones`);
    const room = isNew ? { name, zones: [], tags: {} } : getRoom(name);
    if (!room) throw new Error(`No saved room called '${name}'`);
    const clip = clipOf(body.source) || clipOf(room.source) || R.index.clips[0];
    const resume = R.running() && R.room === name ? clip.file : null;
    stop();
    py("load").catch(() => {});                       // start fetching Python now: Save will need it
    R.edit = { name, resume, source: isNew ? clip.file : room.source };
    R.doc += 1;
    return {
      name, new: isNew, image: `replay/${clip.slug}.jpg`, doc: R.doc, resume: !!resume,
      kinds: R.index.kinds, alert_for: R.index.alert_for, colours: R.index.colours,
      zones: room.zones, overlaps: room.overlaps || [], coverage: room.coverage || 0, dupes: room.dupes || [],
    };
  }

  async function editSave(zones) {
    const ed = R.edit; if (!ed) throw new Error("Not editing zones");
    const check = await py("check", { zones });
    if (!check.zones.length) throw new Error("Draw at least one zone first");
    if (check.overlaps.length) throw new Error("Some zones overlap (shown in red). Fix them before saving");
    const idle = await py("idle", { room: { name: ed.name, zones: check.zones } });
    const rooms = stored();
    rooms[ed.name] = { ...check, source: ed.source, styles: idle.zones, idle: idle.idle };
    keep(rooms);
    R.edit = null; R.ended = false;
    const n = check.zones.length;
    R.message = `Saved ${n} zone${n === 1 ? "" : "s"} for '${ed.name}' in this browser.`;
    if (ed.resume) start(ed.name, ed.resume).catch((e) => say(e.message, true));
    return { ok: true, name: ed.name, message: R.message };
  }

  /* ------------------------------------------------------------------ the page's /api/ calls */
  function fillClips(selected) {
    const sel = document.querySelector("select#c-source"); if (!sel || !R.index) return;
    if (sel.options.length !== R.index.clips.length) {
      sel.replaceChildren(...R.index.clips.map((c) => new Option(c.file.replace(/^videos\//, ""), c.file)));
    }
    if (selected) sel.value = selected;
  }

  async function answer(method, url, body) {
    const p = url.pathname, q = url.searchParams;
    await R.ready;
    if (method === "GET") {
      if (p === "/api/config" || p === "/api/week") return data(p.slice(5));
      if (p === "/api/now") {
        const now = JSON.parse(JSON.stringify(await data("now")));
        now.camera = { ...(now.camera || {}), live: R.running(), room_name: R.running() ? R.room : null };
        return now;
      }
      if (p === "/api/day") {                    // plus the ratings given in this browser
        const day = JSON.parse(JSON.stringify(await data(`day/${(q.get("room") || "k1").replace(/[^\w-]/g, "")}`)));
        const mine = ratings();
        day.cues.forEach((c) => Object.assign(c, mine[c.id] || {}));
        day.rated = day.cues.filter((c) => c.feedback).length;
        return day;
      }
      if (p === "/api/zone_settings") return data(`zone_settings/${(q.get("room") || "k1").replace(/[^\w-]/g, "")}`);
      if (p === "/api/vision") return { live: false };
      if (p === "/api/live/rooms") {
        fillClips();
        return {
          rooms: roomNames().map((n) => { const r = getRoom(n); return { name: n, source: r.source, zones: r.zones.length, adult_sizes: 0 }; }),
          clips: R.index.clips.map((c) => c.file),
        };
      }
      if (p === "/api/live/state") return liveState(q.get("room"), Number(q.get("since") || 0));
      return [404, { error: "Not found" }];
    }
    if (p === "/api/live/start") { await start(body.room, body.source); return { ok: true }; }
    if (p === "/api/live/stop") { stop(); return { ok: true }; }
    if (p === "/api/live/tag") return tag(Number(body.id), body.role);
    if (p === "/api/live/options") {
      ["show_zones", "show_feet"].forEach((k) => { if (k in body) R.options[k] = !!body[k]; });
      drawFrame();
      return { options: R.options };
    }
    if (p === "/api/live/edit/begin") return editBegin(body);
    if (p === "/api/live/edit/check") return py("check", { zones: body.zones });
    if (p === "/api/live/edit/save") return editSave(body.zones);
    if (p === "/api/live/edit/cancel") {
      const ed = R.edit; R.edit = null;
      if (ed && ed.resume) start(ed.name, ed.resume).catch((e) => say(e.message, true));
      return { ok: true };
    }
    if (p === "/api/heartbeat") return { ok: true };
    const rated = p.match(/^\/api\/cues\/([\w-]+)\/feedback$/);
    if (rated) {
      const mine = ratings();
      mine[rated[1]] = { feedback: body.feedback, feedback_reason: body.reason || null };
      try { localStorage.setItem(RATINGS, JSON.stringify(mine)); } catch (e) { /* private mode */ }
      return { ok: true };
    }
    return [400, { error: NOT_HERE }];
  }

  window.fetch = async (input, opt = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith("/api/")) return realFetch(input, opt);
    let out;
    try { out = await answer((opt.method || "GET").toUpperCase(), url, opt.body ? JSON.parse(opt.body) : {}); }
    catch (e) { out = [400, { error: e.message }]; }
    const [status, body] = Array.isArray(out) && typeof out[0] === "number" ? out : [200, out];
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };

  /* ------------------------------------------------------------------ drawing the model's view (render.py) */
  const EDGES = [[5, 7], [7, 9], [6, 8], [8, 10], [5, 6], [5, 11], [6, 12], [11, 12], [11, 13], [13, 15], [12, 14], [14, 16], [0, 5], [0, 6]];
  const COL = { adult: "#2896eb", child: "#ffaa28", other: "#969696", red: "#eb3232", busy: "#e8710a", zone: "#3cdce6", furniture: "#ffd700" };
  const KP_CONF = 0.3;

  function drawZones(g, W, H, zones, active, alerting) {
    zones.forEach((z) => {
      const hot = alerting.has(z.name);
      if (!R.options.show_zones && !hot) return;
      const path = new Path2D();
      z.points.forEach(([x, y], i) => (i ? path.lineTo(x * W, y * H) : path.moveTo(x * W, y * H)));
      path.closePath();
      if (hot || active.has(z.name)) {
        g.fillStyle = hot ? "rgba(235,50,50,.36)" : "rgba(60,220,230,.18)";
        g.fill(path);
      }
      const col = !["normal", "task", "keep_in"].includes(z.kind) ? COL.red
        : z.furniture ? COL.furniture : z.kind === "task" ? COL.busy : COL.zone;
      g.strokeStyle = col; g.lineWidth = hot ? 4 : active.has(z.name) ? 2 : 1;
      g.stroke(path);
      const top = z.points.reduce((a, b) => (b[1] < a[1] || (b[1] === a[1] && b[0] < a[0]) ? b : a));
      g.font = "12px system-ui, sans-serif";
      const tw = g.measureText(z.label).width;
      const x = Math.min(Math.max(top[0] * W, 0), Math.max(W - tw - 6, 0)), y = Math.max(top[1] * H, 15);
      g.fillStyle = hot ? COL.red : "#282828"; g.fillRect(x, y - 14, tw + 6, 17);
      g.fillStyle = hot ? "#fff" : col; g.fillText(z.label, x + 3, y - 1);
    });
  }

  function drawPeople(g, W, H, people, found, scale) {
    const byId = new Map(found.map((p) => [p.id, p]));
    people.forEach((p) => {
      const d = byId.get(p.id); if (!d) return;
      const col = COL[p.role] || COL.other, kp = d.kp;
      g.strokeStyle = col; g.fillStyle = col; g.lineWidth = 2;
      g.beginPath();
      EDGES.forEach(([a, b]) => {
        if (kp[a][2] > KP_CONF && kp[b][2] > KP_CONF) {
          g.moveTo(kp[a][0] * scale, kp[a][1] * scale); g.lineTo(kp[b][0] * scale, kp[b][1] * scale);
        }
      });
      g.stroke();
      kp.forEach(([x, y, c]) => { if (c > KP_CONF) { g.beginPath(); g.arc(x * scale, y * scale, 3, 0, 7); g.fill(); } });
      const [x1, y1, x2, y2] = d.box.map((v) => v * scale);
      g.lineWidth = 1; g.strokeRect(x1, y1, x2 - x1, y2 - y1);
      g.font = "bold 13px system-ui, sans-serif";
      g.lineWidth = 3; g.strokeStyle = "rgba(0,0,0,.6)"; g.strokeText(p.label, x1, Math.max(y1 - 6, 14)); g.fillText(p.label, x1, Math.max(y1 - 6, 14));
      if (p.busy) {
        const by = Math.max(y1 - 22, 22);
        g.fillStyle = COL.busy; g.fillRect(x1, by - 19, 52, 22);
        g.fillStyle = "#fff"; g.font = "bold 15px system-ui, sans-serif"; g.fillText("BUSY", x1 + 6, by - 2);
      }
      if (R.options.show_feet && p.point) {
        const x = p.point[0] * W, y = p.point[1] * H;
        g.fillStyle = "#000"; g.beginPath(); g.arc(x, y, 7, 0, 7); g.fill();
        g.fillStyle = p.sure ? "#00dc00" : "#ffc800"; g.beginPath(); g.arc(x, y, 5, 0, 7); g.fill();
        g.font = "bold 14px system-ui, sans-serif"; g.strokeStyle = "#000"; g.strokeText(p.feet, x + 9, y + 5); g.fillText(p.feet, x + 9, y + 5);
      }
    });
  }

  function drawFrame() {
    const v = R.video; if (!v || !R.tl || !R.started || v.readyState < 2 || v.dataset.slug !== R.clip.slug) return;
    const [W, H] = R.clip.half;
    const k = Math.min(Math.floor(v.currentTime * R.det.fps + 0.01), R.tl.frames.length - 1);
    const drawing = R.tl.drawings[R.tl.frames[k]];
    document.querySelectorAll(".replay-canvas").forEach((c) => {
      if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
      const g = c.getContext("2d");
      g.drawImage(v, 0, 0, W, H);
      if (c.dataset.view !== "model") return;
      const active = new Set(drawing.people.map((p) => p.zone).filter(Boolean));
      drawZones(g, W, H, R.tl.zones, active, new Set(drawing.alerting));
      drawPeople(g, W, H, drawing.people, R.det.frames[k], W / R.det.width);
    });
  }

  let drawing = false;
  function drawLoop() {
    if (drawing) return;
    drawing = true;
    const step = () => {
      drawFrame();
      if (R.started) requestAnimationFrame(step); else drawing = false;
    };
    requestAnimationFrame(step);
  }

  /* ------------------------------------------------------------------ Live view's pictures + controls */
  // app.js points the two <img> at MJPEG streams; here each gets a canvas drawn from the clip.
  const imgSrc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
  Object.defineProperty(HTMLImageElement.prototype, "src", {
    ...imgSrc, set(v) { if (!/\/stream\/\w+\.mjpg/.test(v)) imgSrc.set.call(this, v); },   // no streams here
  });

  function fitScreens() {
    // The zone editor: no camera, so no "take new picture".
    document.querySelectorAll("#c-editor .ed-pic").forEach((e) => e.remove());

    [["#img-camera", "camera"], ["#img-model", "model"]].forEach(([sel, view]) => {
      const img = document.querySelector(sel); if (!img || img.dataset.replay) return;
      img.dataset.replay = "1";
      const c = document.createElement("canvas");
      c.className = "replay-canvas"; c.dataset.view = view; c.setAttribute("role", "img");
      c.setAttribute("aria-label", img.alt);
      img.after(c);
    });
    const head = document.querySelector("#view-camera .cam-head");
    if (head && !head.dataset.replay) {
      head.dataset.replay = "1";
      head.querySelector("h1").textContent = "Live view (replay)";
      head.querySelector("p").textContent = "Recorded demo clips with what Meerkat shows at each moment. Pick a room, press Start, or edit its zones.";
    }
    const input = document.querySelector("input#c-source");
    if (input) {                                   // the camera source box becomes a list of the demo clips
      const sel = document.createElement("select");
      sel.id = "c-source";
      input.closest("label").firstChild.textContent = "Clip ";
      input.replaceWith(sel);
      fillClips();
    }
    const blur = document.querySelector('[data-opt="blur_faces"]');
    if (blur && !blur.disabled) {
      blur.disabled = true;
      blur.closest("label").title = "Always on here: the published clips are blurred.";
    }
    const opts = document.querySelector("#c-opts");
    if (opts && opts.firstChild && !opts.querySelector("#r-behaviour")) {
      const label = document.createElement("label");
      label.className = "switch";
      label.title = "Live view's movement checks (strike, push, yank, shake) and face down. Off by default here: these clips have no hitting, and the checks misfire on quick movements.";
      label.innerHTML = `<input type="checkbox" id="r-behaviour" ${R.behaviour ? "checked" : ""}> Possible hits &amp; face down`;
      label.firstChild.addEventListener("change", (e) => {
        R.behaviour = e.target.checked;
        if (R.running()) redo(R.tags).catch((err) => say(err.message, true));
      });
      opts.append(label);
    }
    const btns = document.querySelector("#view-camera .cam-btns");
    if (btns && !document.querySelector("#r-reset")) {
      const b = document.createElement("button");
      b.type = "button"; b.id = "r-reset"; b.className = "btn ghost"; b.textContent = "Reset demo";
      b.title = "Throw away the zones you changed or added in this browser";
      b.addEventListener("click", () => {
        if (!confirm("Put every room back to its saved zones, and remove rooms you added?")) return;
        try { localStorage.removeItem(STORE); localStorage.removeItem(RATINGS); } catch (e) { /* private mode */ }
        location.reload();
      });
      btns.append(b);
    }
    const grid = document.querySelector("#c-live .cam-grid");
    if (grid && !document.querySelector("#replay-bar")) {
      const bar = document.createElement("div");
      bar.id = "replay-bar"; bar.className = "replay-bar";
      bar.innerHTML = `
        <button type="button" class="btn small" id="r-play">Play</button>
        <input type="range" id="r-seek" min="0" max="1000" value="0" aria-label="Position in the recording">
        <span class="r-time" id="r-time">0:00 / 0:00</span>
        <span class="r-note"></span>`;
      grid.after(bar);
      R.ready.then((i) => { bar.querySelector(".r-note").textContent = i.label; });
      bar.querySelector("#r-play").addEventListener("click", () => {
        if (!R.running()) { document.querySelector("#c-start")?.click(); return; }
        if (R.video.paused) R.video.play().catch(() => {}); else R.video.pause();
      });
      bar.querySelector("#r-seek").addEventListener("input", (e) => {
        const v = R.video;
        if (!R.started || !v || !v.duration) return;                    // press Play first
        v.currentTime = (e.target.value / 1000) * v.duration; R.ended = false;
        drawLoop();
      });
      const side = document.querySelector("#c-live .cam-side");
      if (side && !document.querySelector("#replay-wrist")) {
        const w = document.createElement("div");
        w.id = "replay-wrist"; w.className = "replay-wrist";
        w.innerHTML = `<h2>Teacher's wristband</h2><iframe src="wrist.html?embed" title="The teacher's wristband"></iframe>
          <p class="hint">Buzzes with the zone and what to check. No picture and no names ever reach it.</p>`;
        side.prepend(w);
      }
      syncControls();
    }
  }

  const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  function syncControls() {
    const b = document.querySelector("#r-play"); if (!b) return;
    const v = R.video, d = (R.clip && R.clip.duration) || 0, t = R.started ? R.t() : 0;
    b.textContent = !R.running() ? (R.ended ? "Watch again" : "Play") : v.paused ? "Resume" : "Pause";
    const seek = document.querySelector("#r-seek");
    if (document.activeElement !== seek) seek.value = d ? Math.round((t / d) * 1000) : 0;
    document.querySelector("#r-time").textContent = `${clock(t)} / ${clock(d)}`;
  }

  try { localStorage.removeItem("meerkat.camsrc"); } catch (e) { /* private mode */ }   // each room opens on its clip
  new MutationObserver(fitScreens).observe(document.documentElement, { childList: true, subtree: true });
  if (!location.hash) location.hash = "#camera";             // open on Live view
})();
