// propwave.js (Dec 9 2026): the wavefunction on every player card. Same idea as the Quantum page's: a prop starts as a
// 50/50 cloud, each measurement on the card (projection, form, matchup, the case, the sims, DraftKings, Kalshi, the
// conviction call) moves or narrows it, and live it becomes the real live distribution (docs/livewave.js, the same math
// as Orion) until it collapses on his final number. Playback with narration; the card's stat switcher picks the prop.
"use strict";
const PW = (() => {
  let cur = null;                                   // one wave per open card
  const P0 = p => Math.round(p * 100) + "%";
  const SPEEDS = [1, 2, 4], NP = 900;
  const escH = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  // shape the pregame cloud so the chance of the side equals p; blur it when little is known yet
  function shaped(M, p, sharp) {
    const xs = M.xs, n = xs.length, span = xs[n - 1] - xs[0] || 1, base = M.ws;
    const bw = (1 - sharp) * span * .22; let ws = base;
    if (bw > 0) ws = xs.map(x => { let a = 0; for (let j = 0; j < n; j++) a += base[j] * Math.exp(-((xs[j] - x) ** 2) / (2 * bw * bw)); return a; });
    const Pz = sh => { let a = 0, t = 0; for (let i = 0; i < n; i++) { t += ws[i]; if (M.zone(xs[i] + sh)) a += ws[i]; } return t ? a / t : .5; };
    let lo = -span, hi = span; const up = Pz(span) > Pz(-span);
    for (let k = 0; k < 40; k++) { const m = (lo + hi) / 2; ((Pz(m) < p) === up) ? (lo = m) : (hi = m); }
    const sh = (lo + hi) / 2; return {xs: xs.map(x => x + sh), ws};
  }
  function distOf(s) {
    const M = cur.M;
    if (s.kind === "final") return {xs: [s.v], ws: [1], spike: true};
    if (s.dist) return s.dist;
    return shaped(M, s.p ?? .5, s.kind === "before" ? 0 : s.sharp);
  }
  function axis() {
    const M = cur.M; let lo = M.xs[0], hi = M.xs[M.xs.length - 1];
    for (const s of cur.states) { const d = s.dist; if (d) { lo = Math.min(lo, d.xs[0]); hi = Math.max(hi, d.xs[d.xs.length - 1]); } if (s.v != null) { lo = Math.min(lo, s.v - 1); hi = Math.max(hi, s.v + 1); } }
    cur.lo = Math.min(lo, M.line - 1); cur.hi = Math.max(hi, M.line + 1);
  }

  function mount(el, M) {
    unmount();
    cur = {el, M, states: M.states, k: 0, playing: false, speed: 1, raf: 0, timer: 0, poll: 0, tw: 0};
    axis();
    el.innerHTML = `<div class="pw">
      <div class="pwh"><div><div class="pwk" id="pwPh"></div><div class="pwt">${escH(M.title)}</div></div><span class="pwtag" id="pwTag"></span></div>
      <canvas id="pwCv"></canvas><div class="pwax" id="pwAx"></div>
      <div class="pwtiles"><div><span>Model</span><b id="pwM"></b></div><div><span>Price</span><b id="pwP" style="color:#E8B04A"></b></div><div><span id="pwEk">Edge</span><b id="pwE"></b></div></div>
      <div class="pwnarr" id="pwCap" aria-live="polite"></div>
      <div class="pwpb"><button id="pwPrev" aria-label="Back one step">⏮</button><button class="pwplay" id="pwPlay" aria-label="Play">▶</button><button id="pwNext" aria-label="Forward one step">⏭</button>
        <input type="range" id="pwK" min="0" max="${cur.states.length - 1}" value="0" aria-label="Scrub through the story"><button id="pwSp" class="pwspd">1×</button></div>
      <details class="pwlogd"><summary>The story so far</summary><div id="pwLog"></div></details>
      <div class="pwhint">${M.real ? "The cloud is tonight's 10,000 simulated games" : "No sims for him tonight, so the cloud is a stand-in shape around his projection"}; it moves only when a measurement carries a chance (projection, sims, prices, conviction) and narrows as other evidence comes in.${M.leg ? " Live, it is the real live distribution: what he has now plus the rest of the game." : ""} Green zone: ${escH(M.sideLabel)} wins.</div>
    </div>`;
    const tk = [0, .25, .5, .75, 1].map(f => Math.round(cur.lo + (cur.hi - cur.lo) * f));
    el.querySelector("#pwAx").innerHTML = tk.map(t => `<span>${t}</span>`).join("");
    const cv = el.querySelector("#pwCv"), dpr = Math.min(2.5, devicePixelRatio || 1); cur.cw = cv.clientWidth || 330; cur.ch = 190;
    cv.width = cur.cw * dpr; cv.height = cur.ch * dpr; cur.ctx = cv.getContext("2d"); cur.ctx.scale(dpr, dpr);
    let seed = 13; const r = () => (seed = seed * 16807 % 2147483647) / 2147483647;
    cur.parts = Array.from({length: NP}, (_, i) => ({u: (i + .5) / NP, h: Math.pow(r(), .85), j: r() - .5, x: null, y: null, tx: 0, ty: 0, c: "#7EC8E3", tc: "#7EC8E3", a: .5, ta: .5}));
    for (let i = cur.parts.length - 1; i > 0; i--) { const j = Math.floor(r() * (i + 1)); [cur.parts[i].u, cur.parts[j].u] = [cur.parts[j].u, cur.parts[i].u]; }
    const $p = id => el.querySelector("#" + id);
    $p("pwPlay").onclick = () => cur.playing ? pause() : (cur.k >= cur.states.length - 1 ? show(0, true) : 0, play());
    $p("pwPrev").onclick = () => { pause(); if (cur.k > 0) show(cur.k - 1); };
    $p("pwNext").onclick = () => { pause(); if (cur.k < cur.states.length - 1) show(cur.k + 1); };
    $p("pwSp").onclick = () => { cur.speed = SPEEDS[(SPEEDS.indexOf(cur.speed) + 1) % SPEEDS.length]; $p("pwSp").textContent = cur.speed + "×"; };
    $p("pwK").oninput = e => { pause(); show(+e.target.value, false, true); };
    // start at the latest moment if the game is on or over; otherwise play the story from the top
    const live = cur.states.some(s => s.kind === "live" || s.kind === "final");
    show(live ? cur.states.length - 1 : 0, true);
    if (!live) cur.timer = setTimeout(() => cur && cur.el === el && play(), 900);
    if (M.leg) cur.poll = setInterval(poll, 30000);
    return cur;
  }
  function unmount() { if (!cur) return; cancelAnimationFrame(cur.raf); clearTimeout(cur.timer); clearInterval(cur.poll); clearInterval(cur.tw); cur = null; }
  function play() { if (!cur) return; cur.playing = true; const b = cur.el.querySelector("#pwPlay"); b.textContent = "❚❚"; b.setAttribute("aria-label", "Pause"); later(); }
  function pause() { if (!cur) return; cur.playing = false; clearTimeout(cur.timer); const b = cur.el.querySelector("#pwPlay"); if (b) { b.textContent = "▶"; b.setAttribute("aria-label", "Play"); } }
  function later() {
    clearTimeout(cur.timer); if (!cur.playing) return;
    if (cur.k >= cur.states.length - 1) { if (!cur.M.leg || cur.states.some(s => s.kind === "final")) pause(); return; }
    cur.timer = setTimeout(() => { if (cur && !cur.el.isConnected) return unmount(); if (cur && cur.playing && cur.k < cur.states.length - 1) { show(cur.k + 1); later(); } }, (cur.k === 0 ? 1500 : 2200) / cur.speed);
  }
  function show(k, instant, scrub) {
    const el = cur.el, $p = id => el.querySelector("#" + id), s = cur.states[k], M = cur.M; cur.k = k;
    $p("pwPh").textContent = (s.kind === "before" ? "Superposition" : s.kind === "final" ? "Collapsed" : s.kind === "live" ? "Live · collapsing" : "Collapsing") + " · " + M.unit;
    const tag = $p("pwTag");
    if (s.kind === "final") { tag.textContent = (s.won ? "hit" : "miss") + " · " + s.v; tag.className = "pwtag " + (s.won ? "w" : "l"); }
    else { tag.textContent = s.kind === "before" ? "nothing measured yet" : s.kind === "live" ? (s.det || "live") : `step ${k} of ${cur.states.length - 1}`; tag.className = "pwtag" + (s.kind === "live" ? " w" : ""); }
    const lastMk = [...cur.states.slice(0, k + 1)].reverse().find(x => x.mk != null), lastModel = [...cur.states.slice(0, k + 1)].reverse().find(x => x.model != null);
    const pm = s.kind === "final" ? (s.won ? 1 : 0) : (s.p ?? .5);
    $p("pwM").textContent = P0(pm); $p("pwM").className = pm >= .5 ? "pos" : "neg";
    $p("pwP").textContent = s.kind === "before" || !lastMk ? "–" : P0(lastMk.mk);
    if ((s.kind === "live" || s.kind === "final") && M.tipP != null) { const d = pm - M.tipP; $p("pwEk").textContent = "Since tip"; $p("pwE").textContent = (d >= 0 ? "+" : "") + Math.round(d * 100) + " pts"; $p("pwE").className = d >= 0 ? "pos" : "neg"; }
    else { const e = lastMk && lastModel && s.kind !== "before" ? lastModel.model - lastMk.mk : null; $p("pwEk").textContent = "Edge"; $p("pwE").textContent = e == null ? "–" : (e >= 0 ? "+" : "") + (e * 100).toFixed(1) + "%"; $p("pwE").className = e == null ? "" : e >= 0 ? "pos" : "neg"; }
    const rg = $p("pwK"); rg.max = cur.states.length - 1; if (!scrub) rg.value = k;
    typeCap(s.cap || "", instant || scrub);
    $p("pwLog").innerHTML = cur.states.slice(0, k + 1).map((x, i) => `<div class="pwlg${i === k ? " on" : ""}" data-i="${i}"><i>${i === 0 ? "◌" : x.kind === "live" ? "●" : x.kind === "final" ? "◆" : "·"}</i><span>${x.cap || ""}</span></div>`).reverse().join("");
    $p("pwLog").querySelectorAll(".pwlg").forEach(d => d.onclick = () => { pause(); show(+d.dataset.i); });
    move(distOf(s), s, instant);
  }
  function typeCap(html, instant) {
    const el = cur.el.querySelector("#pwCap"); clearInterval(cur.tw);
    const plain = html.replace(/<[^>]+>/g, "");
    if (instant || !plain) { el.innerHTML = html; return; }
    let n = 0; el.textContent = "";
    cur.tw = setInterval(() => { if (!cur) return; n += Math.max(2, Math.round(plain.length / 40)); if (n >= plain.length) { clearInterval(cur.tw); el.innerHTML = html; } else el.textContent = plain.slice(0, n) + "▍"; }, 22);
  }
  const X = v => 8 + (v - cur.lo) / (cur.hi - cur.lo || 1) * (cur.cw - 16);
  function move(d, s, instant) {
    const base = cur.ch - 14, n = d.xs.length, tot = d.ws.reduce((a, b) => a + b, 0) || 1, mx = Math.max(...d.ws) || 1, cdf = []; let c = 0;
    for (let i = 0; i < n; i++) { c += d.ws[i] / tot; cdf.push(c); }
    const step = n > 1 ? (d.xs[n - 1] - d.xs[0]) / (n - 1) : 1, F = s.kind === "final", M = cur.M;
    for (const p of cur.parts) {
      let j = 0; while (j < n - 1 && cdf[j] < p.u) j++;
      const v = d.xs[j] + (F ? p.j * .25 : p.j * step * .75), h = F ? (base - 26) * (.25 + .75 * p.h) : d.ws[j] / mx * (base - 22) * p.h * 1.05;
      p.tx = X(v); p.ty = base - h - (F ? 0 : Math.abs(p.j) * 3);
      p.tc = F ? (s.won ? "#3ddc97" : "#ff5d73") : M.zone(d.xs[j]) ? "#D8587D" : "#7EC8E3"; p.ta = F ? .85 : .3 + .5 * p.h;
      if (p.x == null || instant) { p.x = p.tx; p.y = p.ty; p.c = p.tc; p.a = p.ta; }
    }
    cur.target = {d, s, mx, base}; animate(instant ? 0 : 750 / Math.sqrt(cur.speed));
  }
  function animate(dur) {
    cancelAnimationFrame(cur.raf);
    const me = cur, from = cur.parts.map(p => [p.x, p.y, p.a]), t0 = performance.now();
    const frame = t => {
      if (cur !== me) return;
      const f = dur ? Math.min(1, (t - t0) / dur) : 1, e = f < .5 ? 4 * f * f * f : 1 - Math.pow(-2 * f + 2, 3) / 2;
      cur.parts.forEach((p, i) => { p.x = from[i][0] + (p.tx - from[i][0]) * e; p.y = from[i][1] + (p.ty - from[i][1]) * e; p.a = from[i][2] + (p.ta - from[i][2]) * e; if (f > .5) p.c = p.tc; });
      draw(e); if (f < 1) cur.raf = requestAnimationFrame(frame);
    };
    cur.raf = requestAnimationFrame(frame);
  }
  function draw(e) {
    const x = cur.ctx, M = cur.M, {d, s, mx, base} = cur.target, W = cur.cw;
    x.clearRect(0, 0, W, cur.ch);
    const lx = X(M.line); x.fillStyle = "#3ddc9714"; if (M.zone(cur.hi)) x.fillRect(lx, 6, W - 8 - lx, base - 6); else x.fillRect(8, 6, lx - 8, base - 6);
    x.globalCompositeOperation = "lighter";
    for (const p of cur.parts) { x.globalAlpha = p.a; x.fillStyle = p.c; x.beginPath(); x.arc(p.x, p.y, 1.4, 0, 7); x.fill(); }
    x.globalCompositeOperation = "source-over"; x.globalAlpha = 1;
    if (!d.spike) { x.globalAlpha = .35 + .65 * e; x.strokeStyle = s.kind === "live" ? "#3ddc97" : "#D8587D"; x.lineWidth = 2; x.beginPath(); d.xs.forEach((v, i) => { const px = X(v), py = base - d.ws[i] / mx * (base - 22); i ? x.lineTo(px, py) : x.moveTo(px, py); }); x.stroke(); x.globalAlpha = 1; }
    x.strokeStyle = "#E8B04A"; x.lineWidth = 2.2; x.shadowColor = "#E8B04A"; x.shadowBlur = 8; x.beginPath(); x.moveTo(lx, 4); x.lineTo(lx, base + 4); x.stroke(); x.shadowBlur = 0;   // the prop's line: gold
    x.font = "700 10px 'JetBrains Mono', ui-monospace, monospace"; x.fillStyle = "#E8B04A"; x.fillText("line " + M.line, Math.min(lx + 5, W - 70), 16);
    if (s.kind === "live" && s.cur != null) { const cx = X(s.cur); x.strokeStyle = "#7EC8E3"; x.lineWidth = 2.5; x.beginPath(); x.moveTo(cx, base + 4); x.lineTo(cx, base - 16); x.stroke(); x.fillStyle = "#7EC8E3"; x.fillText("now " + s.cur, Math.min(cx + 4, W - 56), base - 20); }
    if (s.kind === "final") { const fx = X(s.v); x.strokeStyle = s.won ? "#3ddc97" : "#ff5d73"; x.lineWidth = 3; x.shadowColor = x.strokeStyle; x.shadowBlur = 12; x.beginPath(); x.moveTo(fx, base); x.lineTo(fx, 20); x.stroke(); x.shadowBlur = 0; x.fillStyle = x.strokeStyle; x.fillText("final " + s.v, Math.min(fx + 5, W - 60), 30); }
  }
  // live: a fresh look every 30 s while the card is open; at the edge the story moves forward on its own
  async function poll() {
    if (cur && !cur.el.isConnected) { unmount(); return; }
    if (!cur || !cur.M.leg || document.hidden) return;
    const me = cur, x = await LW.leg(cur.M.leg).catch(() => null); if (!x || cur !== me) return;
    const atEnd = cur.k >= cur.states.length - 1, last = cur.states.filter(s => s.kind === "live").pop();
    if (x.state === "in") {
      LW.record(cur.M.histKey, x.p, {period: x.box.period, clock: x.box.clock, cur: x.cur});
      if (last && Math.abs(last.p - x.p) < .002 && last.cur === x.cur) return;
      const st = liveState(cur.M, x); st.cap = "Just now · " + st.cap; cur.states.push(st);
    } else if (x.state === "post" && !cur.states.some(s => s.kind === "final")) {
      clearInterval(cur.poll); cur.states.push(finalState(cur.M, x));
    } else return;
    axis(); if (atEnd || cur.playing) show(cur.states.length - 1);
  }
  function liveState(M, x, row) {
    let p = x.p, c = x.cur, dist = x.dist, det = x.detail;
    if (row) { c = row[4] ?? c; const tl = LW.remFrac(row[2], row[3]), st = LW.playerLive(x.pre, c, x.pre.min * (1 - tl), row[2], row[3]); dist = LW.finalDist(st); p = row[1];
      det = `Q${Math.min(row[2], 4)}${row[2] > 4 ? " OT" : ""} ${Math.floor(row[3] / 60)}:${String(row[3] % 60).padStart(2, "0")}`; }
    return {kind: "live", p, dist, cur: c, det, cap: `<b>${escH(det)}</b> · ${c} ${escH(M.unit)} so far${row ? "" : ` in ${Math.round(x.mp || 0)} min, about ${Math.round(x.ml || 0)} left`}. ${escH(M.sideLabel[0].toUpperCase() + M.sideLabel.slice(1))} is now <b>${P0(p)}</b>${M.tipP != null ? ` (${P0(M.tipP)} at tip)` : ""}.`};
  }
  function finalState(M, x) {
    const won = x.p === 1;
    return {kind: "final", p: won ? 1 : 0, v: x.cur, won, cap: `<b>Final: ${x.cur} ${escH(M.unit)}.</b> The wavefunction collapses on ${x.cur}: <b class="${won ? "pos" : "neg"}">${M.sideLabel} ${won ? "hits" : "misses"}</b>.`};
  }
  return {mount, unmount, shaped, liveState, finalState};
})();
