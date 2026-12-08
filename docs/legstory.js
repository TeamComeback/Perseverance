/* Leg stories: the after-the-game analysis for ONE settled leg (a player prop, a spread, a total, a team total or a moneyline).
 *
 * Every line is computed from that leg's own player / team / side / line, using ESPN's play-by-play and box score
 * (plus what the model said before the game, when the bet has it). Nothing here is a template that fits every prop in the
 * game: if two legs in the same game share an analysis line, that is a bug (tools/check.js tests it).
 *
 * One file, two users: the page loads it as a script (window.LegStory) so bets you log yourself get the same
 * analysis, and the agent calls it with `node docs/legstory.js` (JSON on stdin, JSON on stdout).
 */
(function (root) {
  "use strict";
  const num = x => { const v = parseFloat(x); return isFinite(v) ? v : 0; };
  const r1 = x => Math.round(x * 10) / 10;
  const g = x => String(r1(x));
  const pct = (a, b) => b > 0 ? Math.round(a / b * 100) : 0;
  const nm = s => String(s || "").toLowerCase().replace(/[^a-z]/g, "");
  const ord = n => n + (["th", "st", "nd", "rd"][(n % 100 >> 3 ^ 1) && n % 10 < 4 ? n % 10 : 0]);
  const pad = n => String(n).padStart(2, "0");
  const STAT_NAME = {pts: "points", reb: "rebounds", ast: "assists", tpm: "threes", pra: "points + rebounds + assists", ra: "rebounds + assists"};
  const COMP = {pts: ["pts"], reb: ["reb"], ast: ["ast"], tpm: ["tpm"], pra: ["pts", "reb", "ast"], ra: ["reb", "ast"]};
  const AB = {pts: "pts", reb: "reb", ast: "ast", tpm: "threes"};

  function clockSec(c) {
    c = String(c == null ? "" : c);
    const m = /^(\d+):(\d+(?:\.\d+)?)/.exec(c);
    if (m) return +m[1] * 60 + parseFloat(m[2]);
    const v = parseFloat(c); return isFinite(v) ? v : 0;
  }
  const clockTxt = c => { c = String(c == null ? "" : c); if (c.includes(":")) return c; const v = parseFloat(c); return isFinite(v) ? `0:${pad(Math.floor(v))}` : c; };
  const perName = p => p <= 4 ? "Q" + p : p === 5 ? "OT" : (p - 4) + "OT";
  const elapsed = (per, clk) => per <= 4 ? (per - 1) * 720 + (720 - clockSec(clk)) : 2880 + (per - 5) * 300 + (300 - clockSec(clk));
  const mmss = s => `${Math.floor(s / 60)}:${pad(Math.round(s % 60) % 60)}`;
  const mins = s => g(s / 60);

  // ------------------------------------------------------------------ parse the ESPN summary
  function parse(sum) {
    const comp = sum.header.competitions[0], teams = {};
    for (const c of comp.competitors) {
      const t = c.team;
      teams[t.id] = {id: t.id, abbr: t.abbreviation, name: t.displayName, home: c.homeAway === "home", score: num(c.score),
        ls: (c.linescores || []).map(x => num(x.displayValue != null ? x.displayValue : x.value))};
    }
    const home = Object.values(teams).find(t => t.home), away = Object.values(teams).find(t => !t.home);
    const nper = Math.max(home.ls.length, away.ls.length, 4);
    const end = nper > 4 ? 2880 + (nper - 4) * 300 : 2880;
    const plays = [];
    for (const p of sum.plays || []) {
      const per = (p.period && p.period.number) || 0, clk = p.clock && p.clock.displayValue;
      if (!per) continue;
      plays.push({t: elapsed(per, clk), per, clk: clockTxt(clk), txt: p.text || "", ty: String((p.type && p.type.text) || "").toLowerCase().replace(/\s+/g, " "),
        team: p.team && p.team.id, pids: (p.participants || []).map(x => x.athlete && x.athlete.id), score: !!p.scoringPlay, shoot: !!p.shootingPlay,
        pa: p.pointsAttempted || 0, sv: p.scoreValue || 0, h: p.homeScore, a: p.awayScore});
    }
    const rows = {};
    for (const tm of (sum.boxscore && sum.boxscore.players) || []) {
      for (const grp of tm.statistics || []) {
        const L = grp.labels || [];
        for (const a of grp.athletes || []) {
          const r = {id: a.athlete.id, name: a.athlete.displayName, team: tm.team.id, abbr: tm.team.abbreviation, starter: !!a.starter, dnp: !!a.didNotPlay, reason: a.reason || ""};
          L.forEach((k, i) => r[k] = a.stats && a.stats[i]);
          const pair = s => { const m = /^(\d+)-(\d+)/.exec(s || ""); return m ? [+m[1], +m[2]] : [0, 0]; };
          const fg = pair(r.FG), tp = pair(r["3PT"]), ft = pair(r.FT);
          Object.assign(r, {min: num(r.MIN), pts: num(r.PTS), reb: num(r.REB), ast: num(r.AST), tov: num(r.TO), pf: num(r.PF), oreb: num(r.OREB), dreb: num(r.DREB),
            fgm: fg[0], fga: fg[1], tpm: tp[0], tpa: tp[1], ftm: ft[0], fta: ft[1], stl: num(r.STL), blk: num(r.BLK)});
          rows[r.id] = r;
        }
      }
    }
    const tstat = {};
    for (const t of (sum.boxscore && sum.boxscore.teams) || []) {
      const o = {}; for (const s of t.statistics || []) o[s.name] = s.displayValue;
      tstat[t.team.id] = o;
    }
    const G = {teams, home, away, plays, rows, end, nper, tstat, sum};
    G.series = plays.filter(p => p.h != null && p.a != null);
    return G;
  }

  const lbl = p => `${p.clk} ${perName(p.per)}`;
  const scoreTxt = (G, p) => `${G.away.abbr} ${p.a}-${p.h} ${G.home.abbr}`;
  function marginAt(G, t, teamId) {            // margin from teamId's side at elapsed time t
    let m = 0;
    for (const p of G.series) { if (p.t > t) break; m = (p.h - p.a) * (teamId === G.home.id ? 1 : -1); }
    return m;
  }

  // on-floor intervals from the substitution log (first name enters, second leaves) and the starters flag
  function intervals(G, pid) {
    const r = G.rows[pid], ev = [];
    for (const p of G.plays) {
      if (p.ty !== "substitution") continue;
      if (p.pids[0] === pid) ev.push([p.t, 1]); else if (p.pids[1] === pid) ev.push([p.t, 0]);
    }
    ev.sort((a, b) => a[0] - b[0]);
    const out = []; let cur = r && r.starter ? 0 : null;
    for (const [t, on] of ev) {
      if (on && cur == null) cur = t;
      else if (!on && cur != null) { out.push([cur, t]); cur = null; }
    }
    if (cur != null) out.push([cur, G.end]);
    return out;
  }
  const onFloor = (iv, t) => iv.some(([a, b]) => t >= a && t <= b);
  const ivTotal = iv => iv.reduce((s, [a, b]) => s + (b - a), 0);

  // everything one player did, in order
  function flow(G, pid) {
    const r = {pts: 0, reb: 0, ast: 0, tpm: 0, tpa: 0, fga: 0, fgm: 0, fta: 0, ftm: 0, tov: 0, pf: 0, oreb: 0, dreb: 0, per: {}, shots: [], fouls: [], assistedBy: {}, assistsTo: {}, trace: []};
    const Q = n => r.per[n] || (r.per[n] = {pts: 0, reb: 0, ast: 0, tpm: 0, fga: 0, fgm: 0});
    for (const p of G.plays) {
      if (!p.pids.includes(pid)) continue;
      const actor = p.pids[0] === pid, q = Q(p.per), ty = p.ty, tx = p.txt.toLowerCase();
      let hit = false;
      if (p.shoot && actor && ty.includes("free throw")) {
        r.fta++; if (p.score) { r.ftm++; r.pts += p.sv; q.pts += p.sv; hit = true; }
      } else if (p.shoot && actor) {
        const three = p.pa === 3, dist = (/(\d+)-foot/.exec(p.txt) || [])[1];
        r.fga++; q.fga++; if (three) r.tpa++;
        r.shots.push({t: p.t, per: p.per, made: p.score, three, rim: /layup|dunk|putback|tip|hook|finger roll/.test(ty + " " + tx), dist: dist ? +dist : null, p});
        if (p.score) {
          r.fgm++; q.fgm++; r.pts += p.sv; q.pts += p.sv; hit = true;
          if (three) { r.tpm++; q.tpm++; }
          if (p.pids[1] && /assist/.test(tx)) r.assistedBy[p.pids[1]] = (r.assistedBy[p.pids[1]] || 0) + 1;
        }
      } else if (p.score && !actor && p.pids[1] === pid && /assist/.test(tx)) {
        r.ast++; q.ast++; hit = true; r.assistsTo[p.pids[0]] = (r.assistsTo[p.pids[0]] || 0) + 1;
      } else if (ty.includes("rebound") && actor) {
        r.reb++; q.reb++; hit = true; if (ty.includes("offensive")) r.oreb++; else r.dreb++;
      } else if (ty.includes("turnover") && actor) {
        r.tov++;
      } else if (ty.includes("foul") && !ty.includes("turnover") && !ty.includes("technical") && actor) {
        r.pf++; r.fouls.push({n: r.pf, t: p.t, p});
      }
      if (hit) r.trace.push({t: p.t, p, pts: r.pts, reb: r.reb, ast: r.ast, tpm: r.tpm});
    }
    return r;
  }

  const comps = (stat, o) => (COMP[stat] || [stat]).reduce((s, k) => s + (o[k] || 0), 0);
  const findRow = (G, leg) => {
    if (leg.player_id && G.rows[leg.player_id]) return G.rows[leg.player_id];
    const n = nm(leg.player); return Object.values(G.rows).find(r => nm(r.name) === n) || null;
  };

  // ------------------------------------------------------------------ minutes
  function minutesStory(G, row, iv, fl, projMin) {
    const out = {lines: [], cause: "normal", delta: null};
    const min = row.min, tm = row.team, mine = G.teams[tm].abbr;
    const derived = ivTotal(iv) / 60, ok = iv.length && Math.abs(derived - min) <= 3.2;
    const pm = projMin || null;
    if (pm) out.delta = (min - pm) / pm;
    const notes = [];
    let cause = "normal";
    if (ok) {
      const sits = [];
      for (let i = 0; i < iv.length - 1; i++) { const a = iv[i][1], b = iv[i + 1][0]; if (b - a >= 150) sits.push({a, b}); }
      const tail = iv[iv.length - 1][1] < G.end - 45 ? {a: iv[iv.length - 1][1], b: G.end} : null;
      if (tail) sits.push(tail);
      const foulAt = t => { const f = fl.fouls.filter(x => x.t <= t + 120).slice(-1)[0]; return f && f.t >= t - 120 ? f : null; };
      for (const s of sits.slice(0, 3)) {
        const mg = marginAt(G, s.a, tm), left = G.end - s.a, endTxt = s === tail;
        const startP = G.plays.find(p => p.t >= s.a) || {per: 1, clk: "12:00"};
        const when = `${clockTxt(startP.clk)} ${perName(startP.per)}`;
        const f = foulAt(s.a), foulsThen = fl.fouls.filter(x => x.t <= s.a).length;
        if (endTxt && Math.abs(mg) >= 15 && left >= 200) {
          notes.push(`sat for good at ${when} with ${mine} ${mg > 0 ? "up" : "down"} ${Math.abs(mg)} — the last ${mmss(left)} of garbage time`); cause = cause === "normal" ? "blowout" : cause;
        } else if (f && f.n >= 3 && (f.p.per <= 2 || f.n >= 4)) {
          notes.push(`${ord(f.n)} foul at ${lbl(f.p)} sent him to the bench for ${mins(s.b - s.a)} min`); cause = "foul";
        } else if (endTxt && foulsThen >= 6) {
          notes.push(`fouled out at ${when}`); cause = "foul";
        } else if (endTxt) {
          notes.push(`left at ${when} and never came back with the game ${Math.abs(mg) <= 12 ? "still close (" + Math.abs(mg) + ")" : "at " + Math.abs(mg)} — the feed doesn't say why (injury, ejection or the coach), ${foulsThen} fouls`); cause = cause === "normal" ? "early-exit" : cause;
        } else if (s.b - s.a >= 360) {
          notes.push(`rested ${mins(s.b - s.a)} min from ${when} (score ${Math.abs(mg) <= 6 ? "close" : mg > 0 ? "up " + mg : "down " + Math.abs(mg)})`);
        }
      }
      if (!notes.length && row.starter === false && min < 12) notes.push("a bench role with short, early-game minutes");
    }
    const lead = pm ? `Played ${g(min)} minutes against ${g(pm)} projected${out.delta <= -0.2 ? " (a cut of " + Math.round(-out.delta * 100) + "%)" : out.delta >= 0.2 ? " (" + Math.round(out.delta * 100) + "% more)" : ""}` : `Played ${g(min)} minutes`;
    if (notes.length) out.lines.push({k: "Minutes", t: `${lead}: ${notes.join("; ")}.`});
    else if (pm && Math.abs(out.delta) >= 0.2) {
      out.lines.push({k: "Minutes", t: `${lead}. ${ok ? "No blowout, foul or early-exit pattern shows in the substitution log, so this was the coach's rotation." : "The substitution log didn't add up, so the reason isn't clear."}`});
      cause = out.delta < 0 ? "rotation-cut" : "rotation-extra";
    } else if (pm) out.lines.push({k: "Minutes", t: `${lead} — right on the projection, so minutes aren't the story.`});
    else out.lines.push({k: "Minutes", t: `${lead}${row.starter ? " as a starter" : " off the bench"}.`});
    out.cause = (out.delta != null && out.delta > 0.2 && cause === "normal") ? "rotation-extra" : cause;
    return out;
  }

  // ------------------------------------------------------------------ team context while he is on / off the floor
  function onOff(G, row, iv) {
    const tm = row.team, o = {onAtt: 0, onMade: 0, offAtt: 0, offMade: 0, onUnast: 0, onReb: 0, onChances: 0, tmReb: {}, tmFga: 0};
    for (const p of G.plays) {
      const on = onFloor(iv, p.t);
      if (p.shoot && !p.ty.includes("free throw") && p.team === tm && p.pids[0] !== row.id) {
        if (on) { o.onAtt++; if (p.score) { o.onMade++; if (!/assist/i.test(p.txt)) o.onUnast++; } } else { o.offAtt++; if (p.score) o.offMade++; }
      }
      if (p.shoot && !p.ty.includes("free throw") && p.team === tm && on) o.tmFga++;
      if (p.ty.includes("rebound") && on) {
        o.onChances++;
        if (p.team === tm && p.pids[0] && p.pids[0] !== row.id) o.tmReb[p.pids[0]] = (o.tmReb[p.pids[0]] || 0) + 1;
      }
    }
    return o;
  }
  const top = (map, G) => Object.entries(map).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([id, n]) => ({n, name: ((G.rows[id] || {}).name || "a teammate")}));
  const last = n => { const w = String(n || "").replace(/[.,]/g, "").split(" ").filter(x => !/^(jr|sr|ii|iii|iv)$/i.test(x)); return w.slice(-1)[0] || ""; };
  const shortName = n => { const s = String(n || "").split(" "); return s.length > 1 ? s[0][0] + ". " + s.slice(1).join(" ") : n; };

  // ------------------------------------------------------------------ prop story
  function propStory(G, leg, ctx) {
    const lines = [], stat = leg.stat, line = leg.point, over = leg.side === "Over", name = leg.player || "He";
    const row = findRow(G, leg), model = leg.model && typeof leg.model === "object" ? leg.model : null;
    const tmAbbr = row ? G.teams[row.team].abbr : "";
    if (!row || row.dnp || (row.min === 0 && !row.pts && !row.reb && !row.ast)) {
      const mates = row ? Object.values(G.rows).filter(r => r.team === row.team && !r.dnp && r.starter).map(r => shortName(r.name)) : [];
      const why = row && row.reason ? ` ESPN's reason: ${row.reason}.` : "";
      lines.push({k: "Role", t: `${name} didn't play, so the bet is voided.${why}${mates.length ? " " + tmAbbr + " started " + mates.join(", ") + "." : ""}`});
      return {lines, verdict: {label: "Didn't play", cause: "dnp"}};
    }
    const fl = flow(G, row.id), iv = intervals(G, row.id), v = comps(stat, row);
    const diff = over ? v - line : line - v, hit = diff > 0;
    const parts = COMP[stat] || [stat], unit = STAT_NAME[stat] || stat;
    const q = n => { const o = fl.per[n] || {}; return parts.reduce((s, k) => s + (o[k] || 0), 0); };
    const nper = G.nper, qs = [];
    for (let i = 1; i <= nper; i++) qs.push(q(i));
    const half = (qs[0] || 0) + (qs[1] || 0), qTxt = qs.map((x, i) => `${perName(i + 1)} ${x}`).join(" · ");
    // --- path to the number
    try {
      const traceTot = fl.trace.length ? comps(stat, fl.trace[fl.trace.length - 1]) : 0;
      const cross = traceTot === v ? fl.trace.find(x => comps(stat, x) > line) : null;
      let path;
      if (over && hit) {
        path = cross ? `Over ${g(line)} was cashed at ${lbl(cross.p)} (${scoreTxt(G, cross.p)}) on ${/free throw/.test(cross.p.ty) ? "a free throw" : cross.p.ty.includes("rebound") ? "a rebound" : /assist/.test(cross.p.txt) && cross.p.pids[1] === row.id ? "an assist" : cross.p.pids[0] === row.id && cross.p.pa === 3 ? "a three" : "a bucket"}; he had ${half} at the half and finished with ${v}.`
          : `He finished with ${v}, ${g(diff)} over ${g(line)}; ${half} came before the half.`;
      } else if (over && !hit) {
        const need2 = line - half, got2 = v - half;
        path = `Finished ${g(-diff)} short of ${g(line)}: ${half} at the half left ${g(Math.max(0, need2))} to find after it and he added ${got2}.`;
        const lateShots = fl.shots.filter(s => s.t >= G.end - 300);
        if (-diff <= 3 && lateShots.length) path += ` In the last 5:00 he took ${lateShots.length} shot${lateShots.length > 1 ? "s" : ""} (${lateShots.filter(s => s.made).length} made).`;
        else if (-diff <= 3 && iv.length && iv[iv.length - 1][1] < G.end - 60) path += ` He was on the bench for the last ${mmss(G.end - iv[iv.length - 1][1])}.`;
      } else if (!over && hit) {
        const preFinal = fl.trace.length ? Math.max(...fl.trace.filter(x => x.p.per < nper || nper > 4).map(x => comps(stat, x)), 0) : 0;
        path = `Stayed under ${g(line)} the whole way: ${qTxt}. ${half <= line / 2 ? "He was well under pace at the half (" + half + ")." : "He had " + half + " at the half, " + (half > line * 0.55 ? "ahead of pace, so the second half did the work: just " + (v - half) + " more." : "right around pace, then cooled with " + (v - half) + " more.")}`;
      } else {
        path = cross ? `Went over ${g(line)} at ${lbl(cross.p)} (${scoreTxt(G, cross.p)}) and kept going to ${v}; ${half} of it came by the half.` : `Finished ${v}, ${g(-diff)} over the ${g(line)} the under needed to hold.`;
      }
      lines.push({k: "Path", t: `${path} By quarter: ${qTxt}.`});
    } catch (e) { }
    // --- minutes
    const mp = model && num(model.minutes) || null;
    const ms = minutesStory(G, row, iv, fl, mp);
    lines.push(...ms.lines);
    // --- stat-specific driver
    const oo = onOff(G, row, iv);
    const rimM = fl.shots.filter(s => s.rim && s.made).length, rimA = fl.shots.filter(s => s.rim).length;
    const jmpM = fl.shots.filter(s => !s.rim && s.made).length, jmpA = fl.shots.filter(s => !s.rim).length;
    const tpPart = row.tpa ? `${row.tpm}-of-${row.tpa} from three` : "no threes taken";
    let shootingCause = null;
    try {
      const drv = [];
      const ptsLine = () => {
        const two = (row.fgm - row.tpm) * 2, thr = row.tpm * 3;
        const shotShare = oo.tmFga ? pct(row.fga, oo.tmFga + row.fga) : 0;
        const sc = Object.values(G.rows).filter(r => r.team === row.team && r.id !== row.id).sort((a, b) => b.fga - a.fga)[0];
        let t = `${row.pts} points = ${two} on twos + ${thr} on threes + ${row.ftm} at the line: ${row.fgm}-of-${row.fga} from the field (${tpPart}), ${row.ftm}-of-${row.fta} on free throws. At the rim ${rimM}-of-${rimA}, jumpers ${jmpM}-of-${jmpA}.`;
        if (shotShare) t += ` He took ${shotShare}% of ${tmAbbr}'s shots while on the floor${sc ? "; " + last(sc.name) + " took " + sc.fga + " in the game" : ""}.`;
        const exp = row.fga * 0.46, d = row.fgm - exp;
        if (row.fga >= 8 && Math.abs(d) >= 2.5) shootingCause = d > 0 ? "hot" : "cold";
        return t;
      };
      if (stat === "pts") drv.push({k: "Scoring", t: ptsLine()});
      if (stat === "reb") {
        const sh = pct(row.reb, oo.onChances), tmTop = top(oo.tmReb, G)[0];
        drv.push({k: "Rebounding", t: `${oo.onChances} rebounds came off the glass while he was on the floor (both teams); he took ${row.reb} of them (${sh}%): ${row.dreb} defensive, ${row.oreb} offensive.${tmTop ? " " + last(tmTop.name) + " took " + tmTop.n + " of the " + tmAbbr + " boards in the same stretch." : ""}`});
      }
      if (stat === "ast") {
        const made = oo.onMade, t2 = top(fl.assistsTo, G);
        drv.push({k: "Passing", t: `${tmAbbr} teammates made ${made} of ${oo.onAtt} shots (${pct(made, oo.onAtt)}%) in his ${g(row.min)} minutes${oo.offAtt >= 5 ? " and " + pct(oo.offMade, oo.offAtt) + "% (" + oo.offMade + "-" + oo.offAtt + ") when he sat" : ""}. He assisted on ${row.ast} of those ${made} (${pct(row.ast, made)}%), ${oo.onUnast} were unassisted, and he had ${row.tov} turnover${row.tov === 1 ? "" : "s"}.${t2.length ? " His assists went to " + t2.map(x => last(x.name) + " (" + x.n + ")").join(", ") + "." : ""}`});
      }
      if (stat === "tpm") {
        const mk = fl.shots.filter(s => s.three && s.made).map(s => s.dist).filter(Boolean), ms_ = fl.shots.filter(s => s.three && !s.made).map(s => s.dist).filter(Boolean);
        const h1 = fl.shots.filter(s => s.three && s.per <= 2), h2 = fl.shots.filter(s => s.three && s.per > 2);
        const exp = row.tpa * 0.36, d = row.tpm - exp;
        drv.push({k: "Threes", t: `${row.tpm}-of-${row.tpa} from three (a 36% shooter makes ${g(exp)} of ${row.tpa}); first half ${h1.filter(s => s.made).length}-of-${h1.length}, second half ${h2.filter(s => s.made).length}-of-${h2.length}.${mk.length ? " Made from " + mk.join(", ") + " ft." : ""}${ms_.length ? " Missed from " + ms_.join(", ") + " ft." : ""}`});
        if (row.tpa >= 4 && Math.abs(d) >= 1.5) shootingCause = d > 0 ? "hot" : "cold";
      }
      if (stat === "pra" || stat === "ra") {
        const tot = row.pts * (stat === "pra" ? 1 : 0) + row.reb + row.ast, big = [["points", stat === "pra" ? row.pts : 0], ["rebounds", row.reb], ["assists", row.ast]].sort((a, b) => b[1] - a[1])[0];
        drv.push({k: "Mix", t: `${stat === "pra" ? row.pts + " pts + " : ""}${row.reb} reb + ${row.ast} ast = ${v}: ${big[0]} carried ${pct(big[1], tot)}% of it.`});
        if (stat === "pra") drv.push({k: "Scoring", t: ptsLine()});
        const sh = pct(row.reb, oo.onChances);
        drv.push({k: "Glass and passing", t: `${row.reb} of ${oo.onChances} rebounds on the floor (${sh}%); teammates shot ${pct(oo.onMade, oo.onAtt)}% in his minutes and he had ${row.ast} assists on ${oo.onMade} makes.`});
      }
      lines.push(...drv.slice(0, 3));
    } catch (e) { }
    // --- who took his share
    try {
      const mates = Object.values(G.rows).filter(r => r.team === row.team && r.id !== row.id && !r.dnp);
      const out = Object.values(G.rows).filter(r => r.team === row.team && r.dnp && r.reason).map(r => shortName(r.name));
      let t;
      if (stat === "pts" || stat === "tpm" || stat === "pra") {
        const lead = mates.sort((a, b) => b.pts - a.pts)[0], key = mates.sort((a, b) => b.fga - a.fga)[0];
        t = `${lead ? last(lead.name) + " led " + tmAbbr + " with " + lead.pts + " on " + lead.fga + " shots" : ""}${key && lead && key.id !== lead.id ? "; " + last(key.name) + " took the most shots (" + key.fga + ")" : ""}.`;
      } else if (stat === "reb" || stat === "ra") {
        const lead = mates.sort((a, b) => b.reb - a.reb)[0];
        t = `${lead ? last(lead.name) + " led the ${tm} rebounders with ".replace("${tm}", tmAbbr) + lead.reb : ""}${lead ? ` (${lead.oreb} offensive)` : ""}; the team had ${G.tstat[row.team] && G.tstat[row.team].totalRebounds || "?"} total, ${G.tstat[row.team] && G.tstat[row.team].offensiveRebounds || "?"} offensive.`;
      } else {
        const lead = mates.sort((a, b) => b.ast - a.ast)[0];
        t = `${lead ? last(lead.name) + " had the most " + tmAbbr + " assists (" + lead.ast + ")" : ""}; the team had ${G.tstat[row.team] && G.tstat[row.team].assists || "?"} assists on ${G.tstat[row.team] && G.tstat[row.team].fieldGoalsMade || "?"} baskets.`;
      }
      if (out.length) t += ` Not playing for ${tmAbbr}: ${out.slice(0, 3).join(", ")}.`;
      lines.push({k: "Teammates", t});
    } catch (e) { }
    // --- the pre-game read
    let readHeld = null, z = null;
    try {
      if (model && model.proj != null) {
        const base = num(model.base), sd = num(model.sd), mult = num(model.mult) || 1, proj = num(model.proj);
        z = sd ? (v - proj) / sd : 0;
        let t = `Model had ${g(proj)} (${g(base)} norm × ${mult.toFixed(2)} matchup${mp ? " over " + g(mp) + " min" : ""}); he finished ${v - proj >= 0 ? "+" : ""}${g(v - proj)} from that${sd ? " (" + (z >= 0 ? "+" : "") + z.toFixed(1) + " standard deviations)" : ""}.`;
        if (mp && base && row.min) {
          const normHere = base * row.min / mp, beat = v > normHere, soft = mult > 1;
          if (Math.abs(v - normHere) > 0.5 && Math.abs(mult - 1) >= 0.02) {
            readHeld = beat === soft;
            const sig = (model.signals || []).find(s => s.k === "dvp") || (model.signals || [])[0];
            t += ` Scaled to the ${g(row.min)} minutes he played his norm was ${g(normHere)}; he ${beat ? "beat" : "fell short of"} it in a matchup rated ${soft ? "soft" : "tough"}, so the matchup read ${readHeld ? "held" : "did not show up"}${sig && sig.txt ? " (" + sig.txt + ")" : ""}.`;
          }
        }
        lines.push({k: "Pre-game read", t});
      } else if (typeof leg.snapshot === "string" && leg.snapshot) {
        lines.push({k: "Pre-game read", t: leg.snapshot});
      }
    } catch (e) { }
    // --- one cause for the learning loop and the badge
    let cause = null, label = null;
    const pctCut = ms.delta;
    if (ms.cause === "blowout") { cause = "minutes-blowout"; label = "Blowout minutes"; }
    else if (ms.cause === "foul") { cause = "minutes-foul"; label = "Foul trouble"; }
    else if (ms.cause === "early-exit") { cause = "minutes-exit"; label = "Left early"; }
    else if (ms.cause === "rotation-cut") { cause = "minutes-cut"; label = "Minutes cut"; }
    else if (ms.cause === "rotation-extra") { cause = "minutes-extra"; label = "Extra minutes"; }
    else if (shootingCause) { cause = "shooting-" + shootingCause; label = shootingCause === "hot" ? "Shooting ran hot" : "Shooting ran cold"; }
    else if (z != null && Math.abs(z) > 1) { cause = z > 0 ? "model-beat" : "model-miss"; label = z > 0 ? "Beat the projection" : "Missed the projection"; }
    else if (readHeld === false) { cause = "matchup-wrong"; label = "Matchup read wrong"; }
    else if (z != null) { cause = "ordinary"; label = "Ordinary variance"; }
    else { cause = hit ? "hit" : "miss"; label = hit ? "Cashed" : "Missed"; }
    return {lines, verdict: {label, cause}, stat: v, line};
  }

  // ------------------------------------------------------------------ game legs
  function teamStatLine(G, id) {
    const s = G.tstat[id] || {}, t = G.teams[id];
    return `${t.abbr} ${s["fieldGoalsMade-fieldGoalsAttempted"] || "?"} FG, ${s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"] || "?"} 3PT, ${s["freeThrowsMade-freeThrowsAttempted"] || "?"} FT`;
  }
  const possessions = (G, id) => { const s = G.tstat[id] || {}, fg = (s["fieldGoalsMade-fieldGoalsAttempted"] || "0-0").split("-").map(Number), ft = (s["freeThrowsMade-freeThrowsAttempted"] || "0-0").split("-").map(Number); return fg[1] + 0.44 * ft[1] - num(s.offensiveRebounds) + num(s.totalTurnovers || s.turnovers); };

  function gameStory(G, leg) {
    const lines = [], m = leg.market, o = leg.outcome, pt = leg.point;
    const H = G.home, A = G.away, f = {home: H.score, away: A.score};
    const periodsScore = tid => G.teams[tid].ls;
    const cum = tid => periodsScore(tid).reduce((a, x) => { a.push((a[a.length - 1] || 0) + x); return a; }, []);
    const lastWhere = (pred) => { let hit = null; for (const p of G.series) if (pred(p)) hit = p; return hit; };
    let verdict = {label: "Result", cause: "game"};
    const myTeam = m === "team_totals" ? (leg.team === H.name || leg.team === leg.home ? H : A) : (o === H.name || o === leg.home ? H : o === A.name || o === leg.away ? A : null);
    const marginOf = (p, t) => (t.home ? p.h - p.a : p.a - p.h);
    const closing = G.series.filter(p => G.end - p.t <= 240);
    if (m === "spreads" && myTeam && pt != null) {
      const opp = myTeam.id === H.id ? A : H;
      const cover = p => marginOf(p, myTeam) + pt;
      const qs = [];
      const hc = cum(H.id), ac = cum(A.id);
      for (let i = 0; i < G.nper; i++) { const mg = (myTeam.home ? hc[i] - ac[i] : ac[i] - hc[i]); qs.push(`${perName(i + 1)} ${mg + pt >= 0 ? "+" : "−"}${g(Math.abs(mg + pt))}`); }
      const final = marginOf({h: f.home, a: f.away}, myTeam) + pt;
      lines.push({k: "Cover path", t: `${myTeam.abbr} ${pt > 0 ? "+" : ""}${g(pt)}: cover margin (their lead plus the number) after each quarter was ${qs.join(", ")}, and it finished ${final > 0 ? "covering by " + g(final) : final < 0 ? "missing by " + g(-final) : "on the number"}.`});
      const flip = lastWhere((p) => cover(p) > 0) && lastWhere((p) => cover(p) <= 0);
      const lastCov = lastWhere(p => cover(p) > 0), lastNo = lastWhere(p => cover(p) <= 0);
      const decide = final > 0 ? lastNo : lastCov;
      const dec = G.series.find(p => decide && p.t > decide.t);
      if (dec) lines.push({k: "Decided", t: `The bet ${final > 0 ? "went on covering for good" : "stopped covering for good"} at ${lbl(dec)} (${scoreTxt(G, dec)}): ${dec.txt}.`});
      const cl = closing[0];
      if (cl) { const lateMove = marginOf({h: f.home, a: f.away}, myTeam) - marginOf(cl, myTeam); lines.push({k: "Final 4:00", t: `With 4:00 left ${myTeam.abbr} ${marginOf(cl, myTeam) >= 0 ? "led" : "trailed"} by ${Math.abs(marginOf(cl, myTeam))}; the last four minutes moved the margin ${lateMove >= 0 ? "+" : ""}${lateMove} for them${Math.abs(marginOf(cl, myTeam)) >= 12 ? " — mostly garbage-time scoring" : ""}.`}); }
      const big = G.series.reduce((b, p) => marginOf(p, myTeam) > b[0] ? [marginOf(p, myTeam), p] : b, [0, null]), small = G.series.reduce((b, p) => marginOf(p, myTeam) < b[0] ? [marginOf(p, myTeam), p] : b, [0, null]);
      lines.push({k: "Swings", t: `${myTeam.abbr}'s biggest lead was ${big[0]}${big[1] ? " (" + lbl(big[1]) + ")" : ""}; their biggest deficit was ${-small[0]}${small[1] ? " (" + lbl(small[1]) + ")" : ""}.`});
      lines.push({k: "Shooting", t: `${teamStatLine(G, myTeam.id)}; ${teamStatLine(G, opp.id)}.`});
      verdict = {label: final > 0 ? "Covered" : final < 0 ? "Missed the spread" : "Pushed", cause: "spread"};
      if (final !== 0 && Math.abs(final) <= 3) verdict = {label: final > 0 ? "Narrow cover" : "Missed by a bucket or two", cause: "spread-narrow"};
    } else if (m === "totals" && pt != null) {
      const over = o === "Over", tot = f.home + f.away, diffv = over ? tot - pt : pt - tot;
      const hc = cum(H.id), ac = cum(A.id), run = [];
      for (let i = 0; i < G.nper; i++) run.push(`${perName(i + 1)} ${hc[i] + ac[i]}`);
      lines.push({k: "Scoring pace", t: `Running total after each quarter: ${run.join(", ")}. A ${g(pt)} line is about ${g(pt / 4)} a quarter; the game went ${tot > pt ? "over" : tot < pt ? "under" : "to the number"} at ${tot}${G.nper > 4 ? " after overtime" : ""}.`});
      const cross = G.series.find(p => p.h + p.a > pt);
      if (cross && tot > pt) lines.push({k: "Crossed", t: `The total passed ${g(pt)} at ${lbl(cross)} (${scoreTxt(G, cross)}) — ${over ? "the over was cashed there" : "the under was dead from there"}.`});
      else lines.push({k: "Stayed under", t: `It never reached ${g(pt)}: the closest it got was ${pt - tot} points shy at the final buzzer.`});
      const pH = possessions(G, H.id), pA = possessions(G, A.id), poss = (pH + pA) / 2;
      lines.push({k: "Pace and shooting", t: `About ${Math.round(poss)} possessions each (${(tot / (2 * poss)).toFixed(2)} points per possession). ${teamStatLine(G, H.id)}; ${teamStatLine(G, A.id)}.`});
      const gt = G.series.filter(p => G.end - p.t <= 240 && Math.abs(p.h - p.a) >= 12);
      const gtPts = gt.reduce((s, p, i, arr) => s + (i ? (p.h + p.a) - (arr[i - 1].h + arr[i - 1].a) : 0), 0);
      const fts = Object.values(G.tstat).reduce((s, x) => s + num(String(x["freeThrowsMade-freeThrowsAttempted"] || "0-0").split("-")[1]), 0);
      lines.push({k: "Late and free throws", t: `${gt.length ? gtPts + " points were scored in garbage time (last 4:00 with the game 12+ apart)" : "No garbage time: the game was within 12 in the last four minutes"}; the teams combined for ${fts} free throws.`});
      verdict = {label: diffv > 0 ? (over ? "Total cleared" : "Total stayed under") : diffv < 0 ? (over ? "Total fell short" : "Total went over") : "Pushed", cause: "total"};
      if (diffv !== 0 && Math.abs(diffv) <= 3) verdict.label = diffv > 0 ? "Total won by a bucket or two" : "Total lost by a bucket or two";
    } else if (m === "team_totals" && myTeam) {
      const over = o === "Over", tt = myTeam.score, d = over ? tt - pt : pt - tt, c = cum(myTeam.id);
      const s = G.tstat[myTeam.id] || {};
      const players = Object.values(G.rows).filter(r => r.team === myTeam.id && !r.dnp).sort((a, b) => b.pts - a.pts).slice(0, 3);
      lines.push({k: "Scoring path", t: `${myTeam.abbr} scored ${myTeam.ls.map((x, i) => perName(i + 1) + " " + x).join(", ")} (${tt}) against ${g(pt)}${G.nper > 4 ? ", including overtime" : ""}; ${g(pt / 4)} a quarter was the pace the number asked for.`});
      const cross = G.series.find(p => (myTeam.home ? p.h : p.a) > pt);
      if (cross) lines.push({k: "Crossed", t: `${myTeam.abbr} passed ${g(pt)} at ${lbl(cross)} (${scoreTxt(G, cross)}).`});
      lines.push({k: "Where it came from", t: `${teamStatLine(G, myTeam.id)}; ${s.pointsInPaint || "?"} points in the paint, ${s.fastBreakPoints || "?"} on the break, ${s.turnoverPoints || "?"} off turnovers. Top scorers: ${players.map(p => last(p.name) + " " + p.pts).join(", ")}.`});
      const margin = Math.abs(H.score - A.score);
      verdict = {label: d > 0 ? "Team total cleared" : d < 0 ? "Team total missed" : "Pushed", cause: "team-total"};
      if (margin >= 18) verdict = {label: (myTeam.score > (myTeam.id === H.id ? A.score : H.score) ? "Blowout win" : "Blowout loss") + (d > 0 ? " still cleared" : " cost the total"), cause: "blowout-team-total"};
    } else if (m === "h2h" && myTeam) {
      const opp = myTeam.id === H.id ? A : H;
      const won = myTeam.score > opp.score;
      const lead = G.series.filter(p => marginOf(p, myTeam) > 0).length / Math.max(1, G.series.length);
      const big = G.series.reduce((b, p) => marginOf(p, myTeam) > b[0] ? [marginOf(p, myTeam), p] : b, [0, null]), small = G.series.reduce((b, p) => marginOf(p, myTeam) < b[0] ? [marginOf(p, myTeam), p] : b, [0, null]);
      lines.push({k: "How it went", t: `${myTeam.abbr} ${won ? "won" : "lost"} ${myTeam.score}-${opp.score}. They led on ${Math.round(lead * 100)}% of scoring plays; biggest lead ${big[0]}${big[1] ? " (" + lbl(big[1]) + ")" : ""}, biggest deficit ${-small[0]}${small[1] ? " (" + lbl(small[1]) + ")" : ""}.`});
      const flipP = (() => { const fin = won ? 1 : -1; let k = null; for (const p of G.series) if (Math.sign(marginOf(p, myTeam)) !== fin && marginOf(p, myTeam) !== 0) k = p; return k && G.series.find(p => p.t > k.t); })();
      if (flipP) lines.push({k: "Decided", t: `${won ? "They went ahead for good" : "The lead was lost for good"} at ${lbl(flipP)} (${scoreTxt(G, flipP)}): ${flipP.txt}.`});
      lines.push({k: "Shooting", t: `${teamStatLine(G, myTeam.id)}; ${teamStatLine(G, opp.id)}.`});
      verdict = {label: won ? (myTeam.score - opp.score >= 15 ? "Won comfortably" : "Won") : (opp.score - myTeam.score >= 15 ? "Lost comfortably" : "Lost close"), cause: "moneyline"};
    }
    return {lines, verdict};
  }

  // ------------------------------------------------------------------ entry
  function legStory(sum, leg) {
    try {
      const G = parse(sum);
      const prop = !!leg.stat && String(leg.market || "").startsWith("player_");
      const r = prop ? propStory(G, leg) : gameStory(G, leg);
      r.lines = (r.lines || []).filter(x => x && x.t && x.t.trim());
      r.v = 1;
      return r;
    } catch (e) { return {lines: [], error: String(e && e.message || e).slice(0, 120), v: 1}; }
  }

  const api = {legStory, parse};
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
    if (require.main === module) {
      let buf = ""; process.stdin.setEncoding("utf8");
      process.stdin.on("data", c => buf += c);
      process.stdin.on("end", () => {
        try { const j = JSON.parse(buf); process.stdout.write(JSON.stringify(legStory(j.summary, j.leg))); }
        catch (e) { process.stdout.write(JSON.stringify({lines: [], error: String(e.message).slice(0, 120), v: 1})); }
      });
    }
  } else root.LegStory = api;
})(typeof window !== "undefined" ? window : this);
