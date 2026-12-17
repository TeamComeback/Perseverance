#!/usr/bin/env node
// Widget feed (Dec 16 2026): works out the owner's open bets for the "Open Bets" iPhone widget and saves them in ONE small
// file, docs/data/widget_bets.json. Before, the phone downloaded ~2 MB (bets, DraftKings history, prop logs, scoreboard and a
// box score per game) on every refresh and iOS cut it off mid-load. Now this runs on GitHub (every agent run and whenever
// manual_import.json changes), the phone fetches ~10 KB. Free: local files + ESPN's public scoreboard and box scores.
// The grading logic below is the widget's own, moved here unchanged. Only the owner's slips (manual_import.json), never the agent's paper bets.
// If ESPN can't be reached the file is NOT rewritten: the old picture stays instead of a worse one.
"use strict";
const fs = require("fs"), path = require("path");
const DOCS = path.join(__dirname, "..", "docs", "data");
const OUT = path.join(DOCS, "widget_bets.json");
const local = rel => { try { return JSON.parse(fs.readFileSync(path.join(DOCS, rel), "utf8")); } catch (e) { return null; } };
let failed = "";
const sleep = ms => new Promise(r => setTimeout(r, ms));
// ESPN with retries: a real failure (not a 404 on a game that doesn't exist yet) stops the whole write.
const getJSON = async url => { for (let i = 0; i < 3; i++) { try { const r = await fetch(url); if (r.ok) return await r.json(); if (r.status === 404) return null; } catch (e) {} await sleep(1500 * (i + 1)); } failed = failed || url; return null; };
const DATA = "";
const DAY = 86400000;
const dayAt = (year, month, day) => Date.UTC(year, month - 1, day) / DAY;
const FORMATS = new Map(), formatOf = (locale, options) => { const key = locale + JSON.stringify(options); if (!FORMATS.has(key)) FORMATS.set(key, new Intl.DateTimeFormat(locale, options)); return FORMATS.get(key); };
const dayOf = (when, zone) => {
  if (typeof when === "string" && /^\d{4}-\d{2}-\d{2}([T ][\d:.]+)?$/.test(when)) return dayAt(+when.slice(0, 4), +when.slice(5, 7), +when.slice(8, 10));
  if (typeof when === "number" && Math.abs(when) < 1e7) return when;
  const date = new Date(typeof when === "number" && when >= 1e9 && when < 4e9 ? when * 1000 : when ?? NaN), p = {};
  if (isNaN(date)) return NaN;
  for (const { type, value } of formatOf("en-US", { timeZone: zone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(date)) p[type] = +value;
  return dayAt(p.year, p.month, p.day);
};
const dstr = (day, sep) => { const x = new Date(day * DAY); return x.getUTCFullYear() + sep + String(x.getUTCMonth() + 1).padStart(2, "0") + sep + String(x.getUTCDate()).padStart(2, "0"); };

const ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=";
const SB = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=";
const ET = "America/New_York", H = 3600000;
const slate = ms => dayOf(ms - 6 * H, ET);   // the betting night runs until 6am ET
const STAT = { pts: "pts", reb: "reb", ast: "ast", tpm: "3pm", pra: "pra", ra: "r+a", pr: "p+r", pa: "p+a", stl: "stl", blk: "blk", sb: "stl+blk", tov: "tov" };
// The surname ("Porter Jr."), or the first name when the surname is too long to fit a row ("Giannis" for Antetokounmpo).
const short = n => { const p = String(n || "").split(" ");
  if (p.length < 2) return p[0] || "Bet";
  const last = /^(Jr\.?|Sr\.?|II|III|IV)$/.test(p[p.length - 1]) ? p.slice(-2).join(" ") : p[p.length - 1];
  return last.length > 11 ? p[0] : last; };
// One game from ESPN: state, clock words, team scores, player stat lines.
const gameOf = d => { const c = d?.header?.competitions?.[0]; if (!c) return null; const ty = c.status?.type || {};
  const teams = (c.competitors || []).map(x => ({ ab: x.team?.abbreviation, name: x.team?.displayName || "", home: x.homeAway === "home", score: +x.score || 0 }));
  const players = {}; for (const side of d.boxscore?.players || []) for (const st of side.statistics || []) for (const a of st.athletes || []) {
    const k = st.keys || [], v = key => { const i = k.indexOf(key); return i < 0 ? 0 : parseInt(String(a.stats?.[i] ?? "0").split("-")[0]) || 0; };
    if (a.didNotPlay || !a.stats?.length) continue;
    const pts = v("points"), reb = v("rebounds"), ast = v("assists"), stl = v("steals"), blk = v("blocks");
    const line = { pts, reb, ast, stl, blk, tov: v("turnovers"), tpm: v("threePointFieldGoalsMade-threePointFieldGoalsAttempted"), pra: pts + reb + ast, ra: reb + ast, pr: pts + reb, pa: pts + ast, sb: stl + blk };
    players[a.athlete?.id] = line; players[(a.athlete?.displayName || "").toLowerCase()] = line; }
  return { state: ty.state, detail: ty.shortDetail || "", teams, players }; };

// The night's slate from the scoreboard: id, tip, state, "AWAY @ HOME".
const boardOf = async night => ((await getJSON(SB + dstr(night, "")))?.events || []).map(e => { const c = e.competitions?.[0]?.competitors || [], ab = x => x?.team?.abbreviation || "";
  return { id: e.id, tip: Date.parse(e.date) || 0, state: e.status?.type?.state || "pre", teams: ab(c.find(x => x.homeAway === "away")) + " @ " + ab(c.find(x => x.homeAway === "home")),
    sides: c.map(x => ({ ab: ab(x), name: x.team?.displayName || "", home: x.homeAway === "home", score: +x.score || 0 })) }; });

const gradeLeg = (L, g) => {
  const p = +L.point, side = String(L.side || "").toLowerCase(), over = /over/.test(side) || /over/i.test(L.outcome || ""), under = /under/.test(side) || /under/i.test(L.outcome || "");
  if (L.result) return { v: L.actual ?? null, st: L.result === "win" ? "win" : L.result === "loss" ? "loss" : L.result };
  if (!g || g.state === "pre") return { v: null, st: "pre" };
  const fin = g.state === "post", m = String(L.market || "");
  const team = g.teams.find(x => (L.outcome || "").startsWith(x.ab + " ") || (L.outcome || "").includes(x.name)) || null, opp = team && g.teams.find(x => x !== team);
  let v;
  if (L.player) { const line = g.players[L.player_id] || g.players[L.player.toLowerCase()]; if (!line) return { v: 0, st: fin ? "void" : "live" }; v = line[L.stat] ?? 0; }
  else if (m === "spreads" && team) { v = team.score - opp.score; const x = v + p; return { v, st: !fin ? "live" : x > 0 ? "win" : x < 0 ? "loss" : "push" }; }
  else if (m === "h2h" && team) { v = team.score - opp.score; return { v, st: !fin ? "live" : v > 0 ? "win" : "loss" }; }
  else if (m === "totals") v = g.teams.reduce((a, x) => a + x.score, 0);
  else if (team) v = team.score;
  else return { v: null, st: fin ? "void" : "live" };
  if (fin) return { v, st: v === p ? "push" : (over ? v > p : v < p) ? "win" : "loss" };
  if (v > p) return { v, st: over ? "win" : under ? "loss" : "live" };
  return { v, st: "live" };
};

// CLV before tip: his price against DraftKings' price now on his side. Same number: price ratio. Number moved: points, + when it moved his way.
const sideOf = L => { const s = L.side + " " + L.outcome; return /under/i.test(s) ? "U" : /over/i.test(s) ? "O" : ""; };
const amer = d => (d >= 2 ? "+" + Math.round((d - 1) * 100) : "−" + Math.round(100 / (d - 1)));
const n1 = x => String(Math.round(x * 10) / 10);
const clvOf = (L, dkh) => {
  const sd = sideOf(L), p = +L.point, mine = +L.price; if (!sd || !(mine > 1) || !dkh) return null;
  let hist, li;
  if (L.player) { hist = dkh.props?.[L.player_id + "|" + L.stat]; li = 1; }
  else if (L.market === "totals") { hist = dkh.games?.[L.espn_id]; li = 4; }
  else return null;
  const row = hist && hist[hist.length - 1]; if (!row) return null;
  const line = row[li], over = row[li + 1], under = row[li + 2];
  const dec = sd === "O" ? over : under; if (!(dec > 1) || !(over > 1) || !(under > 1) || !(line >= 0)) return null;
  const same = Math.abs(line - p) < 0.01, pct = (mine / dec - 1) * 100, pts = sd === "O" ? line - p : p - line, pSide = (1 / dec) / (1 / over + 1 / under);
  // DraftKings' own path on his side: line when it moved, else price. Open, now, number of moves, and a short trail.
  const di = li + (sd === "O" ? 1 : 2), first = hist[0], moved = hist.some(r => Math.abs(r[li] - first[li]) > 0.01);
  const xs = hist.map(r => (moved ? r[li] : r[di])).filter(x => typeof x === "number"), step = Math.ceil(xs.length / 16);
  const tr = xs.length < 2 ? null : xs.filter((x, k) => k % step === 0 || k === xs.length - 1);
  const lo = tr ? Math.min(...tr) : 0, hi = tr ? Math.max(...tr) : 0, pad = (hi - lo) * 0.25 || 0.5;
  return { line, pct: same ? Math.round(pct * 10) / 10 : null, pts: same ? 0 : Math.round(pts * 10) / 10, ok: same ? pct >= 0 : pts > 0, dp: Math.round(pSide * 100), sd, pt: n1(p),
    mine: amer(mine), now: (same ? "" : n1(line) + " ") + amer(dec), open: n1(first[li]) + (first[di] > 1 ? " " + amer(first[di]) : ""), mv: hist.length - 1,
    tr, dom: tr ? [lo - pad, hi + pad] : null };
};
// The model's chance on his side through the day, from the prop log (model blended with the price, at DraftKings' line then).
const waveOf = (L, plog) => { const sd = sideOf(L), rows = plog?.props?.[L.player_id + "|" + L.stat], i = plog?.fields?.indexOf("pm"); if (!L.player || !sd || !rows || !(i >= 0)) return null;
  const at = rows[rows.length - 1][plog.fields.indexOf("line")];
  const xs = rows.map(r => r[i]).filter(x => typeof x === "number").map(x => Math.round((sd === "O" ? x : 1 - x) * 100) / 100); if (xs.length < 2) return null;
  const step = Math.ceil(xs.length / 20), out = xs.filter((x, k) => k % step === 0 || k === xs.length - 1); return { xs: out, at }; };

// A single spread bet: team, number, score, and the margin against the number (+ covers, − is that far away).
const spreadOf = (L, g, side) => {
  const sides = g?.teams || side?.sides || [], out = String(L.outcome || ""), state = g?.state || side?.state || "pre";
  const me = sides.find(x => out.startsWith(x.ab + " ") || (x.name && out.includes(x.name))), opp = me && sides.find(x => x !== me), p = +L.point || 0;
  const full = me?.name || out.replace(/\s*[+-][\d.]+$/, ""), on = state !== "pre" && opp;
  const score = x => x.ab + " " + x.score, away = sides.find(x => !x.home), home = sides.find(x => x.home);
  return { team: /Trail Blazers$/.test(full) ? "Trail Blazers" : full.split(" ").pop(), line: p ? (p > 0 ? "+" : "−") + n1(Math.abs(p)) : "PK",
    m: on ? me.score - opp.score + p : null, score: on ? score(away) + " @ " + score(home) : "" };
};

// A slip as 1 row: who, what, the live value against the line, and its state.
const betOf = (it, games, ext) => {
  const legs = it.legs || (it.leg ? [it.leg] : []), L = legs[0] || {}, g = games[L.espn_id];
  const res = legs.map(l => gradeLeg(l, games[l.espn_id])), sts = res.map(r => r.st);
  const fileSt = { won: "win", lost: "loss", push: "push", void: "void", "cashed out": "void" }[it.result];
  const st = fileSt || (sts.includes("loss") ? "loss" : sts.every(s => ["win", "void", "push"].includes(s)) ? (sts.every(s => s === "void") ? "void" : "win") : sts.includes("live") ? "live" : "pre");
  const dec = it.dec || (legs.length === 1 ? +L.price : 0) || 1, tip = Date.parse(L.commence) || 0;
  const two = legs.length > 1;
  const nm = l => l.player ? short(l.player) : l.market === "totals" ? (ext.teams[l.espn_id] || short(l.away) + " @ " + short(l.home)) : String(l.outcome || "Bet").split(" ")[0];
  const name = two ? legs.slice(0, 2).map(nm).join(" + ") + (legs.length > 2 ? " +" + (legs.length - 2) : "") : nm(L);
  const side = sideOf(L);
  const what = two ? legs.length + "-leg " + (it.sgp ? "SGP" : "parlay") : L.player ? side + " " + L.point + " " + (STAT[L.stat] || L.stat || "") : L.market === "totals" ? side + " " + L.point : String(L.outcome || "").replace(/^(\S+) /, "");
  const hits = sts.filter(s => s === "win").length, v = two ? hits + "/" + legs.length : res[0]?.v;
  const share = two ? hits / legs.length : L.player || L.market === "totals" ? (res[0]?.v || 0) / (+L.point || 1) : 0;
  const clock = g ? (g.state === "post" ? "Final" : g.state === "in" ? g.detail.replace(/^(.*) - (\d)\w*$/, "Q$2 $1") : "") : "";
  const teams = g ? g.teams.filter(x => !x.home).concat(g.teams.filter(x => x.home)).map(x => x.ab).join(" @ ") : (L.away && L.home ? short(L.away) + " @ " + short(L.home) : "");
  // Live or final game: the score, away–home, in the row's second line (the clock is already in clock).
  const sc = g && g.teams.length === 2 && g.state !== "pre" ? g.teams.filter(x => !x.home).concat(g.teams.filter(x => x.home)).map(x => x.ab + " " + x.score).join("–").replace(/^(\S+) (\d+)–(\S+) (\d+)$/, "$1 $2–$4 $3") : "";
  const pre = st === "pre" && !two, clv = pre ? clvOf(L, ext.dkh) : null, wave = pre && clv ? waveOf(L, ext.plogs[L.espn_id]) : null;
  const sp = !two && L.market === "spreads" ? spreadOf(L, g, ext.board?.[L.espn_id]) : null;
  return { id: it.id, sp, name, what, v: v ?? null, share: Math.max(0, Math.min(1, share)), st, tip, clock, sc, teams, stake: +it.stake || 0, win: (+it.stake || 0) * (dec - 1), clv, wave: wave && wave.xs, mp: wave && clv && Math.abs(wave.at - clv.line) < 0.01 ? Math.round(wave.xs[wave.xs.length - 1] * 100) : null, url: L.espn_id ? "https://www.espn.com/nba/game/_/gameId/" + L.espn_id : "https://www.espn.com/nba/scoreboard" };
};
const ORDER = { live: 0, pre: 1, win: 2, loss: 2, push: 2, void: 2 };

(async () => {
  const doc = local("manual_import.json"), items = doc?.items || [], now = Date.now();
  if (!doc) { console.log("widget feed: manual_import.json missing, nothing written"); process.exit(1); }
  // The slate rolls forward once every game of the night is final.
  let night = slate(now), board = await boardOf(night);
  if (board.length && board.every(g => g.state === "post")) { night++; board = await boardOf(night); }
  const tipOf = it => Date.parse((it.legs || [it.leg])[0]?.commence) || 0, legsOf = it => it.legs || [it.leg];
  // The same bet logged twice (same legs and stake) shows once; a settled copy wins over an open one.
  const sig = it => legsOf(it).map(l => [l.espn_id, l.player_id || l.market, l.stat || l.outcome, sideOf(l), l.point].join("|")).sort().join("~") + "#" + (+it.stake || 0);
  const once = new Map();
  for (const it of items) { if (!(it.leg || it.legs) || slate(tipOf(it)) !== night) continue; const k = sig(it), old = once.get(k); if (!old || (it.result && !old.result)) once.set(k, it); }
  const pick = [...once.values()];
  const started = Object.fromEntries(board.map(g => [g.id, g.state !== "pre"]));
  const begun = l => l.espn_id in started ? started[l.espn_id] : Date.parse(l.commence) <= now;
  const ids = [...new Set(pick.filter(it => !it.result).flatMap(legsOf).filter(begun).map(l => l.espn_id).filter(Boolean))].slice(0, 12);
  const games = {};
  await Promise.all(ids.map(async id => { const g = await getJSON(ESPN + id); if (g) games[id] = gameOf(g); }));
  // Before tip: DraftKings' line history (price now) and the prop log (model chance through the day), both free, both local files.
  const waiting = pick.filter(it => !it.result && it.leg && !begun(it.leg)), day = dstr(night, "-");
  const ext = { dkh: waiting.length ? local("dkh/" + day + ".json") : null, plogs: {}, teams: Object.fromEntries(board.map(g => [g.id, g.teams])), board: Object.fromEntries(board.map(g => [g.id, g])) };
  for (const id of [...new Set(waiting.filter(it => it.leg.player).map(it => it.leg.espn_id))].slice(0, 6)) ext.plogs[id] = local("proplog/" + day + "/" + id + ".json");
  if (failed) { console.log("widget feed: could not reach " + failed + ", file not rewritten"); process.exit(1); }
  const bets = pick.map(it => betOf(it, games, ext));
  bets.sort((a, b) => ORDER[a.st] - ORDER[b.st] || a.tip - b.tip);
  const out = { updated: new Date(now).toISOString(), night: day, source: doc.updated || null, bets: bets.slice(0, 14),
    next: board.filter(g => g.state === "pre").sort((a, b) => a.tip - b.tip).slice(0, 6).map(g => ({ teams: g.teams, tip: g.tip })) };
  fs.writeFileSync(OUT, JSON.stringify(out));
  console.log("widget feed: " + out.bets.length + " bets for " + day + ", " + (JSON.stringify(out).length / 1024).toFixed(1) + " KB");
})();
