/* Strength vs weakness: what a player (or a team's offense) is good at, set against how tonight's opponent defends that same thing.
 *
 * Each row gets a label and a direction:
 *   Feast      his strength into their weakness        (helps the Over, strongly)
 *   Clash      his strength into their strength        (leans Under: they take away what he does best)
 *   Open door  his weakness, but they give it up anyway (helps the Over a little)
 *   Shut down  his weakness into their strength        (helps the Under, strongly)
 *   Soft spot / Tough spot   no clear skill either way, just a weak or strong defense
 *   Fast game / Slow game    environment (pace)
 * Colors follow the bet side: green when the row helps your side win, red when it works against it.
 *
 * Used by the player card (index.html), the game page's Matchup tab (games.js) and tools/svw_log.js (tracking), so the
 * rows are computed one way everywhere. Tracked, not applied: nothing here changes a projection or a pick.
 */
(function (root) {
  "use strict";
  const LAB = {"1,1": ["Feast", 2], "1,-1": ["Clash", -1], "-1,1": ["Open door", 1], "-1,-1": ["Shut down", -2],
    "0,1": ["Soft spot", 1], "0,-1": ["Tough spot", -1]};
  const pc = v => v == null ? "–" : Math.round(v * 100) + "%";
  const sg = (v, d) => (v >= 0 ? "+" : "") + (v * 100).toFixed(d || 0) + "%";
  const lvl = (v, cut) => v >= cut ? 1 : v <= -cut ? -1 : 0;
  function row(area, his, opp, hisTxt, oppTxt) {
    if (!opp) return {area, label: "Even", dir: 0, his: hisTxt, opp: oppTxt, h: his, o: opp};
    const [label, dir] = LAB[his + "," + opp];
    return {area, label, dir, his: hisTxt, opp: oppTxt, h: his, o: opp};
  }
  const env = (area, d, up, down, txt) => ({area, label: d > 0 ? up : d < 0 ? down : "Even", dir: d, his: "", opp: txt, env: true, o: d});
  const STATN = {pts: "points", reb: "rebounds", ast: "assists", tpm: "threes"};
  const COMP = {pts: ["pts"], reb: ["reb"], ast: ["ast"], tpm: ["tpm"], pra: ["pts", "reb", "ast"], ra: ["reb", "ast"]};
  const ROLE = {PG: "point guards", SG: "shooting guards", SF: "small forwards", PF: "power forwards", C: "centers"};

  // ---------------------------------------------------------------- a player vs tonight's defense
  // p: card player (game file shape), s: stat, ctx: {tm: team_model.json, peers: players.json players (any shape)}
  function player(p, s, ctx) {
    ctx = ctx || {};
    const rows = [], comps = COMP[s] || [s], tm = ctx.tm, opp = p.opp;
    const L = tm && tm.league, Td = tm && tm.teams && tm.teams[opp], Tm = tm && tm.teams && tm.teams[p.team];
    const Z = tm && tm.zones, zl = Z && Z._league, zd = Z && Z[opp] && Z[opp].def;
    // 1. shot zones (points, threes, PRA): his volume zones vs what this defense gives up there
    if (comps.includes("pts") || s === "tpm") {
      const sh = p.shots;
      if (sh && sh.zones) {
        for (const z of sh.zones) {
          const three = /3/.test(z.z);
          if (s === "tpm" ? !three || z.his < 0.08 : z.his < 0.15) continue;
          const his = lvl(z.his_acc - z.lg_acc, 0.03), o = z.rank <= 8 ? 1 : z.rank >= 23 ? -1 : 0;
          rows.push(row(z.z, his, o, `${pc(z.his)} of his shots, makes ${pc(z.his_acc)} (league ${pc(z.lg_acc)})`,
            `${opp} allows ${sg(z.opp_freq - 1)} attempts there, ${pc(z.opp_acc)} made (#${z.rank} most given up)`));
        }
      } else if (zd && zl) {
        for (const [k, lab] of (s === "tpm" ? [["corner3", "Corner 3"], ["above3", "Above-break 3"]] : [["rim", "Rim"], ["mid", "Mid-range"], ["above3", "Above-break 3"]])) {
          const d = zd[k], l = zl[k]; if (!d || !l) continue;
          const sc = (d[0] / l[0]) * (d[1] / l[1]) - 1;
          if (!lvl(sc, 0.06)) continue;
          rows.push(row(lab, 0, lvl(sc, 0.06), "his zone split isn't in yet", `${opp} allows ${pc(d[0])} of shots there (league ${pc(l[0])}), ${pc(d[1])} made (league ${pc(l[1])})`));
        }
      }
    }
    // 2. each stat: his rate vs players at his position, against what this defense gives his position
    const peers = (ctx.peers || []).filter(x => x.role === p.role && +x.minutes >= 15);
    for (const c of comps) {
      const dv = p.dvp && p.dvp[c]; if (!dv) continue;
      const f = dv[0], rk = dv[1];
      const rate = x => { const pr = x.proj && x.proj[c]; const b = pr == null ? null : Array.isArray(pr) ? pr[1] : pr.base; return b != null && +x.minutes ? b / +x.minutes : null; };
      const mine = rate(p), vals = peers.map(rate).filter(v => v != null).sort((a, b) => a - b);
      let his = 0, hisTxt = "";
      if (mine != null && vals.length >= 8) {
        const pctl = vals.filter(v => v < mine).length / vals.length;
        his = pctl >= 0.7 ? 1 : pctl <= 0.3 ? -1 : 0;
        hisTxt = `${(mine * 36).toFixed(1)} ${STATN[c]} per 36, ${Math.round(pctl * 100)}th percentile of ${ROLE[p.role] || p.role} tonight`;
      }
      rows.push(row(STATN[c][0].toUpperCase() + STATN[c].slice(1), his, lvl(f - 1, 0.04), hisTxt,
        `${opp} gives ${ROLE[p.role] || p.role} ${sg(f - 1)} ${STATN[c]} vs their norm (#${rk} of 30, 1 = gives up most)`));
    }
    // 3. rebounds: the offensive glass
    if ((comps.includes("reb")) && p.pbp && p.pbp.oreb_share != null && Td && L) {
      const o = p.pbp.oreb_share, his = o >= 0.08 ? 1 : o <= 0.03 ? -1 : 0, dr = Td.def.orb / L.orb - 1;
      rows.push(row("Offensive glass", his, lvl(dr, 0.04), `grabs ${pc(o)} of his team's misses when on the floor`,
        `${opp} gives up ${pc(Td.def.orb)} offensive rebounds (league ${pc(L.orb)})`));
    }
    // 4. assists: who his passes go to vs how that shot is defended
    if (comps.includes("ast") && p.pbp && L && Td) {
      const a3 = p.pbp.ast_three, ar = p.pbp.ast_rim;
      if (a3 != null && a3 >= 0.45) rows.push(row("Passes to shooters", 1, lvl((Td.def.tpp - L.tpp) / L.tpp, 0.025), `${pc(a3)} of his assists are threes`,
        `${opp} allows ${pc(Td.def.tpp)} from three (league ${pc(L.tpp)})`));
      if (ar != null && ar >= 0.35 && zd && zl && zd.rim) rows.push(row("Passes at the rim", 1, lvl(zd.rim[1] - zl.rim[1], 0.02), `${pc(ar)} of his assists are at the rim`,
        `${opp} allows ${pc(zd.rim[1])} at the rim (league ${pc(zl.rim[1])})`));
    }
    // 5. free throws for scorers
    if (comps.includes("pts") && Td && L) {
      const d = Td.def.ftr / L.ftr - 1;
      if (Math.abs(d) >= 0.06) rows.push(row("Free throws", 0, lvl(d, 0.06), "", `${opp} sends opponents to the line ${sg(d)} vs the league`));
    }
    // 6. pace
    if (Td && Tm && tm.params) {
      const pace = (Td.pace + Tm.pace) / 2, d = pace - tm.params.pace_mu;
      rows.push(env("Pace", Math.abs(d) >= 1.5 ? Math.sign(d) : 0, "Fast game", "Slow game", `${p.team} ${Tm.pace.toFixed(1)} and ${opp} ${Td.pace.toFixed(1)} possessions (league ${tm.params.pace_mu.toFixed(1)})`));
    }
    return rows;
  }

  // ---------------------------------------------------------------- a team's offense vs the other team's defense
  const FF = [["efg", "Shooting (eFG%)", 1, 0.015], ["tov", "Ball security", -1, 0.04], ["orb", "Offensive rebounding", 1, 0.04],
    ["ftr", "Getting to the line", 1, 0.06], ["tpp", "Three-point %", 1, 0.02], ["tpar", "Three-point volume", 1, 0.05]];
  const SHORT = {efg: "Shooting", tov: "Ball care", orb: "O-boards", ftr: "FTs", tpp: "3P%", tpar: "3PA"};
  function team(tm, off, def) {
    const L = tm.league, O = tm.teams[off], Dd = tm.teams[def], rows = [];
    if (!L || !O || !Dd) return rows;
    for (const [k, lab, sgn, cut] of FF) {
      const or = sgn * (O.off[k] - L[k]) / L[k], dr = sgn * (Dd.def[k] - L[k]) / L[k];
      rows.push(Object.assign(row(lab, lvl(or, cut), lvl(dr, cut),
        k === "tov" ? `${off} turns it over on ${pc(O.off.tov)} of trips (league ${pc(L.tov)})` : `${off} ${pc(O.off[k])} (league ${pc(L[k])})`,
        k === "tov" ? `${def} forces ${pc(Dd.def.tov)}` : `${def} allows ${pc(Dd.def[k])}`), {team: off, def, short: SHORT[k], x: or / cut, y: dr / cut}));
    }
    const Z = tm.zones, zl = Z && Z._league;
    if (Z && Z[off] && Z[def] && zl && zl.rim) {
      const o = Z[off].off.rim, d = Z[def].def.rim, l = zl.rim;
      const or = (o[0] / l[0]) * (o[1] / l[1]) - 1, dr = (d[0] / l[0]) * (d[1] / l[1]) - 1;
      rows.push(Object.assign(row("Rim attack", lvl(or, 0.06), lvl(dr, 0.06), `${off} takes ${pc(o[0])} at the rim, makes ${pc(o[1])}`,
        `${def} allows ${pc(d[0])} there, ${pc(d[1])} made (league ${pc(l[0])}, ${pc(l[1])})`), {team: off, def, short: "Rim", x: or / 0.06, y: dr / 0.06}));
    }
    return rows;
  }
  function pace(tm, a, b) {
    const A = tm.teams[a], B = tm.teams[b]; if (!A || !B || !tm.params) return null;
    const p = (A.pace + B.pace) / 2, d = p - tm.params.pace_mu;
    return env("Pace", Math.abs(d) >= 1.5 ? Math.sign(d) : 0, "Fast game", "Slow game", `${a} ${A.pace.toFixed(1)} and ${b} ${B.pace.toFixed(1)} possessions (league ${tm.params.pace_mu.toFixed(1)})`);
  }

  // helps: +1 green, -1 red, 0 neutral, for a side. side: "Over"/"Under" for props and totals, or a team abbr for a spread.
  function helps(r, side) {
    if (!r.dir) return 0;
    if (side !== "Over" && side !== "Under" && !r.team) return 0;     // pace etc. doesn't pick a spread side
    let d = Math.sign(r.dir);
    if (side === "Under") d = -d;
    else if (side !== "Over" && r.team) d = r.team === side ? d : -d;
    return d;
  }
  function tally(rows, side) {
    let g = 0, rd = 0;
    for (const r of rows) { const h = helps(r, side); if (h > 0) g++; else if (h < 0) rd++; }
    return {gold: g, red: rd, net: rows.reduce((t, r) => t + (Math.sign(helps(r, side)) * Math.abs(r.dir)), 0)};
  }

  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  function html(rows, side, opts) {
    opts = opts || {};
    if (!rows.length) return '<div class="empty">Not enough data on this matchup yet.</div>';
    const t = tally(rows, side);
    const chip = r => { const h = helps(r, side); return `<span class="svw ${h > 0 ? "g" : h < 0 ? "r" : "n"}">${esc(r.label)}</span>`; };
    const head = `<div class="desc" style="margin-bottom:4px"><b class="pos">${t.gold} green</b> · <b class="neg">${t.red} red</b> for the <b style="color:var(--text)">${esc(side)}</b>${opts.note ? " · " + opts.note : ""}</div>`;
    const one = r => `<div class="svwr"><div class="svwh"><span class="t">${r.team ? esc(r.team) + " · " : ""}${esc(r.area)}</span>${chip(r)}</div>
      <div class="desc">${r.his ? esc(r.his) + "<br>" : ""}${esc(r.opp)}</div></div>`;
    const fold = rows.length > 6, live = fold ? rows.filter(r => helps(r, side)) : rows, even = fold ? rows.filter(r => !helps(r, side)) : [];
    return head + live.map(one).join("") + (even.length ? `<details class="svwe"><summary class="desc">${even.length} even or not in play for this side</summary>${even.map(one).join("")}</details>` : "") +
      `<div class="desc" style="margin-top:6px">Green = works for the ${esc(side)}, red = works against it. Feast: his strength into their weakness · Clash: strength into strength · Open door: they give up what he rarely does · Shut down: his weak spot into their strength. Tracked, not used in the projection yet.${opts.track ? " " + opts.track : ""}</div>`;
  }

  // ---------------------------------------------------------------- charts
  const fillOf = h => h > 0 ? "var(--win)" : h < 0 ? "var(--loss)" : "var(--dim)";
  const sideName = side => side === "Over" || side === "Under" ? "the " + side : side + " spread";
  const detail = r => `${r.team ? r.team + " offense · " : ""}${r.area} — ${r.label}|${[r.his, r.opp].filter(Boolean).join(" · ")}`;
  // tap a dot / cell: show its numbers in the box under the chart (no globals needed)
  function tap(el) {
    const box = el.closest(".svwbox"), d = box && box.querySelector(".svwdet"); if (!d) return;
    const [h, b] = (el.getAttribute("data-d") || "").split("|");
    d.innerHTML = `<b>${esc(h)}</b><br>${esc(b)}`;
    box.querySelectorAll(".sel").forEach(x => x.classList.remove("sel")); el.classList.add("sel");
  }
  function meter(net, side) {
    const w = Math.min(50, Math.abs(net) * 6);
    return `<div class="svwm"><div class="svwml"><span>works against</span><b>${net > 0 ? sideName(side).replace(/^the /, "") + " leans +" + net : net < 0 ? "against " + sideName(side).replace(/^the /, "") + " " + net : "no lean"}</b><span>works for</span></div>
      <div class="svwmt"><i class="mid"></i><i class="bar" style="left:${net >= 0 ? 50 : 50 - w}%;width:${w}%;background:${net >= 0 ? "var(--win)" : "var(--loss)"}"></i></div></div>`;
  }
  // Quadrant: across = how good the offense is at it (vs league), up = how much the other defense gives it up.
  // Units are "clear-difference steps" (1 = the cutoff where a label kicks in), so every factor sits on one scale.
  // teams: [away, home]; show: "both" or one team abbr.
  function quad(rows, side, teams, show, extra) {
    const pts = rows.filter(r => r.x != null && (show === "both" || r.team === show));
    const W = 340, H = 300, P = 26, M = 3, cl = v => Math.max(-M, Math.min(M, v));
    const sx = v => W / 2 + cl(v) / M * (W / 2 - P), sy = v => H / 2 - cl(v) / M * (H / 2 - P);
    const zx = sx(1) - sx(0), zy = sy(0) - sy(1);
    let s = `<svg class="svwq" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Quadrant: offense strength across, defense leak up"><title>Strength vs weakness quadrant</title>`;
    s += `<rect x="${W / 2 - zx}" y="${H / 2 - zy}" width="${zx * 2}" height="${zy * 2}" rx="6" class="qz"/>`;
    s += `<line x1="${P}" x2="${W - P}" y1="${H / 2}" y2="${H / 2}" class="qa"/><line y1="${P - 6}" y2="${H - P + 6}" x1="${W / 2}" x2="${W / 2}" class="qa"/>`;
    const corner = (t, sub, x, y, a) => `<text x="${x}" y="${y}" text-anchor="${a}" class="qc">${t}</text><text x="${x}" y="${y + 13}" text-anchor="${a}" class="qs">${sub}</text>`;
    s += corner("Feast", "strength vs weak D", W - 4, 14, "end") + corner("Open door", "weakness, D still leaks", 4, 14, "start")
      + corner("Clash", "strength vs strong D", W - 4, H - 18, "end") + corner("Shut down", "weakness vs strong D", 4, H - 18, "start");
    s += `<text x="${W / 2}" y="${H / 2 + zy + 12}" text-anchor="middle" class="qs">even zone</text>`;
    const order = pts.slice().sort((a, b) => Math.abs(a.dir) - Math.abs(b.dir));       // strong pulls drawn on top
    for (const r of order) {
      const x = sx(r.x), y = sy(r.y), h = helps(r, side), even = !r.dir, sz = even ? 6 : 9, first = r.team === teams[0];
      const at = `data-d="${esc(detail(r))}" onclick="SVW.tap(this)" class="qd${even ? " ev" : ""}" style="fill:${fillOf(h)}"`;
      s += first ? `<circle cx="${x}" cy="${y}" r="${sz}" ${at}/>` : `<rect x="${x - sz}" y="${y - sz}" width="${sz * 2}" height="${sz * 2}" rx="2.5" ${at}/>`;
      const lx = Math.max(4, Math.min(W - 4, x)), an = x < 70 ? "start" : x > W - 70 ? "end" : "middle", ax = an === "start" ? Math.max(4, x - sz) : an === "end" ? Math.min(W - 4, x + sz) : lx;
      if (!even) s += `<text x="${ax}" y="${y - sz - 4}" text-anchor="${an}" class="ql">${show === "both" ? r.team + " " : ""}${esc(r.short)}</text>`;
    }
    s += "</svg>";
    const legend = teams.map((t, i) => `<span>${i ? '<i class="sq"></i>' : '<i class="ci"></i>'}${t} offense vs ${teams[1 - i]} D</span>`).join("");
    return `<div class="svwbox"><div class="svwlg">${legend}${extra || ""}</div><div class="svwlg"><span>→ offense better than league</span><span>↑ defense gives it up</span></div>${s}
      <div class="svwdet">Tap a dot or square for the numbers. Small gray marks sit in the even zone.</div></div>`;
  }
  // Heat grid for a player: one row per check, his skill | their defense | verdict (colored for the side)
  function grid(rows, side) {
    const t = tally(rows, side);
    const HIS = {1: ["Strength", "up"], 0: ["Average", ""], "-1": ["Weak spot", "dn"]}, OPP = {1: ["Gives it up", "up"], 0: ["Average", ""], "-1": ["Takes it away", "dn"]};
    const cells = rows.map(r => {
      const h = helps(r, side), st = Math.abs(r.dir) >= 2 ? "s2" : "s1";
      const hs = r.env ? ["—", ""] : r.h == null || (!r.his && r.h === 0) ? ["—", ""] : HIS[r.h];
      const os = r.env ? [r.o > 0 ? "Fast pace" : r.o < 0 ? "Slow pace" : "Average", ""] : OPP[r.o || 0];
      return `<div class="svwg" data-d="${esc(detail(r))}" onclick="SVW.tap(this)"><span class="a">${esc(r.area)}</span><span class="c ${hs[1]}">${hs[0]}</span><span class="c ${os[1]}">${os[0]}</span>
        <span class="v ${h > 0 ? "g " + st : h < 0 ? "r " + st : "n"}">${esc(r.label)}</span></div>`;
    }).join("");
    return `<div class="svwbox">${meter(t.net, side)}<div class="svwg hd"><span class="a"></span><span class="c">His skill</span><span class="c">Their D</span><span class="v">Verdict</span></div>${cells}
      <div class="svwdet">Tap a row for his number and the defense's number.</div></div>`;
  }

  const api = {player, team, pace, helps, tally, html, quad, grid, meter, tap};
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.SVW = api;
})(typeof window !== "undefined" ? window : this);
