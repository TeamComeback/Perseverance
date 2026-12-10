// Strength vs weakness tracking: log tonight's gold/red balance for every player prop on the slate, then grade past days
// against DraftKings results (dk_recent.json). Writes docs/data/svw_track.json. Tracked only: no projection or pick reads it.
//   node tools/svw_log.js
const fs = require("fs"), path = require("path");
const DATA = process.env.PERSEVERANCE_DATA ? path.join(process.env.PERSEVERANCE_DATA) : path.join(__dirname, "..", "docs", "data");
const SVW = require(path.join(__dirname, "..", "docs", "svw.js"));
const rd = (f, d) => { try { return JSON.parse(fs.readFileSync(path.join(DATA, f), "utf8")); } catch (e) { return d; } };
const pj = rd("players.json", null), tm = rd("team_model.json", null), dk = rd("dk_recent.json", {});
const out = rd("svw_track.json", null) || {since: null, log: {}, record: {}};
const STATS = ["pts", "reb", "ast", "tpm", "pra", "ra"];
if (pj && pj.date && tm) {
  const peers = Object.values(pj.players || {}), day = {};
  for (const g of pj.games || []) {
    if (g.state !== "pre") continue;
    const gf = rd(path.join("games", g.espn_id + ".json"), null); if (!gf || !gf.players) continue;
    for (const p of Object.values(gf.players)) {
      if (p.out === true || p.out === "True") continue;
      for (const s of STATS) {
        if (!p.proj || !p.proj[s]) continue;
        const t = SVW.tally(SVW.player(p, s, {tm, peers}), "Over");
        day[p.pid + "|" + s] = t.gold - t.red;
      }
    }
  }
  if (Object.keys(day).length) { out.log[pj.date] = Object.assign(out.log[pj.date] || {}, day); out.since = out.since || pj.date; }
}
// grade: the side with more gold (by 1, by 2+) against the DraftKings result for that player, stat and date
const rec = {gold1: [0, 0], gold2: [0, 0], by_stat: {}};
for (const [date, m] of Object.entries(out.log)) for (const [k, net] of Object.entries(m)) {
  if (!net) continue;
  const r = (dk[k] || []).find(x => x[0] === date); if (!r || (r[6] !== "over" && r[6] !== "under")) continue;
  const won = (net > 0) === (r[6] === "over") ? 0 : 1, b = Math.abs(net) >= 2 ? "gold2" : "gold1";
  rec[b][won]++;
  const st = k.split("|")[1]; (rec.by_stat[st] = rec.by_stat[st] || [0, 0])[won]++;
}
out.record = rec;
const keep = Object.keys(out.log).sort().slice(-60); out.log = Object.fromEntries(keep.map(d => [d, out.log[d]]));
fs.writeFileSync(path.join(DATA, "svw_track.json"), JSON.stringify(out));
console.log(`[svw] logged ${pj && out.log[pj.date] ? Object.keys(out.log[pj.date]).length : 0} props today; graded 2+: ${rec.gold2.join("-")}, 1: ${rec.gold1.join("-")}`);
