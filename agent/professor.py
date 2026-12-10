"""The Professor (Dec 5 2026): the model's research director. It is always trying something new, and it is built so that
trying many things cannot fool the model into learning luck.

Two halves:
  The lab (this file, a program that runs with the nightly work and the Professor's own mode, free data only):
      idea cards -> backtest (walk-forward, out of sample) -> shadow (frozen fit scored on days it has never seen) -> sticks
      A card is declarative JSON (dataset, filter, features as small formulas, metric). No code is ever run from a card.
      The bar a card must clear rises with the number of cards already tried on the same ground (multiple-testing control).
  The Claude Professor (agents.py role "professor", runbook agent/team/PROFESSOR.md, a light daily run and a deep Sunday run):
      reads `python3 -m agent.professor brief`, designs new cards, interprets results, reviews the Strategist, Patterns and the
      Trend agent, and saves one file (docs/data/agents/professor.json). The lab ingests it on its next run.

The Strategist reports to the Professor: it tunes the settings; the Professor decides what new things the model should be
tested on, and writes its guidance to the Strategist in `strategist_notes`.

Never places or changes a bet, never edits code or config, never promotes anything (a card that sticks becomes an approval
for the owner, through the Overseer), never spends Odds API credits.

  python3 -m agent.professor brief          what the Claude Professor needs, as JSON
  python3 -m agent.professor test card.json a dry run of one card (does not count unless reported in `dry_runs`)
  python3 -m agent.professor run            the engine now (ingest, backtest up to 2 cards, score shadows)
"""
import ast
import glob
import json
import math
import sys
import time
from collections import defaultdict

from . import config, store

LAB = "professor_lab.json"
FILE = "agents/professor.json"
COLS = ("mkt", "sim", "scr", "left", "period", "margin", "tot_now", "dec", "home", "dog", "cl_p", "cl_sp", "cl_tot", "clock")
CATS = ("mk", "side")
DATASETS = ("live",)
RIDGE, ITERS, LR = 20.0, 150, 0.5
FOLDS = 6
Z0 = 1.64                       # one-sided 5%, before the multiple-testing penalty
Z_PER_LN = 0.5                  # bar = Z0 + 0.5 * ln(1 + cards already tried on the same ground)
SHADOW_MIN_DAYS, SHADOW_MIN_ROWS, SHADOW_Z = 7, 150, 1.28
SHADOW_REJECT_DAYS, SHADOW_SHELVE_DAYS = 10, 45
MAX_NEW_WEEK = 3
EDGE_BET = 0.03                 # a policy bet needs this much edge over the price
DEFAULT_PASS = {"ll_gain": 0.0005, "min_rows": 400, "min_days": 10, "min_bets": 60}

SEED = [
    {"id": "live-stack-total", "title": "Live totals: market + sim + game script in one fit", "dataset": "live", "filter": {"mk": ["total"]},
     "features": ["sim-mkt", "scr-mkt"], "metric": "ll", "why": "Audit Dec 5: the stacked totals model was the strongest result (+17% on first-per-game)."},
    {"id": "live-stack-ml", "title": "Live moneylines: market + sim + game script in one fit", "dataset": "live", "filter": {"mk": ["ml"]},
     "features": ["sim-mkt", "scr-mkt"], "metric": "ll", "why": "Audit Dec 5: the live moneyline edge is real but concentrated; does a blend beat each part?"},
    {"id": "live-stack-spread", "title": "Live spreads: market + sim + game script in one fit", "dataset": "live", "filter": {"mk": ["spread"]},
     "features": ["sim-mkt", "scr-mkt"], "metric": "ll", "why": "Audit Dec 5: the sim is overconfident on spreads; can a blend fix it?"},
    {"id": "live-ml-dogs", "title": "Live moneyline underdogs +120 to +250, first three periods", "dataset": "live",
     "filter": {"mk": ["ml"], "dec": [2.2, 3.5], "period": [1, 3]}, "features": ["sim-mkt", "scr-mkt"], "metric": "roi",
     "pass": {"min_rows": 150, "min_bets": 40},
     "why": "Audit Dec 5: the live moneyline edge sat in +120 to +250 dogs and not in Q4."},
]


def _load(name, default=None):
    try:
        return json.loads((config.DATA / name).read_text())
    except Exception:
        return default


# ------------------------------------------------------------------ datasets
_ROWS = {}


def live_rows():
    """One row per (game, market, side, period): the first live snapshot of each period, graded, from the DraftKings day files."""
    if "live" in _ROWS:
        return _ROWS["live"]
    from . import script
    out = []
    for f in sorted(glob.glob(str(config.DATA / "dk" / "20*.json"))):
        day = f.split("/")[-1][:-5]
        try:
            d = json.load(open(f))
        except Exception:
            continue
        for eid, G in (d.get("games") or {}).items():
            if not G.get("final"):
                continue
            close = G.get("close") or {}
            seen = set()
            for s in sorted(G.get("live") or [], key=lambda x: x.get("ts") or ""):
                L, sim, res = s.get("line") or {}, s.get("sim") or {}, s.get("res") or {}
                per = s.get("period")
                if not res or not sim or not per or per > 4:
                    continue
                el = (per - 1) * 720 + (720 - s["clock"])
                left = (2880 - el) / 2880
                fr = script.fair(close, s["score"][0], s["score"][1], per, s["clock"], L.get("sp"), L.get("tot")) if close.get("sp") is not None else None
                g = lambda k: (fr or {}).get(k)

                def add(mk, side, price, oprice, p, key, sc, home):
                    k = (mk, side, per)
                    if k in seen or not price or not oprice or p is None or res.get(key) not in ("won", "lost"):
                        return
                    seen.add(k)
                    q = (1 / price) / ((1 / price) + (1 / oprice))
                    clp = None
                    if mk == "ml" and close.get("ml_h") and close.get("ml_a"):
                        ch = (1 / close["ml_h"]) / ((1 / close["ml_h"]) + (1 / close["ml_a"]))
                        clp = ch if home else 1 - ch
                    out.append({"day": day, "eid": eid, "mk": mk, "side": side, "period": per, "left": left, "clock": s["clock"], "dec": price, "mkt": q,
                                "sim": p, "scr": sc, "y": 1.0 if res[key] == "won" else 0.0, "home": 1.0 if home else 0.0, "dog": 1.0 if price >= 2 else 0.0,
                                "margin": (s["score"][1] - s["score"][0]) * (1 if home else -1), "tot_now": sum(s["score"]), "cl_p": clp,
                                "cl_sp": close.get("sp"), "cl_tot": close.get("tot")})
                ph, po, pw = sim.get("p_home_cover"), sim.get("p_over"), sim.get("p_home_win")
                inv = lambda x: None if x is None else 1 - x
                add("spread", "home", L.get("sp_h"), L.get("sp_a"), ph, "spread_home", g("cover"), True)
                add("spread", "away", L.get("sp_a"), L.get("sp_h"), inv(ph), "spread_away", inv(g("cover")), False)
                add("total", "over", L.get("ov"), L.get("un"), po, "over", g("over"), True)
                add("total", "under", L.get("un"), L.get("ov"), inv(po), "under", inv(g("over")), False)
                add("ml", "home", L.get("ml_h"), L.get("ml_a"), pw, "ml_home", g("win"), True)
                add("ml", "away", L.get("ml_a"), L.get("ml_h"), inv(pw), "ml_away", inv(g("win")), False)
    _ROWS["live"] = out
    return out


def rows_for(dataset):
    if dataset == "live":
        return live_rows()
    return []


# ------------------------------------------------------------------ feature formulas (parsed, never eval'd)
_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b if b else 0.0}
_CMP = {ast.Lt: lambda a, b: a < b, ast.Gt: lambda a, b: a > b, ast.LtE: lambda a, b: a <= b, ast.GtE: lambda a, b: a >= b, ast.Eq: lambda a, b: a == b}


def _node(n):
    if isinstance(n, ast.Expression):
        return _node(n.body)
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
        v = float(n.value)
        return lambda r: v
    if isinstance(n, ast.Name) and n.id in COLS:
        k = n.id
        return lambda r: r[k]
    if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
        a, b, o = _node(n.left), _node(n.right), _OPS[type(n.op)]
        return lambda r: o(a(r), b(r))
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
        a = _node(n.operand)
        return lambda r: -a(r)
    if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in _CMP:
        a, b, o = _node(n.left), _node(n.comparators[0]), _CMP[type(n.ops[0])]
        return lambda r: 1.0 if o(a(r), b(r)) else 0.0
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("abs", "min", "max") and not n.keywords and 1 <= len(n.args) <= 2:
        f, args = {"abs": abs, "min": min, "max": max}[n.func.id], [_node(a) for a in n.args]
        return lambda r: f(*[a(r) for a in args])
    raise ValueError(f"not allowed in a formula: {ast.dump(n)[:60]}")


def compile_formula(s):
    if not isinstance(s, str) or len(s) > 80:
        raise ValueError("a formula is a short string")
    return _node(ast.parse(s, mode="eval"))


def validate(card):
    """Raise ValueError when a card is not runnable; returns the cleaned card."""
    c = {k: card.get(k) for k in ("id", "title", "dataset", "filter", "features", "metric", "why", "pass", "dry_runs")}
    if not isinstance(c["id"], str) or not c["id"].replace("-", "").isalnum() or len(c["id"]) > 40:
        raise ValueError("id must be kebab-case, 40 characters at most")
    if c["dataset"] not in DATASETS:
        raise ValueError(f"dataset must be one of {DATASETS} (new data needs a build)")
    c["metric"] = c["metric"] if c["metric"] in ("ll", "roi") else "ll"
    fl = c["filter"] if isinstance(c["filter"], dict) else {}
    for k, v in fl.items():
        if k not in COLS + CATS or not isinstance(v, list) or not v:
            raise ValueError(f"bad filter {k}")
        if k in CATS and not all(isinstance(x, str) for x in v):
            raise ValueError(f"bad filter {k}")
        if k in COLS and not (len(v) == 2 and all(isinstance(x, (int, float)) for x in v)):
            raise ValueError(f"filter {k} must be [low, high]")
    c["filter"] = fl
    feats = c["features"] if isinstance(c["features"], list) else []
    if not 1 <= len(feats) <= 6:
        raise ValueError("1 to 6 features")
    for f in feats:
        compile_formula(f)
    c["features"] = feats
    c["pass"] = {**DEFAULT_PASS, **(c["pass"] if isinstance(c["pass"], dict) else {})}
    c["title"] = str(c["title"] or c["id"])[:120]
    c["why"] = str(c["why"] or "")[:240]
    try:
        c["dry_runs"] = max(0, min(50, int(c["dry_runs"] or 0)))
    except Exception:
        c["dry_runs"] = 0
    return c


# ------------------------------------------------------------------ the fitting and scoring
def _sig(x):
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, x))))


def _logit(p):
    p = min(0.97, max(0.03, p))
    return math.log(p / (1 - p))


def _ll(p, y):
    p = min(0.97, max(0.03, p))
    return -(math.log(p) if y else math.log(1 - p))


def _prep(card, rows):
    fl = card["filter"]
    fns = [compile_formula(f) for f in card["features"]]
    out = []
    for r in rows:
        ok = True
        for k, v in fl.items():
            x = r.get(k)
            if k in CATS:
                ok = x in v
            else:
                ok = x is not None and v[0] <= x <= v[1]
            if not ok:
                break
        if not ok:
            continue
        try:
            x = [f(r) for f in fns]
        except (TypeError, KeyError):
            continue                                              # a needed column is missing on this row
        out.append((r, _logit(r["mkt"]), x))
    return out


def _fit(D):
    """Ridge logistic on standardized features with the market's logit as the offset: learns only what the price misses."""
    k = len(D[0][2])
    mu = [sum(d[2][j] for d in D) / len(D) for j in range(k)]
    sd = [max(1e-6, (sum((d[2][j] - mu[j]) ** 2 for d in D) / len(D)) ** 0.5) for j in range(k)]
    X = [[1.0] + [(d[2][j] - mu[j]) / sd[j] for j in range(k)] for d in D]
    b = [0.0] * (k + 1)
    n = len(D)
    for _ in range(ITERS):
        g = [0.0] * (k + 1)
        for x, d in zip(X, D):
            e = _sig(d[1] + sum(bi * xi for bi, xi in zip(b, x))) - d[0]["y"]
            for j in range(k + 1):
                g[j] += e * x[j]
        for j in range(k + 1):
            b[j] -= LR * (g[j] + RIDGE * b[j]) / n
    return {"b": b, "mu": mu, "sd": sd}


def _predict(m, d):
    x = [1.0] + [(d[2][j] - m["mu"][j]) / m["sd"][j] for j in range(len(m["mu"]))]
    return _sig(d[1] + sum(bi * xi for bi, xi in zip(m["b"], x)))


def _bets(scored, per="first"):
    """Flat-$1 policy: bet the side when model chance x price - 1 clears EDGE_BET; once per game per market side."""
    seen, units = set(), []
    for d, p in sorted(scored, key=lambda t: (t[0][0]["day"], -t[0][0]["left"])):
        r = d[0]
        key = (r["eid"], r["mk"], r["side"])
        if key in seen or p * r["dec"] - 1 < EDGE_BET:
            continue
        seen.add(key)
        units.append((r["day"], (r["dec"] - 1) if r["y"] else -1.0, r["dec"], p))
    return units


def _z(vals):
    n = len(vals)
    if n < 3:
        return 0.0
    m = sum(vals) / n
    sd = (sum((v - m) ** 2 for v in vals) / (n - 1)) ** 0.5
    return m / (sd / n ** 0.5) if sd > 0 else 0.0


def group_of(card):
    return card["dataset"] + "|" + "/".join(card["filter"].get("mk", ["all"]))


def bar(tries):
    return round(Z0 + Z_PER_LN * math.log(1 + tries), 3)


def evaluate(card, tries=0, deadline=None):
    """Walk-forward test of one card: train on earlier blocks of days, score the next block. Returns the result dict."""
    D = _prep(card, rows_for(card["dataset"]))
    days = sorted({d[0]["day"] for d in D})
    P = card["pass"]
    res = {"at": store.iso(store.now()), "n": len(D), "days": len(days), "bar": bar(tries), "tries": tries}
    if len(D) < P["min_rows"] or len(days) < P["min_days"]:
        res.update(passed=False, reason=f"not enough data yet ({len(D)} rows over {len(days)} days; needs {P['min_rows']} and {P['min_days']})", insufficient=True)
        return res
    k = min(FOLDS, max(3, len(days) // 3))
    blocks = [days[i * len(days) // k:(i + 1) * len(days) // k] for i in range(k)]
    oos = []
    for b in range(1, k):
        if deadline and time.time() > deadline:
            res.update(passed=False, reason="ran out of time; will retry", insufficient=True)
            return res
        train = [d for d in D if d[0]["day"] in set(sum(blocks[:b], []))]
        if len(train) < 100:
            continue
        m = _fit(train)
        oos += [(d, _predict(m, d)) for d in D if d[0]["day"] in set(blocks[b])]
    if not oos:
        res.update(passed=False, reason="no out-of-sample rows", insufficient=True)
        return res
    byday = defaultdict(list)
    for d, p in oos:
        byday[d[0]["day"]].append(_ll(_sig(d[1]), d[0]["y"]) - _ll(p, d[0]["y"]))
    dg = [sum(v) / len(v) for v in byday.values()]
    gain = sum(sum(v) for v in byday.values()) / len(oos)
    zll = _z(dg)
    bt = _bets(oos)
    u = [x[1] for x in bt]
    roi = sum(u) / len(u) if u else 0.0
    zroi = _z(u)
    full = _fit(D)
    res.update(oos=len(oos), base_ll=round(sum(_ll(_sig(d[1]), d[0]["y"]) for d, _ in oos) / len(oos), 5),
               model_ll=round(sum(_ll(p, d[0]["y"]) for d, p in oos) / len(oos), 5), gain=round(gain, 5), z_ll=round(zll, 2),
               bets={"n": len(u), "roi": round(roi, 4), "z": round(zroi, 2), "hit": round(sum(1 for x in u if x > 0) / len(u), 3) if u else None,
                     "need": round(sum(1 / x[2] for x in bt) / len(bt), 3) if bt else None},
               coef={"b": [round(x, 4) for x in full["b"]], "mu": [round(x, 5) for x in full["mu"]], "sd": [round(x, 5) for x in full["sd"]]},
               last_day=days[-1])
    if card["metric"] == "ll":
        ok = gain >= P["ll_gain"] and zll >= res["bar"]
        res["reason"] = f"log-loss gain {gain:+.4f} (z {zll:.2f}) vs bar {res['bar']}"
    else:
        ok = len(u) >= P["min_bets"] and roi > 0 and zroi >= res["bar"]
        res["reason"] = f"{len(u)} bets, ROI {roi * 100:+.1f}% (z {zroi:.2f}) vs bar {res['bar']}"
    res["passed"] = bool(ok)
    return res


def shadow_score(card, lab_card):
    """Score days the frozen fit has never seen: each new day adds its log-loss gain and policy bets. Returns the shadow dict."""
    sh = lab_card["shadow"]
    m = {"b": sh["coef"]["b"], "mu": sh["coef"]["mu"], "sd": sh["coef"]["sd"]}
    D = [d for d in _prep(card, rows_for(card["dataset"])) if d[0]["day"] > sh["start"]]
    byday = defaultdict(list)
    scored = []
    for d in D:
        p = _predict(m, d)
        scored.append((d, p))
        byday[d[0]["day"]].append(_ll(_sig(d[1]), d[0]["y"]) - _ll(p, d[0]["y"]))
    sh["days"] = {k: {"n": len(v), "gain": round(sum(v) / len(v), 5)} for k, v in sorted(byday.items())}
    sh["rows"] = len(D)
    dg = [v["gain"] for v in sh["days"].values()]
    sh["gain"] = round(sum(sum(v) for v in byday.values()) / len(D), 5) if D else None
    sh["z_ll"] = round(_z(dg), 2)
    u = [x[1] for x in _bets(scored)]
    sh["bets"] = {"n": len(u), "roi": round(sum(u) / len(u), 4) if u else None, "z": round(_z(u), 2)}
    return sh


# ------------------------------------------------------------------ the lab file and ladder
def _lab():
    return _load(LAB, None) or {"cards": {}, "tries": {}, "seeded": False, "processed": None, "log": []}


def _event(lab, now, cid, text):
    lab["log"] = (lab.get("log") or [])[-120:] + [{"at": store.iso(now), "card": cid, "text": text[:200]}]


def _add_card(lab, now, card, by):
    cid = card["id"]
    if cid in lab["cards"]:
        return False
    lab["cards"][cid] = {"card": card, "status": "idea", "by": by, "added": store.iso(now), "backtest": None, "shadow": None, "history": [{"at": store.iso(now), "status": "idea"}]}
    lab["tries"][group_of(card)] = lab["tries"].get(group_of(card), 0) + card.get("dry_runs", 0)
    return True


def _move(lab, now, cid, status, note=""):
    c = lab["cards"][cid]
    if c["status"] != status:
        c["status"] = status
        c["history"].append({"at": store.iso(now), "status": status, "note": note[:160]})
        _event(lab, now, cid, f"{status}: {note}")


def ingest(lab, now):
    """Seed the first cards once, then take new cards, retirements and notes from the Claude Professor's file (once per save)."""
    if not lab.get("seeded"):
        for s in SEED:
            _add_card(lab, now, validate(s), "seed")
        lab["seeded"] = True
    doc = _load(FILE, None)
    if not doc or lab.get("processed") == doc.get("updated"):
        return
    lab["processed"] = doc.get("updated")
    week = store.iso(now - __import__("datetime").timedelta(days=7))
    recent = sum(1 for c in lab["cards"].values() if c.get("by") == "professor" and c["added"] >= week)
    for raw in (doc.get("cards") or [])[:MAX_NEW_WEEK]:
        if recent >= MAX_NEW_WEEK:
            _event(lab, now, str(raw.get("id")), f"skipped: {MAX_NEW_WEEK} new cards a week is the cap")
            continue
        try:
            card = validate(raw)
        except Exception as e:
            _event(lab, now, str(raw.get("id") if isinstance(raw, dict) else "?"), f"rejected before running: {e}")
            continue
        if _add_card(lab, now, card, "professor"):
            recent += 1
            _event(lab, now, card["id"], "registered by the Professor")
    for cid in (doc.get("retire") or [])[:10]:
        c = lab["cards"].get(cid)
        if c and c["status"] in ("idea", "shadow"):
            _move(lab, now, cid, "shelved", "retired by the Professor")


def run_engine(now=None, max_eval=2, budget_s=150, log=print):
    """Ingest, backtest up to max_eval waiting cards, score every shadow on new days, decide. Free data only."""
    now = now or store.now()
    lab = _lab()
    ingest(lab, now)
    deadline = time.time() + budget_s
    done = 0
    for cid, c in list(lab["cards"].items()):
        if c["status"] != "idea" or done >= max_eval or time.time() > deadline:
            continue
        if c.get("retest_at") and c["retest_at"] > store.iso(now):
            continue
        g = group_of(c["card"])
        r = evaluate(c["card"], tries=lab["tries"].get(g, 0), deadline=deadline)
        c["backtest"] = r
        if r.get("insufficient"):
            _event(lab, now, cid, "waiting: " + r["reason"])
            continue
        lab["tries"][g] = lab["tries"].get(g, 0) + 1                  # only a completed test spends a try
        done += 1
        if r["passed"]:
            c["shadow"] = {"start": r["last_day"], "coef": r["coef"], "days": {}, "rows": 0}
            _move(lab, now, cid, "shadow", "passed the backtest: " + r["reason"])
        else:
            c["fails"] = c.get("fails", 0) + 1
            b_ = r.get("bets") or {}
            near = ((r.get("gain") or 0) > 0 and (r.get("z_ll") or 0) >= 1.0) if c["card"]["metric"] == "ll" else ((b_.get("roi") or 0) > 0 and (b_.get("z") or 0) >= 1.0)
            if near and c["fails"] < 3:                               # promising but under the bar: look again in a week, with a higher bar
                c["retest_at"] = store.iso(now + __import__("datetime").timedelta(days=7))
                _event(lab, now, cid, f"promising but under the bar, retest in 7 days (try {c['fails']} of 3): " + r["reason"])
            else:
                _move(lab, now, cid, "rejected", "failed the backtest: " + r["reason"])
    for cid, c in lab["cards"].items():
        if c["status"] not in ("shadow", "proposed"):
            continue
        sh = shadow_score(c["card"], c)
        if c["status"] == "proposed":
            continue                                                  # keeps scoring so the owner sees the evidence grow
        nd_, P = len(sh["days"]), c["card"]["pass"]
        if c["card"]["metric"] == "ll":
            sticks = nd_ >= SHADOW_MIN_DAYS and sh["rows"] >= SHADOW_MIN_ROWS and (sh["gain"] or 0) > 0 and sh["z_ll"] >= SHADOW_Z
            txt = f"{nd_} new days, gain {sh['gain']}, z {sh['z_ll']}"
        else:
            sticks = nd_ >= SHADOW_MIN_DAYS and sh["bets"]["n"] >= 40 and (sh["bets"]["roi"] or 0) > 0 and sh["bets"]["z"] >= 1.0
            txt = f"{nd_} new days, {sh['bets']['n']} bets, ROI {(sh['bets']['roi'] or 0) * 100:+.1f}% (z {sh['bets']['z']})"
        worse = (sh["gain"] or 0) <= 0 if c["card"]["metric"] == "ll" else (sh["bets"]["roi"] or 0) <= 0
        if sticks:
            _move(lab, now, cid, "proposed", "it sticks on days it never saw: " + txt)
        elif nd_ >= SHADOW_REJECT_DAYS and worse:
            _move(lab, now, cid, "rejected", "did not hold up in shadow: " + txt)
        elif nd_ >= SHADOW_SHELVE_DAYS:
            _move(lab, now, cid, "shelved", "no clear answer after 45 days: " + txt)
    lab["updated"] = store.iso(now)
    store.save(LAB, lab, compact=True)
    log(f"[professor] {len(lab['cards'])} cards, {sum(1 for c in lab['cards'].values() if c['status'] == 'shadow')} in shadow, {done} backtested now")
    return lab


def sync_queue(ex, lab, now):
    """Mirror the lab into the Overseer's experiment queue; returns [(card id, status, text)] for new proposals."""
    from . import overlearn
    prop = []
    smap = {"idea": "backtest", "shadow": "shadow", "proposed": "shadow", "promoted": "promoted", "rejected": "rejected", "shelved": "shelved"}
    for cid, c in (lab.get("cards") or {}).items():
        qid = "lab-" + cid
        x = next((i for i in ex["items"] if i["id"] == qid), None)
        if x is None:
            ex["items"].append({"id": qid, "title": c["card"]["title"], "status": smap[c["status"]], "gate": f"walk-forward gain at the rising bar (now {bar(_lab().get('tries', {}).get(group_of(c['card']), 0))} z), then 7 new days in shadow",
                                "prio": 4, "key": None, "by": "professor", "added": c["added"], "history": [{"at": c["added"], "status": smap[c["status"]]}], "progress": None, "note": c["card"].get("why", "")})
            x = ex["items"][-1]
        bt, sh = c.get("backtest") or {}, c.get("shadow") or {}
        if c["status"] == "proposed":
            x["progress"] = {"text": "IT STICKS: waiting for your approval. " + (c["history"][-1].get("note") or "")}
            prop.append((cid, "proposed", c["card"]["title"] + ": " + (c["history"][-1].get("note") or "")))
        elif c["status"] == "shadow":
            x["progress"] = {"text": f"in shadow: {len(sh.get('days') or {})} of {SHADOW_MIN_DAYS} new days; backtest {bt.get('reason', '')}"}
        else:
            x["progress"] = {"text": (bt.get("reason") or (c["history"][-1].get("note") or "waiting for its first test"))[:200]}
        want = smap[c["status"]]
        if x["status"] != want and x["status"] != "promoted":
            overlearn.set_experiment(ex, now, qid, want, (c["history"][-1].get("note") or "")[:120])
    return prop


# ------------------------------------------------------------------ the Claude Professor's brief and file
def brief():
    lab = _lab()
    st = _load("overseer.json", {}) or {}
    from . import overlearn
    ob = overlearn.brief()
    week = store.iso(store.now() - __import__("datetime").timedelta(days=7))
    ps = _load("patterns/state.json", {}) or {}
    strat = _load("agents/strategy.json", {}) or {}
    slog = (_load("agents/strategy_log.json", []) or [])[-10:]
    rows = live_rows()
    try:
        from . import synapse
        syn = synapse.brief()
    except Exception:
        syn = None
    return {
        "role": "professor", "now": store.iso(store.now()),
        "synapse": syn,    # Dec 9 2026: the shadow links' scoreboard and which agents feed nothing yet: build cards from it
        "how_it_works": "Design idea cards (see schema). The lab backtests them walk-forward on free data and, if they pass the rising bar, scores them in shadow on days they have never seen. You never run code that changes anything.",
        "datasets": {"live": {"rows": len(rows), "days": len({r['day'] for r in rows}), "columns": list(COLS), "categories": {"mk": ["ml", "spread", "total"], "side": ["home", "away", "over", "under"]},
                              "notes": "one row per game, market, side and period (first snapshot of the period, periods 1-4). mkt = DraftKings no-vig chance of the side, sim = the sim's chance, scr = the game-script chance, y = the side won. cl_p = pregame no-vig chance (moneylines only). Formulas: + - * / abs min max < > == and numbers, over those columns."}},
        "cards": {cid: {"title": c["card"]["title"], "status": c["status"], "by": c["by"], "features": c["card"]["features"], "filter": c["card"]["filter"], "metric": c["card"]["metric"],
                        "backtest": {k: (c.get("backtest") or {}).get(k) for k in ("n", "days", "gain", "z_ll", "bets", "bar", "passed", "reason")},
                        "shadow": {k: (c.get("shadow") or {}).get(k) for k in ("start", "rows", "gain", "z_ll", "bets")} if c.get("shadow") else None,
                        "why": c["card"].get("why"), "history": c["history"][-3:]} for cid, c in lab["cards"].items()},
        "tries": lab.get("tries"), "bar_now": {g: bar(n) for g, n in (lab.get("tries") or {}).items()}, "bar_for_a_new_group": bar(0),
        "new_cards_this_week": sum(1 for c in lab["cards"].values() if c.get("by") == "professor" and c["added"] >= week), "weekly_cap": MAX_NEW_WEEK,
        "queue": [{k: x.get(k) for k in ("id", "title", "status", "prio", "gate", "progress")} for x in ob.get("experiments", []) if not str(x.get("id", "")).startswith("lab-")],
        "headline_metrics": ob.get("metrics"), "ledger": ob.get("ledger"),
        "strategist": {"latest": strat, "log_tail": slog, "params": (_load("state.json", {}) or {}).get("params")},
        "patterns": {"top": (_load("patterns/top.json", {}) or {}), "state_keys": list(ps.keys()) if isinstance(ps, dict) else None},
        "h2h_signal": {"note": "Head-to-head test (agent/h2h.py): does a pair's prior record against the closing line predict the next meeting? Walk-forward, no look-ahead. A positive result here is a lead for a new data build, not a card.",
                       "result": (_load("h2h.json", {}) or {}).get("signal"), "lopsided": ((_load("h2h.json", {}) or {}).get("lopsided") or {}).get("flagged"),
                       "pairs_tested": ((_load("h2h.json", {}) or {}).get("lopsided") or {}).get("pairs_tested"), "coverage": (_load("h2h.json", {}) or {}).get("coverage")},
        "last_notes": {"summary": (_load(FILE, {}) or {}).get("summary"), "strategist_notes": (_load(FILE, {}) or {}).get("strategist_notes")},
        "rules": "paper money, $5 minimum, ten books, sharp books never bettable, no bets, no code, no credits, no promotion",
        "schema": {"summary": "3-5 plain sentences for the owner: what was tried, what stuck, what failed and why, what is next. Numbers from this brief only.",
                   "cards": [{"id": "kebab-case", "title": "", "dataset": "live", "filter": {"mk": ["ml"], "dec": [2.2, 3.5]}, "features": ["sim-mkt", "scr-mkt", "left*(sim-mkt)"],
                              "metric": "ll or roi", "why": "the hypothesis, written before results", "pass": "optional overrides", "dry_runs": "how many dry runs you did while designing this card (counts as tries)"}],
                   "retire": ["card ids to shelve"], "strategist_notes": "guidance for the Strategist: which settings the new evidence bears on, or which new knob is worth adding (max 600 chars)",
                   "patterns_notes": "which Patterns/Trend leads look stale or contradict the market (max 600 chars)", "hall_notes": [{"id": "card id", "lesson": "what failure teaches"}]}}


def save(path):
    with open(path) as f:
        doc = json.load(f)
    if not isinstance(doc, dict):
        raise SystemExit("expected a JSON object")
    out = {"updated": store.iso(store.now()), "by": "professor", "summary": str(doc.get("summary", ""))[:900],
           "cards": [c for c in (doc.get("cards") or []) if isinstance(c, dict)][:MAX_NEW_WEEK],
           "retire": [str(x)[:40] for x in (doc.get("retire") or [])][:10],
           "strategist_notes": str(doc.get("strategist_notes", ""))[:600], "patterns_notes": str(doc.get("patterns_notes", ""))[:600],
           "hall_notes": [h for h in (doc.get("hall_notes") or []) if isinstance(h, dict)][:20]}
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "brief":
        print(json.dumps(brief(), indent=1))
    elif cmd == "test":
        c = validate(json.load(open(sys.argv[2])))
        r = evaluate(c, tries=_lab().get("tries", {}).get(group_of(c), 0))
        r.pop("coef", None)
        print(json.dumps(r, indent=1))
    elif cmd == "promote" and len(sys.argv) > 2:
        # the owner approved a card that stuck and it has been built in: close the loop and write it in the Overseer's ledger
        lab = _lab()
        c = lab["cards"].get(sys.argv[2])
        if not c or c["status"] != "proposed":
            raise SystemExit("only a card that sticks (status proposed) can be promoted")
        now = store.now()
        _move(lab, now, sys.argv[2], "promoted", "approved by the owner and built in")
        store.save(LAB, lab, compact=True)
        from . import overlearn
        overlearn.note(now, "promotion", f"Professor's card {sys.argv[2]} promoted: {c['card']['title']}", overlearn.metrics(), fast=False)
        print("promoted", sys.argv[2])
    else:
        run_engine(max_eval=int(sys.argv[2]) if len(sys.argv) > 2 else 2)
