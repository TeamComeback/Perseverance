// The Storyteller (Dec 8 2026): makes every card tell its own story instead of the slate's.
// The case (docs/case.js) lists every reason that applies; on a busy night most cards share the same few
// (sim, projection, last-10 average, the league's under rate, the game-line backtest). The Storyteller reads the
// whole slate first, then for each card:
//   1. folds sim + projection + average into one "the numbers" line (they usually say the same thing),
//   2. moves sentences that are word-for-word the same on 3+ cards into slate notes, shown once,
//   3. ranks each reason by its weight times how rare it is tonight, so the reason that is special to this
//      player, game or side leads and the ones on most cards sink (dimmed, never deleted),
//   4. names the story's angle (Role, Matchup, Shots, Form, Spot, Script, Market, Minutes, Schedule, Model) and writes a
//      lead from the top distinctive reason plus the main risk.
// It never changes a probability, a pick or a price. Every word it shows comes from the case's own sentences or
// the card's own numbers. Shared by tools/sim_all.js (node), docs/refresh.js and the player card.
// Each priced prop's angle is logged in case_log.json and graded, so best.json -> patterns.angles shows which
// stories actually cash.
(() => {
const ANGLE = {
  "teammate out": "Role", "who's out": "Role", usage: "Role", role: "Role", "role tonight": "Role",
  minutes: "Minutes", availability: "Minutes", injury: "Minutes",
  rest: "Schedule", schedule: "Schedule",
  blowout: "Script", "game script": "Script",
  matchup: "Matchup", "similar players": "Matchup", history: "Matchup", "matchup strength": "Matchup", chances: "Matchup", context: "Matchup",
  "shot diet": "Shots",
  venue: "Spot", "tonight's spot": "Spot",
  "recent form": "Form", trend: "Form", season: "Form", cushion: "Form", "thin margin": "Form", "vs his lines": "Form",
  "second market": "Market", "line move": "Market", market: "Market", price: "Market", "our book": "Market", Vegas: "Market",
  "the numbers": "Model", projection: "Model", simulation: "Model", average: "Model", "team model": "Model", "model record": "Model", "league pattern": "Model", "model's record": "Model"
};
const NUMS = ["simulation", "projection", "average"];
const f1 = v => (Math.round(v * 10) / 10).toFixed(1).replace(/\.0$/, "");
const pc = v => Math.round(v * 100) + "%";
const COMMON = 0.6, MIN_SLATE = 8, NOTE_MIN = 3;

const all = (c, k) => (c.case[k] || []).concat(c.case["more_" + k] || []);
// sim + projection + last-10 average -> one line, when the card carries the numbers to write it
function merge(arr, c) {
  arr = (arr || []).slice();
  const nums = arr.filter(b => NUMS.includes(b.tag));
  if (nums.length < 2 || !c || c.point == null) return arr;
  const has = t => nums.some(b => b.tag === t), parts = [];
  if (has("simulation") && c.sim != null) parts.push(`sim average ${f1(c.sim)}`);
  if (has("projection") && c.proj != null) parts.push(`projection ${f1(c.proj)}`);
  if (has("average") && c.avg10 != null) parts.push(`last-10 average ${f1(c.avg10)}`);
  if (parts.length < 2) return arr;
  const word = (c.side || "").toLowerCase();
  const t = parts.join(", ").replace(/^./, s => s.toUpperCase()) + ` against a line of ${c.point}`
    + (has("simulation") && c.p_sim != null ? `; ${word} in ${pc(c.p_sim)} of 10,000 simulated games` : "") + ".";
  const w = Math.max(...nums.map((b, i) => b.w != null ? b.w : 1.5));
  const at = arr.indexOf(nums[0]);
  const out = arr.filter(b => !NUMS.includes(b.tag));
  out.splice(Math.min(at, out.length), 0, {tag: "the numbers", t, w});
  return out;
}

// what tonight's whole board looks like: how often each reason appears, and sentences repeated word for word
function slate(cards, pat) {
  const cnt = {}, txt = {}, games = {}; let n = 0;
  for (const c of cards || []) {
    if (!c || !c.case) continue;
    n++;
    const seen = new Set();
    for (const [s, arr] of [["f", all(c, "for")], ["a", all(c, "against")]]) for (const b of merge(arr, c)) {
      const k = s + "|" + b.tag;
      if (!seen.has(k)) { seen.add(k); cnt[k] = (cnt[k] || 0) + 1; }
      txt[b.t] = (txt[b.t] || 0) + 1; (games[b.t] = games[b.t] || new Set()).add(c.espn_id);
    }
  }
  const share = {};
  for (const [k, v] of Object.entries(cnt)) share[k] = Math.round(v / Math.max(1, n) * 1000) / 1000;
  // word-for-word the same on several cards from different games: a fact about the night, said once.
  // (The same sentence on cards from one game, like that game's blowout risk, stays on the cards.)
  const isNote = (t, v) => games[t].size >= 2 && (v >= NOTE_MIN && v >= 0.15 * n || n < MIN_SLATE && v >= 2 && v >= 0.5 * n);
  const notes = Object.entries(txt).filter(([t, v]) => isNote(t, v)).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([t, v]) => ({t, n: v}));
  return {n, share, notes, rec: record(pat)};
}

// how each reason has done once graded (best.json -> patterns, every priced prop since Nov 11): a reason that has
// paid when it argued for a play, or whose warning has come true when it argued against, gets more say in the lead
function record(pat) {
  if (!pat || !pat.tags || !pat.n) return null;
  let w = 0, l = 0;
  for (const v of Object.values(pat.conv || {})) { w += v[0] || 0; l += v[1] || 0; }
  const base = w + l ? w / (w + l) : 0.5, out = {base: Math.round(base * 1000) / 1000, f: {}, a: {}};
  for (const [t, v] of Object.entries(pat.tags)) for (const s of ["f", "a"]) { const [x, y] = v[s] || [0, 0]; if (x + y >= 40) out[s][t] = [x, y]; }
  return out;
}
function recMult(R, s, tag) {
  const r = R && R[s] && R[s][tag]; if (!r) return 1;
  const q = (r[0] + 20 * R.base) / (r[0] + r[1] + 20), d = s === "f" ? q - R.base : R.base - q;   // shrunk toward the base rate
  return Math.max(0.75, Math.min(1.3, 1 + 4 * d));
}

const LEADS = new WeakMap();   // slate -> opening lines already taken by an earlier card (kept out of best.json)

function tell(c, S) {
  if (!c || !c.case) return null;
  S = S || {n: 0, share: {}, notes: []};
  const notes = new Set((S.notes || []).map(x => x.t)), big = (S.n || 0) >= MIN_SLATE;
  const prep = (s, arr) => merge(arr, c).filter(b => !notes.has(b.t)).map((b, i) => {
    const w = b.w != null ? b.w : 2 - i * 0.25, sh = S.share[s + "|" + b.tag], d = sh == null ? 1 : 1 - sh;
    return {tag: b.tag, t: b.t, w, rare: Math.round(d * 100) / 100, s: w * (0.15 + 0.85 * d) * recMult(S.rec, s, b.tag), common: !!(big && sh != null && sh >= COMMON)};
  }).sort((a, b) => (a.common - b.common) || (b.s - a.s));
  // up to 5 for and 4 against are shown, as before; reasons most cards share go last and are the first to fold
  const F = prep("f", all(c, "for")).slice(0, 5), A = prep("a", all(c, "against")).slice(0, 4);
  // no two cards open with the same line while the later one has another reason to lead with
  const used = LEADS.get(S), free = b => !used || !used.has(b.t);
  const top = F.find(b => free(b) && !b.common && b.tag !== "the numbers") || F.find(b => free(b) && !b.common) || F.find(free) || F[0] || null;
  const risk = A.find(b => !b.common) || A[0] || null;
  const angle = top ? (ANGLE[top.tag] || "Model") : "Price";
  const shared = all(c, "for").concat(all(c, "against")).filter(b => notes.has(b.t)).length;
  const out = b => ({tag: b.tag, t: b.t, ...(b.common ? {common: 1} : {})});
  return {angle, lead: top ? top.t : null, lead_tag: top ? top.tag : null, risk: risk ? risk.t : null, risk_tag: risk ? risk.tag : null,
    shared, case: {for: F.map(out), against: A.map(out)}};
}

// the one-line verdict, from the story's own top reasons (not the slate-wide ones every card shares)
function verdict(st, tier) {
  if (!st) return null;
  const f = st.case.for.filter(b => !b.common && b.tag !== "the numbers").slice(0, 2).map(b => b.tag);
  const lead = f.length ? f.join(" and ") + (f.length > 1 ? " line up" : " carries it") : "the numbers are the case";
  return `${tier ? tier + " · " : ""}${st.angle} story: ${lead}${st.risk_tag ? `; main risk: ${st.risk_tag}` : ""}.`;
}

// apply to a card in place: reorder its case, add .story, rewrite .verdict
function apply(x, S, tier) {
  const st = tell(x, S);
  if (!st) return x;
  if (S && st.lead) LEADS.set(S, (LEADS.get(S) || new Set()).add(st.lead));
  x.case = st.case;
  x.story = {angle: st.angle, lead: st.lead, lead_tag: st.lead_tag, risk: st.risk, risk_tag: st.risk_tag, shared: st.shared};
  x.verdict = verdict(st, tier || x.tier);
  return x;
}

const api = {ANGLE, merge, slate, tell, verdict, apply};
if (typeof window !== "undefined") window.STORY = api;
if (typeof module !== "undefined") module.exports = api;
})();
