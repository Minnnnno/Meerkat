/* Meerkat replay: stands in for the dashboard's server, so the same page (app.js) runs as static files.

   Loaded before app.js. It answers the page's /api/ calls itself:
     - This week / End of day: the sample history exported by replay/build.py (data/*.json)
     - Live view (/api/live/*): a recorded clip (replay/clip.mp4) and what Live view showed at each moment of it
       (replay/timeline.json), looked up by the video's playback time
   The clip holds the camera picture (faces blurred) and the model's view side by side; each half is drawn into
   its own canvas, so the two always show the same moment. The wristband (wrist.html) asks MEERKAT_REPLAY.wrist().
   Nothing is sent anywhere: there is no server behind this page. */
(() => {
  "use strict";

  const realFetch = window.fetch.bind(window);
  const json = (url) => realFetch(url, { cache: "no-cache" }).then((r) => { if (!r.ok) throw new Error(r.statusText); return r.json(); });
  const cache = {};
  const data = (name) => (cache[name] = cache[name] || json(`data/${name}.json`));
  const NOT_HERE = "This is a replay of a recorded session, so nothing can be changed here. On the centre's computer it works (see README).";

  /* ------------------------------------------------------------------ the recorded session */
  const R = {
    tl: null, video: null, started: false, ended: false, session: "replay-1", floor: 0, runs: 1,
    ready: json("replay/timeline.json").then((tl) => { R.tl = tl; return tl; }),
    t() { return R.video ? R.video.currentTime : 0; },
    running() { return R.started && !R.ended; },
    shown() {                                   // what Live view showed at the current playback time
      const tl = R.tl; if (!tl) return null;
      if (!R.started) return tl.idle;
      const t = R.t(), s = tl.samples;
      let lo = 0, hi = s.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (s[mid][0] <= t + 1e-3) lo = mid; else hi = mid - 1; }
      return tl.states[s[lo][1]];
    },
    noticesUpTo(t) { return R.tl ? R.tl.notices.filter((n) => n.t <= t + 1e-3).length : 0; },
    wrist() { const s = R.running() ? R.shown() : null; return s ? s.wrist : { zones: [], cards: [] }; },
  };
  window.MEERKAT_REPLAY = R;

  function makeVideo() {
    if (R.video) return R.video;
    const v = document.createElement("video");
    v.src = "replay/clip.mp4"; v.muted = true; v.playsInline = true; v.preload = "auto";
    v.setAttribute("playsinline", ""); v.hidden = true;
    v.addEventListener("ended", () => { R.ended = true; syncControls(); });
    v.addEventListener("seeked", () => { R.floor = R.noticesUpTo(R.t()); syncControls(); });   // no alerts replayed on a seek
    v.addEventListener("timeupdate", syncControls);
    v.addEventListener("play", syncControls); v.addEventListener("pause", syncControls);
    document.body.appendChild(v);
    R.video = v;
    return v;
  }

  function start() {
    const v = makeVideo();
    if (R.ended || !R.started) {                // a fresh run: count alerts from 0 again
      R.runs += 1; R.session = `replay-${R.runs}`; R.floor = 0;
      try { v.currentTime = 0; } catch (e) { /* not loaded yet */ }
    }
    R.started = true; R.ended = false;
    v.play().catch(() => {});
    drawLoop();
  }

  function stop() {
    R.started = false; R.ended = false;
    if (R.video) { R.video.pause(); try { R.video.currentTime = 0; } catch (e) { /* not loaded */ } }
  }

  function liveState(since) {
    const tl = R.tl, s = R.shown() || { panels: {}, busy: false };
    const running = R.running(), n = R.started ? R.noticesUpTo(R.t()) : 0;
    const from = Math.max(since, R.floor);
    return {
      session: R.session, status: running ? "running" : "stopped", running,
      message: R.ended ? "The clip has ended. Press Start to watch it again." : null, warn: null,
      room: tl.room, source_label: tl.source_label, fps: running ? Math.round(tl.fps) : 0,
      options: tl.options, tags: running ? tl.tags : {}, teacher_busy: running && s.busy, editing: false,
      notices: running ? tl.notices.slice(from, n).map((x) => ({ title: x.title, body: x.body, tag: "" })) : [],
      notice_count: n, panels: { ...s.panels, status: (s.panels.status || "").replace("</span>LIVE</span>", "</span>REPLAY</span>") },
    };
  }

  /* ------------------------------------------------------------------ the page's /api/ calls */
  async function answer(method, url) {
    const p = url.pathname, q = url.searchParams;
    await R.ready;
    if (method === "GET") {
      if (p === "/api/config" || p === "/api/week") return data(p.slice(5));
      if (p === "/api/now") {
        const now = JSON.parse(JSON.stringify(await data("now")));
        now.camera = { ...(now.camera || {}), live: R.running(), room_name: R.running() ? R.tl.room : null };
        return now;
      }
      if (p === "/api/day") return data(`day/${(q.get("room") || "k1").replace(/[^\w-]/g, "")}`);
      if (p === "/api/zone_settings") return data(`zone_settings/${(q.get("room") || "k1").replace(/[^\w-]/g, "")}`);
      if (p === "/api/vision") return { live: false };
      if (p === "/api/live/rooms") return { rooms: [{ name: R.tl.room, source: "Recorded clip (replay)", zones: 0, adult_sizes: 0 }], clips: [] };
      if (p === "/api/live/state") return liveState(Number(q.get("since") || 0));
      return [404, { error: "Not found" }];
    }
    if (p === "/api/live/start") { start(); return { ok: true }; }
    if (p === "/api/live/stop") { stop(); return { ok: true }; }
    if (p === "/api/heartbeat") return { ok: true };
    if (p === "/api/live/tag") return [400, { error: `The teacher is already tagged in this recording (person ${Object.keys(R.tl.tags).join(", ")}). Tagging works in live mode.` }];
    if (p.startsWith("/api/live/")) return [400, { error: NOT_HERE }];
    return [400, { error: NOT_HERE }];
  }

  window.fetch = async (input, opt = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith("/api/")) return realFetch(input, opt);
    let out;
    try { out = await answer((opt.method || "GET").toUpperCase(), url); }
    catch (e) { out = [500, { error: `Couldn't load the replay: ${e.message}` }]; }
    const [status, body] = Array.isArray(out) && typeof out[0] === "number" ? out : [200, out];
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };

  /* ------------------------------------------------------------------ Live view's two pictures + controls */
  // app.js points the two <img> at MJPEG streams; here each gets a canvas drawn from its half of the clip.
  const imgSrc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
  Object.defineProperty(HTMLImageElement.prototype, "src", {
    ...imgSrc, set(v) { if (!/\/stream\/\w+\.mjpg/.test(v)) imgSrc.set.call(this, v); },   // no streams here
  });
  function fitScreens() {
    [["#img-camera", 0], ["#img-model", 1]].forEach(([sel, half]) => {
      const img = document.querySelector(sel); if (!img || img.dataset.replay) return;
      img.dataset.replay = "1";
      const c = document.createElement("canvas");
      c.className = "replay-canvas"; c.dataset.half = half; c.setAttribute("role", "img");
      c.setAttribute("aria-label", img.alt);
      img.after(c);
    });
    const head = document.querySelector("#view-camera .cam-head");
    if (head && !head.dataset.replay) {
      head.dataset.replay = "1";
      head.querySelector("h1").textContent = "Live view (replay)";
      head.querySelector("p").textContent = "A recorded session, played back with what Meerkat showed at each moment. Press Start.";
    }
    const grid = document.querySelector("#c-live .cam-grid");
    if (grid && !document.querySelector("#replay-bar")) {
      const bar = document.createElement("div");
      bar.id = "replay-bar"; bar.className = "replay-bar";
      bar.innerHTML = `
        <button type="button" class="btn small" id="r-play">Play</button>
        <input type="range" id="r-seek" min="0" max="1000" value="0" aria-label="Position in the recording">
        <span class="r-time" id="r-time">0:00 / 0:00</span>
        <span class="r-note">${R.tl ? R.tl.label : ""}</span>`;
      grid.after(bar);
      bar.querySelector("#r-play").addEventListener("click", () => {
        if (!R.running()) { document.querySelector("#c-start")?.click(); return; }
        if (R.video.paused) R.video.play().catch(() => {}); else R.video.pause();
      });
      bar.querySelector("#r-seek").addEventListener("input", (e) => {
        if (!R.started) return;                    // press Play first
        const v = makeVideo();
        if (v.duration) { v.currentTime = (e.target.value / 1000) * v.duration; R.ended = false; }
        drawFrame();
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
    const v = R.video, d = (v && v.duration) || (R.tl && R.tl.duration) || 0, t = R.t();
    b.textContent = !R.running() ? (R.ended ? "Watch again" : "Play") : v.paused ? "Resume" : "Pause";
    const seek = document.querySelector("#r-seek");
    if (document.activeElement !== seek) seek.value = d ? Math.round((t / d) * 1000) : 0;
    document.querySelector("#r-time").textContent = `${clock(t)} / ${clock(d)}`;
  }

  function drawFrame() {
    const v = R.video; if (!v || !R.tl || v.readyState < 2) return;
    const [hw, hh] = R.tl.half;
    document.querySelectorAll(".replay-canvas").forEach((c) => {
      if (c.width !== hw) { c.width = hw; c.height = hh; }
      c.getContext("2d").drawImage(v, Number(c.dataset.half) * hw, 0, hw, hh, 0, 0, hw, hh);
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

  new MutationObserver(fitScreens).observe(document.documentElement, { childList: true, subtree: true });
  if (!location.hash) location.hash = "#camera";             // open on Live view
  R.ready.then(() => { const n = document.querySelector(".r-note"); if (n) n.textContent = R.tl.label; });
})();
