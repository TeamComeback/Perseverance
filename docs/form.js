/* Form ladder: a player's L5 / L10 / L15 / L20 / season side by side, one shape label, and tonight's defense against
 * the defenses he has been facing. Same rules as agent/form.py (which grades them nightly against DraftKings closing
 * lines into data/form_study.json); tests/test_form.py checks the two agree.
 *
 * Colors: green = the trend points toward the bet side, red = it points away, gray = no direction.
 * Gold is only for a model advantage: the study's record for this label leans the bet's way by 2+ standard errors
 * over its base rate. Tracked, not applied: nothing here changes a projection or pick.
 */
(function (root) {
  "use strict";
  const mean = xs => xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0;
  // Direction each label points for the Over (the plain read of the trend, not a proven edge)
  const DIR = {"Role up": 1, "Role down": -1, "Heater": 1, "Slump": -1, "Rising": 1, "Falling": -1, "Steady": 0,
    "Soft-schedule heater": 0, "Tough-schedule slump": 0, "Easier": 1, "Tougher": -1, "Similar": 0};
  const WHAT = {
    "Role up": "his minutes in the last 5 are 4+ above his last 20",
    "Role down": "his minutes in the last 5 are 4+ below his last 20",
    "Heater": "same minutes, but 15%+ more per minute in his last 5 than his last 20",
    "Slump": "same minutes, but 15%+ less per minute in his last 5 than his last 20",
    "Soft-schedule heater": "a per-minute jump that came against defenses giving up 4%+ more than average",
    "Tough-schedule slump": "a per-minute drop that came against defenses giving up 4%+ less than average",
    "Rising": "L5 above L10 above L20, 8%+ end to end",
    "Falling": "L5 below L10 below L20, 8%+ end to end",
    "Steady": "no clear change in minutes, rate or average"};

  // games: newest last, each [minutes, value, oppFactor]; returns {label, sched10} (label null if under 12 games)
  function label(games) {
    if (games.length < 12) return {label: null, sched10: null};
    const w = n => games.slice(-n), mins = n => mean(w(n).map(g => g[0])), avg = n => mean(w(n).map(g => g[1]));
    const rate = n => { const m = w(n).reduce((a, g) => a + g[0], 0); return m ? w(n).reduce((a, g) => a + g[1], 0) / m : 0; };
    const sched = n => mean(w(n).map(g => g[2]));
    const m5 = mins(5), m20 = mins(20), a5 = avg(5), a10 = avg(10), a20 = avg(20), r5 = rate(5), r20 = rate(20);
    const dr = r20 ? r5 / r20 - 1 : 0, s5 = sched(5);
    let lab;
    if (m5 - m20 >= 4) lab = "Role up";
    else if (m5 - m20 <= -4) lab = "Role down";
    else if (a20 >= 1 && dr >= 0.15) lab = s5 >= 1.04 ? "Soft-schedule heater" : "Heater";
    else if (a20 >= 1 && dr <= -0.15) lab = s5 <= 0.96 ? "Tough-schedule slump" : "Slump";
    else if (a20 > 0 && a5 > a10 && a10 > a20 && a5 / a20 - 1 >= 0.08) lab = "Rising";
    else if (a20 > 0 && a5 < a10 && a10 < a20 && a5 / a20 - 1 <= -0.08) lab = "Falling";
    else lab = "Steady";
    return {label: lab, sched10: sched(10)};
  }
  function tonightVs(sched10, f) {
    if (!sched10) return "Similar";
    const d = f / sched10 - 1;
    return d >= 0.05 ? "Easier" : d <= -0.05 ? "Tougher" : "Similar";
  }
  const sgn = (lab, side) => (DIR[lab] || 0) * (side === "Under" ? -1 : 1);

  // study: form_study.json. Is there a proven lean for this label on this side? (pooled across stats, vs the base rate)
  function edge(study, group, lab, side) {
    const g = study && study[group]; if (!g || !g[lab]) return null;
    let O = 0, U = 0; for (const v of Object.values(g)) { O += v.over; U += v.under; }
    const v = g[lab], n = v.over + v.under; if (n < 80 || !(O + U)) return {n, rec: `${v.over}-${v.under}`, z: 0};
    const base = O / (O + U), p = v.over / n, z = (p - base) / Math.sqrt(base * (1 - base) / n);
    const forSide = side === "Under" ? -z : z;
    return {n, rec: `${v.over}-${v.under}`, pct: Math.round(p * 1000) / 10, base: Math.round(base * 1000) / 10, z: forSide};
  }

  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const f1 = x => x == null ? "–" : (Math.round(x * 10) / 10).toFixed(1);
  // rows: newest last, each {min, v, f, season}; line/side for hit rates and colors; tonightF = tonight's opp factor
  function html(rows, line, side, tonightF, study, opp) {
    if (rows.length < 5) return '<div class="empty">Not enough games yet.</div>';
    const cur = Math.max(...rows.map(r => r.season));
    const wins = [["L5", rows.slice(-5)], ["L10", rows.slice(-10)], ["L15", rows.slice(-15)], ["L20", rows.slice(-20)], ["Season", rows.filter(r => r.season === cur)]];
    const hitOf = xs => line == null ? null : xs.filter(r => side === "Under" ? r.v < line : r.v > line).length;
    const body = wins.filter(([, xs]) => xs.length).map(([k, xs]) => {
      const m = mean(xs.map(r => r.min)), a = mean(xs.map(r => r.v)), per36 = m ? a / m * 36 : 0, sc = mean(xs.map(r => r.f)), h = hitOf(xs);
      const hp = h == null ? null : h / xs.length, hc = hp == null ? "" : hp >= 0.6 ? "g" : hp <= 0.4 ? "r" : "";
      const scTxt = Math.abs(sc - 1) < 0.02 ? "avg" : (sc > 1 ? "soft " : "tough ") + (sc > 1 ? "+" : "−") + Math.round(Math.abs(sc - 1) * 100) + "%";
      return `<tr><td class="w">${k}<span>${xs.length}g</span></td><td>${f1(a)}</td><td class="${hc}">${h == null ? "–" : h + "/" + xs.length}</td><td>${f1(m)}</td><td>${f1(per36)}</td><td class="d">${scTxt}</td></tr>`;
    }).join("");
    const L = label(rows.slice(-20).map(r => [r.min, r.v, r.f]));
    const tv = L.label ? tonightVs(L.sched10, tonightF) : null;
    const chip = (lab, group) => {
      const d = sgn(lab, side), e = edge(study, group, lab, side), gold = e && e.z >= 2;
      return `<span class="fl ${gold ? "y" : d > 0 ? "g" : d < 0 ? "r" : "n"}">${gold ? "★ " : ""}${esc(lab === "Easier" || lab === "Tougher" ? lab + " than his L10 defenses" : lab === "Similar" ? "Similar to his L10 defenses" : lab)}</span>`;
    };
    const rec = (lab, group) => { const e = edge(study, group, lab, side); return e && e.n ? `${e.rec} over-under at the close${e.pct != null ? ` (${e.pct}% over vs ${e.base}% for all props)` : ""}` : "not enough graded props yet"; };
    const tvTxt = tv && `${opp} gives up ${Math.round(Math.abs(tonightF - 1) * 100)}% ${tonightF >= 1 ? "more" : "less"} than average; his last 10 opponents averaged ${Math.round(Math.abs(L.sched10 - 1) * 100)}% ${L.sched10 >= 1 ? "more" : "less"}.`;
    return `<table class="fltab"><thead><tr><th></th><th>Avg</th><th>${line == null ? "Hit" : (side === "Under" ? "Under " : "Over ") + line}</th><th>Min</th><th>Per 36</th><th>Opp D</th></tr></thead><tbody>${body}</tbody></table>
      ${L.label ? `<div class="flrow">${chip(L.label, "labels")}${chip(tv, "tonight")}</div>
      <div class="desc"><b>${esc(L.label)}:</b> ${esc(WHAT[L.label])}. Since Nov 5, DraftKings props with this shape went ${rec(L.label, "labels")}.</div>
      <div class="desc" style="margin-top:4px"><b>Tonight:</b> ${esc(tvTxt)} Props in this spot went ${rec(tv, "tonight")}.</div>` : `<div class="desc">Needs 12+ games for a trend label.</div>`}
      <div class="desc" style="margin-top:6px">Green points toward the ${esc(side)}, red away from it. ★ Gold = a model edge: the graded record for this shape leans the ${esc(side)}'s way by 2+ standard errors. Opp D = how much his opponents give up at his position (soft = more). Tracked, not used in the projection yet.</div>`;
  }

  const api = {label, tonightVs, edge, html, DIR};
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.FORM = api;
})(typeof window !== "undefined" ? window : this);
