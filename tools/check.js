// Pre-push check: run before pushing dashboard or engine changes.  node tools/check.js [--ui]
//  1. every script parses (docs/*.js and the inline script in index.html)
//  2. the data files the dashboard needs exist and have the shapes it reads
//  3. the sim engine runs: one game, 300 sims, sane scores
//  4. the city map: docs/city/cast.json is valid and every module has a desk (tools/orgmap.js --check)
//     --ui also checks the Quantum page (circuit, lattice, wavefunction)
//  5. --ui: every tab renders headless at phone width with no page errors (needs Playwright; serves docs/ on :8899)
const fs = require("fs"), path = require("path");
const ROOT = path.resolve(__dirname, ".."), DOCS = path.join(ROOT, "docs"), DATA = path.join(DOCS, "data");
let fails = 0; const ok = m => console.log("  ok   " + m), bad = m => { fails++; console.log("  FAIL " + m); };
const read = f => JSON.parse(fs.readFileSync(path.join(DATA, f), "utf8"));

console.log("1. scripts parse");
for (const f of ["legstory.js", "svw.js", "form.js", "spots.js", "case.js", "story.js", "refresh.js", "sim.js", "games.js", "city.js", "city3d.js", "quantum.js", "livewave.js", "propwave.js"]) { try { new Function(fs.readFileSync(path.join(DOCS, f), "utf8")); ok(f); } catch (e) { bad(`${f}: ${e.message}`); } }
const html = fs.readFileSync(path.join(DOCS, "index.html"), "utf8");
try { new Function(html.slice(html.indexOf("<script>\nconst $") + 8, html.indexOf("</script>\n<script src="))); ok("index.html inline script"); } catch (e) { bad("index.html inline script: " + e.message); }

console.log("2. data shapes");
const need = {"players.json": d => d.date && Array.isArray(d.games) && d.players, "sims.json": d => d.date && d.games, "best.json": d => d.days,
  "state.json": d => d.book && d.stats, "scoreboard.json": d => d.by_stat, "team_model.json": d => d.teams && d.params, "matchup_hist.json": d => Array.isArray(d.rows) && d.n === d.rows.length && d.rows.length > 0 && d.rows[0].length === 10, "sims_day.json": d => Array.isArray(d.runs)};
for (const [f, t] of Object.entries(need)) { try { t(read(f)) ? ok(f) : bad(f + ": missing fields"); } catch (e) { bad(`${f}: ${e.message}`); } }
try { const pj = read("players.json"); for (const g of pj.games.filter(g => g.state === "pre")) if (!fs.existsSync(path.join(DATA, "games", g.espn_id + ".json"))) bad(`game file missing for ${g.away}@${g.home}`); ok("game files present"); } catch (e) { bad("game files: " + e.message); }

console.log("2c. every Best Bets card tells its own story (docs/story.js)");
try {
  const B = read("best.json"), day = B.days[B.date] || {}, picks = [...(day.props || []), ...(day.games || [])].filter(x => x.story && x.story.lead);
  const seen = {}; let dup = 0;
  // a shared lead is only a failure when one of the two cards had another reason it could have led with
  const only = x => new Set(((x.case || {}).for || []).map(b => b.t)).size < 2;
  for (const x of picks) { const y = seen[x.story.lead]; if (y && !(only(x) && only(y))) { dup++; bad(`two picks open with the same story: "${x.story.lead.slice(0, 70)}"`); } seen[x.story.lead] = x; }
  if (!picks.length) console.log("  note no stories on today's picks yet (written by the next sims run)");
  else if (!dup) ok(`${picks.length} picks: every lead is different`);
  const ST = require(path.join(DOCS, "story.js"));
  const S = ST.slate([1, 2, 3].map(i => ({espn_id: "g" + i, case: {for: [{tag: "league pattern", t: "Same everywhere.", w: 1}, {tag: "recent form", t: "Form " + i, w: 2}], against: []}})));
  const t = ST.tell({espn_id: "g1", case: {for: [{tag: "league pattern", t: "Same everywhere.", w: 1}, {tag: "recent form", t: "Form 1", w: 2}], against: []}}, S);
  S.notes.length === 1 && t.case.for.length === 1 && t.lead === "Form 1" ? ok("story.js: repeats become slate notes") : bad("story.js: slate notes");
  const S2 = ST.slate([]), card = i => ({espn_id: "g" + i, case: {for: [{tag: "second market", t: "Same opener.", w: 3}, {tag: "recent form", t: "Form " + i, w: 1}], against: []}});
  const two = [ST.apply(card(1), S2), ST.apply(card(2), S2)];
  two[0].story.lead === "Same opener." && two[1].story.lead === "Form 2" ? ok("story.js: a taken opener is not repeated") : bad("story.js: repeated opener");
} catch (e) { bad("2c: " + e.message); }

console.log("2b. settled-bet analysis is unique per leg");
try {
  const st = read("state.json"); let games = 0, dup = 0, thin = 0;
  for (const b of st.book.bets) {
    const by = {};
    for (const r of (b.review && b.review.recaps) || []) if (r && r.leg && r.leg.lines) (by[r.espn_id] = by[r.espn_id] || []).push(r.leg.lines.map(x => x.t));
    for (const [id, arr] of Object.entries(by)) {
      games++; const c = {};
      for (const ls of arr) for (const t of new Set(ls)) c[t] = (c[t] || 0) + 1;
      const shared = Object.entries(c).filter(([t, n]) => n > 1);
      if (shared.length) { dup++; bad(`bet ${b.id} game ${id}: legs share "${shared[0][0].slice(0, 70)}"`); }
    }
    for (const r of (b.review && b.review.recaps) || []) if (r && r.kind === "basketball" && !r.error && !(r.leg && r.leg.lines.length)) thin++;
  }
  if (!dup) ok(`${games} games: no two legs share an analysis line`);
  if (thin) console.log(`  note ${thin} basketball legs have no per-leg analysis yet (ESPN feed unavailable when built)`);
  const LS = require(path.join(DOCS, "legstory.js")); typeof LS.legStory === "function" ? ok("legStory exported") : bad("legStory missing");
} catch (e) { bad("2b: " + e.message); }

console.log("2d. strength vs weakness");
try {
  const SVW = require(path.join(DOCS, "svw.js")), pj = read("players.json"), tm = read("team_model.json");
  const g = pj.games.find(x => fs.existsSync(path.join(DATA, "games", x.espn_id + ".json")));
  if (!g) ok("no game file (skipped)");
  else {
    const gf = read(path.join("games", g.espn_id + ".json")), p = Object.values(gf.players).find(x => x.proj && x.proj.pts);
    const rows = SVW.player(p, "pts", {tm, peers: Object.values(pj.players)}), t = SVW.team(tm, g.away, g.home);
    rows.length && t.length >= 6 ? ok(`${p.name} points: ${rows.length} rows; ${g.away} offense vs ${g.home} defense: ${t.length} rows`) : bad(`svw rows: player ${rows.length}, team ${t.length}`);
    const r = rows.find(x => x.dir); const flip = r ? SVW.helps(r, "Over") === -SVW.helps(r, "Under") : true;
    flip ? ok("gold for the Over is red for the Under") : bad("svw colors don't flip with the side");
    const tr = t.find(x => x.dir); tr && SVW.helps(tr, g.away) !== SVW.helps(tr, g.home) ? ok("team rows flip between the two spread sides") : tr ? bad("team rows don't flip by spread side") : ok("no directional team row tonight");
  }
} catch (e) { bad("2c: " + e.message); }

console.log("3. sim engine");
try {
  global.window = global; global.RENDER = {}; global.D = {};
  eval(fs.readFileSync(path.join(DOCS, "sim.js"), "utf8"));
  const pj = read("players.json"); D.players = pj;
  const g = pj.games.find(x => fs.existsSync(path.join(DATA, "games", x.espn_id + ".json")));
  if (!g) bad("no game file to simulate");
  else {
    const E = window.simEngine, gf = read(path.join("games", g.espn_id + ".json"));
    E.setSeed(7); const P = E.calibrate(E.prep(g, gf), 2, 120);
    let tot = 0; for (let i = 0; i < 300; i++) { const r = E.simGame(P, false); tot += r.score.home + r.score.away; }
    const avg = tot / 300;
    avg > 180 && avg < 280 ? ok(`${g.away}@${g.home}: 300 sims, average total ${avg.toFixed(1)}`) : bad(`average total ${avg.toFixed(1)} is not believable`);
  }
} catch (e) { bad("sim engine: " + e.message); }

console.log("4. city map");
try { const out = require("child_process").execFileSync(process.execPath, [path.join(ROOT, "tools", "orgmap.js"), "--check"], {encoding: "utf8", stdio: ["ignore", "pipe", "pipe"]}); ok(out.trim().replace("[city] ", "")); }
catch (e) { bad("city map: " + ((e.stderr || "") + (e.stdout || "")).trim().replace(/\n\s*/g, "; ")); }

(async () => {
  if (process.argv.includes("--ui")) {
    console.log("5. every tab renders (phone width)");
    const http = require("http"), mime = {".html": "text/html", ".js": "text/javascript", ".json": "application/json", ".css": "text/css"};
    const srv = http.createServer((q, r) => { const f = path.join(DOCS, decodeURIComponent(q.url.split("?")[0]).replace(/\/$/, "/index.html"));
      fs.readFile(f, (e, b) => { if (e) { r.writeHead(404); return r.end(); } r.writeHead(200, {"content-type": mime[path.extname(f)] || "application/octet-stream"}); r.end(b); }); }).listen(8899);
    try {
      const {chromium} = require("playwright"), b = await chromium.launch({args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]}), p = await b.newPage({viewport: {width: 390, height: 844}});
      const errs = []; p.on("pageerror", e => errs.push(e.message));
      await p.route(/espn\.com|cdn\.|github\.com/, r => r.fulfill({status: 200, contentType: "application/json", headers: {"access-control-allow-origin": "*"}, body: "{}"}));
      await p.goto("http://localhost:8899/index.html"); await p.waitForTimeout(2500);
      for (const t of ["today", "games", "props", "bets", "health", "book", "trends", "agent", "sim"]) {
        const n = errs.length; await p.evaluate(v => go(v), t); await p.waitForTimeout(1200);
        const txt = await p.evaluate(() => [...document.querySelectorAll(".view.on")].map(v => v.innerText.length).join(","));
        errs.length === n && +txt > 50 ? ok(`${t} (${txt} chars)`) : bad(`${t}: ${errs.slice(n).join(" | ") || "renders nearly empty"}`);
      }
      // the one prop list (Props tab): presets, filters and sorter act on the same rows; Winning bets are all real wins; Clear restores the list
      console.log("5b. prop list: presets, filters and sorter");
      try {
        const gid0 = await p.evaluate(() => { const g = D.players.games.find(x => x.state !== "post" && new Date(x.start) > Date.now() - 3 * 3600e3); return g && g.espn_id; });
        if (!gid0) ok("prop list: no game left to test against (skipped)");
        else {
          await p.evaluate(g => { go("props"); store.set("flt", {}); setFlt("game", g); setFlt("pre", "all"); }, gid0); await p.waitForTimeout(700);
          const base = await p.evaluate(() => document.querySelectorAll("#v-props .ur").length);
          base ? ok(`${base} rows in one list (preset All, one game)`) : bad("prop list is empty for a live game");
          const side = await p.evaluate(() => { setFlt("side", "Over"); return [...document.querySelectorAll("#v-props .ur")].every(el => el.querySelector(".ubt.Over")); });
          side ? ok("side filter: every row is an over") : bad("side filter leaks unders");
          await p.evaluate(() => { setFlt("side", ""); setFlt("pre", "priced"); setFlt("sort", "edge"); }); await p.waitForTimeout(500);
          const ev = await p.evaluate(() => { const rows = [...document.querySelectorAll("#v-props .ur")].map(el => propRows().find(x => String(x.pid) === el.dataset.pid && x.stat === el.dataset.stat)).filter(Boolean);
            const e = rows.map(r => r.ev ?? -9); return {n: rows.length, priced: rows.every(r => r.line != null), sorted: e.every((v, i) => i === 0 || v <= e[i - 1] + 1e-9)}; });
          // early in the day a game can be listed before any book has posted its prop lines: nothing to sort yet
          const lines = await p.evaluate(g => propRows().filter(r => String(r.espn_id) === String(g) && r.line != null).length, gid0);
          if (!ev.n && !lines) ok("priced + sort by edge: no prop lines posted for this game yet (skipped)");
          else ev.n && ev.priced && ev.sorted ? ok(`priced + sort by edge: ${ev.n} rows in order`) : bad("priced/edge sort: " + JSON.stringify(ev));
          const win = await p.evaluate(() => { setFlt("sort", ""); setFlt("pre", "win"); return [...document.querySelectorAll("#v-props .ur")].map(el => propRows().find(x => String(x.pid) === el.dataset.pid && x.stat === el.dataset.stat)).filter(Boolean).every(isWin); });
          win ? ok("Winning bets: every row clears the bar") : bad("Winning bets shows a row that is not a win");
          const rec = await p.evaluate(() => { const x = mxRecord({stat: "ast", mxPos: "soft"}); return {n: x.A.n, ok: x.A.n > 0 && x.A.o <= x.A.n}; });
          rec.ok ? ok(`record panel: ${rec.n} graded assist props in soft position matchups`) : bad("matchup record panel is empty");
          // names stay on every row; one sort changes who is on the list; one matchup dropdown filters; stale hidden settings are cleared
          const one = await p.evaluate(() => D.players.games.some(g => g.state === "pre" && new Date(g.start) > Date.now()) ? "" : (D.players.games.find(g => g.state !== "post" && new Date(g.start) > Date.now() - 3 * 3600e3) || {}).espn_id);
          const nm = await p.evaluate(one => { store.set("flt", {}); if (one) setFlt("game", one); setFlt("pre", "all"); const r = [...document.querySelectorAll("#v-props .ur .nm")]; return {n: r.length, ok: r.every(e => e.getBoundingClientRect().width > 30 && e.textContent.trim().length > 1)}; }, one);
          nm.n && nm.ok ? ok(`names visible on all ${nm.n} rows`) : bad("player name missing or squeezed on a row: " + JSON.stringify(nm));
          const srt = await p.evaluate(() => { const ids = () => [...document.querySelectorAll("#v-props .ur")].map(e => e.dataset.pid + e.dataset.stat).join(",");
            setFlt("pre", "priced"); setFlt("sort", ""); const a = ids(); setFlt("sort", "win"); const b = ids(); setFlt("sort", "conv"); const c = ids(); return {same: a === b && b === c, n: a.split(",").length}; });
          !srt.same ? ok("sort: Best, Hit chance and Conviction give different lists") : bad("sorting does not change the list");
          const mxs = await p.evaluate(() => { setFlt("sort", ""); setFlt("mxPos", "tough"); const r = [...document.querySelectorAll("#v-props .ur")].map(el => propRows().find(x => String(x.pid) === el.dataset.pid && x.stat === el.dataset.stat)).filter(Boolean);
            return {n: r.length, okAll: r.every(x => mxInfo(x).pos >= MX.hi), line: !!document.querySelector("#v-props .mxrec"), sel: !!document.querySelector('#fbar select[data-f="mxPos"]')}; });
          mxs.sel && mxs.okAll && mxs.line ? ok(`matchup dropdown: ${mxs.n} rows, all tough, record line shown`) : bad("matchup dropdown: " + JSON.stringify(mxs));
          // hit chance and price limits: every row meets both; Value preset sets 55% / -130; an empty result explains itself
          const hp = await p.evaluate(() => { store.set("flt", {}); setFlt("pre", "priced"); setFlt("hit", "55"); setFlt("price", "-130");
            const r = [...document.querySelectorAll("#v-props .ur")].map(el => propRows().find(x => String(x.pid) === el.dataset.pid && x.stat === el.dataset.stat)).filter(Boolean);
            return {n: r.length, ok: r.every(x => x.p_win >= 0.55 && x.am >= -130), sel: !!document.querySelector('#fbar select[data-f="hit"]') && !!document.querySelector('#fbar select[data-f="price"]')}; });
          hp.sel && hp.ok ? ok(`hit chance 55%+ and price -130 or better: ${hp.n} rows, all within both limits`) : bad("hit/price filter: " + JSON.stringify(hp));
          const vp = await p.evaluate(() => { document.querySelector('#fbar button[data-fp="value"]').click(); const f = FLT(); return {f: [f.pre, f.hit, f.price, f.sort].join("|")}; });
          vp.f === "value|55|-130|win" ? ok("Value preset sets 55% / -130 / hit-chance sort") : bad("Value preset: " + vp.f);
          const em = await p.evaluate(() => { setFlt("hit", "65"); setFlt("price", "100"); const e = document.querySelector("#v-props .empty"); return e ? e.textContent : (document.querySelectorAll("#v-props .ur").length + " rows"); });
          /Nothing has both|rows/.test(em) ? ok("empty hit/price result explains itself") : bad("empty message: " + em);
          const old = await p.evaluate(() => { store.set("flt", {mxSort: "win", mxDir: "u", mxPace: "lo", sort: "mx"}); return JSON.stringify(FLT()); });
          /mx(Sort|Dir|Pace)/.test(old) || /"sort":"mx"/.test(old) ? bad("old matchup settings not cleared: " + old) : ok("old hidden matchup settings are cleared");
          await p.evaluate(() => { store.set("flt", {}); fbar("props"); renderProps(); });
        }
      } catch (e) { bad("prop list: " + e.message); }
      // line movement on My bets: history files exist for the days with bets, rows and chart render, no page errors
      console.log("5c. line movement and CLV");
      try {
        const n = errs.length; await p.evaluate(() => go("bets")); await p.waitForTimeout(2200);
        const r = await p.evaluate(async () => { const m = L.book.bets.filter(b => b.legs.length === 1); let ok = 0, alt = 0;
          for (const b of m) { const x = await moveOf(b).catch(() => null); if (x) { ok++; if (x.alt) alt++; if (!x.pts.length || !x.last) return {bad: b.id}; } }
          return {bets: m.length, ok, alt, rows: document.querySelectorAll(".lmrow").length}; });
        r.bad ? bad("line movement: broken series for " + r.bad) : r.bets && !r.ok ? bad("line movement found no history for any bet") : ok(`line movement: ${r.ok}/${r.bets} bets have history (${r.alt} alternate lines), ${r.rows} rows`);
        errs.length === n ? ok("no page errors on My bets") : bad("My bets errors: " + errs.slice(n).join(" | "));
      } catch (e) { bad("line movement: " + e.message); }
      // edit a bet: a lost under 2.5 (finished 3) edited to 3.5 re-grades to a win, cash and record move together, the original number stays in the note
      console.log("5d. edit a bet");
      try {
        const r = await p.evaluate(async () => { go("bets"); saveL = () => {};
          const bet = (id, st) => ({id, placed: "2026-11-23T20:00:00Z", run: L.book.run, source: "you", playbook: "manual", dec: 1.9, stake: 5, note: "", status: st, payout: st === "lost" ? 0 : null, profit: st === "lost" ? -5 : null, settled: st === "lost" ? "2026-11-24T03:00:00Z" : null,
            legs: [{sport: "basketball_nba", commence: "2026-11-24T00:00Z", market: "player_rebounds", outcome: "Test Player Under", side: "Under", player: "Test Player", stat: "reb", point: 2.5, price: 1.9, book: "draftkings", result: st === "lost" ? "loss" : null, actual: st === "lost" ? 3 : undefined}]});
          L.book.bets.push(bet("edt1", "lost"), bet("edt2", "open")); L.book.cash = cashFromBets(L.book); syncManual();
          const c0 = L.book.cash; editBet("edt1"); document.getElementById("el").value = "3.5"; document.getElementById("er").value = "auto"; document.getElementById("ego").click();
          const b1 = L.book.bets.find(x => x.id === "edt1"), c1 = L.book.cash;
          editBet("edt2"); document.getElementById("ek").value = "10"; document.getElementById("ego").click();
          const b2 = L.book.bets.find(x => x.id === "edt2");
          L.book.bets = L.book.bets.filter(x => !x.id.startsWith("edt")); L.book.cash = cashFromBets(L.book); syncManual();
          return {st: b1.status, d1: +(c1 - c0).toFixed(2), ed: b1.edited, note: /line 2\.5 → 3\.5/.test(b1.note), st2: b2.status, stake2: b2.stake, d2: +(L.book.cash - c1).toFixed(2) }; });
        r.st === "won" && r.d1 === 9.5 && r.ed && r.note && r.st2 === "open" && r.stake2 === 10 ? ok("edit: regraded to a win, cash +$9.50, note kept; open bet stake change re-prices cash") : bad("edit bet: " + JSON.stringify(r));
      } catch (e) { bad("edit bet: " + e.message); }
      // My bets opens fully collapsed (every date and every menu) and lists newest first
      console.log("5e. My bets collapsed, newest first");
      try {
        await p.evaluate(() => { go("today"); }); await p.waitForTimeout(300);
        await p.evaluate(() => { D.bfOpen = new Set(["x"]); store.set("o-b-race", true); go("bets"); }); await p.waitForTimeout(1200);
        const r = await p.evaluate(() => { const days = [...document.querySelectorAll("#betList details.bday")], keys = days.map(d => d.dataset.day).filter(k => k !== "unknown");
          return {n: days.length, open: days.filter(d => d.open).length, sorted: keys.every((k, i) => i === 0 || k <= keys[i - 1]), menus: [...document.querySelectorAll("#v-bets > details.sec")].filter(d => d.open).length, sortBtn: !!document.getElementById("bfSort")}; });
        r.n && !r.open && r.sorted && !r.menus && !r.sortBtn ? ok(`${r.n} dates, all closed, newest first, all menus closed`) : bad("My bets layout: " + JSON.stringify(r));
      } catch (e) { bad("my bets collapsed: " + e.message); }
      // live tracker: record by sim edge size, and the live table says "Move vs pregame" not CLV
      console.log("5f. live record by sim edge size");
      try {
        const r = await p.evaluate(async () => { D.livetrack = D.livetrack || await get("live_track.json", {}); const h = edgeHtml(); return {rows: (h.match(/<tr>/g) || []).length, has: /Live record by sim edge size/.test(h) || h === ""}; });
        r.has ? ok(`edge table renders (${r.rows} rows)`) : bad("edge table: " + JSON.stringify(r));
        const sj = await (await fetch("http://localhost:8899/sim.js")).text();
        /Move vs pregame/.test(sj) && !/<th>CLV<\/th>/.test(sj) ? ok("live column renamed Move vs pregame") : bad("live CLV header not renamed");
      } catch (e) { bad("edge table: " + e.message); }
      console.log("5g. calibration shadow card");
      try {
        const r = await p.evaluate(async () => { D.calib = await get("calibration.json", null); const h = calibHtml(); return {has: !!D.calib && /Calibration shadow/.test(h), mk: (h.match(/<tr><td class="t">(Spread|Total|Moneyline)/g) || []).length, shadowOnly: /Spread, total and moneyline are behind a live gate/.test(h), gate: !D.calib.live || /Live gate/.test(h)}; });
        r.has && r.mk >= 1 && r.shadowOnly && r.gate ? ok(`calibration card renders (${r.mk} markets, moneyline gated with spread and total, live gate shown)`) : bad("calibration card: " + JSON.stringify(r));
      } catch (e) { bad("calibration card: " + e.message); }
      try {
        const r = await p.evaluate(() => { const S0 = window.SIMV; const C = {live: {spread: {on: false, w: null}, total: {on: true, w: 0.4}}};
          const keep = S0.calib; S0.calib = C;
          const t = SL.calP("tot", 0.70, 0.50), sp = SL.calP("sp", 0.70, 0.50); S0.calib = keep; return {t, sp}; });
        Math.abs(r.t - 0.58) < 1e-9 && r.sp === null ? ok("live gate: total ON blends 40% sim + 60% DraftKings (70%/50% -> 58%); spread OFF stays raw") : bad("live gate math: " + JSON.stringify(r));
      } catch (e) { bad("live gate math: " + e.message); }
      console.log("5h. backtester overdue flag");
      try {
        const r = await p.evaluate(() => ({old: backtestHtml({updated: new Date(Date.now() - 264 * 3600e3).toISOString(), verdict: []}), fresh: backtestHtml({updated: new Date().toISOString(), verdict: []})}));
        /overdue/.test(r.old) && !/overdue/.test(r.fresh) ? ok("backtester shows overdue after 8 days, not when fresh") : bad("backtester overdue flag: " + JSON.stringify({old: /overdue/.test(r.old), fresh: /overdue/.test(r.fresh)}));
      } catch (e) { bad("backtester overdue: " + e.message); }
      console.log("5i. sim top 5, ATS home/away, Edge Lab fits");
      try {
        const r = await p.evaluate(async () => { D.simtop = await get("simtop.json", null); const h = simTopHtml();
          D.trends = D.trends || await get("trends.json", {teams: []}); const t = teamTable();
          const E = await get("edgelab.json", null); const f = E ? elFitsSec(E) : "";
          return {top: !D.simtop || (D.simtop.picks || []).length === 0 || (/Research only/.test(h) && (h.match(/class="urow"/g) || []).length <= 5), ats: /ATS home/.test(t) && /ATS away/.test(t) && /ATS margin/.test(t), fits: !E || (!E.fits) || (/Research only/.test(f) && /-130 or better/.test(f)),
            price: !E || !E.fits || E.fits.edge.every(g => g.odds >= 1.769) && E.fits.patterns.every(g => g.odds >= 1.769), pick: D.simtop && D.simtop.picks ? D.simtop.picks.every(c => c.dec >= 1.769 && c.cal >= 0.45) : true}; });
        r.top && r.ats && r.fits ? ok("sim top 5 card (max 5, research only), ATS home/away columns, Edge Lab fits section render") : bad("new cards: " + JSON.stringify(r));
        r.price && r.pick ? ok("every sim pick and every fit is -130 or better; picks have a 45%+ calibrated chance") : bad("price/hit floors: " + JSON.stringify(r));
      } catch (e) { bad("sim top 5 / ATS / fits: " + e.message); }
      console.log("5j. matchup top 5 (softest overs, toughest unders, -120 or better)");
      try {
        const r = await p.evaluate(async () => { D.matchtop = await get("matchtop.json", null); const M = D.matchtop;
          const hs = matchTopHtml("soft"), ht = matchTopHtml("tough");
          const picks = M ? (M.soft || []).concat(M.tough || []) : [];
          return {render: /Research only/.test(hs) && /Research only/.test(ht), max: !M || (M.soft.length <= 5 && M.tough.length <= 5),
            price: picks.every(c => Math.round(c.dec * 100) >= 183), sides: !M || (M.soft.every(c => c.side === "Over" && c.shift >= 0.08) && M.tough.every(c => c.side === "Under" && c.shift <= -0.08)),
            model: picks.every(c => c.side === "Over" ? c.proj > c.line : c.proj < c.line)}; });
        r.render && r.max && r.sides ? ok("matchup cards render (max 5 each, research only): softest are overs, toughest are unders") : bad("matchup cards: " + JSON.stringify(r));
        r.price && r.model ? ok("every matchup pick is -120 or better and the model sits on the pick's side of the line") : bad("matchup price/model rule: " + JSON.stringify(r));
      } catch (e) { bad("matchup top 5: " + e.message); }
      console.log("5k. game-script price and favorite-trailing record");
      try {
        const r = await p.evaluate(() => { const S = window.SIMV, tip = S.scriptFair({period: 1, clock: 720, score: [0, 0]}, {sp: -8.5, tot: 220}, {sp: -8.5, tot: 220}),
          early = S.scriptFair({period: 1, clock: 300, score: [30, 27]}, {sp: -4.5, tot: 220}, null), late = S.scriptFair({period: 3, clock: 100, score: [80, 77]}, {sp: -4.5, tot: 220}, null);
          D.livetrack = {script: {fav: {"half|ml": {n: 5, w: 2, l: 3, units: -1, need: 2.8}}, edge: {all: {huge: {n: 4, w: 3, l: 1, push: 0, units: 1.2, p: 3, need: 2}}}}};
          return {tip: tip && tip.win > 0.72 && Math.abs(tip.cover - 0.5) < 0.02, shrink: early && late && early.win > late.win, ot: S.scriptFair({period: 5, clock: 100, score: [1, 1]}, {sp: 1, tot: 1}, null) === null,
            fav: /Pregame favorite trailing/.test(favTrailHtml()), edge: /game-script/.test(edgeHtml("script"))}; });
        r.tip && r.shrink && r.ot ? ok("game-script price: tip-off matches the close, the edge shrinks with time, overtime is skipped") : bad("script price: " + JSON.stringify(r));
        r.fav && r.edge ? ok("Model > live record shows the favorite-trailing table and the script edge table") : bad("script tables: " + JSON.stringify(r));
      } catch (e) { bad("script: " + e.message); }
      console.log("5l. soft refresh");
      try {
        const r = await p.evaluate(async () => {
          const before = D.state.updated; D.state = {...D.state, updated: "2000-01-01T00:00:00Z"};          // pretend the page is stale
          let n = 0; const orig = RENDER[store.get("tab", "today")]; const t = store.get("tab", "today"); RENDER[t] = () => { n++; return orig(); };
          await softRefresh(true); RENDER[t] = orig;
          const fresh = D.state.updated === before && n === 1;
          $("sheet").classList.add("on"); D.state = {...D.state, updated: "2000-01-01T00:00:00Z"}; n = 0;
          await softRefresh(false); $("sheet").classList.remove("on");                                       // a card is open: it must wait
          const waited = D.state.updated === "2000-01-01T00:00:00Z";
          await softRefresh(true);
          return {fresh, waited, tap: typeof $("updated").onclick === "function", label: /^updated/.test($("updated").textContent)}; });
        r.fresh && r.waited ? ok("soft refresh: pulls new data and redraws the tab, waits while a card is open") : bad("soft refresh: " + JSON.stringify(r));
        r.tap && r.label ? ok("the updated tag is tappable and shows the age again") : bad("updated tag: " + JSON.stringify(r));
      } catch (e) { bad("soft refresh: " + e.message); }
      console.log("5m. Overseer card");
      try {
        const r = await p.evaluate(() => {
          const o = {updated: new Date().toISOString(), status: "red", headline: "1 red: Sharp Watch flags held", credit_per_day: 900,
            issues: [{id: "x", family: "B", component: "sharp", sev: "red", title: "Sharp Watch flags held", detail: "data looks wrong"}, {id: "y", family: "C", component: "sim", sev: "info", title: "New: live sim edges clear zero", detail: "n 100"}],
            components: {sharp: {name: "Sharp Watch", status: "red", detail: "sharp.json is stale", age_h: 9}, dk: {name: "DraftKings lines", status: "ok", age_h: 0.2, detail: "on time"}},
            holds: {sharp: {kind: "flags", since: new Date().toISOString(), why: "bad data"}}, approvals: [{id: "a", title: "Conviction model is ready", detail: "d"}],
            fixes: [{mode: "research", why: "stale", at: new Date().toISOString()}], morning: {day: "2026-12-06", lines: ["25 of 25 agents on time"]}};
          const X = {ser: {updated: new Date().toISOString(), meta: {cal_gap: ["Calibrated sim vs market", "lower", 0.001], equity: ["Agent bankroll", "higher", 0]}, pulses: [{}], days: [{d: "2026-12-01", cal_gap: -0.001, equity: 100}, {d: "2026-12-02", cal_gap: -0.002, equity: 110}, {d: "2026-12-03", cal_gap: -0.0026, equity: 120}]},
            led: {entries: [{id: "a", at: "2026-12-02T10:00:00Z", kind: "code", what: "Added a thing", review_at: "2026-12-16T10:00:00Z", verdict: null}, {id: "b", at: "2026-11-20T10:00:00Z", kind: "tuning", what: "Moved settings", review_at: "2026-12-01T10:00:00Z", verdict: "improved", overlap: 1}]},
            exp: {items: [{id: "live-stack", title: "Live stack learner", status: "idea", prio: 5, gate: "beats each part"}]}};
          o.next_up = "live-stack"; o.alarm_stats = {sharp: {real: 3, blip: 7}}; o.tune = {sharp: {mult: 1.25}}; o.review_summary = "All good";
          const h = overseerHtml(o, X);
          return {card: /Overseer/.test(h) && /Needs your approval/.test(h) && /Holding sharp/.test(h) && /Morning report/.test(h) && /1 of 2 agents reporting/.test(h) && /Improvement over time/.test(h) && /improving vs a week ago/.test(h) && /Next up/.test(h) && /leash x1.25/.test(h) && /<span class="tag">code/.test(h) && />improved</.test(h) && /Approve%3A%20a/.test(h) && /Decline%3A%20a/.test(h), empty: /first report arrives/.test(overseerHtml(null))}; });
        r.card && r.empty ? ok("Overseer card shows approvals (with Approve / Decline), holds, issues, every agent's report, fixes and the morning report") : bad("overseer card: " + JSON.stringify(r));
      } catch (e) { bad("overseer card: " + e.message); }
      console.log("5n. Professor tab");
      try {
        const r = await p.evaluate(() => {
          const card = (t, st, extra) => ({card: {title: t, why: "hypothesis", metric: "ll", features: ["sim-mkt"], filter: {}}, status: st, by: "professor", added: new Date().toISOString(), history: [], ...extra});
          const lab = {tries: {"live|total": 2}, log: [{at: new Date().toISOString(), card: "a", text: "registered"}], cards: {a: card("Totals blend", "proposed", {backtest: {reason: "gain +0.007 (z 2.1) vs bar 1.8"}, shadow: {days: {d1: {}}, rows: 200, gain: 0.004, z_ll: 1.4}}),
            b: card("Dogs", "idea", {backtest: {reason: "waiting"}, retest_at: new Date(Date.now() + 3 * 864e5).toISOString()}), c: card("Spread blend", "rejected", {backtest: {reason: "gain -0.002"}})}};
          const h = professorHtml(lab, {updated: new Date().toISOString(), summary: "Tried 3 ideas.", strategist_notes: "Look at max bets.", hall_notes: [{id: "c", lesson: "sim is overconfident"}]});
          return {sticks: /It sticks: needs your approval/.test(h) && /Totals blend/.test(h), flight: /In flight/.test(h) && /retest in 3d/.test(h), hall: /Hall of Rejects/.test(h) && /Lesson: sim is overconfident/.test(h), strat: /Guidance to the Strategist/.test(h), bar: /bar to pass is now 2\.4/.test(h) || /bar to pass/.test(h), empty: /first written report/.test(professorHtml(null, null))}; });
        r.sticks && r.flight && r.hall && r.strat && r.bar && r.empty ? ok("Professor tab: sticks need approval, ideas in flight with retest dates, Hall of Rejects with lessons, guidance to the Strategist") : bad("professor tab: " + JSON.stringify(r));
      } catch (e) { bad("professor tab: " + e.message); }
      console.log("5o. Tappable boxes and collapsed groups");
      try {
        const r = await p.evaluate(() => ({pt: typeof ptGo === "function", el: typeof elGo === "function", css: !!Array.from(document.querySelectorAll("style")).some(st => /\.elc\.tap/.test(st.textContent))}));
        r.pt && r.el && r.css ? ok("Pattern and Edge Lab boxes are tappable") : bad("tappable boxes: " + JSON.stringify(r));
      } catch (e) { bad("tappable boxes: " + e.message); }
      console.log("5p. Head to head");
      try {
        const r = await p.evaluate(() => {
          D.h2h = {seasons: ["25-26", "26-27"], signal: {spread: {n: 249, corr: 0.002, z: 0.04, hit: 0.498, verdict: "no sign it predicts anything the line misses"}}, lopsided: {list: [{a: "NY", b: "TOR", n: 7, a_cover: 6, b_cover: 1, z: 1.89, avg_margin: 11.6, over: 1, under: 6}], pairs_tested: 37, flagged: 5, expected_by_luck: 5, since: "2023-12-01", min_n: 6},
            pairs: {"BOS|NY": [["2026-11-20", "NY", "BOS", 110, 100, -2.5, -3.5, 214, 215.5, 0, {NY: ["Star"]}], ["2026-01-05", "BOS", "NY", 99, 101, null, null, null, null, 0, {}]]}};
          const h = h2hHtml({home: "NY", away: "BOS", state: "pre"});
          const t = h2hTrendsHtml();
          return {head: /Head to head/.test(h) && /2 meetings on record/.test(h), su: /NY straight up/.test(h) && /<b>2-0<\/b>/.test(h), cover: /NY covered/.test(h) && /open -2\.5/.test(h), miss: /NY without Star/.test(h), none: h2hHtml({home: "LAL", away: "UTA", state: "pre"}) === "", lop: /NY<\/b> vs TOR/.test(t) && /37<\/b> pairs qualify/.test(t) && /luck alone/.test(t)};
        });
        Object.values(r).every(Boolean) ? ok("Head to head: record, open and close lines, missing players, Trends list with the luck count") : bad("head to head: " + JSON.stringify(r));
      } catch (e) { bad("head to head: " + e.message); }
      // simulation box on the player card: shown with avg, typical range, over/under at the card's line; moves with the line; shown for every player with a saved sim
      console.log("5c. simulation box on the player card");
      try {
        const sc = await p.evaluate(async () => { D.sims = D.sims || await get("sims.json", {games: {}}); const r = propRows().find(x => x.line != null && D.sims.games[x.espn_id] && D.sims.games[x.espn_id].players[x.pid] && D.sims.games[x.espn_id].players[x.pid].h[x.stat]); return r && {pid: r.pid, stat: r.stat}; });
        if (!sc) ok("sim box: no simmed player tonight (skipped)");
        else {
          await p.evaluate(x => openPlayer(x.pid, x.stat), sc); await p.waitForTimeout(1500);
          const a = await p.evaluate(() => { const b = document.querySelector(".simb"); const d = b && b.closest("details"); if (d) d.open = true; return b ? {txt: b.innerText, over: b.querySelectorAll(".kv .v")[2].textContent, bars: b.querySelectorAll(".sbars i").length} : null; });
          await p.evaluate(() => { for (let i = 0; i < 6; i++) document.querySelector('.lineset .step[data-d="1"]').click(); }); await p.waitForTimeout(700);
          const b2 = await p.evaluate(() => { const b = document.querySelector(".simb"); return b ? b.querySelectorAll(".kv .v")[2].textContent : null; });
          a && /range/i.test(a.txt) && a.bars > 3 ? ok(`sim box on the card: ${a.over} over, ${a.bars} bars`) : bad("sim box missing or empty: " + JSON.stringify(a));
          a && b2 && a.over !== b2 ? ok(`sim over % moves with the line (${a.over} → ${b2})`) : bad(`sim over % did not move with the line (${a && a.over} → ${b2})`);
          const nos = await p.evaluate(() => { const g = Object.values(D.sims.games)[0], r = propRows().find(x => x.line != null && !(D.sims.games[x.espn_id] && D.sims.games[x.espn_id].players[x.pid])); return r ? (document.body.dataset.x = 1, simCardHtml(r, r.stat, r.line, "Over")) : "skip"; });
          nos === "skip" || /No sim yet/.test(nos) ? ok("player without a sim: gray note, no empty boxes") : bad("player without a sim shows: " + nos.slice(0, 80));
          await p.evaluate(() => history.back()); await p.waitForTimeout(300);
        }
      } catch (e) { bad("sim box: " + e.message); }
      // colors: green is only for winning / hitting, red only for losing / missing; Over and Under tags are neutral; the amber note color is not the pink brand color
      console.log("5r. Tonight's lazy lists survive a data refresh (Dec 10: Sim top 5 / matchup top 5s stuck on Loading…)");
      try {
        await p.evaluate(() => go("today")); await p.waitForTimeout(1500);
        const stuck = () => p.evaluate(() => ["t-simtop", "t-mt-soft", "t-mt-tough"].filter(id => { const b = document.getElementById("b-" + id); return b && /Loading…/.test(b.textContent); }));
        await p.evaluate(() => { ["livetrack", "calib", "matchtop", "simtop", "carpet"].forEach(k => { D[k] = undefined; }); renderToday(); }); await p.waitForTimeout(2000);
        await p.evaluate(() => { ["matchtop", "simtop"].forEach(k => { D[k] = undefined; }); renderToday(); }); await p.waitForTimeout(2000);
        const st = await stuck();
        !st.length ? ok("Sim top 5 and the matchup top 5s load again after two data refreshes") : bad("still loading after a refresh: " + st.join(", "));
        // live "Price the line" / "Use the line" (Dec 10): ± flips the sign (iPhone's number pad has no minus) and drafts survive a redraw
        const pm = await p.evaluate(() => { const box = document.createElement("div"); box.innerHTML = SL.priceForm("MEM", "SA") + SL.useLineForm("MEM", "SA", {}); document.body.appendChild(box);
          const f = box.querySelector(".plf:not(.ulf)"), ip = f.querySelector(".plp"), is = box.querySelector(".ulsp");
          ip.value = "5.5"; ip.dispatchEvent(new Event("input", {bubbles: true})); f.querySelector('[data-pm="plp"]').click();
          is.value = "3.5"; is.dispatchEvent(new Event("input", {bubbles: true})); box.querySelector('[data-pm="ulsp"]').click();
          box.innerHTML = SL.priceForm("MEM", "SA") + SL.useLineForm("MEM", "SA", {}); const r = {line: box.querySelector(".plp").value, sp: box.querySelector(".ulsp").value, odds: SL.pmFlip("+150")}; box.remove(); return r; });
        pm.line === "-5.5" && pm.sp === "-3.5" && pm.odds === "-150" ? ok("live line boxes: ± flips the sign and typed values survive a redraw") : bad("live ± / drafts: " + JSON.stringify(pm));
        // leaving for a wavefunction and coming back lands on the same screen (Dec 10)
        const rt = await p.evaluate(async () => { const pid = Object.keys(D.players.players || {})[0]; if (!pid) return "no players";
          await openPlayer(pid, "pts"); sessionStorage.setItem("pz-return", JSON.stringify({at: Date.now(), tab: "props", y: 0, card: {pid, stat: "pts", side: "Over", line: D.pc.line, y: 0}, game: null}));
          closeSheet(); go("today"); await restoreReturn(); await new Promise(x => setTimeout(x, 300));
          const r = store.get("tab") === "props" && $("sheet").classList.contains("on") && D.pc.p.pid === pid && !sessionStorage.getItem("pz-return"); closeSheet(); return r; });
        rt === true ? ok("back from a wavefunction: same tab and the same player card reopen") : bad("return from wavefunction: " + rt);
        // Carpet Bombs (Dec 10): every ladder names its game and shows its hit chance (or rungs hit) on the front
        await p.evaluate(() => { store.set("o-t-carpet", true); renderToday(); }); await p.waitForTimeout(2500);
        const cb = await p.evaluate(() => { const L = [...document.querySelectorAll("#b-t-carpet .ur")]; return {n: L.length, game: L.filter(e => / @ /.test(e.textContent)).length, rate: L.filter(e => /Hit chance:|Hit \d+ of \d+ rungs/.test(e.textContent)).length, empty: !!document.querySelector("#b-t-carpet .empty")}; });
        !cb.n && cb.empty ? ok("Carpet Bombs: no ladders tonight") : cb.n && cb.game === cb.n && cb.rate === cb.n ? ok(`Carpet Bombs: all ${cb.n} ladders name their game and show their hit chance`) : bad("Carpet Bombs cards: " + JSON.stringify(cb));
      } catch (e) { bad("5s: " + e.message); }
      console.log("5t. the game behind the game (spots)");
      try {
        const gid = await p.evaluate(() => { const S = D.situ || {}; const g = (D.players.games || []).find(x => (S.tonight || {})[x.espn_id] && x.state === "pre" && new Date(x.start) > Date.now()); return g && g.espn_id; });
        if (!gid) ok("no pre-game spots tonight (skipped)");
        else {
          await p.evaluate(g => { go("games"); openGame(g, "game"); }, gid); await p.waitForTimeout(1500);
          const s = await p.evaluate(() => { const c = document.querySelector("#gBody .spg"); return c ? {rows: c.querySelectorAll(".spr").length, tags: c.querySelectorAll(".spt").length, both: [...c.querySelectorAll(".spr")].every(r => r.querySelectorAll(".spq").length === 2), gold: c.querySelectorAll(".spt.y").length, proven: Object.values((D.situ || {}).study || {}).filter(x => x.proven).length} : null; });
          const want = await p.evaluate(g => { const T = D.situ.tonight[g]; return T.home.length + T.away.length; }, gid);
          s && s.rows === want && s.tags === s.rows ? ok(`spots card: ${s.rows} spots, each with a verdict tag`) : bad("spots card: " + JSON.stringify(s) + " want " + want);
          s && s.both ? ok("every spot shows both readings") : bad("a spot is missing one of its two readings");
          s && (s.gold === 0 || s.proven > 0) ? ok(`gold only for proven spots (${s.proven} proven)`) : bad("gold tag on an unproven spot");
        }
      } catch (e) { bad("5t: " + e.message); }
      console.log("5s. form ladder on the player card");
      try {
        const pid = await p.evaluate(() => { const r = propRows().find(x => x.line != null) || propRows()[0]; return r ? [r.pid, r.stat] : null; });
        if (!pid) ok("no props tonight (skipped)");
        else {
          await p.evaluate(x => { store.set("o-cg-match", true); openPlayer(x[0], x[1]); }, pid); await p.waitForTimeout(1500);
          const f = await p.evaluate(() => { const d = document.querySelector('[data-id="c-form"]'); if (!d) return null;
            return {rows: [...d.querySelectorAll(".fltab tbody tr")].map(r => r.cells[0].firstChild.textContent), chips: [...(d.querySelector(".flrow") || d).querySelectorAll(".fl")].map(x => x.className + ":" + x.textContent),
              gold: d.querySelectorAll(".fl.y").length, text: d.innerText}; });
          const want = ["L5", "L10", "L15", "L20", "Season"];
          f && want.every(w => f.rows.includes(w)) ? ok(`form ladder rows: ${f.rows.join(" ")}`) : bad("form ladder rows: " + JSON.stringify(f && f.rows));
          f && (f.chips.length === 2 || /Needs 12\+ games/.test(f.text)) ? ok(`form chips: ${f.chips.map(c => c.split(":")[1]).join(" | ")}`) : bad("form chips: " + JSON.stringify(f && f.chips));
          f && f.chips.every(c => !/\by\b/.test(c.split(":")[0]) || /★/.test(c)) ? ok("gold only on study-proven edges (★)") : bad("gold chip without a star");
          await p.evaluate(() => history.back()); await p.waitForTimeout(300);
        }
      } catch (e) { bad("5s: " + e.message); }
      console.log("5q. strength vs weakness: heat grid on the card, team-colored list on the Matchup tab");
      try {
        const pid = await p.evaluate(() => { const r = propRows().find(x => x.line != null) || propRows()[0]; return r ? [r.pid, r.stat] : null; });
        if (!pid) ok("no props tonight (skipped)");
        else {
          await p.evaluate(x => { store.set("o-cg-match", true); openPlayer(x[0], x[1]); }, pid); await p.waitForTimeout(1500);
          const c = await p.evaluate(() => { const d = document.querySelector('[data-id="c-svw"]'); if (!d) return null; const r = d.querySelectorAll(".svwg:not(.hd)"); if (r[0]) r[0].click();
            return {rows: r.length, meter: !!d.querySelector(".svwmt .bar"), det: (d.querySelector(".svwdet b") || {}).textContent || ""}; });
          c && c.rows > 0 && c.meter && c.det ? ok(`card heat grid: ${c.rows} rows, meter, tap shows "${c.det.slice(0, 40)}"`) : bad("card heat grid: " + JSON.stringify(c));
          await p.evaluate(() => history.back()); await p.waitForTimeout(300);
        }
        const gid = await p.evaluate(() => { const g = (D.players.games || [])[0]; return g && g.espn_id; });
        if (gid) {
          await p.evaluate(g => { go("games"); openGame(g, "match"); }, gid); await p.waitForTimeout(1500);
          // Matchup tab (redesigned Dec 10): a list read top to bottom, tags in the team colors, gold rows where a team excels, the old map folded
          const m = await p.evaluate(() => { const c = document.querySelector("#gBody .svw2"); if (!c) return null;
            const tags = [...c.querySelectorAll(".svp")], cols = new Set(tags.map(t => t.style.color));
            return {rows: c.querySelectorAll(".svr").length, sec: c.querySelectorAll(".svh").length, tags: tags.length, cols: cols.size, gold: c.querySelectorAll(".svr.ex .svx").length, ex: c.querySelectorAll(".svr.ex").length,
              head: /Edge |Even matchup/.test((c.querySelector(".svv") || {}).textContent || ""), total: /For the total/.test(c.textContent), map: !!c.querySelector("details .svwq"), rank: /(best|worst|softest|toughest)/.test(c.textContent)}; });
          m && m.sec === 2 && m.rows >= 2 && m.tags === m.rows && m.cols >= 1 && m.head && m.total && m.map && m.gold === m.ex
            ? ok(`strength vs weakness list: ${m.rows} rows in 2 sections, ${m.cols} team color${m.cols === 1 ? "" : "s"}, ${m.ex} gold "excels" row${m.ex === 1 ? "" : "s"}, ranks ${m.rank ? "shown" : "missing"}, map folded`)
            : bad("strength vs weakness list: " + JSON.stringify(m));
        }
      } catch (e) { bad("5q: " + e.message); }
      console.log("5u. readable card (Dec 11): team-color header, the call up top, 4 key numbers, readable text");
      try {
        const pid = await p.evaluate(() => { const r = propRows().find(x => x.line != null) || propRows()[0]; return r ? [r.pid, r.stat] : null; });
        if (!pid) ok("no props tonight (skipped)");
        else {
          await p.evaluate(x => openPlayer(x[0], x[1]), pid); await p.waitForTimeout(1500);
          const u = await p.evaluate(() => { const P = $("pane"), call = P.querySelector(".pcall");
            const small = [...P.querySelectorAll("*")].filter(e => e.childElementCount === 0 && e.textContent.trim() && e.offsetParent && parseFloat(getComputedStyle(e).fontSize) < 11.5 && !e.closest("svg,canvas")).length;
            const caps = [...P.querySelectorAll(".lbl,.kv .k,.seas .k")].filter(e => getComputedStyle(e).textTransform === "uppercase").length;
            return {team: P.classList.contains("team"), tc: getComputedStyle(P).getPropertyValue("--tch").trim(), call: !!call, keys: P.querySelectorAll(".pkeys > div").length,
              model: call ? /Model/.test(call.textContent) && /Book/.test(call.textContent) && /Edge/.test(call.textContent) : false, full: /The full case/.test(P.textContent), small, caps}; });
          u.team && u.tc && u.call && u.keys === 4 && u.model && u.full && u.small === 0 && u.caps === 0
            ? ok(`card: team header ${u.tc}, call box (model · book · edge), 4 key numbers, nothing under 11.5px, no all-caps labels`)
            : bad("readable card: " + JSON.stringify(u));
          await p.evaluate(() => history.back()); await p.waitForTimeout(300);
          const gone = await p.evaluate(() => $("pane").classList.contains("team"));
          !gone ? ok("team color cleared when the card closes") : bad("team color stuck after close");
        }
      } catch (e) { bad("5u: " + e.message); }
      console.log("5v. everything fits: no text runs off a phone screen on any Model tab, Tonight, Games, Players, My bets");
      try {
        const bad5v = [];
        for (const m of ["health", "book", "trends", "edge", "patterns", "professor", "sentinel", "orion", "synapse", "agent"]) {
          await p.evaluate(m => { store.set("msub", m); go("model"); renderModel(); }, m); await p.waitForTimeout(900);
          await p.evaluate(() => document.querySelectorAll("#v-model details").forEach(d => d.open = true)); await p.waitForTimeout(300);
          const o = await p.evaluate(() => [...document.querySelectorAll("#app *")].filter(e => e.offsetParent && !e.closest("svg,canvas,.seg,.chips,.tscroll") && e.getBoundingClientRect().width && (e.getBoundingClientRect().right > innerWidth + 1 || e.getBoundingClientRect().left < -1)).map(e => e.tagName + "." + e.className + "«" + e.textContent.trim().slice(0, 30) + "»").slice(0, 3));
          if (o.length) bad5v.push(m + ": " + o.join(" | "));
        }
        for (const v of ["today", "games", "players", "bets"]) {
          await p.evaluate(v => go(v), v); await p.waitForTimeout(800);
          const o = await p.evaluate(() => [...document.querySelectorAll("#app *")].filter(e => e.offsetParent && !e.closest("svg,canvas,.seg,.chips,.tscroll") && e.getBoundingClientRect().width && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className + "«" + e.textContent.trim().slice(0, 30) + "»").slice(0, 3));
          if (o.length) bad5v.push(v + ": " + o.join(" | "));
        }
        bad5v.length ? bad("text off screen: " + bad5v.join("; ")) : ok("no text runs off screen on Model (10 tabs), Tonight, Games, Players, My bets");
      } catch (e) { bad("5v: " + e.message); }
console.log("5w. whole words: no number, score, date, time or word splits across two lines on any Model tab, Tonight, Games, Players, My bets");
      try {
        const split = () => p.evaluate(() => { const out = new Set(); const roots = [document.querySelector("#app"), document.querySelector(".sheet")].filter(Boolean);
          for (const root of roots) { const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); let n; while ((n = w.nextNode())) { const el = n.parentElement; if (!el || !el.offsetParent || el.closest("svg,canvas,script,style")) continue;
            const re = /\S+/g; let m; while ((m = re.exec(n.textContent))) { if (m[0].length < 2 || m[0].length > 22) continue; const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
              const rs = [...r.getClientRects()].filter(x => x.width > 0), tops = new Set(rs.map(x => Math.round(x.top / 3))); if (tops.size > 1 && rs.length > 1) out.add(el.tagName + "«" + m[0] + "»"); } } }
          return [...out].slice(0, 4); });
        const bad5w = [];
        for (const m of ["health", "book", "trends", "edge", "patterns", "professor", "sentinel", "orion", "synapse", "agent"]) {
          await p.evaluate(m => { store.set("msub", m); go("model"); renderModel(); }, m); await p.waitForTimeout(900);
          await p.evaluate(() => document.querySelectorAll("#v-model details").forEach(d => d.open = true)); await p.waitForTimeout(500);
          const o = await split(); if (o.length) bad5w.push(m + ": " + o.join(" "));
        }
        for (const v of ["today", "games", "players", "bets"]) { await p.evaluate(v => go(v), v); await p.waitForTimeout(900); const o = await split(); if (o.length) bad5w.push(v + ": " + o.join(" ")); }
        bad5w.length ? bad("words split across lines: " + bad5w.join("; ")) : ok("no word or number is split across two lines");
      } catch (e) { bad("5w: " + e.message); }
console.log("5x. CLV follows the number: a better number than the close is positive, a worse one negative, price aside");
      try {
        const r = await p.evaluate(async () => {
          const day = "2026-12-20", t = day + "T20:00:00Z", out = {};
          D.lh = D.lh || {}; D.lh[day] = Promise.resolve({h: {props: {"k1|pra": [["2026-12-20T10:00:00Z", 30.5, 1.85, 1.95], ["2026-12-20T11:00:00Z", 36.5, 2.2, 1.7], ["2026-12-20T15:00:00Z", 33.5, 1.90, 1.90]]}}, d: {props: {"k1": {stat: "pra", name: "Test Player"}}}});
          const mk = (side, point, price) => ({id: "x", status: "open", placed: "2026-12-20T14:00:00Z", legs: [{market: "player_points_rebounds_assists", stat: "pra", player_id: "k1", player: "Test Player", side, outcome: side, point, price, commence: t}]});
          const cases = {overBetter: mk("Over", 30.5, 1.85), overWorse: mk("Over", 36.5, 2.2), underBetter: mk("Under", 36.5, 1.85), underWorse: mk("Under", 30.5, 2.2)};
          for (const [k, b] of Object.entries(cases)) { const m = await moveOf(b); out[k] = m && m.clv; }
          return out; });
        r.overBetter > 0 && r.underBetter > 0 && r.overWorse < 0 && r.underWorse < 0
          ? ok(`CLV sign follows the number (over 3 pts better ${(r.overBetter * 100).toFixed(1)}%, worse ${(r.overWorse * 100).toFixed(1)}%)`)
          : bad("CLV sign wrong: " + JSON.stringify(r));
      } catch (e) { bad("5x: " + e.message); }
console.log("5d. color rules and line history");
      try {
        const cr = await p.evaluate(async () => { const cs = getComputedStyle(document.documentElement), v = k => cs.getPropertyValue(k).trim().toLowerCase();
          const el = document.createElement("span"); el.className = "lean Under"; document.body.appendChild(el); const under = getComputedStyle(el).color; el.className = "lean Over"; const over = getComputedStyle(el).color; el.remove();
          const lossRGB = "rgb(255, 93, 115)", winRGB = "rgb(61, 220, 151)";
          D.dkRecent = D.dkRecent || await get("dk_recent.json", {}); const pl = Object.values(D.players.players).find(x => x.logs && x.logs.length > 3 && ["pts", "ast", "reb"].some(s => (D.dkRecent[x.pid + "|" + s] || []).length)); let hist = "";
          if (pl) { const s = ["pts", "ast", "reb"].find(s => (D.dkRecent[pl.pid + "|" + s] || []).length); hist = dkHistHtml(pl, s); }
          return {gold: v("--gold"), accent: v("--accent"), tagsNeutral: ![lossRGB, winRGB].includes(under) && ![lossRGB, winRGB].includes(over), hist: /<table/.test(hist) && !/class="m"|class="h"/.test(hist.replace(/<td class="(h|m)">/g, "")) , histNoRedOver: !/<td class="(h|m)">/.test(hist)}; });
        cr.gold !== cr.accent && cr.tagsNeutral && cr.histNoRedOver ? ok("Over/Under tags are neutral, amber is not the brand pink, line history O / U is not win/loss colored") : bad("color rules: " + JSON.stringify(cr));
      } catch (e) { bad("color rules: " + e.message); }
      // one side per prop (dropped best-bet cards are the morning record, so they are left out): every OVER/UNDER tag on every screen, for the same player-stat, must be the same side
      console.log("6. one side per prop on every screen");
      const seen = {};
      const grab = () => p.evaluate(() => [...document.querySelectorAll(".view.on [data-pid][data-stat]:not(.drop)")].map(el => {
        const t = el.querySelector(":scope > div > .lean, :scope .lean"); return t ? [el.dataset.pid + "|" + el.dataset.stat, t.textContent.trim()] : null; }).filter(Boolean));
      for (const t of ["today", "props"]) { await p.evaluate(v => go(v), t); await p.waitForTimeout(900);
        if (t === "props") { await p.evaluate(() => { setFlt("pre", "all"); }); await p.waitForTimeout(600); }
        for (const [k, v] of await grab()) (seen[k] = seen[k] || new Set()).add(v); }
      const gl = await p.evaluate(() => D.players.games.filter(g => g.state === "pre").map(g => g.espn_id));
      const up = await p.evaluate(() => D.players.games.filter(g => g.state === "pre" && new Date(g.start) > Date.now()).map(g => g.espn_id));
      for (const g of gl) { await p.evaluate(x => { go("games"); openGame(x, "props"); }, g); await p.waitForTimeout(500); for (const [k, v] of await grab()) (seen[k] = seen[k] || new Set()).add(v); }
      const two = Object.entries(seen).filter(([, v]) => v.size > 1);
      two.length ? bad(`${two.length} prop(s) shown with both sides: ${two.slice(0, 4).map(([k, v]) => k + " " + [...v].join("/")).join("; ")}`) : ok(`${Object.keys(seen).length} props tagged, one side each`);
      const gid = await p.evaluate(() => (D.players.games[0] || {}).espn_id);
      if (gid) for (const sub of ["game", "match", "props", "lines", "box"]) { const n = errs.length; await p.evaluate(([g, s]) => { go("games"); openGame(g, s); }, [gid, sub]); await p.waitForTimeout(800);
        errs.length === n ? ok(`game page · ${sub}`) : bad(`game page ${sub}: ${errs.slice(n).join(" | ")}`); }
      // Dec 8: the game page keeps every section: first game opened, a second game, and through a soft refresh
      if (!up.length) ok("game page research and Trend of the game: no pre-game game left (skipped)");
      else { const secs = () => p.evaluate(() => [...document.querySelectorAll("#gBody .lbl, #gBody h2")].map(x => x.textContent.trim().slice(0, 18)));
        await p.evaluate(() => { D._rs = undefined; D._rsP = null; D.ptd = undefined; }); await p.evaluate(x => { go("games"); openGame(x, "game"); }, up[0]);
        // wait for the research files themselves, not a fixed pause: on a busy machine 1.5s was not enough
        await p.waitForFunction(() => D._rs === 2, null, {timeout: 15000}).catch(() => {}); await p.waitForTimeout(1000);
        const a = await secs(); await p.evaluate(x => { go("games"); openGame(x, "game"); }, up[up.length - 1]); await p.waitForTimeout(1200);
        const b = await secs(); await p.evaluate(() => softRefresh(true)); await p.waitForTimeout(2500); const c2 = await secs();
        const lost = b.filter(x => !c2.includes(x)), research = a.some(x => /Sharp check|Head to head|Against the spread/.test(x));
        research && !lost.length ? ok(`game page: research on the first game opened, ${b.length} sections kept through a refresh`) : bad(`game page lost data: first-open research ${research}, lost on refresh ${lost.join(", ")}`);
        const gt = await p.evaluate(() => !!document.querySelector("#gBody") && [...document.querySelectorAll("#gBody .lbl")].some(x => /Trend of the game/.test(x.textContent)));
        const want = await p.evaluate(() => { const T = D.gtr; return !!(T && T.day === D.players.date && Object.values(T.games || {}).some(g => g.items && g.items.length)); });
        !want || gt ? ok(want ? "Trend of the game card on the game page" : "Trend of the game: no file for today yet") : bad("Trend of the game card missing"); }
      // the city: draws, opens a building, traces a bet to its end
      { const n = errs.length; await p.goto("http://localhost:8899/city.html"); await p.waitForTimeout(1500);
        const blds = await p.evaluate(() => document.querySelectorAll("#city .bld[data-co]").length);
        // inside a building: every desk is a room with a worker and a chart; walk to the next building and back out
        await p.evaluate(() => document.querySelector("#b-lab polygon").dispatchEvent(new MouseEvent("click", {bubbles: true}))); await p.waitForTimeout(1200);
        const rooms = await p.evaluate(() => [document.querySelectorAll("#inroom .room").length, document.querySelectorAll("#inroom .room .holo").length, document.querySelectorAll("#inroom .room .wk").length]);
        await p.evaluate(() => document.querySelector("#inroom .nextb").click()); await p.waitForTimeout(500);
        const next = await p.evaluate(() => document.querySelectorAll("#inroom .room").length);
        await p.evaluate(() => document.querySelector('#inroom [data-in="back"]').click()); await p.waitForTimeout(700);
        const out = await p.evaluate(() => !document.querySelector("#inroom") && document.querySelector("#city").style.display !== "none");
        rooms[0] >= 5 && rooms[1] === rooms[0] && rooms[2] === rooms[0] && next >= 2 && out ? ok(`city inside: ${rooms[0]} rooms, each with a worker and a chart; next building ${next} rooms; back to the city`) : bad(`city inside: rooms ${rooms}, next ${next}, back ${out}`);
        await p.evaluate(() => document.querySelector("#seg [data-v=trace]").click()); await p.waitForTimeout(800);
        const bets = await p.evaluate(() => document.querySelectorAll("#pane .bet").length);
        if (bets) { await p.evaluate(() => document.querySelector("#pane .bet").click()); await p.waitForTimeout(400);
          for (let i = 0; i < 40; i++) await p.evaluate(() => { const b = document.querySelector('#pane [data-act="next"]'); b && b.click(); }); }
        const end = await p.evaluate(() => (document.querySelector("#pane .ctl span") || {}).textContent || "");
        await p.evaluate(() => document.querySelector("#seg [data-v=coh]").click()); await p.waitForTimeout(500);
        errs.length === n && blds >= 10 && bets ? ok(`city: ${blds} buildings, ${bets} bets listed, trace reached ${end}, coherence opens`) : bad(`city: ${errs.slice(n).join(" | ") || `${blds} buildings, ${bets} bets`}`); }
      // live status: the run log replays desk by desk; a run in progress (GitHub) takes over the strip
      { const n = errs.length; let ghs = "in_progress";
        await p.unroute(/espn\.com|cdn\.|github\.com/);
        await p.route(/api\.github\.com/, r => r.fulfill({status: 200, contentType: "application/json", headers: {"access-control-allow-origin": "*"}, body: JSON.stringify({workflow_runs: [{id: 1, status: ghs, conclusion: null, created_at: new Date(Date.now() - 9000).toISOString(), run_started_at: new Date(Date.now() - 6000).toISOString()}]})}));
        const three = await new Promise(res => { const f = path.join(require("os").tmpdir(), "three-r128.min.js"); if (fs.existsSync(f) && fs.statSync(f).size > 3e5) return res(fs.readFileSync(f));
          require("https").get("https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js", r => { if (r.statusCode !== 200) return res(null); const ch = []; r.on("data", d => ch.push(d)); r.on("end", () => { const bf = Buffer.concat(ch); try { fs.writeFileSync(f, bf); } catch (e) {} res(bf); }); }).on("error", () => res(null)).setTimeout(15000, function () { this.destroy(); res(null); }); });
        await p.route(/cdnjs\.cloudflare\.com/, r => three ? r.fulfill({status: 200, contentType: "text/javascript", body: three}) : r.abort());
        await p.goto("http://localhost:8899/city.html"); await p.waitForTimeout(1200);
        const steps = (() => { try { return read("city_now.json").steps.length; } catch (e) { return 0; } })();
        const hasRp = await p.evaluate(() => !!document.querySelector("#rp"));
        if (!steps) ok("city live: no run log yet (the next agent run writes docs/data/city_now.json)");
        else if (!hasRp) ok("city live: replay control not on the old city page (Quantum's Circuit replays runs now)");
        else { await p.evaluate(() => { const r = document.querySelector("#rp"); if (r && r.textContent.includes("stop")) r.click(); });
          await p.evaluate(() => document.querySelector("#rp").click()); await p.waitForTimeout(600);
          const rpl = await p.evaluate(() => [document.querySelector("#now").classList.contains("run"), document.querySelector("#now em").textContent, document.querySelectorAll(".bld.act").length]);
          await p.evaluate(() => document.querySelector("#rp").click()); await p.waitForTimeout(13000);
          const busy = await p.evaluate(() => [document.querySelector("#b-spire").classList.contains("busy"), document.querySelector("#now b").textContent]);
          ghs = "completed";
          rpl[0] && /1\//.test(rpl[1]) && rpl[2] >= 1 && busy[0] ? ok(`city live: ${steps}-step run log replays desk by desk; a run in progress shows "${busy[1]}"`) : bad(`city live: replay ${rpl}, in progress ${busy}`); }
        // the 3D city: same towers and floors, tap a tower to go inside, 2D still there without WebGL or the library
        if (!three) ok("city 3D: skipped (three.js could not be fetched here)");
        else { await p.evaluate(() => document.querySelector('#mode [data-m="3d"]').click()); await p.waitForTimeout(4500);
          const gl = await p.evaluate(() => !!window.City3D && window.City3D.supported());
          if (!gl) ok("city 3D: skipped (no WebGL in this browser); 2D map stays");
          else { const s3 = await p.evaluate(() => { const cv = document.querySelector("#map3d canvas"), r = cv && cv.getBoundingClientRect(); return {cv: !!cv, w: r ? r.width : 0, svg: document.querySelector("#city").style.display, ctl: document.querySelectorAll(".c3ctl button").length, x: r ? r.left + r.width / 2 : 0, y: r ? r.top + r.height * .6 : 0}; });
            let inside = null; for (const dy of [0, -40, 40, -80, 80, -120]) { await p.mouse.click(s3.x, s3.y + dy); await p.waitForTimeout(700); inside = await p.evaluate(() => document.querySelectorAll("#inroom .room").length); if (inside) break; }
            await p.evaluate(() => { const x = document.querySelector('#inroom [data-in="back"]'); x && x.click(); }); await p.waitForTimeout(400);
            const back3 = await p.evaluate(() => document.querySelector("#map3d").style.display !== "none");
            await p.evaluate(() => document.querySelector('#mode [data-m="2d"]').click()); await p.waitForTimeout(300);
            const two = await p.evaluate(() => document.querySelector("#city").style.display !== "none" && document.querySelector("#map3d").style.display === "none");
            s3.cv && s3.w > 300 && s3.svg === "none" && s3.ctl === 6 && inside && back3 && two ? ok(`city 3D: draws, a tapped tower opens ${inside} rooms, back to 3D, switch back to 2D`) : bad(`city 3D: ${JSON.stringify(s3)}, inside ${inside}, back ${back3}, 2D ${two}`); } }
        if (errs.length !== n) bad("city live/3D: " + errs.slice(n).join(" | ")); }
      // Quantum: the header opens it; circuit gates, replay, lattice nodes, and a bet's wavefunction through Before / During / After
      { const n = errs.length; await p.goto("http://localhost:8899/index.html#today"); await p.waitForTimeout(1500);
        const link = await p.evaluate(() => !!document.querySelector('header a[href="quantum.html"]'));
        await p.goto("http://localhost:8899/quantum.html"); await p.waitForTimeout(1800);
        const c = await p.evaluate(() => ({runs: Q.runs.length, gates: document.querySelectorAll("#circ .gate").length, wires: document.querySelectorAll("#circ .names div").length, meas: document.querySelectorAll("#meas .mrow").length, tests: document.querySelectorAll("#tests .test").length}));
        if (c.gates) { await p.click("#circ .gate"); await p.waitForTimeout(200); }
        const gd = await p.evaluate(() => document.querySelector("#gdet").textContent.includes("gate 1 of"));
        await p.click("#sPlay"); await p.waitForTimeout(1300); const played = await p.evaluate(() => !!Q.playing && document.querySelectorAll("#circ .gate.hot").length === 1); await p.click("#sPlay");
        await p.click('#tabs [data-v="lattice"]'); await p.waitForTimeout(500);
        const nodes = await p.evaluate(() => document.querySelectorAll("#lat .nd").length); await p.evaluate(() => document.querySelector('#lat .nd[data-n="lab"]').dispatchEvent(new MouseEvent("click", {bubbles: true}))); await p.waitForTimeout(300);
        const nd = await p.evaluate(() => /entangled with \d+/.test(document.querySelector("#node").textContent));
        await p.click('#tabs [data-v="circuit"]'); await p.waitForTimeout(200);
        let wave = "no bets traced";
        if (c.meas) { await p.evaluate(() => document.querySelector("#meas .mrow").click()); await p.waitForTimeout(1500);
          const w = await p.evaluate(async () => { const r = {open: document.querySelector("#sheet").classList.contains("on"), cv: !!document.querySelector("#wcv"), states: W ? W.states.length : 0, k0: W ? W.k : -1};
            await new Promise(x => setTimeout(x, 2600)); r.played = W && W.k > r.k0; r.cap = (document.querySelector("#wcap").textContent || "").length > 10;
            document.querySelector("#wprev").click(); r.paused = W && !W.playing; r.log = document.querySelectorAll("#wlog .lg").length >= 1;
            closeWave(); r.closed = !document.querySelector("#sheet").classList.contains("on"); return r; });
          wave = w.open && w.cv && w.states > 1 && w.played && w.cap && w.paused && w.log && w.closed ? `wavefunction ${w.states} states, plays with narration, pauses` : "BAD " + JSON.stringify(w); }
        errs.length === n && link && c.runs && c.gates && gd && played && nodes >= 10 && nd && !/^BAD/.test(wave) ? ok(`Quantum: header link, ${c.runs} runs, ${c.gates} gates on ${c.wires} wires, replay, ${nodes} lattice nodes, ${c.tests} tests, ${wave}`)
          : bad(`Quantum: ${errs.slice(n).join(" | ")} link ${link} ${JSON.stringify(c)} gate ${gd} play ${played} nodes ${nodes} node ${nd} ${wave}`); }
      // Live bet cards (Dec 9): an open NBA prop of yours gets the live wavefunction strip; Orion's tab renders
      { const n = errs.length; await p.goto("http://localhost:8899/index.html#bets"); await p.waitForTimeout(1500);
        const made = await p.evaluate(async () => { const S = await get("sims.json", null), g = S && Object.entries(S.games || {})[0]; if (!g) return false;
          const pid = Object.keys(g[1].players)[0], pl = g[1].players[pid];
          L.book.bets.push({id: "chk-lw", status: "open", source: "you", playbook: "manual", placed: new Date().toISOString(), stake: 5, dec: 1.9, legs: [{sport: "basketball_nba", market: "player_rebounds", stat: "reb", side: "Over", point: Math.round(pl.s.reb[0]) + .5, player_id: pid, espn_id: g[0], player: pl.name, price: 1.9, commence: g[1].start}]});
          syncManual(); return true; });
        let lw = "no sims file";
        if (made) { await p.evaluate(() => { go("bets"); }); await p.waitForTimeout(800);
          await p.evaluate(() => { const F = D.bf || {}; F.who = "you"; F.status = "open"; D.bfOpen = new Set([...document.querySelectorAll("details.bday")].map(d => d.dataset.day)); betList(); document.querySelectorAll("details.bday").forEach(d => d.open = true); }); await p.evaluate(() => liveTick()); await p.waitForTimeout(2500);
          lw = await p.evaluate(() => { const el = document.querySelector('.lwv[data-wave="mybet-chk-lw-0"]'); return el ? (el.querySelector("svg") && /\d+%/.test(el.textContent) ? "ok" : "strip without cloud or chance") : "no strip"; });
          await p.evaluate(() => { L.book.bets = L.book.bets.filter(b => b.id !== "chk-lw"); syncManual(); }); }
        // the wavefunction on a player card: plays, narrates, follows the stat switcher
        let cw = "no sims file";
        if (made) { const pid = await p.evaluate(async () => { const S = await get("sims.json", null), g = Object.values(S.games)[0]; return Object.keys(g.players).find(k => g.players[k].h && g.players[k].h.reb); });
          if (pid) { await p.evaluate(id => openPlayer(id, "reb"), pid); await p.waitForTimeout(1500);
            cw = await p.evaluate(async () => { const r = {pw: !!document.querySelector("#pcWave .pw"), n: +(document.querySelector("#pwK") || {}).max || 0};
              await new Promise(x => setTimeout(x, 1500));
              r.now = +(document.querySelector("#pwK") || {}).value === r.n; r.still = (document.querySelector("#pwPlay") || {}).textContent === "▶"; r.cap = (document.querySelector("#pwCap").textContent || "").length > 10;
              const c = document.querySelector("#pwCv"); c.scrollIntoView({block: "center"}); await new Promise(x => setTimeout(x, 300)); const a1 = c.toDataURL().length; await new Promise(x => setTimeout(x, 600)); r.float = c.toDataURL().length !== a1;
              document.querySelector("#pwPlay").click(); await new Promise(x => setTimeout(x, 2400)); r.played = +(document.querySelector("#pwK") || {}).value > 0 && +(document.querySelector("#pwK") || {}).value < r.n; document.querySelector("#pwPlay").click();
              const sw = document.querySelector('#cst button[data-s="pts"]'); if (!sw) return "BAD no stat chips " + JSON.stringify(r); sw.click(); await new Promise(x => setTimeout(x, 1200)); r.sw = /points|PTS/i.test((document.querySelector(".pwt") || {}).textContent || "");
              history.back(); return r.pw && r.n > 3 && r.now && r.still && r.float && r.played && r.cap && r.sw ? "ok (opens on now, floats, ▶ replays)" : "BAD " + JSON.stringify(r); }); await p.waitForTimeout(400); } }
        await p.evaluate(() => { go("model"); }); await p.waitForTimeout(300);
        await p.evaluate(() => { const b = document.querySelector('#mSeg [data-m="orion"]'); if (b) b.click(); }); await p.waitForTimeout(800);
        const ot = await p.evaluate(() => (document.querySelector("#v-orion") || {}).textContent || "");
        errs.length === n && (lw === "ok" || lw === "no sims file") && (/^ok/.test(cw) || cw === "no sims file") && /Orion/.test(ot) ? ok(`live bet card: wavefunction strip ${lw}; player card wavefunction ${cw}; Orion tab renders`) : bad(`live bet card: ${lw}; card wave ${cw}; Orion tab ${ot.slice(0, 80)}; ${errs.slice(n).join(" | ")}`); }
      await b.close();
    } catch (e) { bad("ui: " + e.message); }
    srv.close();
  }
  console.log(fails ? `\n${fails} check(s) failed` : "\nall checks passed");
  process.exit(fails ? 1 : 0);
})();
