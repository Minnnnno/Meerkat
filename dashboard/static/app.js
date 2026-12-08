/* Meerkat dashboard. Plain JS, no build step. */
(() => {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const lc = (s) => String(s || "").toLowerCase();
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const mins = (m) => (m >= 10 ? Math.round(m) : Math.round(m * 10) / 10);
  const secs = (s) => (s < 60 ? plural(s, "second") : `${Math.floor(s / 60)} min ${s % 60 ? (s % 60) + " s" : ""}`.trim());

  const api = async (path, body) => {
    const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const r = await fetch(path, opt);
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  };

  const toast = (msg) => {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), 3200);
  };

  let config = null;
  let view = "now";
  let dayRoom = localStorage.getItem("meerkat.room") || "k1";
  let lastStatus = {};
  let lastNow = null;
  let lastRev = null;
  let lastInteract = 0;      // don't redraw a screen under someone who is using it

  /* ------------------------------------------------------------------ routing */
  function route() {
    view = (location.hash || "#week").slice(1);
    if (!["now", "week", "camera", "day"].includes(view)) view = "week";
    document.querySelectorAll(".tabs a").forEach((a) => {
      if (a.dataset.tab === view) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== `view-${view}`));
    if (view === "now") renderNow(lastNow);
    if (view === "week") loadWeek();
    if (view === "day") loadDay();
    if (view === "camera") enterCamera(); else leaveCamera();
  }

  /* ------------------------------------------------------------------ NOW */
  async function pollNow() {
    try {
      const data = await api("/api/now");
      lastNow = data;
      if ($("#now-dot")) $("#now-dot").hidden = !data.rooms.some((r) => r.status === "backup");
      const cam = $("#cam");
      cam.classList.toggle("on", data.camera.live);
      cam.textContent = data.camera.live ? `Camera live${data.camera.room_name ? ` in ${data.camera.room_name}` : ""}` : "Camera off";
      if (view === "now") renderNow(data);
      if (view === "week") renderLiveLog(data);
      renderDemoActive(data);
      if (lastRev !== null && data.rev !== lastRev && !busyHere()) {
        if (view === "week") loadWeek();
        if (view === "day") loadDay();
      }
      if (!busyHere()) lastRev = data.rev;
    } catch (e) {
      /* server restarting; try again next tick */
    }
  }

  function busyHere() {
    const a = document.activeElement;
    const typing = a && a.closest && a.closest("#main") && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName);
    const choosing = $("#main .chip");        // a "Why not?" question is open
    return typing || choosing || Date.now() - lastInteract < 15000;
  }

  function headline(data) {
    const backup = data.rooms.filter((r) => r.status === "backup");
    const cue = data.rooms.filter((r) => r.status === "cue");
    if (backup.length) {
      const r = backup[0];
      const z = r.active.find((a) => a.escalated);
      return { text: `${r.name} needs a second adult at the ${lc(z.zone)}.`, alarm: true };
    }
    if (cue.length) {
      const r = cue[0];
      return { text: `${r.name} has a cue at the ${lc(r.active[0].zone)}. The room is on it.`, alarm: false };
    }
    if (data.rooms.some((r) => r.status === "on_way")) return { text: "Backup is on the way.", alarm: false };
    return { text: "All rooms are calm.", alarm: false };
  }

  function renderNow(data) {
    const el = $("#view-now");
    if (!data) { el.innerHTML = `<p class="muted">Loading…</p>`; return; }
    const h = headline(data);
    const top = data.headsup.find((x) => !x.past);
    const sub = top && top.state === data.state
      ? `It's ${lc(data.state)}: usually the hardest stretch to cover. Keep an eye on ${top.room_name}.`
      : data.state === "Closed" ? "The centre is closed. Today's cues are in End of day." : `${data.state} across the centre.`;

    const rows = data.rooms.map((r) => {
      let status = `<span class="sym" aria-hidden="true"></span><span>Calm</span>`;
      let go = "";
      if (r.status === "cue") {
        const a = r.active[0];
        status = `<span class="sym" aria-hidden="true"></span><span>Cue at the ${esc(lc(a.zone))}
          <span class="detail">${a.busy_reason ? `Adults are ${esc(a.busy_reason)}. ` : ""}${secs(a.age_s)} so far.</span></span>`;
      } else if (r.status === "backup") {
        const a = r.active.find((x) => x.escalated);
        status = `<span class="sym" aria-hidden="true"></span><span>Needs backup at the ${esc(lc(a.zone))}
          <span class="detail">Nobody has reached it for ${secs(a.age_s)}.</span></span>`;
        go = `<button class="btn alarm go" data-ack="${esc(a.id)}">On my way</button>`;
      } else if (r.status === "on_way") {
        status = `<span class="sym" aria-hidden="true"></span><span>Backup on the way to the ${esc(lc(r.on_way[0].zone))}</span>`;
      }
      const flash = r.status === "backup" && lastStatus[r.id] !== "backup" ? " flash" : "";
      return `<div class="room ${r.status}${flash}">
        <div class="name">${esc(r.name)}</div>
        <div class="activity">${esc(r.state)}</div>
        <div class="status">${status}</div>
        <div>${go}</div>
      </div>`;
    }).join("");
    data.rooms.forEach((r) => (lastStatus[r.id] = r.status));

    const cover = data.headsup.length ? data.headsup.map((s) => `
      <div class="cover${s.past ? " past" : ""}">
        <div class="when">${esc(s.start)} to ${esc(s.end)}</div>
        <div class="where">${esc(s.room_name)}, ${esc(lc(s.zone_name))}</div>
        <p class="why">${mins(s.minutes_week)} uncovered minutes a week lately${s.top_reason ? `, mostly while adults were ${esc(s.top_reason)}` : ""}.${s.past ? " Done for today." : ""}</p>
      </div>`).join("") : `<p class="muted small">No gaps stand out from the last two weeks.</p>`;

    const t = data.today;
    el.innerHTML = `
      <div class="now-grid">
        <div>
          <h1 class="lede${h.alarm ? " alarm" : ""}" aria-live="polite">${esc(h.text)}</h1>
          <p class="sub">${esc(sub)}</p>
          <div class="rooms">${rows}</div>
          <p class="tally">Today so far: <strong>${plural(t.cues, "cue")}</strong>${t.live ? ` (${t.live} live from the camera)` : ""}, ${t.handled_in_room} handled in the room, ${plural(t.backup_calls, "backup call")}.</p>
        </div>
        <aside class="side">
          <h2>Cover today</h2>
          <p class="intro">Where an extra pair of eyes helped most over the last two weeks.</p>
          ${cover}
        </aside>
      </div>`;
  }

  /* ------------------------------------------------------------------ WEEK */
  async function loadWeek() {
    const el = $("#view-week");
    if (!el.innerHTML) el.innerHTML = `<p class="muted">Loading…</p>`;
    try { renderWeek(await api("/api/week")); } catch (e) { el.innerHTML = `<p class="muted">Couldn't load this week: ${esc(e.message)}</p>`; }
  }

  function renderWeek(w) {
    const el = $("#view-week");
    const change = w.change_pct;
    const maxT = Math.max(...w.trend.map((t) => t.minutes), 1);
    const trend = w.trend.map((t) => `
      <div class="col${t.current ? " current" : ""}" title="${esc(t.label)}: ${mins(t.minutes)} min">
        <span class="val">${mins(t.minutes)}</span>
        <span class="bar" style="height:${Math.max(2, (t.minutes / maxT) * 100)}%"></span>
        <span class="lbl">${t.current ? "Last 7 days" : esc(t.label)}</span>
      </div>`).join("");

    const chg = change === null ? "" : change < 0 ? `<span class="delta down">▼ ${Math.abs(change)}% vs the week before</span>`
      : change > 0 ? `<span class="delta up">▲ ${change}% vs the week before</span>` : `<span class="delta">Same as the week before</span>`;
    el.innerHTML = `
      <div class="week-hero">
        <div>
          <h1 class="lede">${mins(w.uncovered_min)} uncovered minutes in the last 7 days</h1>
          <p class="sub">${chg}</p>
          <p class="defn">A child at a door, window or climbing spot while every adult was busy.</p>
          <p class="sample-note">Earlier weeks are sample data. Cues tagged Live come from the camera.</p>
        </div>
        <figure style="margin:0">
          <div class="trend" role="img" aria-label="Uncovered minutes per week: ${w.trend.map((t) => `${t.label} ${mins(t.minutes)}`).join(", ")}">${trend}</div>
          <figcaption class="trend-cap">Uncovered minutes per week</figcaption>
        </figure>
      </div>

      <div id="live-log"></div>

      <section class="section">
        <div class="section-head">
          <h2>When and where it happens</h2>
          <span class="note">Last 7 days, by half hour</span>
        </div>
        <div class="heat-wrap">${heatmap(w.heatmap)}
          <div class="heat-foot">${heatScale(w.heatmap)}<button class="linkish" id="heat-table-btn" aria-expanded="false">Show as table</button></div>
          <div id="heat-table" hidden>${heatTable(w.heatmap)}</div>
        </div>
      </section>

      <section class="section">
        <div class="section-head"><h2>Fix next</h2></div>
        ${w.suggestions.length ? `<div class="fixes">${w.suggestions.map((s, i) => fixRow(s, i, w.suggestions[0].minutes_week)).join("")}</div>`
          : `<p class="empty">No gaps left to fix this week.</p>`}
      </section>

      ${w.trials.length ? `<section class="section">
        <div class="section-head"><h2>Being tried</h2></div>
        <div class="trials">${w.trials.map(trialCard).join("")}</div>
      </section>` : ""}

      ${voices(w.voices, w.feedback)}`;

    bindHeat(el, w.heatmap);
    markChanged(el, w.heatmap);
    renderLiveLog(lastNow, true);
    $("#heat-table-btn", el).addEventListener("click", (e) => {
      const tbl = $("#heat-table", el);
      tbl.hidden = !tbl.hidden;
      e.target.setAttribute("aria-expanded", String(!tbl.hidden));
      e.target.textContent = tbl.hidden ? "Show as table" : "Hide table";
    });
    bindFixes(el, w.suggestions);
    el.querySelectorAll("[data-trial]").forEach((b) => b.addEventListener("click", async () => {
      const id = b.dataset.trial, act = b.dataset.act;
      try {
        if (act === "ff") { await api("/api/demo/fast_forward", { trial_id: Number(id) }); toast("Skipped ahead two weeks (demo)."); }
        else { await api(`/api/trials/${id}`, { status: act }); toast(act === "kept" ? "Kept. It's part of the routine now." : "Trial stopped."); }
        loadWeek();
      } catch (e) { toast(e.message); }
    }));
  }

  let prevHeat = null;
  function markChanged(el, hm) {
    const cur = hm.rows.map((r) => r.minutes);
    if (prevHeat) {
      cur.forEach((row, ri) => row.forEach((v, i) => {
        if (prevHeat[ri] && v > prevHeat[ri][i]) { const c = el.querySelector(`.cell[data-r="${ri}"][data-i="${i}"]`); if (c) c.classList.add("changed"); }
      }));
    }
    prevHeat = cur;
  }

  let seenLive = null;
  function renderLiveLog(data, force) {
    const box = $("#live-log");
    if (!box || !data) return;
    const items = data.live_recent || [];
    if (!data.camera.live && !items.length) { box.innerHTML = ""; return; }
    const sig = JSON.stringify(items.map((c) => [c.id, c.active, c.seconds > 0]));
    if (!force && box.dataset.sig === sig && box.innerHTML) {
      box.querySelectorAll("[data-sec]").forEach((s) => {
        const c = items.find((x) => x.id === s.dataset.sec); if (c && c.active) s.textContent = `${secs(c.seconds)} so far`;
      });
      return;
    }
    box.dataset.sig = sig;
    const first = seenLive === null; seenLive = seenLive || new Set();
    const rows = items.map((c) => {
      const isNew = !first && !seenLive.has(c.id); seenLive.add(c.id);
      const why = c.teacher_busy && c.busy_reason ? `, adults ${esc(c.busy_reason)}` : "";
      return `<li class="${isNew ? "new" : ""}"><span class="tm">${esc(c.time)}</span>
        <span><strong>${esc(c.room_name)}, ${esc(lc(c.zone))}</strong>${why}<span class="live-tag">Live</span></span>
        <span class="st" ${c.active ? `data-sec="${esc(c.id)}"` : ""}>${c.active ? `${secs(c.seconds)} so far` : `${secs(c.seconds)}, cleared`}</span></li>`;
    }).join("");
    box.innerHTML = `<div class="live-log">
      <div class="head"><h2>From the camera today</h2><span>${data.camera.live ? "Camera live. New cues are added to this week as they happen." : "Camera off."}</span></div>
      ${rows ? `<ul>${rows}</ul>` : `<p class="waiting">No cues yet today. When the wristband buzzes, it shows up here.</p>`}
    </div>`;
  }

  const RAMP = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)", "var(--s7)"];
  function heatColor(v, max) {
    if (!v) return "var(--empty)";
    return RAMP[Math.min(RAMP.length - 1, Math.max(0, Math.ceil((v / max) * RAMP.length) - 1))];
  }

  function heatmap(hm) {
    const n = hm.slots.length;
    const max = Math.max(...hm.rows.flatMap((r) => r.minutes), 0.1);
    let hotCol = 0, hotV = -1;
    for (let i = 0; i < n; i++) { const s = hm.rows.reduce((a, r) => a + r.minutes[i], 0); if (s > hotV) { hotV = s; hotCol = i; } }
    let html = `<div class="heat" style="grid-template-columns:130px repeat(${n}, minmax(26px, 1fr))">`;
    html += hm.bands.map((b) => `<div class="band${hotCol >= b.start && hotCol < b.end ? " hot" : ""}" style="grid-column:${b.start + 2} / ${b.end + 2}" title="${esc(b.state)}">${esc(b.end - b.start > 1 ? b.state : b.short)}</div>`).join("");
    hm.rows.forEach((r, ri) => {
      html += `<div class="rowname" style="grid-row:${ri + 2};grid-column:1">${esc(r.name)}</div>`;
      r.minutes.forEach((v, i) => {
        html += `<button class="cell" style="grid-row:${ri + 2};grid-column:${i + 2};background:${heatColor(v, max)}"
          data-r="${ri}" data-i="${i}" aria-label="${esc(r.name)}, ${hm.slots[i]}: ${mins(v)} uncovered minutes, ${plural(r.cues[i], "cue")}"></button>`;
      });
    });
    hm.slots.forEach((s, i) => { if (s.endsWith(":00") && (i % 4 === 0)) html += `<div class="hour" style="grid-column:${i + 2} / span 2">${s}</div>`; });
    return html + `</div>`;
  }

  function heatScale(hm) {
    const max = Math.max(...hm.rows.flatMap((r) => r.minutes), 0);
    return `<div class="scale" aria-hidden="true">None <i style="background:var(--empty)"></i>
      ${RAMP.map((c) => `<i style="background:${c}"></i>`).join("")} ${mins(max)} min in a half hour</div>`;
  }

  function heatTable(hm) {
    const rows = [];
    hm.rows.forEach((r) => r.minutes.forEach((v, i) => { if (v > 0) rows.push([r.name, hm.slots[i], v, r.cues[i]]); }));
    rows.sort((a, b) => b[2] - a[2]);
    return `<table class="data"><thead><tr><th>Room</th><th>Half hour from</th><th>Uncovered minutes</th><th>Cues</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r[0])}</td><td>${r[1]}</td><td>${mins(r[2])}</td><td>${r[3]}</td></tr>`).join("")}</tbody></table>`;
  }

  function bindHeat(el, hm) {
    let tip = $(".tip");
    if (!tip) { tip = document.createElement("div"); tip.className = "tip"; tip.hidden = true; document.body.appendChild(tip); }
    const show = (cell, x, y) => {
      const r = hm.rows[cell.dataset.r], i = Number(cell.dataset.i);
      const end = hm.slots[i + 1] || "18:30";
      tip.innerHTML = `<strong>${esc(r.name)}</strong><br>${hm.slots[i]} to ${end}<br>${mins(r.minutes[i])} uncovered min, ${plural(r.cues[i], "cue")}`;
      tip.hidden = false;
      const w = tip.offsetWidth;
      tip.style.left = Math.min(window.innerWidth - w - 8, x + 14) + "px";
      tip.style.top = y + 14 + "px";
    };
    el.querySelectorAll(".cell").forEach((c) => {
      c.addEventListener("mousemove", (e) => show(c, e.clientX, e.clientY));
      c.addEventListener("focus", () => { const b = c.getBoundingClientRect(); show(c, b.right, b.bottom); });
      c.addEventListener("mouseleave", () => (tip.hidden = true));
      c.addEventListener("blur", () => (tip.hidden = true));
    });
  }

  const short = (reason) => { const r = String(reason || "").replace(/^at (the )?/, ""); return r.charAt(0).toUpperCase() + r.slice(1); };

  function fixRow(s, idx, top) {
    const [first, ...rest] = s.options;
    const px = Math.max(4, Math.round((s.minutes_week / Math.max(top, 0.1)) * 100));
    const why = s.top_reason ? `<span class="chip-s" title="Adults were ${esc(s.top_reason)} in ${s.top_reason_n} of ${s.cues} cues">${esc(short(s.top_reason))}</span>` : "";
    const backup = s.backup_calls ? `<span class="chip-s" title="Backup was called ${s.backup_calls} times">${plural(s.backup_calls, "backup")}</span>` : "";
    const idea = s.ideas.length ? `<span class="chip-s idea" title="“${esc(s.ideas[0])}”">Teacher idea</span>` : "";
    return `<div class="fx" data-i="${idx}">
      <div class="fx-when">${esc(s.start)}–${esc(s.end)}</div>
      <div class="fx-where">${esc(s.room_name)}, ${esc(lc(s.zone_name))}</div>
      <div class="fx-size" title="${mins(s.minutes_week)} uncovered minutes a week, ${plural(s.cues, "cue")}"><span class="bar" style="width:${px}px"></span><span class="n">${mins(s.minutes_week)} min/wk</span></div>
      <div class="fx-why">${why}${backup}${idea}</div>
      <div class="fx-act">
        <button class="btn primary" data-try="${idx}" data-o="0" title="${esc(first.long)}">${esc(first.short)}</button>
        <details class="more"><summary>More</summary>
          <div class="more-pop">
            ${rest.map((o, k) => `<button class="btn" data-try="${idx}" data-o="${k + 1}" title="${esc(o.long)}">${esc(o.short)}</button>`).join("")}
            <form class="own" data-try-own="${idx}"><input type="text" placeholder="Our own idea" aria-label="Our own idea"><button class="btn" type="submit">Try</button></form>
          </div>
        </details>
      </div>
    </div>`;
  }

  function bindFixes(el, list) {
    const go = async (s, action) => {
      try {
        await api("/api/trials", { room: s.room, zone: s.zone, start_slot: s.start_slot, end_slot: s.end_slot, action });
        toast(`Trying “${action}” for 2 weeks.`);
        loadWeek();
      } catch (err) { toast(err.message); }
    };
    el.querySelectorAll("[data-try]").forEach((b) => b.addEventListener("click", () => {
      const s = list[b.dataset.try]; go(s, s.options[b.dataset.o].short);
    }));
    el.querySelectorAll("form[data-try-own]").forEach((f) => f.addEventListener("submit", (e) => {
      e.preventDefault();
      const v = $("input", f).value.trim();
      if (!v) { toast("Type your idea first."); return; }
      go(list[f.dataset.tryOwn], v);
    }));
  }

  const CHECK = `<svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="9" fill="currentColor"/><path d="M5 9.2l2.6 2.6L13 6.4" stroke="#fff" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

  function trialCard(t) {
    const before = t.baseline_min_week, after = t.after_min_week;
    const top = Math.max(before || 0, after || 0, 0.1);
    let big = "", actions = "";
    if (t.status === "kept") {
      big = `<p class="tr-big good">${CHECK}<span>${t.change_pct !== null ? `${t.change_pct}%` : "Kept"}</span></p><p class="tr-note">Kept as routine</p>`;
    } else if (t.verdict === "working") {
      big = `<p class="tr-big good">${CHECK}<span>${t.change_pct}%</span></p><p class="tr-note">Working</p>`;
      actions = `<button class="btn primary" data-trial="${t.id}" data-act="kept">Keep it</button><button class="btn" data-trial="${t.id}" data-act="stopped">Stop</button>`;
    } else if (t.verdict === "unclear") {
      big = `<p class="tr-big"><span>${t.change_pct !== null ? `${t.change_pct > 0 ? "+" : ""}${t.change_pct}%` : "?"}</span></p><p class="tr-note">No clear change</p>`;
      actions = `<button class="btn" data-trial="${t.id}" data-act="running">Give it longer</button><button class="btn" data-trial="${t.id}" data-act="stopped">Stop</button>`;
    } else {
      big = `<div class="progress" aria-hidden="true"><span style="width:${Math.min(100, (t.days / 14) * 100)}%"></span></div><p class="tr-note">Day ${t.days} of 14</p>`;
      actions = `<button class="btn" data-trial="${t.id}" data-act="stopped">Stop</button>
        <button class="btn ghost demo-only" data-trial="${t.id}" data-act="ff">Skip 2 weeks (demo)</button>`;
    }
    const bars = after === null || t.days < 1 ? "" : `
      <div class="ba">
        <span>Before</span><div class="row"><span class="b before" style="width:${(before / top) * 70}%"></span><span class="v">${mins(before)} min</span></div>
        <span>Since</span><div class="row"><span class="b after" style="width:${(after / top) * 70}%"></span><span class="v">${mins(after)} min</span></div>
      </div>`;
    return `<div class="trial">
      <div class="tr-head"><h3>${esc(t.room_name)}, ${esc(lc(t.zone_name))}</h3><span class="tr-act">${esc(t.action)}</span></div>
      <div class="tr-body">${bars}<div class="tr-res">${big}</div></div>
      ${actions ? `<div class="act">${actions}</div>` : ""}
    </div>`;
  }

  function roomName(id) { return (config.rooms.find((r) => r.id === id) || {}).name || id; }

  function voices(v, fb) {
    const items = [
      ...v.ideas.map((i) => ({ at: i.created_at, kind: "Idea", text: i.text, where: roomName(i.room) })),
      ...v.missed.map((m) => ({ at: m.created_at, kind: "Missed", text: m.note, where: `${m.room_name}${m.zone_name ? `, ${lc(m.zone_name)}` : ""}` })),
    ].sort((a, b) => (a.at < b.at ? 1 : -1)).slice(0, 6);
    if (!items.length) return "";
    const counts = [v.ideas.length && plural(v.ideas.length, "idea"), v.missed.length && plural(v.missed.length, "missed moment")].filter(Boolean).join(", ");
    return `<details class="voices section">
      <summary>From teachers: ${counts}${fb.useful_pct !== null ? `<span class="note">${fb.useful_pct}% of rated cues useful</span>` : ""}</summary>
      <ul>${items.map((i) => `<li><span class="kind">${i.kind}</span><span>${esc(i.text)}</span><span class="who">${esc(i.where)}, ${ago(i.at)}</span></li>`).join("")}</ul>
    </details>`;
  }

  function ago(iso) {
    const d = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
    return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`;
  }

  /* ------------------------------------------------------------------ CAMERA */
  let camTimer = null, camWasLive = null;

  function enterCamera() {
    const el = $("#view-camera");
    el.innerHTML = `
      <h1 class="lede small-lede">What Meerkat sees</h1>
      <div class="cam-grid">
        <figure class="feed">
          <figcaption>Camera</figcaption>
          <div class="screen"><img id="img-camera" alt="Camera picture"><div class="off" id="off-camera">Camera off</div></div>
        </figure>
        <figure class="feed">
          <figcaption>Model output</figcaption>
          <div class="screen"><img id="img-model" alt="The model's view: people, roles and zones"><div class="off" id="off-model">Camera off</div></div>
          <div class="readout" id="readout"></div>
        </figure>
      </div>
      <p class="sample-note" id="cam-hint"></p>`;
    camWasLive = null;
    pollVision();
    clearInterval(camTimer);
    camTimer = setInterval(pollVision, 1000);
  }

  function leaveCamera() {
    clearInterval(camTimer); camTimer = null;
    ["#img-camera", "#img-model"].forEach((s) => { const i = $(s); if (i) i.removeAttribute("src"); });
  }

  async function pollVision() {
    let v;
    try { v = await api("/api/vision"); } catch (e) { return; }
    const live = !!v.live;
    if (live !== camWasLive) {
      camWasLive = live;
      [["camera", "#img-camera", "#off-camera"], ["model", "#img-model", "#off-model"]].forEach(([n, img, off]) => {
        const i = $(img); if (!i) return;
        if (live) i.src = `/stream/${n}.mjpg?t=${Date.now()}`; else i.removeAttribute("src");
        i.hidden = !live; $(off).hidden = live;
      });
      $("#cam-hint").textContent = live ? "Nothing is saved. Only the newest picture is kept in memory."
        : "Start Live view in the Meerkat app (streamlit run app.py) and press Start.";
    }
    const r = $("#readout"); if (!r) return;
    if (!live) { r.innerHTML = ""; return; }
    const chips = [
      `<span class="rd">${plural(v.children || 0, "child", "children")}</span>`,
      `<span class="rd">${plural(v.teachers || 0, "teacher")}</span>`,
      v.teachers ? `<span class="rd ${v.teacher_busy ? "busy" : ""}">${v.teacher_busy ? `Busy${v.busy_reason ? `: ${esc(short(v.busy_reason))}` : ""}` : "Teacher free"}</span>` : "",
      ...(v.alerts || []).map((a) => `<span class="rd alert">${esc(a.zone)}</span>`),
    ];
    r.innerHTML = chips.join("");
  }

  /* ------------------------------------------------------------------ DAY */
  async function loadDay() {
    const el = $("#view-day");
    if (!el.innerHTML) el.innerHTML = `<p class="muted">Loading…</p>`;
    try { renderDay(await api(`/api/day?room=${encodeURIComponent(dayRoom)}`)); } catch (e) { el.innerHTML = `<p class="muted">Couldn't load today: ${esc(e.message)}</p>`; }
  }

  function cueStory(c) {
    const who = { exit: "A child was at the door", window: "A child was by the window", climb: "A child was climbing the " + lc(c.zone), corner: "A child was in the " + lc(c.zone) }[c.kind] || `A child was at the ${lc(c.zone)}`;
    const busy = c.busy_reason ? ` while adults were ${c.busy_reason}` : "";
    const end = c.active ? "Still going." : c.cleared_by === "backup" ? "Backup came." : c.cleared_by === "adult arrived" ? "An adult got there." : "The child moved away.";
    return `${who} for ${secs(c.seconds)}${busy}. ${end}`;
  }

  const REASONS = ["I could already see", "Normal play", "Wrong spot"];

  function cueItem(c) {
    let ask;
    if (c.feedback === "useful") ask = `<span class="done">${CHECK.replace('fill="currentColor"', 'fill="var(--good)"')}Marked useful</span> <button class="linkish" data-fb="${c.id}" data-v="">Change</button>`;
    else if (c.feedback === "not_needed") ask = `<span class="done">Marked not needed${c.feedback_reason ? `: ${esc(lc(c.feedback_reason))}` : ""}</span> <button class="linkish" data-fb="${c.id}" data-v="">Change</button>`;
    else ask = `<button class="btn" data-fb="${c.id}" data-v="useful">Useful</button><button class="btn" data-fb="${c.id}" data-v="not_needed">Not needed</button>`;
    return `<div class="cue-item" id="cue-${c.id}">
      <div class="t">${esc(c.time)}</div>
      <div>
        <div class="z">${esc(c.zone)}${c.live ? `<span class="live-tag">Live</span>` : ""}</div>
        <p class="story">${esc(cueStory(c))}</p>
        <div class="ask">${ask}</div>
      </div>
    </div>`;
  }

  function renderDay(d) {
    const el = $("#view-day");
    const pick = config.rooms.map((r) => `<button type="button" data-room="${r.id}" aria-pressed="${r.id === d.room}">${esc(r.name)}</button>`).join("");
    const todo = d.cues.filter((c) => !c.feedback).length;
    const lede = d.cues.length ? `${d.room_name} had ${plural(d.cues.length, "cue")} today.` : `No cues in ${d.room_name} today.`;
    const sub = d.cues.length
      ? (todo ? `Optional: tap Useful or Not needed on any of them. It helps Meerkat suggest when to buzz less.` : "All rated. Thank you, that's it for today.")
      : "Nothing to rate. If something happened that Meerkat missed, tell us on the right.";
    const tuning = d.tuning.map((z) => {
      const w = z.kind === "exit" ? "Unchanged" : `Wait ${z.wait_s} s`;
      const why = z.kind === "exit" ? "Doors are never slowed down by ratings."
        : z.tuned ? `Was ${z.base_wait_s} s. ${z.not_needed} of ${z.rated} recent cues were marked not needed.`
        : z.rated ? `${z.rated - z.not_needed} of ${z.rated} recent cues were useful.` : "No ratings yet.";
      return `<div class="tune"><span class="zn">${esc(z.zone_name)}</span><span class="w">${w}</span><span class="why">${esc(why)}</span></div>`;
    }).join("");

    el.innerHTML = `
      <div class="roompick" role="group" aria-label="Room">${pick}</div>
      <h1 class="lede">${esc(lede)}</h1>
      <p class="sub">${esc(sub)} <span class="muted">${esc(d.date_label)}.</span></p>
      <div class="day-cols">
        <section aria-label="Today's cues">${d.cues.map(cueItem).join("") || ""}</section>
        <aside>
          <div class="panel">
            <h2>How your ratings tune the buzz</h2>
            <p class="intro">Spots where cues are often not needed get a longer wait before the wristband buzzes. Your centre applies it in Room setup.</p>
            ${tuning}
          </div>
          <div class="panel">
            <h2>Something we missed?</h2>
            <p class="intro">Tell us about a moment the camera didn't catch.</p>
            <form class="stack" id="missed-form">
              <div class="two">
                <label>About when <input type="time" name="at"></label>
                <label>Where <select name="zone"><option value="">Somewhere else</option>${d.zones.map((z) => `<option value="${z.id}">${esc(z.name)}</option>`).join("")}</select></label>
              </div>
              <label>What happened <textarea name="note" required></textarea></label>
              <div><button class="btn primary" type="submit">Send</button></div>
            </form>
          </div>
          <div class="panel">
            <h2>What would help in your room?</h2>
            <p class="intro">Your principal sees this next to the week's fixes.</p>
            <form class="stack" id="idea-form">
              <label class="sr">Your idea <textarea name="text" required></textarea></label>
              <div><button class="btn primary" type="submit">Share idea</button></div>
            </form>
          </div>
        </aside>
      </div>`;

    el.querySelectorAll(".roompick button").forEach((b) => b.addEventListener("click", () => {
      dayRoom = b.dataset.room; localStorage.setItem("meerkat.room", dayRoom); loadDay();
    }));
    el.querySelectorAll("[data-fb]").forEach((b) => b.addEventListener("click", () => rate(b.dataset.fb, b.dataset.v || null, d)));
    $("#missed-form", el).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      try { await api("/api/missed", { room: d.room, zone: f.get("zone"), at: f.get("at"), note: f.get("note") }); toast("Sent. Thanks for telling us."); e.target.reset(); }
      catch (err) { toast(err.message); }
    });
    $("#idea-form", el).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      try { await api("/api/ideas", { room: d.room, text: f.get("text") }); toast("Shared with your principal."); e.target.reset(); }
      catch (err) { toast(err.message); }
    });
  }

  async function rate(id, value, d) {
    if (value === "not_needed") {
      const box = $(`#cue-${id} .ask`);
      box.innerHTML = `<span class="muted small">Why not?</span>` + REASONS.map((r) => `<button class="chip" type="button" data-r="${esc(r)}">${esc(r)}</button>`).join("") +
        `<button class="linkish" data-skip>Skip</button>`;
      box.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => send(id, "not_needed", c.dataset.r)));
      $("[data-skip]", box).addEventListener("click", () => send(id, "not_needed", null));
      return;
    }
    send(id, value, null);
  }

  async function send(id, value, reason) {
    try { await api(`/api/cues/${id}/feedback`, { feedback: value, reason }); loadDay(); }
    catch (e) { toast(e.message); }
  }

  /* ------------------------------------------------------------------ demo controls */
  function setupDemo() {
    const toggle = $("#demo-toggle"), panel = $("#demo");
    const open = (on) => { panel.hidden = !on; toggle.setAttribute("aria-expanded", String(on)); document.body.classList.toggle("demo-on", on); };
    toggle.addEventListener("click", () => open(panel.hidden));
    const room = $("#d-room"), zone = $("#d-zone");
    room.innerHTML = config.rooms.map((r) => `<option value="${r.id}">${esc(r.name)}</option>`).join("");
    room.value = "k1";
    const fillZones = () => { const r = config.rooms.find((x) => x.id === room.value); zone.innerHTML = r.zones.map((z) => `<option value="${z.id}">${esc(z.name)}</option>`).join(""); };
    room.addEventListener("change", fillZones); fillZones();
    $("#d-start").addEventListener("click", async () => {
      await api("/api/cues/start", { room: room.value, zone: zone.value, busy_reason: $("#d-reason").value, tier: 1 });
      pollNow();
    });
    $("#d-reset").addEventListener("click", async () => {
      if (!confirmReset()) return;
      await api("/api/demo/reset", {}); toast("Sample data reset."); lastStatus = {}; route(); pollNow();
    });
    $("#d-active").addEventListener("click", async (e) => {
      const b = e.target.closest("button[data-clear]"); if (!b) return;
      await api(`/api/cues/${b.dataset.clear}/clear`, { cleared_by: b.dataset.by }); pollNow();
    });
  }

  let resetArmed = 0;
  function confirmReset() {
    if (Date.now() - resetArmed < 4000) return true;
    resetArmed = Date.now(); toast("Press Reset again to wipe and refill the sample data."); return false;
  }

  function renderDemoActive(data) {
    const box = $("#d-active"); if (!box || $("#demo").hidden) return;
    const act = data.rooms.flatMap((r) => [...r.active, ...r.on_way].map((a) => ({ ...a, room: r.name })));
    box.innerHTML = act.length ? act.map((a) => `<div class="act-cue"><span>${esc(a.room)}, ${esc(lc(a.zone))}${a.age_s !== undefined ? `, ${a.age_s} s` : ", backup on the way"}</span>
      <div><button class="btn" data-clear="${a.id}" data-by="child moved away">Child left</button><button class="btn" data-clear="${a.id}" data-by="adult arrived">Adult arrived</button></div></div>`).join("")
      : `<p class="hint">No active cues.</p>`;
  }

  /* ------------------------------------------------------------------ boot */
  function tick() {
    const d = new Date();
    $("#clock").textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-ack]"); if (!b) return;
    b.disabled = true;
    try { await api(`/api/cues/${b.dataset.ack}/ack`, {}); toast("Thanks. The room knows you're coming."); pollNow(); } catch (err) { toast(err.message); }
  });

  ["input", "change"].forEach((ev) => document.addEventListener(ev, (e) => {
    if (e.target.closest && e.target.closest("#main form")) lastInteract = Date.now();
  }));

  async function boot() {
    config = await api("/api/config");
    setupDemo();
    window.addEventListener("hashchange", route);
    tick(); setInterval(tick, 10000);
    await pollNow();
    route();
    setInterval(pollNow, 2000);
  }
  boot();
})();
