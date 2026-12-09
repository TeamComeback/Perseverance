// Quantum (Dec 8 2026): the model drawn three ways, all from data the agent already saves. Read only.
//   Circuit      docs/data/city_log.json (every run, desk by desk) + city_now.json (the run in progress), on a timeline
//   Lattice      docs/city/org.json (companies, desks, routes between them) lit by the work in the chosen window
//   Wavefunction docs/data/city_trace.json (each bet, step by step) + sims.json (tonight's 10,000-game distributions)
//   Tests card   calibration.json (raw sims vs calibrated shadow), overseer_experiments.json, professor_lab.json,
//                overseer_ledger.json (what changed and when it gets reviewed), overseer.json (approvals waiting)
// The page scrolls inside #app (app shell), never the document.
"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const get = async (u, d) => { try { const r = await fetch(u + (u.includes("?") ? "&" : "?") + "_=" + Date.now()); return r.ok ? await r.json() : d; } catch (e) { return d; } };
const pct = p => Math.round(p * 100) + "%";
const ET = {timeZone: "America/New_York"};
const tET = iso => new Date(iso).toLocaleTimeString("en-US", {...ET, hour: "numeric", minute: "2-digit"}).replace(" AM", "a").replace(" PM", "p");
const dET = iso => new Date(iso).toLocaleDateString("en-US", {...ET, month: "short", day: "numeric"});
const ago = iso => { const m = (Date.now() - new Date(iso)) / 6e4; return m < 1 ? "just now" : m < 60 ? Math.round(m) + "m ago" : m < 2880 ? Math.round(m / 60) + "h ago" : Math.round(m / 1440) + "d ago"; };

const Q = {org: null, log: null, now: null, trace: null, sims: null, cal: null, exp: null, lab: null, ledger: null, ov: null,
  runs: [], ri: -1, gate: null, playing: 0, latW: "day", node: null, measAll: false};

// ---------------------------------------------------------------- companies, desks, short codes
const ORDER = ["wire", "exchange", "lab", "sim", "ourbook", "news", "audit", "trading", "ops", "front"];
const SHORT = {wire: "Wire", exchange: "Exchange", lab: "Lab", sim: "Sims", ourbook: "Our Book", news: "Newsroom", audit: "Audit", trading: "Trading", ops: "Ops", front: "Storefront"};
const FALLBACK_CO = {wire: "#7FE3FF", exchange: "#E5C158", lab: "#A78BFA", sim: "#5EEAD4", ops: "#94A3B8", ourbook: "#F0ABFC", news: "#FCA5A5", audit: "#86EFAC", trading: "#FDBA74", front: "#ADD8E6"};
let DESK = {}, CO = {}, CODE = {};
function indexOrg() {
  DESK = {}; CO = {}; CODE = {};
  for (const c of (Q.org && Q.org.companies) || []) CO[c.id] = c;
  for (const d of (Q.org && Q.org.desks) || []) DESK[d.id] = d;
  const used = new Set();
  for (const id of Object.keys(DESK).sort()) {
    const w = id.replace(/[^a-z]/gi, "").toUpperCase(); let c = w.slice(0, 2);
    for (let i = 2; used.has(c) && i < w.length; i++) c = w[0] + w[i];
    used.add(c); CODE[id] = c;
  }
}
const coOf = desk => (DESK[desk] && DESK[desk].company) || "ops";
const colOf = co => (CO[co] && CO[co].color) || FALLBACK_CO[co] || "#94A3B8";
const deskTitle = d => (DESK[d] && DESK[d].title) || d;
const codeOf = d => CODE[d] || String(d).slice(0, 2).toUpperCase();

// ---------------------------------------------------------------- starfield (ambient, cheap)
function stars() {
  const c = $("stars"), x = c.getContext("2d"), dpr = Math.min(2, devicePixelRatio || 1);
  const fit = () => { c.width = innerWidth * dpr; c.height = innerHeight * dpr; c.style.width = innerWidth + "px"; c.style.height = innerHeight + "px"; };
  fit(); addEventListener("resize", fit);
  const S = Array.from({length: 70}, () => ({x: Math.random(), y: Math.random(), r: Math.random() * 1.2 + .3, p: Math.random() * 6.28, c: Math.random() < .3 ? "#D8587D" : Math.random() < .5 ? "#7EC8E3" : "#ffffff"}));
  const tick = t => { x.clearRect(0, 0, c.width, c.height); for (const s of S) { x.globalAlpha = .25 + .35 * Math.sin(t / 1400 + s.p) ** 2; x.fillStyle = s.c; x.beginPath(); x.arc(s.x * c.width, s.y * c.height, s.r * dpr, 0, 7); x.fill(); } if (!document.hidden) requestAnimationFrame(tick); };
  requestAnimationFrame(tick); document.addEventListener("visibilitychange", () => { if (!document.hidden) requestAnimationFrame(tick); });
}

// ================================================================= CIRCUIT
function buildRuns() {
  const runs = ((Q.log && Q.log.runs) || []).filter(r => !r.idle && r.steps && r.steps.length);
  if (Q.now && Q.now.started && Q.now.steps && Q.now.steps.length && !runs.some(r => r.started === Q.now.started)) runs.push({...Q.now, live: !Q.now.finished});
  runs.sort((a, b) => a.started < b.started ? -1 : 1);
  Q.runs = runs.slice(-80);
}
// consecutive steps at the same desk merge into one gate
function gatesOf(run) {
  const G = [];
  for (const s of run.steps) {
    const last = G[G.length - 1];
    if (last && last.desk === s.desk) { last.texts.push(s); last.q = last.q && !!s.q; }
    else G.push({desk: s.desk, co: coOf(s.desk), at: s.at || 0, q: !!s.q, texts: [s]});
  }
  return G;
}
function renderScrub() {
  const n = Q.runs.length, el = $("scrub");
  if (!n) { el.innerHTML = '<div class="empty">No runs logged yet. The next agent run writes its log here.</div>'; return; }
  const r = Q.runs[Q.ri], p = n > 1 ? Q.ri / (n - 1) * 100 : 100;
  el.innerHTML = `<div class="ctl"><button id="sPrev" aria-label="Previous run">‹</button>
    <input type="range" id="sRange" min="0" max="${n - 1}" value="${Q.ri}" style="--pct:${p}%" aria-label="Pick a run">
    <button id="sNext" aria-label="Next run">›</button><button class="play" id="sPlay" aria-label="Replay this run">${Q.playing ? "■" : "▶"}</button></div>
    <div class="lab"><span>${dET(Q.runs[0].started)} ${tET(Q.runs[0].started)}</span><span class="p">${dET(r.started)} ${tET(r.started)}${Q.ri === n - 1 ? " · latest" : ""}</span><span>${tET(Q.runs[n - 1].started)}</span></div>
    <div class="chips">${runChips(r)}</div>`;
  $("sRange").oninput = e => { stopPlay(); Q.ri = +e.target.value; Q.gate = null; renderCircuit(); renderScrubLite(); };
  $("sRange").onchange = () => renderScrub();
  $("sPrev").onclick = () => { if (Q.ri > 0) { stopPlay(); Q.ri--; Q.gate = null; renderCircuit(); renderScrub(); } };
  $("sNext").onclick = () => { if (Q.ri < n - 1) { stopPlay(); Q.ri++; Q.gate = null; renderCircuit(); renderScrub(); } };
  $("sPlay").onclick = () => Q.playing ? stopPlay() : play();
}
function renderScrubLite() { const r = Q.runs[Q.ri], s = $("sRange"); if (s) s.style.setProperty("--pct", (Q.runs.length > 1 ? Q.ri / (Q.runs.length - 1) * 100 : 100) + "%"); const l = document.querySelector("#scrub .lab .p"); if (l) l.textContent = `${dET(r.started)} ${tET(r.started)}`; const c = document.querySelector("#scrub .chips"); if (c) c.innerHTML = runChips(r); }
function runChips(r) {
  const G = gatesOf(r), work = G.filter(g => !g.q).length, live = (r.steps.find(s => /games live/.test(s.text)) || {}).text;
  return `<span class="chip"><b>${G.length}</b> gates</span><span class="chip"><b>${work}</b> changed something</span><span class="chip"><b>${(r.secs || 0).toFixed(1)}s</b></span>${live ? `<span class="chip">${esc(live)}</span>` : ""}${r.live ? '<span class="chip" style="color:var(--win)">running now</span>' : ""}`;
}
const GW = 42, RH = 46, X0 = 22;
function renderCircuit() {
  const box = $("circ");
  if (!Q.runs.length) { box.innerHTML = ""; $("gdet").innerHTML = '<span class="hint">Waiting for the first run.</span>'; return; }
  const r = Q.runs[Q.ri], G = gatesOf(r);
  const wires = ORDER.filter(c => G.some(g => g.co === c)).concat([...new Set(G.map(g => g.co))].filter(c => !ORDER.includes(c)));
  const wy = c => 23 + wires.indexOf(c) * RH, W = X0 + G.length * GW + 56, H = wires.length * RH, mx = W - 26;
  $("runtag").textContent = `${r.mode || "run"} · ${tET(r.started)}`;
  let s = `<defs><filter id="gl" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>`;
  for (const c of wires) { const y = wy(c), col = colOf(c);
    s += `<line class="wire" x1="0" y1="${y}" x2="${mx - 16}" y2="${y}" stroke="${col}" stroke-opacity=".28"/>`;
    s += `<line class="wire flow" x1="0" y1="${y}" x2="${mx - 16}" y2="${y}" stroke="${col}" stroke-opacity=".75"/>`; }
  // connectors: data passing from one company's wire to the next gate's wire
  G.forEach((g, i) => { if (!i) return; const p = G[i - 1]; if (p.co === g.co) return; const x = X0 + i * GW + 14, y1 = wy(p.co), y2 = wy(g.co), col = colOf(g.co);
    s += `<line x1="${x}" y1="${y1}" x2="${x}" y2="${y2}" stroke="${col}" stroke-width="1.6" stroke-opacity="${g.q ? .25 : .7}" data-c="${i}"/><circle cx="${x}" cy="${y1}" r="3.6" fill="${col}" fill-opacity="${g.q ? .3 : .9}"/>`; });
  G.forEach((g, i) => { const x = X0 + i * GW, y = wy(g.co), col = colOf(g.co);
    s += `<g class="gate${g.q ? " q" : ""}${Q.gate === i ? " sel" : ""}" data-g="${i}"><rect x="${x}" y="${y - 14}" width="28" height="28" rx="8" stroke="${col}"/><text x="${x + 14}" y="${y + 3.5}" fill="${col}">${esc(codeOf(g.desk))}</text></g>`; });
  // meters: where this run measured something (a company that changed something)
  for (const c of wires) { const did = G.filter(g => g.co === c && !g.q).length, y = wy(c), op = did ? 1 : .3;
    s += `<g class="meter" data-m="${c}" opacity="${op}"><rect x="${mx - 15}" y="${y - 12}" width="30" height="24" rx="6" fill="#120c18" stroke="#ECE6F2" stroke-width="1.3"/>
      <path d="M${mx - 8} ${y + 5} A9 9 0 0 1 ${mx + 8} ${y + 5}" fill="none" stroke="#ECE6F2" stroke-width="1.3"/><line x1="${mx}" y1="${y + 5}" x2="${mx + (did ? 7 : -6)}" y2="${y - 4}" stroke="${did ? "#3ddc97" : "#ECE6F2"}" stroke-width="1.5"/></g>`; }
  s += `<line class="nowl" id="nowl" x1="${W - 50}" y1="2" x2="${W - 50}" y2="${H - 2}" style="display:none"/>`;
  box.innerHTML = `<div class="names">${wires.map(c => `<div style="color:${colOf(c)}">${esc(SHORT[c] || c)}</div>`).join("")}</div>
    <div class="sc" id="csc"><svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${s}</svg></div>`;
  box.querySelectorAll(".gate").forEach(el => el.onclick = () => { stopPlay(); Q.gate = +el.dataset.g; renderCircuit(); });
  box.querySelectorAll(".meter").forEach(el => el.onclick = () => meterTap(el.dataset.m));
  renderGate(G);
  if (Q.gate != null) { const sc = $("csc"), x = X0 + Q.gate * GW; if (x < sc.scrollLeft || x > sc.scrollLeft + sc.clientWidth - 40) sc.scrollLeft = x - 60; }
  else $("csc").scrollLeft = 0;
}
function renderGate(G) {
  const el = $("gdet");
  if (Q.gate == null) { const w = G.filter(g => !g.q).length;
    el.innerHTML = `<div class="k">This run</div><div style="margin-top:4px">${G.length} desks checked in; <b>${w}</b> changed something (bright gates). Dim gates looked and found nothing new. Tap a gate for what it did, or ▶ to replay the run.</div>`; return; }
  const g = G[Q.gate], c = CO[g.co] || {};
  el.innerHTML = `<div class="row"><div><div class="k" style="color:${colOf(g.co)}">${esc(c.name || g.co)} · gate ${Q.gate + 1} of ${G.length}</div><b>${esc(deskTitle(g.desk))}</b></div><span class="pill" style="background:${g.q ? "#ffffff10" : "#3ddc9722"};color:${g.q ? "var(--dim)" : "var(--win)"}">${g.q ? "nothing new" : "changed state"}</span></div>
    ${g.texts.map(t => `<div class="t"><i>+${(t.at || 0).toFixed(1)}s</i><span>${esc(t.text)}</span></div>`).join("")}
    ${DESK[g.desk] && DESK[g.desk].job ? `<div class="hint">${esc(DESK[g.desk].job)}</div>` : ""}`;
}
function meterTap(co) {
  if (co === "trading" || co === "news") { $("meas").scrollIntoView({behavior: "smooth", block: "start"}); return; }
  const G = gatesOf(Q.runs[Q.ri]), i = G.findIndex(g => g.co === co && !g.q); Q.gate = i >= 0 ? i : G.findIndex(g => g.co === co); renderCircuit();
}
function play() {
  const G = gatesOf(Q.runs[Q.ri]); if (!G.length) return; Q.playing = 1; Q.gate = null; renderCircuit(); renderScrub();
  let i = 0; const nl = $("nowl"); if (nl) nl.style.display = "";
  const step = () => {
    if (!Q.playing) return;
    document.querySelectorAll("#circ .gate").forEach(el => { const k = +el.dataset.g; el.classList.toggle("hot", k === i); el.classList.toggle("dim", k > i); });
    document.querySelectorAll("#circ [data-c]").forEach(el => el.style.opacity = +el.dataset.c > i ? .1 : 1);
    const x = X0 + i * GW + 14, l = $("nowl"); if (l) { l.setAttribute("x1", x); l.setAttribute("x2", x); }
    const sc = $("csc"); if (sc && (x > sc.scrollLeft + sc.clientWidth - 50 || x < sc.scrollLeft)) sc.scrollLeft = x - 80;
    Q.gate = i; renderGate(G); Q.gate = null;
    i++; if (i < G.length) Q.playing = setTimeout(step, G[i - 1].q ? 260 : 620); else { Q.playing = setTimeout(() => { stopPlay(); Q.gate = G.length - 1; renderCircuit(); }, 900); }
  };
  step();
}
function stopPlay() { if (Q.playing) { clearTimeout(Q.playing); Q.playing = 0; const b = $("sPlay"); if (b) b.textContent = "▶"; } }

// ---------------------------------------------------------------- tests: what is being changed, before vs after
const uniqLedger = () => { const seen = new Set(), out = []; for (const e of ((Q.ledger && Q.ledger.entries) || []).slice().reverse()) { if (ROUTINE.test(e.what || "") || seen.has(e.what)) continue; seen.add(e.what); out.push(e); } return out; };   // newest first
const ROUTINE = /^(patterns|briefing|agent|sims|research|data|skeptic on shift|skeptic: no holds|daily|refresh|kalshi|dk|lines|odds|run)\b/i;
function renderTests() {
  const el = $("tests"); let h = `<div class="row"><div><div class="k p">Gates being tested</div><b style="font-size:15px">Before vs after, nothing goes live without you</b></div></div>`;
  const ap = (Q.ov && Q.ov.approvals) || [];
  if (ap.length) h += `<div class="test"><span class="pill" style="background:#E8B04A22;color:var(--gold)">${ap.length} waiting on your approval</span>${ap.slice(0, 3).map(a => `<div class="dd" style="margin-top:4px">${esc(a.title || a.what || a.id || "")}</div>`).join("")}</div>`;
  const C = Q.cal;
  if (C && C.shadow && C.shadow.raw && C.shadow.cal) {
    const R = C.shadow.raw, K = C.shadow.cal, per = x => x.n ? (x.units / x.n * 100).toFixed(1) : "0", w = C.w || {};
    const ready = C.ready, tag = ready ? `<span class="pill" style="background:#E8B04A22;color:var(--gold)">ready for your look</span>` : `<span class="pill" style="background:#B9A4E622;color:var(--vio)">shadow</span>`;
    h += `<div class="test"><div class="row"><div class="tt">CB · Calibration (how far to trust the sims vs the market)</div>${tag}</div>
      <div class="diff"><div><span class="k">Before · raw sims</span><b>${R.w}-${R.l}</b>${R.units >= 0 ? "+" : ""}${R.units.toFixed(1)}u · ${per(R)}% per bet</div>
      <div style="border:1px solid ${K.units / Math.max(1, K.n) >= R.units / Math.max(1, R.n) ? "#3ddc9755" : "#ff5d7355"}"><span class="k ${K.units / Math.max(1, K.n) >= R.units / Math.max(1, R.n) ? "g" : "r"}">After · calibrated</span><b>${K.w}-${K.l}</b>${K.units >= 0 ? "+" : ""}${K.units.toFixed(1)}u · ${per(K)}% per bet</div></div>
      <div class="dd" style="margin-top:8px">Shadow only, nothing live uses it yet. Its learned sim weight: spreads <b class="mono">${(w.spread ?? 0).toFixed(2)}</b>, totals <b class="mono">${(w.total ?? 0).toFixed(2)}</b>, moneylines <b class="mono">${(w.ml ?? 0).toFixed(2)}</b> (1 = all sim, 0 = all market). Learned from ${C.games || 0} games.</div></div>`;
  }
  const exps = ((Q.exp && Q.exp.items) || []).filter(x => x.status !== "retired").sort((a, b) => (b.progress ? b.progress.n / (b.progress.of || 1) : 0) - (a.progress ? a.progress.n / (a.progress.of || 1) : 0)).slice(0, 4);
  for (const x of exps) { const P = x.progress || {}, f = P.of ? Math.min(1, P.n / P.of) : 0;
    h += `<div class="test"><div class="row"><div class="tt">${esc(x.title)}</div><span class="pill" style="background:#B9A4E622;color:var(--vio)">${esc(x.status)}</span></div>
      <div class="dd">${esc(P.text || x.gate || "")}</div><div class="prog"><i style="width:${(f * 100).toFixed(0)}%"></i></div></div>`; }
  const cards = Object.values((Q.lab && Q.lab.cards) || {}).filter(c => !["retired", "rejected", "shelved"].includes(c.status)).slice(0, 3);
  for (const c of cards) { const b = c.backtest || {}, bets = b.bets || {};
    h += `<div class="test"><div class="row"><div class="tt">Professor · ${esc((c.card || {}).title || "idea")}</div><span class="pill" style="background:#D8587D22;color:var(--pink)">${esc(c.status)}</span></div>
      <div class="dd">${b.n ? `Backtest on ${b.n} rows: fit gain ${b.gain >= 0 ? "+" : ""}${(b.gain * 100).toFixed(2)}%${bets.n ? `, ${bets.n} bets at ${bets.roi >= 0 ? "+" : ""}${(bets.roi * 100).toFixed(1)}%` : ""}.` : "Waiting for its first backtest."}</div></div>`; }
  const L = uniqLedger().slice(0, 4);
  if (L.length) h += `<div class="k" style="margin-top:12px">Recent changes · scored two weeks later</div>` + L.map(e => {
    const b = e.before || {}, a = e.after;
    return `<div class="test"><div class="tt">${esc(e.what)}</div><div class="dd">${dET(e.at)} · before: book ROI ${((b.book_roi || 0) * 100).toFixed(1)}%, CLV ${((b.book_clv || 0) * 100).toFixed(1)}%${a ? ` → after: ROI ${((a.book_roi || 0) * 100).toFixed(1)}%, CLV ${((a.book_clv || 0) * 100).toFixed(1)}%` : ""} · ${e.verdict ? `<b>${esc(e.verdict)}</b>` : `review ${dET(e.review_at)}`}</div></div>`; }).join("");
  el.innerHTML = h;
}

// ---------------------------------------------------------------- measurements: tonight's bets (tap = wavefunction)
const NUM = /(\d+(?:\.\d+)?)%/;
function probOf(t) {
  let m;
  if ((m = t.match(/gives it (\d+(?:\.\d+)?)%/)) || (m = t.match(/Fair chance across the books: (\d+(?:\.\d+)?)%/))) return {k: "market", p: +m[1] / 100};
  if ((m = t.match(/prices the same side at (\d+(?:\.\d+)?)%/))) return {k: "market2", p: +m[1] / 100};
  if ((m = t.match(/\b(?:over|under|away|home|covers|Covers) in (\d+(?:\.\d+)?)%/)) || (m = t.match(/\bin (\d+(?:\.\d+)?)% of (?:sims|\d|ten)/i)) || (m = t.match(/simulated games[^%]*?(\d+(?:\.\d+)?)%/))) return {k: "sim", p: +m[1] / 100};
  if ((m = t.match(/We priced it at (\d+(?:\.\d+)?)%/)) || (m = t.match(/model (\d+(?:\.\d+)?)%/))) return {k: "model", p: +m[1] / 100};
  if ((m = t.match(/have won about (\d+(?:\.\d+)?)%/))) return {k: "conv", p: +m[1] / 100};
  if ((m = t.match(/Closing (?:fair chance|consensus) (\d+(?:\.\d+)?)%/))) return {k: "close", p: +m[1] / 100};
  if ((m = t.match(/(?:has to win|needed to break even)[^%]*?(\d+(?:\.\d+)?)%/)) || (m = t.match(/(\d+(?:\.\d+)?)% needed to break even/))) return {k: "need", p: +m[1] / 100};
  return null;
}
function modelP(tr) { let m = null, mk = null; for (const s of tr.steps) { const q = probOf(s.t); if (!q) continue; if (q.k === "sim" || q.k === "model") m = q.p; if ((q.k === "market" || q.k === "market2") && mk == null) mk = q.p; } return {m, mk}; }
const stChip = st => st === "won" ? `<span class="pill" style="background:#3ddc9722;color:var(--win)">hit</span>` : st === "lost" ? `<span class="pill" style="background:#ff5d7322;color:var(--loss)">miss</span>` : `<span class="pill" style="background:#B9A4E622;color:var(--vio)">open</span>`;
function renderMeas() {
  const T = (Q.trace && Q.trace.traces) || [], el = $("meas");
  const days = [...new Set(T.filter(t => t.kind === "best").map(t => t.day))].sort().reverse();
  const day = days[0];
  let L = T.filter(t => (t.kind === "best" || t.kind === "yours") && t.day === day);
  const earlier = T.filter(t => t.kind === "best" && days.slice(1, 3).includes(t.day));
  const all = Q.measAll ? L.concat(earlier) : L;
  const row = t => { const {m, mk} = modelP(t), p = m ?? mk;
    return `<div class="mrow" data-id="${esc(t.id)}"><div class="nm">${esc(t.label)}<span>${esc(t.sub || "")}${t.day !== day ? " · " + dET(t.day + "T17:00Z") : ""}</span></div>
      <div><div class="bar"><i style="width:${p != null ? (p * 100).toFixed(0) : 0}%;background:${t.status === "won" ? "var(--win)" : t.status === "lost" ? "var(--loss)" : "linear-gradient(90deg,var(--vio),var(--pink))"}"></i></div><div style="display:flex;justify-content:space-between;margin-top:4px;font:700 10.5px var(--mono);color:var(--dim)"><span>${p != null ? pct(p) : "n/a"}</span>${stChip(t.status)}</div></div>
      <div style="text-align:right;color:var(--pink);font-size:18px">›</div></div>`; };
  el.innerHTML = `<div class="row"><div><div class="k">Measurements · ${day ? dET(day + "T17:00Z") : "tonight"}</div><b style="font-size:15px">Tap a bet to see its wavefunction</b></div></div>
    ${all.length ? all.map(row).join("") : '<div class="empty">No bets traced yet today.</div>'}
    ${earlier.length ? `<button class="more" id="mMore">${Q.measAll ? "Show tonight only" : `Show ${earlier.length} graded from the last two nights`}</button>` : ""}`;
  el.querySelectorAll(".mrow").forEach(r => r.onclick = () => openWave(r.dataset.id));
  const mb = $("mMore"); if (mb) mb.onclick = () => { Q.measAll = !Q.measAll; renderMeas(); };
}

// ================================================================= LATTICE
function windowSteps(w) {
  const R = Q.runs; if (!R.length) return [];
  if (w === "last") return R[R.length - 1].steps;
  if (w === "prev") return R.length > 1 ? R[R.length - 2].steps : [];
  return R.flatMap(r => r.steps);
}
function activity(w) { const A = {}; for (const s of windowSteps(w)) if (!s.q) { const c = coOf(s.desk); A[c] = (A[c] || 0) + 1; } return A; }
function links() {
  const M = {};
  for (const r of (Q.org && Q.org.routes) || []) { if (r.from === r.to || !CO[r.from] || !CO[r.to]) continue; const k = [r.from, r.to].sort().join("|"); (M[k] = M[k] || {a: r.from, b: r.to, docs: new Set(), dir: new Set()}); r.docs.forEach(d => M[k].docs.add(d)); M[k].dir.add(r.from + ">" + r.to); }
  return Object.values(M);
}
function renderLattice() {
  const cos = ORDER.filter(c => CO[c]).concat(Object.keys(CO).filter(c => !ORDER.includes(c)));
  if (!cos.length) { $("lat").innerHTML = '<div class="empty" style="padding:14px">The company map has not been drawn yet.</div>'; return; }
  const A = activity(Q.latW), cx = 180, cy = 180, R = 132, n = cos.length;
  const pos = {}; cos.forEach((c, i) => { const a = i / n * 6.283 - 1.5708; pos[c] = [cx + R * Math.cos(a), cy + R * Math.sin(a)]; });
  const T = (Q.trace && Q.trace.traces) || [], day = [...new Set(T.filter(t => t.kind === "best").map(t => t.day))].sort().pop();
  const picks = T.filter(t => t.kind === "best" && t.day === day), conf = picks.filter(t => /Confident/.test(t.sub || "")).length;
  let s = `<defs><radialGradient id="core"><stop offset="0" stop-color="#fff"/><stop offset=".25" stop-color="#D8587D"/><stop offset="1" stop-color="#D8587D" stop-opacity="0"/></radialGradient>
    <radialGradient id="halo"><stop offset="0" stop-color="#7EC8E3" stop-opacity=".55"/><stop offset="1" stop-color="#7EC8E3" stop-opacity="0"/></radialGradient>
    <filter id="lg" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>
    <g fill="none" stroke="#2c2236"><circle cx="${cx}" cy="${cy}" r="70"/><circle cx="${cx}" cy="${cy}" r="${R}" stroke-dasharray="2 5"/><circle cx="${cx}" cy="${cy}" r="168" stroke-dasharray="1 7"/></g>`;
  const LK = links(); let pulses = 0;
  for (const l of LK) {
    const p = pos[l.a], q = pos[l.b]; if (!p || !q) continue;
    const mx = (p[0] + q[0]) / 2 * .62 + cx * .38, my = (p[1] + q[1]) / 2 * .62 + cy * .38, d = `M${p[0].toFixed(1)},${p[1].toFixed(1)} Q${mx.toFixed(1)},${my.toFixed(1)} ${q[0].toFixed(1)},${q[1].toFixed(1)}`;
    const act = (A[l.a] || 0) && (A[l.b] || 0), sel = Q.node && (l.a === Q.node || l.b === Q.node), w = Math.min(A[l.a] || 0, A[l.b] || 0);
    const col = sel ? "#7EC8E3" : act ? "#D8587D" : "#4a3a58", op = Q.node ? (sel ? .95 : .12) : act ? .75 : .3;
    s += `<path class="lk${act ? " act" : ""}" d="${d}" stroke="${col}" stroke-opacity="${op}" stroke-width="${(sel ? 1.6 : .9) + Math.min(3, Math.log2(1 + w))}"${sel || act ? ' filter="url(#lg)"' : ""}/>`;
    if (act && pulses < 14 && (!Q.node || sel)) { pulses++; const dur = (2.4 + (pulses % 4) * .5).toFixed(1); s += `<circle r="2.6" fill="#fff" filter="url(#lg)"><animateMotion dur="${dur}s" repeatCount="indefinite" path="${d}"/></circle>`; }
  }
  for (const c of cos) { if (!A[c]) continue; const [x, y] = pos[c]; s += `<path d="M${x},${y} L${cx},${cy}" stroke="${colOf(c)}" stroke-opacity="${Q.node && Q.node !== c ? .06 : .22}" stroke-width="1" stroke-dasharray="1 5"/>`; }
  s += `<circle cx="${cx}" cy="${cy}" r="50" fill="url(#core)"><animate attributeName="r" values="46;54;46" dur="4s" repeatCount="indefinite"/></circle>
    <text x="${cx}" y="${cy - 3}" text-anchor="middle" style="font:800 11px Inter,sans-serif;fill:#fff;letter-spacing:.12em">DECISION</text>
    <text x="${cx}" y="${cy + 12}" text-anchor="middle" style="font:700 9.5px 'JetBrains Mono';fill:#fff">${picks.length} picks${conf ? ` · ${conf} Confident` : ""}</text>`;
  for (const c of cos) { const [x, y] = pos[c], col = colOf(c), on = Q.node === c, a = A[c] || 0, lab = SHORT[c] || c, below = y > cy + 10;
    s += `<g class="nd" data-n="${c}">${on ? `<circle cx="${x}" cy="${y}" r="36" fill="url(#halo)"/>` : ""}<circle cx="${x}" cy="${y}" r="24" fill="transparent"/>
      <circle cx="${x}" cy="${y}" r="${on ? 19 : 15 + Math.min(4, a / 6)}" fill="#120c18" stroke="${col}" stroke-width="${on ? 2.6 : 1.5}" stroke-opacity="${a || on ? 1 : .45}"${on || a ? ' filter="url(#lg)"' : ""}/>
      <text x="${x}" y="${y + 3.5}" fill="${col}">${a}</text><text class="nl" x="${x}" y="${below ? y + 32 : y - 24}">${esc(lab)}</text></g>`; }
  $("lat").innerHTML = `<svg viewBox="-12 -12 384 384">${s}</svg><div class="hint" style="padding:0 10px 8px">Each node is a company; the number is how many times its desks changed something in this window. Lit links carry work both ways. Tap a node.</div>`;
  $("lat").querySelectorAll(".nd").forEach(el => el.onclick = () => { Q.node = Q.node === el.dataset.n ? null : el.dataset.n; renderLattice(); renderNode(); });
}
function renderNode() {
  const el = $("node"), c = Q.node && CO[Q.node];
  if (!c) { el.innerHTML = `<div class="k s">Selected node</div><div class="sub" style="margin-top:4px">Tap any company in the lattice to light up everything entangled with it: the documents passing between them, which desks worked, and how this run compares with the one before.</div>`; return; }
  const before = activity("prev")[Q.node] || 0, now = activity("last")[Q.node] || 0, day = activity("day")[Q.node] || 0;
  const LK = links().filter(l => l.a === Q.node || l.b === Q.node), live = (Q.live && Q.live.docs) || {};
  const desks = (c.desks || []).map(d => ({d, last: windowSteps("day").filter(s => s.desk === d && !s.q).pop()}));
  const act = desks.filter(x => x.last), idle = desks.filter(x => !x.last);
  el.style.borderColor = colOf(Q.node) + "88";
  el.innerHTML = `<div class="row"><div><div class="k" style="color:${colOf(Q.node)}">${esc(c.subtitle || "")}</div><b style="font-size:16px">${esc(c.name)}</b></div><span class="pill" style="background:#7EC8E322;color:var(--sky)">entangled with ${LK.length}</span></div>
    <div class="sub" style="margin:6px 0 4px">${esc(c.about || "")}</div>
    <div class="diff"><div><span class="k">Run before</span><b>${before}</b>state changes</div><div style="border:1px solid ${now >= before ? "#3ddc9755" : "#ff5d7355"}"><span class="k ${now >= before ? "g" : "r"}">Last run</span><b>${now}</b>${day} in 36 hours</div></div>
    <div class="k" style="margin-top:12px">Links · what passes between them</div>
    <div class="wt">${LK.map(l => { const o = l.a === Q.node ? l.b : l.a, out = l.dir.has(Q.node + ">" + o), inn = l.dir.has(o + ">" + Q.node), docs = [...l.docs], fresh = docs.map(d => live[d] && live[d].at).filter(Boolean).sort().pop();
      return `<span><b style="color:${colOf(o)}">${out && inn ? "⇄" : out ? "→" : "←"} ${esc(SHORT[o] || o)}</b> <span style="color:var(--dim)">${esc(docs.slice(0, 3).join(", "))}${docs.length > 3 ? ` +${docs.length - 3}` : ""}</span></span><span class="n" style="color:var(--dim)">${fresh ? ago(fresh) : ""}</span>`; }).join("")}</div>
    <div class="k" style="margin-top:12px">Desks · ${act.length} of ${desks.length} worked in 36 hours</div>
    ${act.map(x => `<div class="t" style="display:flex;gap:8px;margin-top:6px;font-size:12.5px"><b class="mono" style="color:${colOf(Q.node)};flex:none">${esc(codeOf(x.d))}</b><span><b>${esc(deskTitle(x.d))}</b><span style="color:var(--dim)"> · ${esc(x.last.text)}</span></span></div>`).join("")}
    ${idle.length ? `<div class="hint">Quiet: ${idle.map(x => esc(deskTitle(x.d))).join(", ")}</div>` : ""}`;
}
function renderRipple() {
  const E = [];
  for (const e of uniqLedger().slice(0, 8)) E.push({at: e.at, co: "ops", who: "Overseer", t: `logged a change: ${e.what}` + (e.verdict ? ` (verdict: ${e.verdict})` : "")});
  for (const x of (Q.exp && Q.exp.items) || []) for (const h of x.history || []) E.push({at: h.at, co: "ops", who: "Overseer", t: `${x.title}: ${h.status}`});
  for (const c of Object.values((Q.lab && Q.lab.cards) || {})) E.push({at: c.added, co: "audit", who: "Professor", t: `${(c.card || {}).title || "idea"}: ${c.status}`});
  for (const b of (Q.org && Q.org.bulletin) || []) E.push({at: b.at + "T12:00:00Z", co: "front", who: b.by, t: b.text});
  E.sort((a, b) => a.at < b.at ? 1 : -1);
  $("ripple").innerHTML = `<div class="k">Ripple log · what moved what</div>` + (E.length ? E.slice(0, 10).map(e => `<div class="rip"><span class="tm">${dET(e.at)}<br>${/T12:00:00Z$/.test(e.at) ? "" : tET(e.at)}</span><span><b style="color:${colOf(e.co)}">${esc(e.who)}</b> ${esc(e.t)}</span></div>`).join("") : '<div class="empty">Nothing logged yet.</div>');
}

// ================================================================= WAVEFUNCTION
const STATK = {pts: "points", reb: "rebounds", ast: "assists", tpm: "threes", pra: "pts+reb+ast", ra: "reb+ast"};
const EVIDENCE = new Set(["boxscore", "research", "matchup", "team", "roster", "foreman", "engine", "conviction", "lineup", "doctor", "film", "travel", "refs", "schedule", "historian", "setter"]);
function normal(mu, sd, lo, hi) { const xs = [], ws = []; for (let v = lo; v <= hi; v += (hi - lo) / 120) { xs.push(v); ws.push(Math.exp(-((v - mu) ** 2) / (2 * sd * sd))); } return {xs, ws}; }
// the outcome space for one bet: tonight's real sim histogram where it exists, a stand-in shape otherwise
function space(tr) {
  const P = tr.id.split("-"), kind = P[P.length - 1], lab = tr.label || "";
  const side = /\bUnder\b/i.test(lab) ? "under" : /\bOver\b/i.test(lab) ? "over" : null, line = +(lab.match(/([+-]?\d+(?:\.\d+)?)(?!.*\d)/) || [])[1];
  const S = (Q.sims && Q.sims.games) || {}, out = {side, line, real: false, unit: STATK[kind] || "", zone: null};
  const fromHist = h => { const ks = Object.keys(h).map(Number).sort((a, b) => a - b); return {xs: ks, ws: ks.map(k => h[k])}; };
  if (tr.kind === "best" && STATK[kind] && isFinite(line)) {
    const pid = P[P.length - 2]; let g = null; for (const id in S) if (S[id].players && S[id].players[pid]) { g = S[id]; break; }
    const pl = g && g.players[pid], h = pl && pl.h && pl.h[kind];
    if (h && tr.day === Q.sims.date) { Object.assign(out, fromHist(h)); out.real = true; }
    else { const mu = Math.max(.5, line), sd = Math.max(1, Math.sqrt(mu) * 1.1); Object.assign(out, normal(mu, sd, 0, mu + sd * 4)); }
    out.zone = side === "under" ? (v => v < line) : (v => v > line); return out;
  }
  if (tr.kind === "best" && (kind === "spread" || kind === "total")) {
    const g = S[P[P.length - 2]];
    if (kind === "total") { out.unit = "total points"; if (g && g.th && tr.day === Q.sims.date) { Object.assign(out, fromHist(g.th)); out.real = true; } else Object.assign(out, normal(line || 220, 17, (line || 220) - 60, (line || 220) + 60)); out.zone = side === "under" ? (v => v < line) : (v => v > line); return out; }
    // spread: the axis is the picked team's winning margin; it covers above -line
    const m = lab.match(/@\s*\w+\s+(\w+)\s+([+-]?\d+(?:\.\d+)?)/), team = m && m[1], sl = m ? +m[2] : line; out.unit = (team || "team") + " margin"; out.line = -sl;
    if (g && g.mh && tr.day === Q.sims.date) { const sign = team && team === g.away ? -1 : 1, h = {}; for (const k in g.mh) h[sign * +k] = g.mh[k]; Object.assign(out, fromHist(h)); out.real = true; }
    else Object.assign(out, normal(-sl, 12, -sl - 45, -sl + 45));
    out.zone = v => v > -sl; out.lineLabel = "covers above " + (-sl); return out;
  }
  // the agent's own props and totals carry a line in the label: same picture, stand-in shape
  if (side && isFinite(line) && line > 0) {
    const wd = (lab.match(/\b(points|rebounds|assists|threes|reb\+ast|pts\+reb\+ast|total)\b/i) || [])[1]; out.unit = wd ? wd.toLowerCase() : "outcome";
    const mu = line, sd = line > 60 ? 16 : Math.max(1, Math.sqrt(mu) * 1.1); Object.assign(out, normal(mu, sd, Math.max(0, mu - sd * 4), mu + sd * 4));
    out.zone = side === "under" ? (v => v < line) : (v => v > line); return out;
  }
  // no line (moneylines, futures): a two-state system, lose on the left, win on the right
  out.unit = "lose ⟷ win"; out.line = 0; Object.assign(out, normal(0, 1, -3, 3)); out.binary = true; out.zone = v => v > 0; return out;
}
// shape the cloud so the chance of the bet's side equals p, and spread it out when little is known yet
function shaped(sp, p, sharp) {
  if (sp.binary) { const ws = sp.xs.map(v => Math.exp(-((v - (v > 0 ? 1.3 : -1.3)) ** 2) / (2 * (.45 + (1 - sharp) * .9) ** 2)) * (v > 0 ? p : 1 - p)); return ws; }
  const n = sp.xs.length, span = sp.xs[n - 1] - sp.xs[0] || 1, base = sp.ws.slice();
  // blur toward a wide shape when sharpness is low
  const bw = (1 - sharp) * span * .22; let ws = base;
  if (bw > 0) { ws = sp.xs.map((x, i) => { let a = 0; for (let j = 0; j < n; j++) a += base[j] * Math.exp(-((sp.xs[j] - x) ** 2) / (2 * bw * bw)); return a; }); }
  // shift along the axis until P(side) = p
  const P = sh => { let a = 0, t = 0; for (let i = 0; i < n; i++) { const w = ws[i]; t += w; if (sp.zone(sp.xs[i] + sh)) a += w; } return t ? a / t : .5; };
  let lo = -span, hi = span; const up = P(span) > P(-span);
  for (let k = 0; k < 40; k++) { const m = (lo + hi) / 2; ((P(m) < p) === up) ? (lo = m) : (hi = m); }
  const sh = (lo + hi) / 2; return {ws, sh};
}
let W = null;
function waveStates(tr) {
  const st = [{p: .5, sharp: 0, i: -1, label: "Before: every outcome possible"}]; let mk = null, model = null, need = null, ev = 0;
  const nEv = tr.steps.filter(s => EVIDENCE.has(s.desk)).length || 1;
  tr.steps.forEach((s, i) => {
    if (s.desk === "settle" || s.desk === "teacher" || s.desk === "coroner" || s.desk === "sportswriter" || s.desk === "audit_score") return;
    const q = probOf(s.t); if (EVIDENCE.has(s.desk)) ev++;
    if (q) { if (q.k === "market" || q.k === "market2") mk = mk ?? q.p; else if (q.k === "sim" || q.k === "model") model = q.p; else if (q.k === "conv" && model == null) model = q.p; else if (q.k === "need") need = q.p; }
    const p = model ?? mk ?? .5, prev = st[st.length - 1];
    st.push({p, sharp: Math.min(1, model != null ? Math.max(ev / nEv, .7) : ev / nEv * .7 + (mk != null ? .2 : 0)), i, mk, model, need: need ?? prev.need});
  });
  return st;
}
function settleOf(tr) {
  const s = tr.steps.find(x => x.desk === "settle"); if (!s || /superposition/.test(s.t)) return null;
  const co = tr.steps.find(x => x.desk === "coroner" && /^(?:Total )?\d/.test(x.t));
  const m = s.t.match(/Final:\s*(\d+(?:\.\d+)?)/) || s.t.match(/with (\d+(?:\.\d+)?)/) || (co && co.t.match(/^(?:Total )?(\d+(?:\.\d+)?)/));
  return {won: tr.status === "won", lost: tr.status === "lost", v: m ? +m[1] : null, t: s.t};
}
function openWave(id) {
  const tr = ((Q.trace && Q.trace.traces) || []).find(t => t.id === id); if (!tr) return;
  const sp = space(tr), states = waveStates(tr), fin = settleOf(tr);
  W = {tr, sp, states, fin, k: states.length - 1, phase: fin ? "after" : "during"};
  history.replaceState(null, "", "#bet=" + encodeURIComponent(id));
  $("sheet").classList.add("on"); drawWave(); $("pane").scrollTop = 0;
}
function closeWave() { $("sheet").classList.remove("on"); W = null; history.replaceState(null, "", "#" + (document.querySelector("#tabs .on") || {dataset: {v: "circuit"}}).dataset.v); }
function drawWave() {
  const {tr, sp, states, fin} = W, cur = W.phase === "before" ? states[0] : states[Math.min(W.k, states.length - 1)];
  const last = states[states.length - 1], edge = last.model != null && last.mk != null ? last.model - last.mk : null;
  const phaseBtn = (v, l) => `<button data-ph="${v}" class="${W.phase === v ? "on" : ""}"${v === "after" && !fin ? ' style="opacity:.45"' : ""}>${l}</button>`;
  const lo = sp.xs[0], hi = sp.xs[sp.xs.length - 1], ticks = sp.binary ? ["lose", "", "win"] : [lo, lo + (hi - lo) / 4, lo + (hi - lo) / 2, lo + 3 * (hi - lo) / 4, hi].map(v => Math.round(v));
  const learn = tr.steps.filter(s => ["teacher", "sportswriter", "coroner", "audit_score"].includes(s.desk));
  const calW = Q.cal && Q.cal.w, mkt = /spread$/.test(tr.id) ? "spread" : /total$/.test(tr.id) ? "total" : tr.kind === "agent" ? "ml" : null;
  $("pane").innerHTML = `<div class="hd"><button class="x" id="wx" aria-label="Close">×</button><div style="flex:1"><div class="k">Wavefunction · ${esc(tr.sub || tr.kind)}</div><div class="ttl">${esc(tr.label)}</div></div></div>
    <div class="seg" style="margin-top:0">${phaseBtn("before", "Before")}${phaseBtn("during", "During")}${phaseBtn("after", "After")}</div>
    <div class="card" style="padding:12px 10px 10px">
      <div class="row" style="padding:0 4px"><div class="k">${W.phase === "after" && fin ? "Collapsed" : W.phase === "before" ? "Superposition" : "Collapsing"} · ${esc(sp.unit)}</div><span class="pill" style="background:${W.phase === "after" && fin ? (fin.won ? "#3ddc9722" : "#ff5d7322") : "#D8587D22"};color:${W.phase === "after" && fin ? (fin.won ? "var(--win)" : "var(--loss)") : "var(--pink)"}">${W.phase === "after" && fin ? (fin.won ? "hit" : fin.lost ? "miss" : "settled") + (fin.v != null ? " · " + fin.v : "") : W.phase === "after" ? "still open" : W.phase === "before" ? "nothing measured yet" : "step " + Math.max(0, W.k) + " of " + (states.length - 1)}</span></div>
      <canvas id="wcv"></canvas>
      <div class="axis">${ticks.map(t => `<span>${t}</span>`).join("")}</div>
      ${W.phase === "during" ? `<input type="range" id="wk" min="0" max="${states.length - 1}" value="${W.k}" style="width:100%;margin-top:8px;accent-color:#D8587D" aria-label="Step through the measurements">` : ""}
      <div class="tiles"><div><span class="k">Model</span><b class="${(cur.p ?? .5) >= .5 ? "g" : "r"}">${pct(cur.p ?? .5)}</b></div><div><span class="k">Price</span><b class="y">${cur.mk != null ? pct(cur.mk) : last.mk != null && W.phase !== "before" ? "…" : "–"}</b></div><div><span class="k">Edge</span><b class="${edge == null ? "" : edge >= 0 ? "g" : "r"}">${W.phase === "before" || edge == null ? "–" : (edge >= 0 ? "+" : "") + (edge * 100).toFixed(1) + "%"}</b></div></div>
      <div class="hint" style="padding:0 2px">${sp.real ? "The cloud is tonight's 10,000 simulated games," : "Tonight's sims aren't kept for this bet, so the cloud is a stand-in shape,"} reshaped at each step to what the model believed then. Green zone: the bet wins.</div>
    </div>
    <div class="card"><div class="k" style="margin-bottom:2px">Measurements, in order · tap one to rewind</div>
      ${tr.steps.map((s, i) => { const q = probOf(s.t), co = coOf(s.desk), col = colOf(co), si = states.findIndex(x => x.i === i), past = W.phase === "after" || (W.phase === "during" && si >= 0 && si <= W.k) || (W.phase === "during" && si < 0 && s.desk !== "settle" && i <= (states[W.k] || {}).i), curr = W.phase === "during" && states[W.k] && states[W.k].i === i;
        return `<div class="op${past ? "" : " fut"}${curr ? " cur" : ""}" data-si="${si}" style="color:${col}"><div class="dot">${esc(codeOf(s.desk))}</div><div class="t"><b>${esc(deskTitle(s.desk))}${s.k ? ` <span class="pill" style="background:${s.k === "for" ? "#3ddc9722" : "#ff5d7322"};color:${s.k === "for" ? "var(--win)" : "var(--loss)"}">${s.k === "for" ? "for" : "against"}${s.tag ? " · " + esc(s.tag) : ""}</span>` : ""}</b>${esc(s.t)}</div>${q ? `<div class="d" style="color:${q.k === "market" || q.k === "market2" ? "var(--gold)" : "var(--text)"}">${pct(q.p)}</div>` : ""}</div>`; }).join("")}</div>
    ${fin || learn.length ? `<div class="card"><div class="k">After · what the model learned</div>
      ${fin ? `<div style="margin-top:6px;font-size:13px">${esc(fin.t)}</div>` : ""}
      ${learn.map(s => `<div class="fb"><span class="g" style="font-size:16px">↺</span><span><b style="color:var(--text)">${esc(deskTitle(s.desk))}:</b> ${esc(s.t)}</span></div>`).join("")}
      ${calW && mkt && calW[mkt] != null ? `<div class="fb"><span class="g" style="font-size:16px">↺</span><span>Calibration now trusts the sims <b class="mono g">${calW[mkt].toFixed(2)}</b> vs the market on ${mkt === "ml" ? "moneylines" : mkt + "s"}; every graded game moves it.</span></div>` : ""}</div>` : ""}`;
  $("wx").onclick = closeWave;
  $("pane").querySelectorAll("[data-ph]").forEach(b => b.onclick = () => { const v = b.dataset.ph; if (v === "after" && !fin) { W.phase = "during"; W.k = states.length - 1; } else { W.phase = v; if (v === "during") W.k = Math.max(1, Math.min(W.k, states.length - 1)); } drawWave(); });
  const wk = $("wk"); if (wk) { wk.oninput = e => { W.k = +e.target.value; waveLite(); }; wk.onchange = () => drawWave(); }
  $("pane").querySelectorAll(".op").forEach(o => o.onclick = () => { const si = +o.dataset.si; if (si >= 0) { W.phase = "during"; W.k = si; drawWave(); } });
  paintCloud(cur);
}
// while the slider moves: repaint the cloud and the tiles only (a full redraw would drop the finger on iPhone)
function waveLite() {
  const st = W.states[W.k], b = document.querySelectorAll("#pane .tiles b"), last = W.states[W.states.length - 1];
  if (b[0]) { b[0].textContent = pct(st.p ?? .5); b[0].className = (st.p ?? .5) >= .5 ? "g" : "r"; }
  if (b[1]) b[1].textContent = st.mk != null ? pct(st.mk) : last.mk != null ? "…" : "–";
  document.querySelectorAll("#pane .op").forEach(o => { const si = +o.dataset.si; o.classList.toggle("fut", !(si >= 0 && si <= W.k)); o.classList.toggle("cur", si === W.k); });
  const tag = document.querySelector("#pane .card .pill"); if (tag) tag.textContent = "step " + W.k + " of " + (W.states.length - 1);
  paintCloud(st);
}
function paintCloud(cur) {
  const cv = $("wcv"), dpr = Math.min(2.5, devicePixelRatio || 1), Wd = cv.clientWidth || 340, Hd = 230; cv.width = Wd * dpr; cv.height = Hd * dpr;
  const x = cv.getContext("2d"); x.scale(dpr, dpr);
  const {sp, fin} = W, n = sp.xs.length, lo = sp.xs[0], hi = sp.xs[n - 1], X = v => 10 + (v - lo) / (hi - lo || 1) * (Wd - 20), base = Hd - 16;
  const after = W.phase === "after" && fin;
  const S = shaped(sp, cur.p ?? .5, W.phase === "before" ? 0 : cur.sharp), ws = Array.isArray(S) ? S : S.ws, sh = Array.isArray(S) ? 0 : S.sh;
  const max = Math.max(...ws) || 1, lx = sp.binary ? X(0) : X(sp.line);
  // win zone
  x.fillStyle = "#3ddc9714"; if (sp.zone(hi)) x.fillRect(lx, 8, Wd - 10 - lx, base - 8); else x.fillRect(10, 8, lx - 10, base - 8);
  // particles (seeded so a step doesn't reshuffle the whole cloud)
  let seed = 11; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  x.globalCompositeOperation = "lighter"; const tot = ws.reduce((a, b) => a + b, 0) || 1, N = 1500;
  for (let i = 0; i < n; i++) {
    const v = sp.xs[i] + sh, cnt = Math.round(ws[i] / tot * N), h = ws[i] / max * (base - 26), win = sp.zone(sp.binary ? sp.xs[i] : v);
    const hit = after && (fin.v != null ? Math.abs(v - fin.v) < Math.max(.5, (hi - lo) / n) : (fin.won ? win : !win));
    for (let k = 0; k < cnt; k++) {
      const px = X(v) + (rnd() - .5) * (Wd / n) * 1.6, py = base - Math.abs(rnd() + rnd() - 1) * h * 1.6 - rnd() * 3;
      x.globalAlpha = after ? (hit ? .9 : .06) : .22 + rnd() * .45; x.fillStyle = after ? (hit ? (fin.won ? "#3ddc97" : "#ff5d73") : "#7EC8E3") : win ? "#D8587D" : "#7EC8E3";
      x.beginPath(); x.arc(px, py, .8 + rnd() * 1.5, 0, 7); x.fill();
    }
  }
  x.globalCompositeOperation = "source-over"; x.globalAlpha = 1;
  // envelope
  x.strokeStyle = after ? "#ffffff33" : "#D8587D"; x.lineWidth = 2.2; x.beginPath();
  for (let i = 0; i < n; i++) { const px = X(sp.xs[i] + sh), py = base - ws[i] / max * (base - 26); i ? x.lineTo(px, py) : x.moveTo(px, py); } x.stroke();
  if (W.phase !== "before" && !after) { const S0 = shaped(sp, .5, 0), w0 = Array.isArray(S0) ? S0 : S0.ws, s0 = Array.isArray(S0) ? 0 : S0.sh, m0 = Math.max(...w0) || 1; x.setLineDash([5, 6]); x.strokeStyle = "#7EC8E388"; x.lineWidth = 1.6; x.beginPath(); for (let i = 0; i < n; i++) { const px = X(sp.xs[i] + s0), py = base - w0[i] / m0 * (base - 26); i ? x.lineTo(px, py) : x.moveTo(px, py); } x.stroke(); x.setLineDash([]); }
  // the line
  x.strokeStyle = "#ffffffcc"; x.lineWidth = 1.6; x.setLineDash([3, 5]); x.beginPath(); x.moveTo(lx, 6); x.lineTo(lx, base + 4); x.stroke(); x.setLineDash([]);
  x.font = "700 10px 'JetBrains Mono', monospace"; x.fillStyle = "#fff"; x.fillText(sp.binary ? "" : sp.lineLabel || "line " + sp.line, Math.min(lx + 5, Wd - 110), 18);
  if (after && fin.v != null) { const fx = X(fin.v); x.strokeStyle = fin.won ? "#3ddc97" : "#ff5d73"; x.lineWidth = 3; x.shadowColor = x.strokeStyle; x.shadowBlur = 14; x.beginPath(); x.moveTo(fx, base); x.lineTo(fx, 22); x.stroke(); x.shadowBlur = 0; x.fillStyle = x.strokeStyle; x.fillText("final " + fin.v, Math.min(fx + 5, Wd - 64), 34); }
  if (W.phase !== "before" && !after) { x.fillStyle = "#7EC8E3"; x.fillText("before", 14, 18); }
}

// ================================================================= load, tabs, live
function go(v) {
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.v === v));
  document.querySelectorAll(".view").forEach(s => s.classList.toggle("on", s.id === "v-" + v));
  if (!/^#bet=/.test(location.hash)) history.replaceState(null, "", "#" + v);
  if (v === "lattice") { renderLattice(); renderNode(); renderRipple(); }
  $("app").scrollTop = 0;
}
document.querySelectorAll("#tabs button").forEach(b => b.onclick = () => go(b.dataset.v));
document.querySelectorAll("#lwin button").forEach(b => b.onclick = () => { document.querySelectorAll("#lwin button").forEach(x => x.classList.toggle("on", x === b)); Q.latW = b.dataset.w; renderLattice(); renderNode(); });
$("sheet").onclick = e => { if (e.target.id === "sheet") closeWave(); };
function setLive() { const r = Q.runs[Q.runs.length - 1]; $("live").innerHTML = `<i></i>${r ? (r.live ? "running now" : "last run " + ago(r.finished || r.started)) : "no runs yet"}`; }
async function load() {
  [Q.org, Q.log, Q.now, Q.trace, Q.sims, Q.cal, Q.exp, Q.lab, Q.ledger, Q.ov, Q.live] = await Promise.all([
    get("city/org.json", null), get("data/city_log.json", {runs: []}), get("data/city_now.json", null), get("data/city_trace.json", {traces: []}),
    get("data/sims.json", {games: {}}), get("data/calibration.json", null), get("data/overseer_experiments.json", null), get("data/professor_lab.json", null),
    get("data/overseer_ledger.json", null), get("data/overseer.json", null), get("data/city_live.json", null)]);
  indexOrg(); buildRuns(); Q.ri = Q.runs.length - 1;
  renderScrub(); renderCircuit(); renderTests(); renderMeas(); setLive();
  const h = decodeURIComponent(location.hash.slice(1));
  if (h === "lattice") go("lattice"); else if (h.startsWith("bet=")) openWave(h.slice(4));
}
// live: a new run shows up on its own; if you were on the latest run you follow it
setInterval(async () => {
  if (document.hidden) return;
  const n = await get("data/city_now.json", null); if (!n || !n.started) return;
  const known = Q.runs.find(r => r.started === n.started);
  if (known && (known.finished === n.finished)) { setLive(); return; }
  const atEnd = Q.ri === Q.runs.length - 1; Q.now = n;
  if (!known) Q.log = await get("data/city_log.json", Q.log); else Object.assign(known, n, {live: !n.finished});
  buildRuns(); if (atEnd && !Q.playing) { Q.ri = Q.runs.length - 1; Q.gate = null; renderCircuit(); renderScrub(); }
  setLive(); if ($("v-lattice").classList.contains("on")) { renderLattice(); renderNode(); }
}, 60000);
stars(); load();
