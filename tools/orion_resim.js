// Orion's live re-sim (Dec 14 2026, shadow): run the dashboard's possession engine (docs/sim.js) for the REST of every
// live game, from the live score, clock and each player's minutes so far. Fouled-out players sit. The final for each
// player = what he has now + the simulated rest. Input on stdin: {games: [{eid, period, clock, home, away,
// players: {pid: {min, pts, reb, ast, tpm, pf}}}], n}. Output (last line): {games: {eid: {pid: {stat: {final: count}}}}}.
const fs = require("fs"), path = require("path");
const ROOT = path.resolve(__dirname, "..");
const DATA = process.env.PERSEVERANCE_DATA || path.join(ROOT, "docs", "data");
global.window = global; global.RENDER = {}; global.D = {};
eval(fs.readFileSync(path.join(ROOT, "docs", "sim.js"), "utf8"));
const E = window.simEngine;
const read = (f, d) => { try { return JSON.parse(fs.readFileSync(path.join(DATA, f), "utf8")); } catch (e) { return d; } };
const inp = JSON.parse(fs.readFileSync(0, "utf8") || "{}");
const N = Math.max(100, Math.min(5000, +inp.n || 1000));
const pj = read("players.json", {});
D.players = pj;
const out = {games: {}, n: N, ms: {}};
for (const L of inp.games || []) {
  const t0 = Date.now();
  try {
    const g = (pj.games || []).find(x => String(x.espn_id) === String(L.eid));
    const gf = read(`games/${L.eid}.json`, null);
    if (!g || !gf) continue;
    E.setSeed(parseInt(L.eid, 10) % 2147483647);
    const P = E.calibrate(E.prep(g, gf), 2, 250);
    for (const s of ["home", "away"]) P.teams[s].players = P.teams[s].players.filter(p => !(L.players[p.pid] && (L.players[p.pid].pf || 0) >= 6));
    const secs = {}; for (const pid in L.players) secs[pid] = (L.players[pid].min || 0) * 60;
    const start = {period: L.period, clock: L.clock, home: L.home, away: L.away, secs};
    const H = {};
    for (const s of ["home", "away"]) P.teams[s].players.forEach(p => { H[p.pid] = {pts: {}, reb: {}, ast: {}, tpm: {}, pra: {}, ra: {}}; });
    for (let i = 0; i < N; i++) {
      const r = E.simGame(P, false, start);
      for (const pid in H) {
        const b = r.box[pid] || {pts: 0, reb: 0, ast: 0, tpm: 0}, c = L.players[pid] || {};
        const f = {pts: (c.pts || 0) + b.pts, reb: (c.reb || 0) + b.reb, ast: (c.ast || 0) + b.ast, tpm: (c.tpm || 0) + b.tpm};
        f.pra = f.pts + f.reb + f.ast; f.ra = f.reb + f.ast;
        for (const k in f) H[pid][k][f[k]] = (H[pid][k][f[k]] || 0) + 1;
      }
    }
    out.games[L.eid] = H;
  } catch (e) { out.err = (out.err || "") + L.eid + ": " + e.message + "; "; }
  out.ms[L.eid] = Date.now() - t0;
}
console.log(JSON.stringify(out));
