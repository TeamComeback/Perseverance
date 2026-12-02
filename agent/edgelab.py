"""Edge Lab: an always-learning search for NBA points-prop edges (trial: points props + Kalshi, started Nov 30 2026).

What it does, every night (and a light refresh through the day), using ONLY files the agent already saves, so it
spends **zero Odds API credits**:
  1. Builds one row per points prop from docs/data/dk/<day>.json (DraftKings open and close line + prices, the
     final points), docs/data/kalshi/<day>.json (Kalshi's chance of the over at that same line) and the box-score
     store (data/nba/games-*.json: recent form, minutes, rest, opponent). Features only use games BEFORE the prop.
  2. Tests a fixed, pre-registered family of hypotheses ("under when the line is 2+ above his last-10 average",
     "over when Kalshi likes it 4+ points more than DraftKings and the total is high", ...): every single rule plus
     every pair of rules, each as an over bet or an under bet, at the price you could actually have taken.
  3. Scores each against the MARKET (not against zero): did the bets win more than the no-vig price says they
     should? The p-values are corrected for the number of rules tried (Benjamini-Hochberg), then the survivors must
     win in both halves of the data, then on games played AFTER the rule was registered. Nothing is ever applied
     to a bet or an alert automatically: the top stage is "ready for paper bets, needs the owner's OK".
  4. Locks today's paper picks from rules that are past the first stage (1 unit each, never bet with real money),
     grades them the next night, and writes docs/data/edgelab.json for the Model > Edge Lab tab.

The researcher loop: `python -m agent.edgelab brief` prints what is known and what is still untried, and
`python -m agent.edgelab add ideas.json` registers new rules (they start their own forward test the day they are
added). Stages: 0 tracking, 1 candidate, 2 replicated, 3 confirmed on fresh games, 4 ready for paper bets.

Honest limits: a few weeks of games is a small sample. Early on almost every rule should stay at stage 0, and with
~1,000 rules tried a few will look good by luck: that is exactly what the correction and the fresh-games test are
for. A rule that passes stage 3 has still only shown an edge on one month of points props."""
import bisect
import itertools
import json
import math
import sys
from datetime import date, timedelta

from . import config, store

FILE, STATE, PICKS, IDEAS = "edgelab.json", "edgelab_state.json", "edgelab_picks.json", "edgelab_ideas.json"
TRIAL_START = "2026-11-30"
TRIAL_DAYS = 28
MIN_N = 40            # a rule needs this many graded bets to be tested at all
CAND_N = 60           # ... and this many to become a candidate
FDR_Q = 0.10          # Benjamini-Hochberg false discovery rate across every rule tried
FWD_N = 50            # fresh-games test: bets placed after the rule was registered
FWD_DAYS = 10         # ... on at least this many days
FWD_P = 0.10          # ... one-sided p-value, same sign
KALSHI_MIN_VOL = 1000  # contracts traded: below this, Kalshi's price is not a real price
MIN_LOGS = 10         # prior games a player needs before his form counts
KEEP_PICK_DAYS = 60
STAGES = ["Tracking", "Candidate", "Replicated", "Confirmed on fresh games", "Ready for paper bets (needs your OK)"]
LOGS_DIR = config.ROOT / "data" / "nba"
OPS = {"ge": lambda v, t: v >= t, "le": lambda v, t: v <= t, "eq": lambda v, t: v == t}
SYM = {"ge": "≥", "le": "≤", "eq": "="}


# ------------------------------------------------------------------ box-score history
def season_start(day):
    d = date.fromisoformat(day)
    return f"{d.year if d.month >= 8 else d.year - 1}-08-01"


def load_logs(path=None):
    """pid -> (dates, [min, pts, started]); team -> (dates, [points for, points against])."""
    pl, tg = {}, {}
    for f in sorted((path or LOGS_DIR).glob("games-*.json")):
        try:
            db = json.load(open(f))
        except Exception:
            continue
        for g in (db.get("games") or {}).values():
            d, teams = g.get("d"), g.get("teams") or {}
            if not d or len(teams) != 2:
                continue
            ab = list(teams)
            for t, o in ((ab[0], ab[1]), (ab[1], ab[0])):
                tg.setdefault(t, []).append((d, teams[t].get("score"), teams[o].get("score")))
            for p in g.get("players") or []:
                if p[4] and p[4] > 0:
                    pl.setdefault(p[0], []).append((d, p[4], p[5], p[13]))
    P = {k: ([x[0] for x in sorted(v)], [x[1:] for x in sorted(v)]) for k, v in pl.items()}
    T = {k: ([x[0] for x in sorted(v)], [x[1:] for x in sorted(v)]) for k, v in tg.items()}
    return P, T


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def form(day, pid, team, opp, P, T):
    """Everything about a player known before `day`."""
    out = {}
    if pid in P:
        dates, v = P[pid]
        i = bisect.bisect_left(dates, day)
        if i >= MIN_LOGS:
            last10, last5, last20 = v[max(0, i - 10):i], v[max(0, i - 5):i], v[max(0, i - 20):i]
            j = bisect.bisect_left(dates, season_start(day))
            cur = v[j:i]
            out["l5"] = _mean([x[1] for x in last5])
            out["l10"] = _mean([x[1] for x in last10])
            out["season"] = _mean([x[1] for x in (cur if len(cur) >= 5 else last20)])
            out["min_trend"] = _mean([x[0] for x in last5]) - _mean([x[0] for x in last20])
            out["start_rate"] = _mean([x[2] for x in last10])
    if team in T:
        dates, _ = T[team]
        i = bisect.bisect_left(dates, day)
        if i:
            out["rest"] = (date.fromisoformat(day) - date.fromisoformat(dates[i - 1])).days
    if opp in T:
        dates, v = T[opp]
        i = bisect.bisect_left(dates, day)
        allowed = [x[1] for x in v[max(0, i - 10):i] if x[1] is not None]
        if len(allowed) >= 5:
            out["opp_pa10"] = _mean(allowed)
    return out


# ------------------------------------------------------------------ rows: one per points prop
def nv(over, under):
    """No-vig probability of the over from the two decimal prices."""
    a, b = 1 / over, 1 / under
    return a / (a + b)


def build_rows(P, T, days=None):
    rows = []
    for f in sorted((config.DATA / "dk").glob("*.json")):
        day = f.stem
        if days and day not in days:
            continue
        try:
            d = json.load(open(f))
        except Exception:
            continue
        kd = store.load(f"kalshi/{day}.json", {}).get("props", {})
        games = d.get("games") or {}
        for k, r in (d.get("props") or {}).items():
            if r.get("stat") != "pts" or not r.get("c") or len(r["c"]) < 3:
                continue
            g = games.get(r.get("espn_id")) or {}
            kk = kd.get(k) or {}
            kp = kk.get("p") if (kk.get("vol") or 0) >= KALSHI_MIN_VOL and kk.get("line") == r["c"][0] else None
            row = {"day": day, "pid": str(r.get("pid")), "name": r.get("name"), "team": r.get("team"), "opp": r.get("opp"),
                   "o": r.get("o") if r.get("o") and len(r["o"]) >= 3 else None, "c": r["c"], "actual": r.get("actual"),
                   "dnp": r.get("res") == "dnp", "pm": r.get("pm"), "kp": kp,
                   "go": g.get("open") or {}, "gc": g.get("close") or {}, "home": g.get("home"), "key": k}
            row.update(form(day, row["pid"], row["team"], row["opp"], P, T))
            rows.append(row)
    return rows


# ------------------------------------------------------------------ features (what a rule can look at)
def _team_sp(row, G):
    sp = G.get("sp")
    if sp is None or not row.get("home") or not row.get("team"):
        return None
    return sp if row["team"] == row["home"] else -sp


def _n(a, b):
    return None if a is None or b is None else a - b


# name -> (needs the closing price/lines, function(row, mode, (line, over odds, under odds), game lines))
FEATURES = {
    "line": (False, lambda r, m, L, G: L[0]),
    "gap_l10": (False, lambda r, m, L, G: _n(L[0], r.get("l10"))),
    "gap_season": (False, lambda r, m, L, G: _n(L[0], r.get("season"))),
    "min_trend": (False, lambda r, m, L, G: r.get("min_trend")),
    "rest": (False, lambda r, m, L, G: r.get("rest")),
    "start_rate": (False, lambda r, m, L, G: r.get("start_rate")),
    "total": (False, lambda r, m, L, G: G.get("tot")),
    "team_sp": (False, lambda r, m, L, G: _team_sp(r, G)),
    "opp_pa10": (False, lambda r, m, L, G: r.get("opp_pa10")),
    "market_lean": (False, lambda r, m, L, G: nv(L[1], L[2])),
    "home": (False, lambda r, m, L, G: None if not r.get("home") else (1 if r.get("team") == r["home"] else 0)),
    "kalshi_gap": (True, lambda r, m, L, G: _n(r.get("kp"), nv(L[1], L[2])) if r.get("kp") is not None else None),
    "line_move": (True, lambda r, m, L, G: _n(r["c"][0], r["o"][0]) if r.get("o") else None),
    "model_edge": (True, lambda r, m, L, G: _n(r.get("pm"), nv(L[1], L[2])) if r.get("pm") is not None else None),
}
# the pre-registered atoms: (id, feature, op, threshold, plain-English label)
ATOMS = [
    ("line_le_12.5", "line", "le", 12.5, "low line (12.5 or less)"),
    ("line_ge_24.5", "line", "ge", 24.5, "star line (24.5+)"),
    ("gap10_ge_2", "gap_l10", "ge", 2.0, "line 2+ above his last-10 average"),
    ("gap10_le_-2", "gap_l10", "le", -2.0, "line 2+ below his last-10 average"),
    ("gapS_ge_2", "gap_season", "ge", 2.0, "line 2+ above his season average"),
    ("gapS_le_-2", "gap_season", "le", -2.0, "line 2+ below his season average"),
    ("mint_ge_3", "min_trend", "ge", 3.0, "minutes up 3+ lately"),
    ("mint_le_-3", "min_trend", "le", -3.0, "minutes down 3+ lately"),
    ("rest_eq_1", "rest", "eq", 1, "second night of a back-to-back"),
    ("rest_ge_3", "rest", "ge", 3, "3+ days of rest"),
    ("tot_ge_230", "total", "ge", 230.0, "high game total (230+)"),
    ("tot_le_214", "total", "le", 214.0, "low game total (214 or less)"),
    ("fav_le_-9", "team_sp", "le", -9.0, "his team a 9+ point favorite"),
    ("dog_ge_9", "team_sp", "ge", 9.0, "his team a 9+ point underdog"),
    ("home_1", "home", "eq", 1, "home"),
    ("home_0", "home", "eq", 0, "road"),
    ("opp_ge_117", "opp_pa10", "ge", 117.0, "opponent allows 117+ points"),
    ("opp_le_108", "opp_pa10", "le", 108.0, "opponent allows 108 or fewer"),
    ("starter", "start_rate", "ge", 0.8, "usual starter"),
    ("bench", "start_rate", "le", 0.2, "usual bench player"),
    ("lean_ge_53", "market_lean", "ge", 0.53, "market already leans over"),
    ("lean_le_47", "market_lean", "le", 0.47, "market already leans under"),
    ("kal_ge_4", "kalshi_gap", "ge", 0.04, "Kalshi likes the over 4+ pts more than DraftKings"),
    ("kal_le_-4", "kalshi_gap", "le", -0.04, "Kalshi likes the under 4+ pts more than DraftKings"),
    ("move_ge_.5", "line_move", "ge", 0.5, "line rose half a point or more"),
    ("move_le_-.5", "line_move", "le", -0.5, "line fell half a point or more"),
    ("model_ge_5", "model_edge", "ge", 0.05, "our model likes the over 5+ pts more"),
    ("model_le_-5", "model_edge", "le", -0.05, "our model likes the under 5+ pts more"),
]
ATOM = {a[0]: a for a in ATOMS}
WHY = {"s:rest_eq_1:under": "tired legs and managed minutes", "s:gap10_ge_2:under": "the book is paying for a hot streak",
       "s:fav_le_-9:under": "blowouts cost starters fourth-quarter minutes", "s:tot_ge_230:over": "fast, high-scoring games lift everyone",
       "s:kal_ge_4:over": "a second crowd sees something DraftKings doesn't", "s:kal_le_-4:under": "a second crowd sees something DraftKings doesn't"}


def mode_of(atom_ids):
    return "close" if any(FEATURES[ATOM[a][1]][0] for a in atom_ids) else "open"


def _label(atom_ids, side):
    return side.capitalize() + ": " + " + ".join(ATOM[a][4] for a in atom_ids)


def registry(ideas=None):
    """Every rule that gets tested: all singles, all pairs of different features, plus researcher ideas."""
    H = {}

    def add(hid, atoms, side, fam, label=None, why=None, mode=None):
        H[hid] = {"id": hid, "atoms": list(atoms), "side": side, "fam": fam, "label": label or _label(atoms, side),
                  "mode": mode or mode_of(atoms), "why": why or WHY.get(hid, "")}

    for a in ATOMS:
        for side in ("over", "under"):
            add(f"s:{a[0]}:{side}", [a[0]], side, "single")
    for a, b in itertools.combinations(ATOMS, 2):
        if a[1] == b[1]:
            continue
        for side in ("over", "under"):
            add(f"p:{a[0]}+{b[0]}:{side}", [a[0], b[0]], side, "pair")
    for idea in ideas or []:
        ok, conds = validate_idea(idea)
        if not ok:
            continue
        mode = "close" if any(FEATURES[c[0]][0] for c in conds) else "open"
        H["i:" + idea["id"]] = {"id": "i:" + idea["id"], "atoms": conds, "side": idea["side"], "fam": "idea", "mode": mode,
                                "label": idea.get("label") or idea["id"], "why": idea.get("why", ""), "custom": True}
    return H


def validate_idea(idea):
    """An idea is {id, side, when: [[feature, op, value], ...], label?, why?}; returns (ok, conditions)."""
    try:
        if idea["side"] not in ("over", "under") or not str(idea["id"]).strip():
            return False, None
        conds = [(str(f), str(op), float(v)) for f, op, v in idea["when"]]
        if not conds or any(f not in FEATURES or op not in OPS for f, op, v in conds):
            return False, None
        return True, conds
    except Exception:
        return False, None


def _cond(h, k):
    c = h["atoms"][k]
    if isinstance(c, str):
        a = ATOM[c]
        return a[1], a[2], a[3]
    return c


def fires(h, row):
    """Does this rule apply to this row (using the prices of the rule's own time)?"""
    m = h["mode"]
    L = row["o"] if m == "open" else row["c"]
    if not L:
        return False
    G = row["go"] if m == "open" else row["gc"]
    for k in range(len(h["atoms"])):
        f, op, t = _cond(h, k)
        v = FEATURES[f][1](row, m, L, G or {})
        if v is None or not OPS[op](v, t):
            return False
    return True


# ------------------------------------------------------------------ results
def settle(row, side, mode):
    """(win, decimal odds, fair probability of this side, line) or None if there is no result to count."""
    L = row["o"] if mode == "open" else row["c"]
    if not L or row.get("actual") is None or row.get("dnp") or row["actual"] == L[0]:
        return None
    po = nv(L[1], L[2])
    win = (row["actual"] > L[0]) if side == "over" else (row["actual"] < L[0])
    return (1 if win else 0), (L[1] if side == "over" else L[2]), (po if side == "over" else 1 - po), L[0]


def _p2(z):
    return math.erfc(abs(z) / math.sqrt(2))


def summarize(bets, reg):
    """bets: [(day, win, odds, pfair, line, move_for_us)] -> the numbers a rule is judged on."""
    n = len(bets)
    out = {"n": n}
    if not n:
        return out
    prof = [(b[2] - 1) if b[1] else -1.0 for b in bets]
    x = [p - (b[3] * b[2] - 1) for p, b in zip(prof, bets)]          # profit beyond what a fair price would pay
    mx = sum(x) / n
    sd = math.sqrt(sum((v - mx) ** 2 for v in x) / (n - 1)) if n > 1 else 0
    se = sd / math.sqrt(n) if sd else 0
    z = mx / se if se else 0.0
    days = sorted({b[0] for b in bets})
    mid = days[len(days) // 2] if len(days) >= 4 else None

    def roi(sel):
        return sum(p for p, b in zip(prof, bets) if sel(b)) / max(1, sum(1 for b in bets if sel(b))) if any(sel(b) for b in bets) else None
    fb = [(p, v, b) for p, v, b in zip(prof, x, bets) if b[0] > reg]
    out.update({"days": len(days), "hit": sum(b[1] for b in bets) / n, "roi": sum(prof) / n, "excess": mx, "z": z, "p": _p2(z),
                "roi_h1": roi(lambda b: b[0] < mid) if mid else None, "roi_h2": roi(lambda b: b[0] >= mid) if mid else None,
                "avg_odds": sum(b[2] for b in bets) / n})
    if mid:
        out["exc_h1"] = _mean([v for v, b in zip(x, bets) if b[0] < mid])
        out["exc_h2"] = _mean([v for v, b in zip(x, bets) if b[0] >= mid])
    mv = [b[5] for b in bets if b[5] is not None]
    if mv:
        out["clv_pts"], out["clv_pos"] = _mean(mv), sum(1 for v in mv if v > 0) / len(mv)
    nf = len(fb)
    out["fwd_n"] = nf
    if nf:
        fx = [v for _, v, _ in fb]
        fm = sum(fx) / nf
        fsd = math.sqrt(sum((v - fm) ** 2 for v in fx) / (nf - 1)) if nf > 1 else 0
        fz = fm / (fsd / math.sqrt(nf)) if fsd else 0.0
        out.update({"fwd_days": len({b[0] for _, _, b in fb}), "fwd_roi": sum(p for p, _, _ in fb) / nf, "fwd_excess": fm,
                    "fwd_z": fz, "fwd_p1": 0.5 * math.erfc(fz / math.sqrt(2))})
    cum, run, byday = [], 0.0, {}
    for p, b in zip(prof, bets):
        byday[b[0]] = byday.get(b[0], 0.0) + p
    for dday in days:
        run += byday[dday]
        cum.append([dday[5:], round(run, 2)])
    out["cum"] = cum[-40:]
    return out


def collect(h, rows):
    out = []
    for r in rows:
        if not fires(h, r):
            continue
        s = settle(r, h["side"], h["mode"])
        if s is None:
            continue
        win, odds, pf, line = s
        mv = None
        if h["mode"] == "open" and r.get("o"):
            mv = (r["c"][0] - r["o"][0]) if h["side"] == "over" else (r["o"][0] - r["c"][0])
        out.append((r["day"], win, odds, pf, line, mv))
    return out


def bh(ps, q):
    """Benjamini-Hochberg: the set of ids whose p-value survives a false discovery rate of q."""
    s = sorted(ps, key=lambda t: t[1])
    m, k = len(s), 0
    for i, (_, p) in enumerate(s, 1):
        if p <= q * i / m:
            k = i
    return {hid for hid, _ in s[:k]}


def stage_of(st, passed):
    """0 tracking, 1 candidate, 2 replicated, 3 confirmed on fresh games, 4 ready for paper bets."""
    if st["n"] < CAND_N or not passed or st["excess"] <= 0 or st["roi"] <= 0:
        return 0
    s = 1
    if st.get("roi_h1") is not None and st["roi_h1"] > 0 and st["roi_h2"] > 0 and st["exc_h1"] > 0 and st["exc_h2"] > 0:
        s = 2
    if s == 2 and st.get("fwd_n", 0) >= FWD_N and st.get("fwd_days", 0) >= FWD_DAYS and st["fwd_excess"] > 0 \
            and st["fwd_roi"] > 0 and st["fwd_p1"] < FWD_P:
        s = 4 if passed else 3
    return s


def failed_forward(st):
    """Looked good on the old games, then lost on fresh ones: retired for good."""
    return st.get("fwd_n", 0) >= FWD_N and st.get("fwd_excess", 0) < 0 and st["n"] >= CAND_N and st["excess"] > 0 and st["p"] < 0.2


# ------------------------------------------------------------------ the nightly job
def _et_day():
    return store.et_now().date().isoformat()


def evaluate(rows, H, reg_dates):
    graded = [r for r in rows if r.get("actual") is not None]
    res = {}
    for hid, h in H.items():
        bs = collect(h, graded)
        if len(bs) >= MIN_N:
            res[hid] = summarize(bs, reg_dates[hid])
    passed = bh([(hid, st["p"]) for hid, st in res.items()], FDR_Q)
    for hid, st in res.items():
        st["bh"] = hid in passed
        st["stage"] = stage_of(st, hid in passed)
        st["dead"] = failed_forward(st)
    return res


def baselines(rows):
    out = {}
    for mode in ("open", "close"):
        for side in ("over", "under"):
            bs = []
            for r in rows:
                if r.get("actual") is None:
                    continue
                s = settle(r, side, mode)
                if s:
                    bs.append((r["day"], s[0], s[1], s[2], s[3], None))
            if bs:
                st = summarize(bs, "9999")
                out[f"{side}_{mode}"] = {k: st[k] for k in ("n", "hit", "roi")}
    return out


def load_ideas():
    return store.load(IDEAS, [])


def _patterns():
    """Patterns' saved file (its prop trends' fits), or None: Edge Lab never depends on it."""
    try:
        p = config.DATA / "patterns" / "patterns.json"
        return json.load(open(p)) if p.exists() else None
    except Exception:
        return None


def run(log=print):
    P, T = load_logs()
    rows = build_rows(P, T)
    if not rows:
        log("[edgelab] no prop history yet")
        return None
    today = _et_day()
    state = store.load(STATE, {"started": today if today > TRIAL_START else TRIAL_START, "reg": {}, "history": []})
    H = registry(load_ideas())
    for hid in H:
        state["reg"].setdefault(hid, today)           # first time a rule is seen = the day it was registered
    res = evaluate(rows, H, state["reg"])
    for hid, st in res.items():
        if st["stage"] >= 1:
            state.setdefault("first_flag", {}).setdefault(hid, today)

    def item(hid, st):
        h = H[hid]
        keep = ("n", "days", "hit", "roi", "excess", "z", "p", "roi_h1", "roi_h2", "fwd_n", "fwd_days", "fwd_roi", "fwd_excess",
                "fwd_p1", "clv_pts", "clv_pos", "avg_odds", "cum", "bh", "stage", "dead")
        d = {k: st[k] for k in keep if k in st}
        d.update({"id": hid, "label": h["label"], "side": h["side"], "fam": h["fam"], "why": h["why"], "price": h["mode"],
                  "reg": state["reg"][hid]})
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}

    order = sorted(res.items(), key=lambda kv: (-kv[1]["stage"], -kv[1]["z"]))   # best first; the mirror-image bet of a loser is a winner, so only positive ones list
    tops = [item(hid, st) for hid, st in order if st["stage"] >= 1 or st.get("dead")]
    tops += [item(hid, st) for hid, st in order if st["stage"] == 0 and not st.get("dead") and st["z"] > 0][:max(0, 15 - len(tops))]
    dead = [item(hid, st) for hid, st in res.items() if st["dead"]]
    counts = [sum(1 for st in res.values() if st["stage"] == k) for k in range(5)]
    graded = [r for r in rows if r.get("actual") is not None and not r.get("dnp")]
    days = sorted({r["day"] for r in graded})
    t0 = date.fromisoformat(state["started"])
    tdy = date.fromisoformat(today)
    picks = picks_tick(rows, H, res, state, today)
    hist = {"date": today, "lines": len(graded), "tested": len(res), "stage1": counts[1], "stage2": counts[2],
            "stage3": counts[3] + counts[4], "best_z": round(max((st["z"] for st in res.values()), default=0), 2)}
    if not state["history"] or state["history"][-1]["date"] != today:
        state["history"].append(hist)
    else:
        state["history"][-1] = hist
    state["history"] = state["history"][-60:]
    budget = store.load("budget.json", {})
    out = {"updated": store.iso(store.now()), "started": state["started"], "trial_end": (t0 + timedelta(days=TRIAL_DAYS)).isoformat(),
           "day": min(TRIAL_DAYS, max(1, (tdy - t0).days + 1)), "trial_days": TRIAL_DAYS,
           "market": "Points props (DraftKings open and close) with Kalshi as the second price",
           "data": {"lines": len(graded), "days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None,
                    "with_kalshi": sum(1 for r in graded if r.get("kp") is not None), "with_open": sum(1 for r in graded if r.get("o"))},
           "family": {"registered": len(H), "tested": len(res), "bh_pass": sum(1 for st in res.values() if st["bh"]),
                      "ideas": sum(1 for h in H.values() if h["fam"] == "idea"), "fdr_q": FDR_Q},
           "stages": counts, "stage_names": STAGES, "top": tops, "dead": dead[:10], "baselines": baselines(rows),
           "picks": picks, "fits": fits_today(rows, H, res, today, _patterns()), "history": state["history"],
           "credits": {"edge_lab_used": 0, "plan_remaining": budget.get("remaining")},
           "rules": {"min_n": MIN_N, "cand_n": CAND_N, "fwd_n": FWD_N, "fwd_days": FWD_DAYS, "fwd_p": FWD_P}}
    store.save(FILE, out, compact=True)
    store.save(STATE, state, compact=True)
    log(f"[edgelab] {len(graded)} graded lines over {len(days)} days, {len(res)} of {len(H)} rules testable, "
        f"stages {counts}, {len(picks['today'])} paper picks today")
    return out


# ------------------------------------------------------------------ paper picks (locked, never real money)
def picks_tick(rows, H, res, state, today):
    book = store.load(PICKS, {})
    by_key = {(r["day"], r["key"]): r for r in rows}
    for day, lst in book.items():                                   # grade yesterday's and older picks
        for p in lst:
            if p.get("res") is not None:
                continue
            r = by_key.get((day, p["key"]))
            if not r:
                continue
            s = settle(r, p["side"], p["price"])
            if s:
                p["res"] = "win" if s[0] else "loss"
                p["profit"] = round(s[1] - 1, 3) if s[0] else -1.0
            elif r.get("actual") is not None:
                p["res"] = "push" if not r.get("dnp") else "dnp"
                p["profit"] = 0.0
    live = {hid for hid, st in res.items() if st["stage"] >= 1}
    todays = book.setdefault(today, [])
    seen = {(p["hid"], p["key"]) for p in todays}
    for r in rows:
        if r["day"] != today or r.get("actual") is not None:
            continue
        for hid in live:
            h = H[hid]
            if (hid, r["key"]) in seen or not fires(h, r):
                continue
            L = r["o"] if h["mode"] == "open" else r["c"]
            todays.append({"hid": hid, "label": h["label"], "key": r["key"], "name": r["name"], "team": r["team"], "opp": r["opp"],
                           "side": h["side"], "price": h["mode"], "line": L[0], "odds": L[1] if h["side"] == "over" else L[2],
                           "stage": res[hid]["stage"], "res": None, "at": store.iso(store.now())})
            seen.add((hid, r["key"]))
    cut = (date.fromisoformat(today) - timedelta(days=KEEP_PICK_DAYS)).isoformat()
    book = {d: v for d, v in book.items() if d >= cut}
    store.save(PICKS, book, compact=True)
    done = [p for lst in book.values() for p in lst if p.get("res") in ("win", "loss")]
    return {"today": book.get(today, [])[:60], "graded": len(done),
            "units": round(sum(p["profit"] for p in done), 2),
            "record": f"{sum(1 for p in done if p['res'] == 'win')}-{sum(1 for p in done if p['res'] == 'loss')}"}


# ------------------------------------------------------------------ today's fits (research only, Dec 1 2026)
PRICE_FLOOR = 1 + 100 / 130       # -130 or better: the price on the fitting side
FIT_MAX_PROPS, FIT_MAX_RULES = 60, 8
FIT_AHEAD_Z = 1.0                 # a fit counts as "ahead of the market" when a tested rule it fits beats the price by z >= 1


def fits_today(rows, H, res, today, patterns=None):
    """Tonight's props that fit a rule Edge Lab is tracking or testing (and Patterns' 3PM and R+A prop trends), where the
    price on the fitting side is -130 or better. Research only: this is a list of what fits, never a pick, and it spends
    nothing. A rule that has already shown it loses (tested, below the market) is left out, since its mirror-image rule
    is the one that wins; Retired rules are left out. Rules still under the testing minimum are listed as tracking."""
    groups = {}
    for r in rows:
        if r["day"] != today or r.get("actual") is not None or not r.get("c"):
            continue
        for hid, h in H.items():
            st = res.get(hid) or {}
            if st.get("dead") or (st.get("n", 0) >= MIN_N and st.get("z", 0) < 0):
                continue
            if not fires(h, r):
                continue
            L = r["o"] if h["mode"] == "open" else r["c"]
            odds = L[1] if h["side"] == "over" else L[2]
            if not odds or odds < PRICE_FLOOR:
                continue
            g = groups.setdefault((r["key"], h["side"]), {"key": r["key"], "name": r["name"], "team": r["team"], "opp": r["opp"], "stat": "pts",
                                                          "side": h["side"], "line": L[0], "odds": odds, "rules": []})
            if odds > g["odds"]:
                g["odds"], g["line"] = odds, L[0]
            g["rules"].append({"id": hid, "label": h["label"], "stage": st.get("stage", 0), "n": st.get("n", 0),
                               "hit": round(st["hit"], 3) if st.get("hit") is not None else None,
                               "roi": round(st["roi"], 3) if st.get("roi") is not None else None,
                               "z": round(st.get("z", 0), 2), "fwd_n": st.get("fwd_n", 0)})
    out = []
    for g in groups.values():
        g["rules"].sort(key=lambda x: (-x["stage"], -(x["z"] if x["n"] >= MIN_N else -9)))
        g["n_rules"], g["best_stage"] = len(g["rules"]), g["rules"][0]["stage"]
        tz = [x["z"] for x in g["rules"] if x["n"] >= MIN_N]
        g["top_z"] = max(tz) if tz else None          # best z among rules with enough bets to be tested (None = all still tracking)
        g["rules"] = g["rules"][:FIT_MAX_RULES]
        out.append(g)
    out.sort(key=lambda g: (-g["best_stage"], -(g["top_z"] if g["top_z"] is not None else -9), -g["n_rules"]))
    both = {k for k in {g["key"] for g in out} if len({g["side"] for g in out if g["key"] == k}) > 1}
    for g in out:
        g["conflict"] = g["key"] in both
    prop = []
    if patterns:
        day = store.load(f"dk/{today}.json", {}).get("props", {})
        by_name = {(v["name"], v["stat"]): v for v in day.values() if v.get("c")}
        T = {t["id"]: t for t in patterns.get("trends", [])}
        for gm in ((patterns.get("today") or {}).get("fits") or {}).get("games", []):
            for f in gm["fits"]:
                if f.get("m") not in ("tpm", "ra") or not f.get("p"):
                    continue
                rec = by_name.get((f["p"], f["m"]))
                if not rec or rec.get("actual") is not None:
                    continue
                c = rec["c"]
                odds = c[1] if f["b"] == "over" else c[2]
                if not odds or odds < PRICE_FLOOR:
                    continue
                t = T.get(f["t"], {})
                prop.append({"key": f"{rec['pid']}|{f['m']}", "name": f["p"], "team": rec["team"], "opp": rec["opp"], "stat": f["m"], "side": f["b"],
                             "line": c[0], "odds": odds, "trend": f["t"], "label": t.get("label") or f["x"], "status": f["s"],
                             "n": t.get("n"), "hit": round(t["hit"], 3) if t.get("hit") is not None else None,
                             "roi": round(t["roi"], 3) if t.get("roi") is not None else None, "game": gm["game"]})
    return {"edge": out[:FIT_MAX_PROPS], "edge_total": len(out), "edge_ahead": sum(1 for g in out if g["top_z"] is not None and g["top_z"] >= FIT_AHEAD_Z), "patterns": prop[:FIT_MAX_PROPS], "patterns_total": len(prop),
            "price_floor": round(PRICE_FLOOR, 4)}


# ------------------------------------------------------------------ the researcher loop
def brief():
    """What a researcher (me, or a scheduled Claude agent) needs: results so far, what is tried, how to add an idea."""
    out = store.load(FILE, None)
    return {"how_to_add": "write a JSON list of {id, side: over|under, when: [[feature, ge|le|eq, value], ...], label, why} "
                          "and run: python -m agent.edgelab add ideas.json. A new rule starts its own fresh-games test that day.",
            "features": {k: {"needs_closing_price": v[0]} for k, v in FEATURES.items()},
            "tried_atoms": [{"id": a[0], "feature": a[1], "op": a[2], "value": a[3], "label": a[4]} for a in ATOMS],
            "status": None if not out else {k: out[k] for k in ("day", "data", "family", "stages", "baselines")},
            "leaders": None if not out else [{k: t[k] for k in ("id", "label", "stage", "n", "roi", "excess", "p", "fwd_n") if k in t} for t in out["top"][:10]],
            "retired": None if not out else [t["label"] for t in out["dead"]]}


def add_ideas(path):
    new, bad = [], []
    for idea in json.load(open(path)):
        ok, _ = validate_idea(idea)
        (new if ok else bad).append(idea)
    have = {i["id"] for i in load_ideas()}
    merged = load_ideas() + [i for i in new if i["id"] not in have]
    store.save(IDEAS, merged)
    return {"added": len([i for i in new if i["id"] not in have]), "skipped": len(bad) + len([i for i in new if i["id"] in have])}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "brief":
        print(json.dumps(brief(), indent=1))
    elif cmd == "add":
        print(add_ideas(sys.argv[2]))
    else:
        run()
