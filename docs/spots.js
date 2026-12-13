/* The game behind the game (data from agent/spots.py → data/spots.json).
 * Every spot carries two readings (one says it helps the team, the other says it hurts) and the data's verdict from four
 * angles: margin vs expectation (3 seasons), against the closing spread, closing totals, and that team's player props.
 * Colors: team colors for which team a spot leans toward (game page, no bet chosen); on the player card green = points
 * toward the bet side, red = away. Gold ★ only for a proven edge (2+ standard errors at the close, same direction every
 * season). Tracked, not applied.
 */
(function (root) {
  "use strict";
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const pct = (a, b) => a + b ? Math.round(a / (a + b) * 100) + "%" : "–";
  const rec = x => x && x[0] + x[1] ? `${x[0]}-${x[1]} (${pct(x[0], x[1])})` : "no games yet";
  const sg = v => (v > 0 ? "+" : "") + (Math.round(v * 10) / 10).toFixed(1);

  // which way the data points for the team in the spot: +1 helps it, -1 hurts it, 0 no verdict; gold = proven
  function verdict(st) {
    if (!st) return {d: 0, gold: false, word: "No games yet"};
    if (st.proven) return {d: Math.sign(st.ats_z), gold: true, word: "Proven"};
    if (st.lean) return {d: Math.sign(st.ats_z), gold: false, word: "Leans"};
    return {d: 0, gold: false, word: "No edge in the data"};
  }
  function totVerdict(st) {
    if (!st) return 0;
    return st.proven_tot || st.lean_tot ? Math.sign(st.tot_z) : 0;
  }
  function dataLine(st) {
    if (!st) return "Not measured yet.";
    const seas = Object.entries(st.seasons || {}).map(([s, v]) => `${+s - 1}-${String(s).slice(2)} ${sg(v)}`).join(", ");
    return `Margin vs expected ${sg(st.res)} pts (±${st.res_se}, ${st.n} games${seas ? ": " + seas : ""}) · against the spread ${rec(st.ats)} · totals over ${rec(st.tot)}${st.props && st.props[0] + st.props[1] ? ` · that team's props over ${rec(st.props)}` : ""}${st.live && st.live.n ? ` · since launch ${rec(st.live.ats)}` : ""}.`;
  }

  // Game page card. data = spots.json, g = game (home/away/espn_id), COL = {team: color}
  function gameHtml(data, g, COL) {
    const T = data && data.tonight && data.tonight[g.espn_id]; if (!T) return "";
    const A = g.away, H = g.home, S = data.study || {}, R1 = data.read1 || {}, TX = data.text || {};
    let lean = {[A]: 0, [H]: 0}, totLean = 0;
    const row = (team, opp, [k, label]) => {
      const st = S[k], v = verdict(st), c = COL[v.d >= 0 ? team : opp] || "var(--text)", tv = totVerdict(st);
      if (v.d) lean[v.d > 0 ? team : opp] += v.gold ? 2 : 1;
      totLean += tv;
      const reads = TX[k] || ["", "", ""], helps = R1[k] || 1;
      const rA = reads[1], rB = reads[2], dataSide = v.d === 0 ? null : (v.d === helps ? rA : rB);
      const tag = v.d ? `<span class="spt${v.gold ? " y" : ""}" style="${v.gold ? "" : `color:${c};border-color:${c}66;background:${c}22`}">${v.gold ? "★ " : ""}${v.word} ${esc(v.d > 0 ? team : opp)}</span>`
        : `<span class="spt n">No edge yet</span>`;
      return `<div class="spr"><div class="spl"><b>${esc(label)}</b>${tag}</div>
        <div class="desc"><span class="spq">${esc(rA)}</span> <i>or</i> <span class="spq">${esc(rB)}</span>${dataSide ? ` · <b style="color:var(--text)">the data sides with "${esc(dataSide.toLowerCase())}"</b>` : ""}${tv ? ` · totals ${st.proven_tot ? "proven" : "lean"} ${tv > 0 ? "over" : "under"}${st.proven_tot ? "" : " (watch)"}` : ""}</div>
        <div class="desc spd">${esc(dataLine(st))}</div></div>`;
    };
    const sec = (team, opp, side) => `<div class="svh"><b style="color:${COL[team] || "var(--text)"}">${esc(team)}</b><span>${T[side].length ? T[side].length + " spot" + (T[side].length > 1 ? "s" : "") : "no special spot"}</span></div>${T[side].map(x => row(team, opp, x)).join("")}`;
    const body = sec(A, H, "away") + sec(H, A, "home");
    const lead = lean[A] === lean[H] ? null : lean[A] > lean[H] ? A : H;
    return `<h2>The game behind the game</h2><div class="card spg">
      <div class="desc">Where each team is in its schedule, streaks and standings. Every spot has two readings; the data (3 seasons of games, DraftKings closing lines since Nov 2025, and player props) says which one has held up, if either.</div>
      <div class="svv" style="margin:8px 0"><b style="font-size:16px;color:${lead ? COL[lead] : "var(--text)"}">${lead ? "Spots lean " + esc(lead) : "No team gets an edge from its spots"}</b>${totLean ? `<span class="desc"> · totals lean ${totLean > 0 ? "over" : "under"}</span>` : ""}</div>
      ${body}
      <div class="desc" style="margin-top:8px">Team color = the team the data leans toward. <b class="gold">★ Gold</b> only for a proven edge: 2+ standard errors against the closing spread and the same direction every season. Tracked, not used in the projection yet.</div></div>`;
  }

  // Player card: his team's spots tonight plus his own (first game back, new team), colored for the bet side via props
  function playerHtml(data, p, side) {
    if (!data) return "";
    const T = (data.tonight || {})[p.game];
    const mine = T ? (T[p.home ? "home" : "away"] || []) : [];
    const own = (data.players || {})[p.pid] || [];
    if (!mine.length && !own.length) return `<div class="desc" style="margin-top:8px"><b>Spots tonight:</b> nothing special for ${esc(p.team)}.</div>`;
    const S = data.study || {}, PS = data.players_study || {};
    const chip = ([k, label], own) => {
      const st = own ? PS[k] : S[k], pr = st && st.props, n = pr ? pr[0] + pr[1] : 0;
      const z = n ? ((pr[0] / n) - 0.494) / Math.sqrt(0.494 * 0.506 / n) : 0;
      const d = n >= 80 && Math.abs(z) >= 1.5 ? Math.sign(z) * (side === "Under" ? -1 : 1) : 0, gold = d > 0 && n >= 80 && Math.abs(z) >= 2.5;
      return `<span class="fl ${gold ? "y" : d > 0 ? "g" : d < 0 ? "r" : "n"}" title="${esc(n ? "props over " + rec(pr) : "no props measured yet")}">${gold ? "★ " : ""}${esc(label)}</span>`;
    };
    const recs = [...own.map(x => [x, true]), ...mine.map(x => [x, false])].map(([x, o]) => { const st = o ? PS[x[0]] : S[x[0]];
      return `${esc(x[1])}: props over ${rec(st && st.props)}${o && st && st.min_delta != null ? `, minutes ${sg(st.min_delta)} vs his norm` : ""}`; }).join(" · ");
    return `<div class="lbl" style="margin-top:10px">Spots tonight</div><div class="flrow">${own.map(x => chip(x, true)).join("")}${mine.map(x => chip(x, false)).join("")}</div>
      <div class="desc">${recs}. Green/red only when props in that spot leaned 1.5+ standard errors over 80+ props.</div>`;
  }

  const api = {gameHtml, playerHtml, verdict};
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.SPOTS = api;
})(typeof window !== "undefined" ? window : this);
