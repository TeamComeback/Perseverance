// livewave.js (Dec 9 2026): the live wavefunction, shared by the Quantum page and the live bet cards.
// Mirrors agent/orion.py exactly, so a card, the wavefunction and Orion's alerts always show the same chance:
//   player prop  final = what he has now + the rest, a negative binomial sized by tonight's pregame sims (mean, spread,
//                minutes), the minutes left in the game, how much he has played so far, foul trouble and garbage time
//   total/spread final total / home margin ~ Normal(score now + the pregame script x time left, 17 / 12 x sqrt(time left))
// Free: ESPN's live box score (every 30 s while a page is open). History: Orion's snapshots (orion_live.json, every
// couple of minutes from the agent) merged with the ones this phone took while the page was open.
"use strict";
const LW = (() => {
  const SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba";
  const C = {};                                   // url -> {at, p}
  const fetchJ = (u, ttl) => { const c = C[u]; if (c && Date.now() - c.at < ttl) return c.p;
    const p = fetch(u + (u.includes("?") ? "&" : "?") + "_=" + Date.now(), {cache: "no-store"}).then(r => r.ok ? r.json() : null).catch(() => null); C[u] = {at: Date.now(), p}; return p; };
  const STATS = ["pts", "reb", "ast", "tpm", "pra", "ra"];
  const STATN = {pts: "points", reb: "rebounds", ast: "assists", tpm: "threes", pra: "pts+reb+ast", ra: "reb+ast"};
  const MKT = {player_points: "pts", player_rebounds: "reb", player_assists: "ast", player_threes: "tpm", player_points_rebounds_assists: "pra", player_rebounds_assists: "ra"};
  const phi = x => 0.5 * (1 + erf(x / Math.SQRT2));
  function erf(x) { const t = 1 / (1 + 0.3275911 * Math.abs(x)), y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x); return x >= 0 ? y : -y; }
  function iphi(p) {                               // inverse normal (Acklam)
    if (p <= 0) return -8; if (p >= 1) return 8;
    const a = [-39.6968302866538, 220.946098424521, -275.928510446969, 138.357751867269, -30.6647980661472, 2.50662827745924],
      b = [-54.4760987982241, 161.585836858041, -155.698979859887, 66.8013118877197, -13.2806815528857],
      c = [-0.00778489400243029, -0.322396458041136, -2.40075827716184, -2.54973253934373, 4.37466414146497, 2.93816398269878],
      d = [0.00778469570904146, 0.32246712907004, 2.445134137143, 3.75440866190742], pl = 0.02425;
    if (p < pl) { const q = Math.sqrt(-2 * Math.log(p)); return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1); }
    if (p > 1 - pl) { const q = Math.sqrt(-2 * Math.log(1 - p)); return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1); }
    const q = p - 0.5, r = q * q; return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
  }

  // ---------------------------------------------------------------- the model (agent/orion.py)
  function remFrac(period, clock) { if (period <= 0) return 1; if (period > 4) return Math.max(0, clock) / 2880; const el = (period - 1) * 720 + (720 - Math.max(0, clock)); return Math.max(0, (2880 - el) / 2880); }
  function pmf(mean, disp, kmax) {                // negative binomial (Poisson when disp ~ 1), P(0..kmax)
    const out = new Array(kmax + 1).fill(0);
    if (mean <= 1e-9) { out[0] = 1; return out; }
    if (disp <= 1.02) { let p = Math.exp(-mean); for (let i = 0; i <= kmax; i++) { out[i] = p; p *= mean / (i + 1); } return out; }
    const r = mean / (disp - 1), q = r / (r + mean); let p = Math.pow(q, r);
    for (let i = 0; i <= kmax; i++) { out[i] = p; p *= (i + r) / (i + 1) * (1 - q); }
    return out;
  }
  function preOf(sp, stat) { const s = sp && sp.s && sp.s[stat]; if (!s) return null; const mean = s[0], sd = s.length >= 10 && s[9] > s[1] ? (s[9] - s[1]) / 2.563 : Math.sqrt(Math.max(mean, .1)); return {mean, sd: Math.max(.4, sd), min: sp.min || 24, hist: sp.h && sp.h[stat]}; }
  function preGame(G) { const v = (G && G.vegas) || {}, a = (G && G.avg) || {};
    return {mar: v.spread_home != null ? -v.spread_home : (typeof G.margin === "number" ? G.margin : (a.home || 110) - (a.away || 110)), tot: v.total || ((a.home || 110) + (a.away || 110))}; }
  function playerLive(pre, cur, mp, period, clock, pf = 0, margin = 0) {
    const m0 = Math.max(1, pre.min || 24), mu = Math.max(.05, pre.mean || .1), tl = remFrac(period, clock), e = 1 - tl;
    let r = 1; if (m0 * e > 4) r = Math.min(1.4, Math.max(.5, mp / (m0 * e)));
    if (pf >= 5 && tl > .08) r *= .7; else if (pf >= 4 && period <= 3) r *= .85;
    if (period >= 4 && Math.abs(margin) >= 20) r *= .55;
    let ml = m0 * tl * r; if (period > 4) ml = Math.min(ml, 5 * tl * 2880 / 300);
    const w = mp / (mp + 20), rate = (1 - w) * (mu / m0) + w * (mp > 0 ? cur / mp : mu / m0);
    return {lam: Math.max(0, rate * ml), disp: Math.max(1, Math.min(4, pre.sd * pre.sd / mu)), ml, cur, tl, mp};
  }
  function finalDist(st) { const kmax = Math.max(6, Math.ceil(st.lam + 6 * Math.sqrt(st.lam * st.disp + 1))), w = pmf(st.lam, st.disp, kmax); return {xs: w.map((_, i) => st.cur + i), ws: w}; }
  function pOver(st, line) { const need = Math.floor(line - st.cur) + 1; if (need <= 0) return 1; const w = pmf(st.lam, st.disp, need - 1); return Math.max(0, Math.min(1, 1 - w.reduce((a, b) => a + b, 0))); }
  function gameLive(pre, hs, as, period, clock) { const tl = Math.max(.005, remFrac(period, clock)); return {mar: hs - as + pre.mar * tl, mar_sd: 12 * Math.sqrt(tl), tot: hs + as + pre.tot * tl, tot_sd: 17 * Math.sqrt(tl), tl}; }
  function normDist(mu, sd, lo, hi, n = 140) { const xs = [], ws = []; for (let i = 0; i <= n; i++) { const x = lo + (hi - lo) * i / n; xs.push(x); ws.push(Math.exp(-((x - mu) ** 2) / (2 * sd * sd))); } return {xs, ws}; }

  // ---------------------------------------------------------------- data
  const sims = () => fetchJ("data/sims.json", 300000);
  const orionLive = () => fetchJ("data/orion_live.json", 60000);
  async function box(eid) {
    const d = await fetchJ(`${SITE}/summary?event=${eid}`, 25000); if (!d || !d.header) return null;
    const comp = d.header.competitions[0], st = comp.status, side = {}, out = {state: st.type.state, period: st.period || 0, detail: st.type.shortDetail || "", players: {}, eid};
    const clk = String(st.displayClock || "0"); out.clock = clk.includes(":") ? +clk.split(":")[0] * 60 + +clk.split(":")[1] : +clk || 0;
    for (const c of comp.competitors) { side[String((c.team || {}).id)] = c.homeAway; out[c.homeAway] = (c.team || {}).abbreviation; out[c.homeAway + "Name"] = (c.team || {}).displayName; out[c.homeAway === "home" ? "hs" : "as"] = +c.score || 0; }
    for (const t of ((d.boxscore || {}).players || [])) { const s = side[String((t.team || {}).id)];
      for (const g of (t.statistics || [])) { const L = g.labels || [];
        for (const a of (g.athletes || [])) { if (a.didNotPlay || !a.stats || !a.stats.length) continue; const v = k => { const i = L.indexOf(k); return i < 0 ? 0 : parseFloat(String(a.stats[i]).split("-")[0]) || 0; };
          const r = {min: v("MIN"), pts: v("PTS"), reb: v("REB"), ast: v("AST"), tpm: v("3PT"), pf: v("PF"), team: s, name: a.athlete.shortName || a.athlete.displayName}; r.pra = r.pts + r.reb + r.ast; r.ra = r.reb + r.ast; out.players[String(a.athlete.id)] = r; } } }
    return out;
  }
  async function findGame(leg) {                   // ESPN event for a game leg without an espn_id
    if (leg.espn_id) return String(leg.espn_id);
    const d = new Date(leg.commence || Date.now()), ds = new Intl.DateTimeFormat("en-CA", {timeZone: "America/New_York"}).format(d).replace(/-/g, "");
    const sb = await fetchJ(`${SITE}/scoreboard?dates=${ds}`, 60000); if (!sb) return null;
    const txt = [leg.home, leg.away, leg.outcome].filter(Boolean).join(" ").toLowerCase();
    const e = (sb.events || []).find(e => e.competitions[0].competitors.every(c => { const t = c.team || {}; return [t.abbreviation, t.displayName, t.name, t.shortDisplayName].filter(Boolean).some(n => txt.includes(String(n).toLowerCase())); }))
      || (sb.events || []).find(e => e.competitions[0].competitors.some(c => { const t = c.team || {}; return [t.displayName, t.name].filter(Boolean).some(n => txt.includes(String(n).toLowerCase())); }));
    return e ? e.id : null;
  }
  const statOf = l => l.stat && STATS.includes(l.stat) ? l.stat : MKT[l.market] || null;
  const sideOf = l => /^under/i.test(l.side || l.outcome || "") ? "under" : /^over/i.test(l.side || l.outcome || "") ? "over" : null;

  // One NBA leg, live (or pregame): {kind, p, line, side, stat, cur, dist {xs, ws}, zone(v), state, detail, box, pre, unit, team, eid, G}
  async function leg(l) {
    if (l.sport && l.sport !== "basketball_nba") return null;
    const stat = statOf(l), S = await sims(), mk = String(l.market || "");
    const eid = await findGame(l); if (!eid) return null;
    const G = ((S && S.games) || {})[eid] || null, bx = await box(eid);
    const state = bx ? bx.state : "pre", period = bx ? bx.period : 0, clock = bx ? bx.clock : 720;
    if (stat) {
      const pid = String(l.player_id || ""), sp = G && G.players && G.players[pid], line = +l.point, side = sideOf(l) || "over";
      let pre = preOf(sp, stat);
      if (!pre) pre = {mean: Math.max(.5, line), sd: Math.max(1, Math.sqrt(Math.max(line, .5)) * 1.1), min: 30};    // no sims for this game: a stand-in centred on the line
      const b = bx && bx.players[pid], cur = b ? b[stat] : 0, mp = b ? b.min : 0;
      const marg = bx ? (b && b.team === "away" ? bx.as - bx.hs : bx.hs - bx.as) : 0;
      const st = state === "pre" || !bx ? playerLive(pre, 0, 0, 0, 720) : playerLive(pre, cur, mp, period, clock, b ? b.pf : 0, marg);
      let dist = finalDist(st);
      if (state === "post") dist = {xs: [cur], ws: [1]};
      const po = state === "post" ? (cur > line ? 1 : 0) : pOver(st, line);
      return {kind: "prop", stat, unit: STATN[stat], p: side === "over" ? po : 1 - po, line, side, cur, mp, ml: st.ml, dist, zone: v => side === "over" ? v > line : v < line,
              state, detail: bx ? bx.detail : "", box: bx, pre, real: !!sp, pid, eid, G, name: (b && b.name) || (sp && sp.name) || l.player || ""};
    }
    if (mk === "totals" || mk === "spreads" || /total$|spread$/.test(mk)) {
      if (!bx) return null;
      const pre = preGame(G || {}), g = gameLive(pre, state === "pre" ? 0 : bx.hs, state === "pre" ? 0 : bx.as, state === "pre" ? 0 : period, state === "pre" ? 720 : clock);
      if (mk.includes("total")) { const side = sideOf(l) || "over", line = +l.point, cur = bx.hs + bx.as;
        const p = state === "post" ? ((side === "over" ? cur > line : cur < line) ? 1 : 0) : (side === "over" ? 1 - phi((line - g.tot) / g.tot_sd) : phi((line - g.tot) / g.tot_sd));
        const dist = state === "post" ? {xs: [cur], ws: [1]} : normDist(g.tot, g.tot_sd, g.tot - 4 * g.tot_sd, g.tot + 4 * g.tot_sd);
        return {kind: "total", unit: "total points", p, line, side, cur: state === "pre" ? 0 : cur, dist, zone: v => side === "over" ? v > line : v < line, state, detail: bx.detail, box: bx, pre, eid, G, gl: g}; }
      const t = String(l.outcome || l.team || "").toLowerCase(), home = [bx.home, bx.homeName].filter(Boolean).some(n => t.includes(String(n).toLowerCase()) || String(n).toLowerCase().includes(t.split(" ")[0]));
      const sl = l.point != null ? +l.point : +(String(l.outcome || "").match(/[+-]\d+(\.\d+)?/) || [0])[0], mu = home ? g.mar : -g.mar, cur = home ? bx.hs - bx.as : bx.as - bx.hs;
      const p = state === "post" ? (cur + sl > 0 ? 1 : 0) : phi((mu + sl) / g.mar_sd), lo = mu - 4 * g.mar_sd, hi = mu + 4 * g.mar_sd;
      return {kind: "spread", unit: (home ? bx.home : bx.away) + " margin", team: home ? bx.home : bx.away, p, line: -sl, side: "cover", cur: state === "pre" ? 0 : cur,
              dist: state === "post" ? {xs: [cur], ws: [1]} : normDist(mu, g.mar_sd, lo, hi), zone: v => v > -sl, state, detail: bx.detail, box: bx, pre, eid, G, gl: g};
    }
    return null;
  }

  // Same-game legs move together: tonight's sim correlations (margin, total, players' pts/reb/ast) through a Gaussian copula.
  function combined(Ls, legs) {
    const ok = Ls.filter(Boolean); if (!ok.length) return null;
    if (ok.some(x => x.p === 0)) return 0;
    const byGame = {}; ok.forEach((x, i) => (byGame[x.eid] = byGame[x.eid] || []).push({x, l: legs[Ls.indexOf(x)]}));
    let P = 1, corr = false;
    for (const eid in byGame) {
      const L = byGame[eid], G = L[0].x.G, cols = G && G.corr && G.corr.cols;
      if (L.length < 2 || !cols) { L.forEach(({x}) => P *= x.p); continue; }
      const key = ({x}) => x.kind === "spread" ? "margin" : x.kind === "total" ? "total" : `${x.pid}|${x.stat}`;
      const idx = L.map(o => cols.indexOf(key(o))), n = L.length, M = [];
      for (let i = 0; i < n; i++) { M.push([]); for (let j = 0; j < n; j++) M[i].push(i === j ? 1 : idx[i] < 0 || idx[j] < 0 ? 0 : triAt(G.corr.tri, idx[i], idx[j], cols.length)); }
      const ch = chol(M); if (!ch) { L.forEach(({x}) => P *= x.p); continue; }
      corr = true;
      // high = the leg wins when its variable is high (over, home cover)
      const hi = L.map(({x}) => x.kind === "spread" ? x.team === (x.box && x.box.home) : x.side !== "under");
      let win = 0, N = 4000, seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647, gz = () => Math.sqrt(-2 * Math.log(rnd() + 1e-12)) * Math.cos(6.2831853 * rnd());
      const cut = L.map(({x}, i) => hi[i] ? iphi(1 - x.p) : iphi(x.p));
      for (let k = 0; k < N; k++) { const z = Array.from({length: n}, gz), y = ch.map(r => r.reduce((a, v, j) => a + v * z[j], 0));
        if (y.every((v, i) => hi[i] ? v > cut[i] : v < cut[i])) win++; }
      P *= win / N;
    }
    return {p: P, corr};
  }
  function triAt(tri, i, j, n) { if (i === j) return 1; const a = Math.max(i, j), b = Math.min(i, j); const k = a * (a - 1) / 2 + b; return tri[k] ?? 0; }
  function chol(A) { const n = A.length, L = A.map(() => new Array(n).fill(0));
    for (let i = 0; i < n; i++) for (let j = 0; j <= i; j++) { let s = A[i][j]; for (let k = 0; k < j; k++) s -= L[i][k] * L[j][k]; if (i === j) { if (s <= 1e-9) return null; L[i][j] = Math.sqrt(s); } else L[i][j] = s / L[j][j]; }
    return L; }

  // ---------------------------------------------------------------- history: Orion's snapshots + this phone's
  const HK = "lw-hist-v1";
  function hLoad() { try { return JSON.parse(localStorage.getItem(HK) || "{}"); } catch (e) { return {}; } }
  function record(key, p, x) {                     // at most one point a minute per bet
    try { const H = hLoad(), a = H[key] || (H[key] = []), t = new Date().toISOString().slice(0, 16), row = [t, +p.toFixed(4), x.period || 0, Math.round(x.clock || 0), x.cur ?? null];
      if (a.length && a[a.length - 1][0] === t) a[a.length - 1] = row; else a.push(row);
      H[key] = a.slice(-240); const cut = new Date(Date.now() - 3 * 864e5).toISOString(); for (const k in H) if (!H[k].length || H[k][H[k].length - 1][0] < cut) delete H[k];
      localStorage.setItem(HK, JSON.stringify(H)); } catch (e) {}
  }
  async function history(key, orionKey) {          // [[iso, p, period, clock, cur]] oldest first
    const O = await orionLive(), rows = [];
    for (const r of ((O && O.bets) || {})[orionKey] || []) rows.push([r[0], r[1], r[2], r[3], r[6] ?? null]);
    for (const r of hLoad()[key] || []) rows.push(r);
    rows.sort((a, b) => a[0] < b[0] ? -1 : 1);
    return rows.filter((r, i) => !i || r[0] !== rows[i - 1][0]);
  }

  // ---------------------------------------------------------------- drawing
  function mini(cv, x, hist) {
    const dpr = Math.min(2.5, devicePixelRatio || 1), W = cv.clientWidth || 300, H = cv.clientHeight || 70; cv.width = W * dpr; cv.height = H * dpr;
    const c = cv.getContext("2d"); c.scale(dpr, dpr);
    const {xs, ws} = x.dist, n = xs.length; if (!n) return;
    let lo = Math.min(xs[0], x.line - 1), hi = Math.max(xs[n - 1], x.line + 1); if (n === 1) { lo = Math.min(lo, xs[0] - 3); hi = Math.max(hi, xs[0] + 3); }
    const X = v => 6 + (v - lo) / (hi - lo || 1) * (W - 12), base = H - 8, mx = Math.max(...ws) || 1;
    const lx = X(x.line); c.fillStyle = "#3ddc9718"; if (x.zone(hi)) c.fillRect(lx, 4, W - 6 - lx, base - 4); else c.fillRect(6, 4, lx - 6, base - 4);
    let seed = 3; const r = () => (seed = seed * 16807 % 2147483647) / 2147483647, tot = ws.reduce((a, b) => a + b, 0) || 1;
    c.globalCompositeOperation = "lighter";
    for (let i = 0; i < n; i++) { const cnt = Math.round(ws[i] / tot * 420), h = ws[i] / mx * (base - 10), win = x.zone(xs[i]), bw = Math.max(2, (W - 12) / Math.max(n, 12));
      for (let k = 0; k < cnt; k++) { c.globalAlpha = .3 + r() * .5; c.fillStyle = x.state === "post" ? (win ? "#3ddc97" : "#ff5d73") : win ? "#D8587D" : "#7EC8E3"; c.beginPath(); c.arc(X(xs[i]) + (r() - .5) * bw, base - Math.abs(r() + r() - 1) * h * 1.5, .7 + r() * 1.2, 0, 7); c.fill(); } }
    c.globalCompositeOperation = "source-over"; c.globalAlpha = 1;
    c.strokeStyle = "#ffffffaa"; c.setLineDash([3, 4]); c.beginPath(); c.moveTo(lx, 2); c.lineTo(lx, base + 3); c.stroke(); c.setLineDash([]);
    if (x.kind === "prop" && x.state !== "pre") { const cx = X(x.cur); c.strokeStyle = "#E8B04A"; c.lineWidth = 2; c.beginPath(); c.moveTo(cx, base + 3); c.lineTo(cx, base - 10); c.stroke(); }
  }
  function spark(hist, w = 120, h = 28) {
    if (!hist || hist.length < 2) return "";
    const ps = hist.map(r => r[1]), pts = ps.map((p, i) => `${(i / (ps.length - 1) * w).toFixed(1)},${(h - 2 - p * (h - 4)).toFixed(1)}`).join(" "), last = ps[ps.length - 1];
    return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" style="display:block"><line x1="0" x2="${w}" y1="${h / 2}" y2="${h / 2}" stroke="#ffffff22" stroke-dasharray="2 3"/><polyline points="${pts}" fill="none" stroke="${last >= .5 ? "#3ddc97" : "#ff5d73"}" stroke-width="1.8"/><circle cx="${w}" cy="${(h - 2 - last * (h - 4)).toFixed(1)}" r="2.6" fill="#fff"/></svg>`;
  }
  // a small static cloud as SVG (bet cards re-render every 30 s, so no canvas to keep alive)
  function miniSvg(x, w = 300, h = 64) {
    const {xs, ws} = x.dist, n = xs.length; if (!n) return "";
    let lo = Math.min(xs[0], x.line - 1), hi = Math.max(xs[n - 1], x.line + 1); if (n === 1) { lo = Math.min(lo, xs[0] - 3); hi = Math.max(hi, xs[0] + 3); }
    const X = v => 4 + (v - lo) / (hi - lo || 1) * (w - 8), base = h - 6, mx = Math.max(...ws) || 1, tot = ws.reduce((a, b) => a + b, 0) || 1, lx = X(x.line);
    let seed = 5; const r = () => (seed = seed * 16807 % 2147483647) / 2147483647; let dots = "";
    const bw = Math.max(2, (w - 8) / Math.max(n, 14));
    for (let i = 0; i < n; i++) { const cnt = Math.round(ws[i] / tot * 260), hh = ws[i] / mx * (base - 8), win = x.zone(xs[i]);
      const col = x.state === "post" ? (win ? "#3ddc97" : "#ff5d73") : win ? "#D8587D" : "#7EC8E3";
      for (let k = 0; k < cnt; k++) dots += `<circle cx="${(X(xs[i]) + (r() - .5) * bw).toFixed(1)}" cy="${(base - Math.abs(r() + r() - 1) * hh * 1.5).toFixed(1)}" r="${(.8 + r()).toFixed(1)}" fill="${col}" fill-opacity="${(.35 + r() * .5).toFixed(2)}"/>`; }
    const zone = x.zone(hi) ? `<rect x="${lx}" y="2" width="${w - 4 - lx}" height="${base - 2}" fill="#3ddc97" fill-opacity=".09"/>` : `<rect x="4" y="2" width="${lx - 4}" height="${base - 2}" fill="#3ddc97" fill-opacity=".09"/>`;
    const cur = x.kind === "prop" && x.state === "in" ? `<line x1="${X(x.cur)}" x2="${X(x.cur)}" y1="${base + 3}" y2="${base - 12}" stroke="#E8B04A" stroke-width="2"/>` : "";
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" preserveAspectRatio="none" style="display:block">${zone}${dots}<line x1="${lx}" x2="${lx}" y1="1" y2="${base + 3}" stroke="#fff" stroke-opacity=".7" stroke-dasharray="3 4"/>${cur}</svg>`;
  }
  return {miniSvg, remFrac, pmf, preOf, preGame, playerLive, finalDist, pOver, gameLive, normDist, phi, iphi, box, sims, orionLive, findGame, leg, combined, record, history, mini, spark, STATN, statOf, sideOf};
})();
if (typeof module !== "undefined") module.exports = LW;
