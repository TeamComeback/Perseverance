"""The Sentinel (Dec 9 2026): the agent in the shadows whose one job is victory against the books.

Owner's words: "an agent that is always working on the model ... ensuring every task and every statistical data input
leads to a winner. Its sole purpose is victory against the books. It will always look to get better and be better."

What it does, every run (it ticks right before the Overseer, so it works as often as the Overseer does):
  1. Archive     keeps every graded priced prop and game line from case_log.json forever (case_log only keeps 30 days),
                 with the inputs that argued for and against it ("ingredients").
  2. Attribution scores every ingredient against the books' price: does a bet backed by it hit more often than the price
                 says it should? Two views: the raw lift vs the price (does it beat the books on its own?) and the
                 marginal effect with every other ingredient held fixed (a logistic fit on top of the price). Out of
                 sample check on the latest 7 days. The result is the Input Ledger: adds edge / costing / dead weight /
                 warning works / too early.
  3. Veto        before games, writes a silent call on every priced prop: back, veto or neutral, using only the
                 ingredients with proven value. The calls are frozen on first sight and graded after the games.
                 Scored only: it never blocks a bet (owner choice: shadow until it proves out).
  4. Report card grades every agent in Perseverance on one scale: their record against the price they bet at.
  5. Market intel where the books beat us and where we beat them (stat, side, price band, conviction band).
  6. Proposals   turns all of it into proposals. The Overseer makes the final call (owner: "it can propose changes with
                 the Overseer making the final call"). Anything that would change a bet, code, config or the books still
                 goes to the owner through the Overseer's approvals (bylaws).
  7. Self-improvement grades its own verdicts 14 days later (did "costing" keep costing on new games?) and proposes
                 retuning its own thresholds, inside fixed bounds, when they cry wolf or miss.

NBA first (owner). Local files only, 0 Odds API credits. Paper money only. It never places, changes or cancels a bet and
never edits code, config or weights.

Files: sentinel.json (state, ledger, veto record, report card, intel, proposals), sentinel_archive.json (graded rows),
sentinel_veto.json (calls), sentinel_log.json (daily Victory Index, verdict history). The Claude side ("the Sentinel's
mind", agent/team/SENTINEL.md) writes agents/sentinel.json through `python3 -m agent.agents save sentinel`.

  python3 -m agent.sentinel            a full pass now (forces the fit)
  python3 -m agent.sentinel brief      what the Claude side reads
"""
import json
import math
import sys
from datetime import timedelta

from . import config, store

STATE, ARCH, VETO, LOG = "sentinel.json", "sentinel_archive.json", "sentinel_veto.json", "sentinel_log.json"
MAX_ROWS = 50000                  # about five months of priced props (~9 MB)
FIT_EVERY_H = 3.0
HOLDOUT_DAYS = 7
CHECK_AFTER_D = 14
MIN_FEAT_ROWS = 60
RULES = "paper|min5|ten-books|sharp-never-bettable|no-bets|no-code|overseer-final-call"

# its own thresholds: (default, low, high). It may only move these inside the bounds, through the Overseer.
TUNE = {
    "min_n": (300, 150, 1000),        # graded rows before an ingredient gets a verdict
    "z_verdict": (3.0, 2.5, 4.0),     # how sure before a verdict (high because ~60 ingredients are tested at once)
    "z_proven": (2.0, 1.5, 3.0),      # an ingredient counts in the veto score from here
    "veto_margin": (0.05, 0.0, 0.3),  # logit points the proven ingredients must push before back/veto
    "ridge": (2.0, 0.5, 10.0),        # shrinkage in the marginal fit
}
PRICE_BANDS = [(0, 1.70, "fav -143 or shorter"), (1.70, 1.85, "-142 to -118"), (1.85, 2.0, "-117 to +100"),
               (2.0, 2.3, "+100 to +130"), (2.3, 99, "+130 or longer")]
RUNBOOK_ROLES = {"newsroom", "skeptic", "strategist", "auditor", "professor", "designer", "briefing"}
CONV_BANDS = [(0, 30, "conviction under 30"), (30, 40, "30-39"), (40, 50, "40-49"), (50, 999, "50+")]


# ------------------------------------------------------------------ helpers
def _load(name, default):
    try:
        return store.load(name, default)
    except Exception:
        return default


def tune(st):
    t = st.get("tune") or {}
    return {k: min(hi, max(lo, t.get(k, d))) for k, (d, lo, hi) in TUNE.items()}


def et_day(now):
    return (now - timedelta(hours=5)).strftime("%Y-%m-%d")


def _lgt(p):
    p = min(0.98, max(0.02, p))
    return math.log(p / (1 - p))


def _sig(x):
    return 1 / (1 + math.exp(-max(-30, min(30, x))))


def _units(res, dec):
    return dec - 1 if res == "w" else -1.0 if res == "l" else 0.0


def _stat_of(key):
    parts = key.split("|")
    return parts[2] if parts[0] == "g" and len(parts) > 2 else parts[-1]


def _band(x, bands):
    for lo, hi, name in bands:
        if lo <= x < hi:
            return name
    return bands[-1][2]


# ------------------------------------------------------------------ 1. archive
def update_archive(arch):
    """Copy every graded row from case_log.json into the permanent archive. Returns how many were new."""
    rows = arch.setdefault("rows", {})
    days = (_load("case_log.json", {"days": {}}) or {}).get("days") or {}
    new = 0
    for day, items in days.items():
        for key, r in (items or {}).items():
            if not isinstance(r, list) or len(r) < 8 or r[7] not in ("w", "l", "p"):
                continue
            try:
                dec = float(r[3])
            except (TypeError, ValueError):
                continue
            if dec <= 1.01:
                continue
            k = f"{day}|{key}"
            row = [day, _stat_of(key), r[1], r[2], round(dec, 3), r[4], list(r[5] or []), list(r[6] or []), r[7]]
            if rows.get(k) != row:
                new += k not in rows
                arch["_dirty"] = True
                rows[k] = row
    if len(rows) > MAX_ROWS:
        for k in sorted(rows, key=lambda k: rows[k][0])[:len(rows) - MAX_ROWS]:
            rows.pop(k)
    arch["n"] = len(rows)
    return new


def _graded(arch):
    """(key, row) for won or lost rows (pushes carry no information about the price)."""
    return [(k, r) for k, r in (arch.get("rows") or {}).items() if r[8] in ("w", "l")]


# ------------------------------------------------------------------ record maths
def record(rows):
    """rows: iterables of (res, dec). Hit vs need (the price's implied chance, vig included), units on $1, z."""
    n = w = 0
    need = units = 0.0
    var = 0.0
    for res, dec in rows:
        if res not in ("w", "l"):
            continue
        n += 1
        q = 1 / dec
        need += q
        var += q * (1 - q)
        w += res == "w"
        units += _units(res, dec)
    if not n:
        return {"n": 0}
    hit, nd = w / n, need / n
    z = (w - need) / math.sqrt(var) if var > 0 else 0.0
    return {"n": n, "w": w, "l": n - w, "hit": round(hit, 4), "need": round(nd, 4), "lift": round(hit - nd, 4),
            "units": round(units, 2), "roi": round(units / n, 4), "z": round(z, 2)}


# ------------------------------------------------------------------ 2. attribution
def _features(graded):
    cnt = {}
    for _, r in graded:
        for t in r[6]:
            cnt["f:" + t] = cnt.get("f:" + t, 0) + 1
        for t in r[7]:
            cnt["a:" + t] = cnt.get("a:" + t, 0) + 1
    return sorted(f for f, c in cnt.items() if c >= MIN_FEAT_ROWS)


def _rowfeats(r, idx):
    out = set()
    for t in r[6]:
        j = idx.get("f:" + t)
        if j is not None:
            out.add(j)
    for t in r[7]:
        j = idx.get("a:" + t)
        if j is not None:
            out.add(j)
    return sorted(out)


def _solve(A, b):
    """Gauss-Jordan; returns (x, inverse). A is k x k, symmetric positive definite after the ridge."""
    k = len(A)
    M = [A[i][:] + [b[i]] + [1.0 if j == i else 0.0 for j in range(k)] for i in range(k)]
    for c in range(k):
        p = max(range(c, k), key=lambda i: abs(M[i][c]))
        M[c], M[p] = M[p], M[c]
        pv = M[c][c] or 1e-12
        M[c] = [v / pv for v in M[c]]
        for i in range(k):
            if i != c and M[i][c]:
                f = M[i][c]
                Mi, Mc = M[i], M[c]
                M[i] = [Mi[j] - f * Mc[j] for j in range(2 * k + 1)]
    return [M[i][k] for i in range(k)], [M[i][k + 1:] for i in range(k)]


def fit(rows, nfeat, ridge, iters=8):
    """Logistic regression on top of the price: logit P(hit) = logit(need) + b0 + sum b_j x_j (x binary, sparse).
    rows: [(y, offset, [feature indexes])]. Newton steps with an L2 ridge on b_j (not b0). Returns (coef, se)."""
    k = nfeat + 1
    beta = [0.0] * k
    inv = None
    for _ in range(iters):
        H = [[0.0] * k for _ in range(k)]
        g = [0.0] * k
        for y, off, fs in rows:
            eta = off + beta[0] + sum(beta[j + 1] for j in fs)
            p = _sig(eta)
            wgt = p * (1 - p)
            r = y - p
            idx = [0] + [j + 1 for j in fs]
            for a in idx:
                g[a] += r
                Ha = H[a]
                for c in idx:
                    Ha[c] += wgt
        for j in range(1, k):
            g[j] -= ridge * beta[j]
            H[j][j] += ridge
        H[0][0] += 1e-6
        step, inv = _solve(H, g)
        beta = [beta[i] + step[i] for i in range(k)]
        if max(abs(s) for s in step) < 1e-5:
            break
    se = [math.sqrt(max(inv[i][i], 1e-12)) for i in range(k)] if inv else [None] * k
    return beta, se


def _ll(rows, beta):
    s = 0.0
    for y, off, fs in rows:
        p = min(0.999, max(0.001, _sig(off + beta[0] + sum(beta[j + 1] for j in fs))))
        s -= y * math.log(p) + (1 - y) * math.log(1 - p)
    return s


def attribution(arch, tn, now):
    graded = _graded(arch)
    if len(graded) < 200:
        return None
    feats = _features(graded)
    idx = {f: i for i, f in enumerate(feats)}
    data = [(1 if r[8] == "w" else 0, _lgt(1 / r[4]), _rowfeats(r, idx), r[0]) for _, r in graded]
    days = sorted({d[3] for d in data})
    cut = days[-HOLDOUT_DAYS] if len(days) > HOLDOUT_DAYS + 7 else None
    oos = None
    if cut:
        tr = [d[:3] for d in data if d[3] < cut]
        te = [d[:3] for d in data if d[3] >= cut]
        b_full, _ = fit(tr, len(feats), tn["ridge"])
        b_base, _ = fit([(y, o, []) for y, o, _ in tr], 0, tn["ridge"])
        ll_f, ll_b = _ll(te, b_full), _ll([(y, o, []) for y, o, _ in te], b_base)
        ll_p = _ll([(y, o, []) for y, o, _ in te], [0.0])
        oos = {"from": cut, "rows": len(te), "gain_vs_base": round((ll_b - ll_f) / max(1, len(te)), 5),
               "gain_vs_price": round((ll_p - ll_f) / max(1, len(te)), 5),
               "verdict": "the ingredients add information the price misses" if ll_f < ll_b else "the ingredients add nothing the price did not already know, on days the fit never saw"}
    beta, se = fit([d[:3] for d in data], len(feats), tn["ridge"])
    # raw records per ingredient
    raw = {f: [] for f in feats}
    for _, r in graded:
        for t in r[6]:
            if "f:" + t in raw:
                raw["f:" + t].append((r[8], r[4]))
        for t in r[7]:
            if "a:" + t in raw:
                raw["a:" + t].append((r[8], r[4]))
    base = record([(r[8], r[4]) for _, r in graded])
    ledger = []
    for f in feats:
        j = idx[f] + 1
        rec = record(raw[f])
        coef, s = beta[j], se[j]
        zc = coef / s if s else 0.0
        ledger.append({"id": f, "side": "for" if f[0] == "f" else "against", "name": f[2:], **rec,
                       "rel": round(rec["lift"] - base["lift"], 4), "coef": round(coef, 4), "z_coef": round(zc, 2),
                       "verdict": _verdict(f[0], rec, zc, tn)})
    ledger.sort(key=lambda x: -x["z_coef"])
    return {"at": store.iso(now), "rows": len(graded), "days": len(days), "base": base, "intercept": round(beta[0], 4),
            "oos": oos, "ledger": ledger, "features": len(feats)}


def _verdict(side, rec, zc, tn):
    n = rec.get("n", 0)
    if n < tn["min_n"]:
        return "too early"
    if side == "f":
        if zc >= tn["z_verdict"]:
            return "beats the books" if rec.get("z", 0) >= 2 and rec.get("lift", 0) > 0 else "adds edge"
        if zc <= -tn["z_verdict"]:
            return "costing"
    else:
        if zc <= -tn["z_verdict"]:
            return "warning works"
        if zc >= tn["z_verdict"]:
            return "warning misleads"
    return "dead weight" if abs(zc) < 1 else "unclear"


# ------------------------------------------------------------------ 3. the silent veto
def _proven(att, tn):
    return {x["id"]: x["coef"] for x in (att or {}).get("ledger", []) if abs(x["z_coef"]) >= tn["z_proven"] and x["n"] >= tn["min_n"] // 2}


def _plays(today):
    best = (_load("best.json", {}) or {}).get("days") or {}
    out = set()
    for day in (today,):
        d = best.get(day) or {}
        for x in d.get("props") or []:
            if x.get("pid") and x.get("stat"):
                out.add((f"{x['pid']}|{x['stat']}", x.get("side")))
        for x in d.get("games") or []:
            if x.get("espn_id") and x.get("kind"):
                out.add((f"g|{x['espn_id']}|{x['kind']}", x.get("side")))
    return out


def veto_calls(vdb, att, tn, now):
    """Write a call on every priced row we have not seen yet (frozen on first sight: case_log rows appear before tip)."""
    proven = _proven(att, tn)
    calls = vdb.setdefault("calls", {})
    days = (_load("case_log.json", {"days": {}}) or {}).get("days") or {}
    made = 0
    for day, items in days.items():
        plays = None
        for key, r in (items or {}).items():
            if not isinstance(r, list) or len(r) < 8 or r[7] is not None:
                continue
            k = f"{day}|{key}"
            if k in calls:
                continue
            if plays is None:
                plays = _plays(day)
            fs = ["f:" + t for t in r[5] or []] + ["a:" + t for t in r[6] or []]
            score = sum(proven.get(f, 0.0) for f in fs)
            why = sorted(((f, proven[f]) for f in fs if f in proven), key=lambda x: -abs(x[1]))[:3]
            v = "back" if score > tn["veto_margin"] else "veto" if score < -tn["veto_margin"] else "neutral"
            try:
                dec = float(r[3])
            except (TypeError, ValueError):
                continue
            calls[k] = {"at": store.iso(now), "side": r[1], "line": r[2], "dec": dec, "score": round(score, 3), "call": v,
                        "why": [f"{f[2:]} ({'for' if f[0] == 'f' else 'against'}) {c:+.2f}" for f, c in why],
                        "play": (key, r[1]) in plays, "res": None, "model": (att or {}).get("at")}
            made += 1
    return made


def grade_calls(vdb, arch):
    rows = arch.get("rows") or {}
    done = 0
    for k, c in (vdb.get("calls") or {}).items():
        if c.get("res") is not None:
            continue
        r = rows.get(k)
        if not r:
            continue
        c["res"] = r[8] if (r[2] == c["side"] and r[3] == c["line"]) else "void"
        done += 1
    # keep 120 days of calls
    cut = sorted({k[:10] for k in vdb.get("calls", {})})[-120:]
    keep = set(cut)
    vdb["calls"] = {k: v for k, v in vdb.get("calls", {}).items() if k[:10] in keep}
    return done


def veto_record(vdb):
    out = {}
    for scope in ("all", "plays"):
        sub = {}
        for v in ("back", "neutral", "veto"):
            rows = [(c["res"], c["dec"]) for c in vdb.get("calls", {}).values()
                    if c["call"] == v and c.get("res") in ("w", "l", "p") and (scope == "all" or c.get("play"))]
            sub[v] = record(rows)
        allr = [(c["res"], c["dec"]) for c in vdb.get("calls", {}).values()
                if c.get("res") in ("w", "l", "p") and (scope == "all" or c.get("play"))]
        sub["every"] = record(allr)
        out[scope] = sub
    pend = [c for c in vdb.get("calls", {}).values() if c.get("res") is None]
    out["pending"] = {"n": len(pend), "back": sum(c["call"] == "back" for c in pend), "veto": sum(c["call"] == "veto" for c in pend)}
    return out


# ------------------------------------------------------------------ 4. agent report card
def _grade(n, z, lift=None, min_n=50):
    if not n or n < min_n:
        return "too early"
    if z is not None and z >= 2 and (lift is None or lift > 0):
        return "beating the books"
    if z is not None and z <= -2:
        return "losing to the books"
    return "even with the books"


def _wl(rec, need=None):
    """{'n','w','l','units','need'} style records -> lift and z."""
    w, l = rec.get("w") or 0, rec.get("l") or 0
    n = w + l
    if not n:
        return {"n": 0}
    nd = rec.get("need")
    if nd is not None and nd > 1.5:           # some records keep the summed need
        nd = nd / max(1, rec.get("n") or n)
    nd = nd if nd is not None else need
    out = {"n": n, "w": w, "l": l, "units": round(rec.get("units", rec.get("u", 0)) or 0, 2), "hit": round(w / n, 4)}
    out["roi"] = round(out["units"] / n, 4)
    if nd:
        out["need"] = round(nd, 4)
        out["lift"] = round(w / n - nd, 4)
        out["z"] = round((w - n * nd) / math.sqrt(n * nd * (1 - nd)), 2) if 0 < nd < 1 else None
    else:
        out["z"] = round(out["roi"] / (1 / math.sqrt(n)), 2)          # about even money: SE of ROI ~ 1/sqrt(n)
    return out


def report_card(veto_rec, att):
    cards = []

    def add(aid, name, rec, note="", min_n=50):
        r = dict(rec or {})
        r.update(id=aid, name=name, note=note, grade=_grade(r.get("n"), r.get("z"), r.get("lift"), min_n))
        cards.append(r)

    try:
        st = (_load("state.json", {}) or {}).get("stats") or {}
        n = (st.get("won") or 0) + (st.get("lost") or 0)
        z = (st.get("roi") or 0) * math.sqrt(n) if n else None
        add("agent_book", "Agent book (all sports)", {"n": n, "w": st.get("won"), "l": st.get("lost"), "units": st.get("profit"), "roi": st.get("roi"), "z": round(z, 2) if z is not None else None, "clv": st.get("clv")},
            f"CLV {((st.get('clv') or 0) * 100):+.1f}% on {st.get('clv_n', 0)} bets (beating the close is the earliest sign of an edge)")
    except Exception:
        pass
    try:
        r = (_load("simtop.json", {}) or {}).get("record") or {}
        add("simtop", "Sim top 5", _wl(r))
    except Exception:
        pass
    try:
        r = (_load("matchtop.json", {}) or {}).get("record") or {}
        add("matchtop_soft", "Matchup top 5 (softest)", _wl(r.get("soft") or {}))
        add("matchtop_tough", "Matchup top 5 (toughest)", _wl(r.get("tough") or {}))
    except Exception:
        pass
    try:
        r = (_load("carpet.json", {}) or {}).get("record") or {}
        r1 = (r.get("by_rung") or {}).get("1") or {}
        if r1.get("n"):
            w = round(r1["n"] * r1.get("hit", 0))
            add("carpet", "Carpet Bombs (first rung)", _wl({"w": w, "l": r1["n"] - w, "need": r1.get("need"), "units": (r1.get("roi") or 0) * r1["n"]}),
                f"ladder ROI {(((r.get('arms') or {}).get('ladder') or {}).get('roi') or 0) * 100:+.1f}% on {r.get('n', 0)} ladders", min_n=30)
    except Exception:
        pass
    try:
        lt = (_load("live_track.json", {}) or {}).get("edge") or {}
        for b in ("huge", "large"):
            r = (lt.get("all") or {}).get(b)
            if r:
                add(f"live_{b}", f"Live edge ({b} edges)", _wl(r))
    except Exception:
        pass
    try:
        rec = (_load("best.json", {}) or {}).get("record") or {}
        add("best_props", "Best bets: props", _wl(rec.get("props") or {}))
        add("best_games", "Best bets: game lines", _wl(rec.get("games") or {}))
        for t in ("Confident", "Consider"):
            if (rec.get("tiers") or {}).get(t):
                add(f"tier_{t.lower()}", f"Best bets tier: {t}", _wl(rec["tiers"][t]), min_n=30)
    except Exception:
        pass
    try:
        tot = (_load("briefing_track.json", {}) or {}).get("total") or {}
        fin = tot.get("final") or {}
        ov = tot.get("overrides") or {}
        add("briefing", "Daily Briefing (final card)", _wl(fin), f"writer overrides right {ov.get('right', 0)}, wrong {ov.get('wrong', 0)}")
    except Exception:
        pass
    try:
        sh = (_load("agents.json", {}) or {}).get("shadow") or {}
        for role, nm in (("skeptic", "Skeptic"), ("newsroom", "Newsroom")):
            s = sh.get(role) or {}
            h, rest = s.get("held") or {}, s.get("rest") or {}
            hn, rn = (h.get("won", 0) + h.get("lost", 0)), (rest.get("won", 0) + rest.get("lost", 0))
            if hn and rn:
                lr_h, lr_r = h.get("lost", 0) / hn, rest.get("lost", 0) / rn
                se = math.sqrt(lr_r * (1 - lr_r) / hn) if 0 < lr_r < 1 else None
                z = round((lr_h - lr_r) / se, 2) if se else None
                add(role, f"{nm} (bets it would hold)", {"n": hn, "w": h.get("lost", 0), "l": h.get("won", 0), "hit": round(lr_h, 4), "need": round(lr_r, 4), "lift": round(lr_h - lr_r, 4), "z": z, "units": round(-(h.get("profit") or 0), 2)},
                    f"held bets lost {h.get('lost', 0)} of {hn}; would have saved ${s.get('saved', 0):.2f} (a hit here = a held bet that lost)", min_n=15)
    except Exception:
        pass
    try:
        sb = (_load("scoreboard.json", {}) or {}).get("all") or {}
        if sb.get("n"):
            gap = (sb["model"]["ll"] - sb["market"]["ll"])
            add("prop_model", "Prop model vs the market", {"n": sb["n"], "z": round(-gap * math.sqrt(sb["n"]) / 0.5, 2), "ll_gap": round(gap, 4)},
                f"model log loss {sb['model']['ll']:.4f} vs market {sb['market']['ll']:.4f} (lower wins); best blend weight on the model {sb.get('best_w')}")
    except Exception:
        pass
    try:
        e = _load("edgelab.json", {}) or {}
        h = (e.get("history") or [{}])[-1]
        cards.append({"id": "edgelab", "name": "Edge Lab (points props)", "n": h.get("lines"), "grade": "searching",
                      "note": f"{h.get('tested', 0)} rules tested, {h.get('stage1', 0)} candidates, best z {h.get('best_z')}; day {e.get('day')} of {e.get('trial_days')}"})
    except Exception:
        pass
    try:
        p = _load("patterns/patterns.json", {}) or {}
        led = p.get("ledger") or {}
        agg = {"w": sum((v or {}).get("wins", 0) for v in led.values()), "l": sum((v or {}).get("losses", 0) for v in led.values()),
               "units": sum((v or {}).get("units", 0) for v in led.values())}
        add("patterns", "Patterns (paper picks)", _wl(agg), f"trends: {json.dumps(p.get('counts') or {})[:120]}", min_n=30)
    except Exception:
        pass
    try:
        lab = _load("professor_lab.json", {}) or {}
        cs = [c.get("status") for c in (lab.get("cards") or {}).values()]
        cards.append({"id": "professor", "name": "Professor (ideas)", "n": len(cs), "grade": "searching",
                      "note": f"{cs.count('proposed') + cs.count('promoted')} stuck, {cs.count('shadow')} in shadow, {cs.count('rejected')} rejected"})
    except Exception:
        pass
    vr = (veto_rec or {}).get("all") or {}
    if (vr.get("veto") or {}).get("n"):
        v, b = vr["veto"], vr.get("back") or {}
        add("sentinel", "Sentinel veto (itself)", {"n": v["n"], "w": v.get("l"), "l": v.get("w"), "hit": round(1 - v["hit"], 4), "need": round(1 - v["need"], 4),
                                                   "lift": round(v["need"] - v["hit"], 4), "z": round(-v.get("z", 0), 2), "units": round(-v.get("units", 0), 2)},
            f"vetoed props ROI {v.get('roi', 0) * 100:+.1f}%, backed {((b.get('roi') or 0) * 100):+.1f}% (a hit = a vetoed prop that lost)")
    order = {"losing to the books": 0, "even with the books": 1, "beating the books": 2, "searching": 3, "too early": 4}
    cards.sort(key=lambda c: (order.get(c["grade"], 5), c.get("z") if c.get("z") is not None else 0))
    return cards


# ------------------------------------------------------------------ 5. market intel
def market_intel(arch, now, days=None):
    graded = _graded(arch)
    if days:
        cut = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        graded = [(k, r) for k, r in graded if r[0] >= cut]
    cells = {}
    for _, r in graded:
        for kind, name in (("stat-side", f"{r[1]} {r[2]}"), ("price", _band(r[4], PRICE_BANDS)),
                           ("conviction", _band(r[5] if isinstance(r[5], (int, float)) else 0, CONV_BANDS)),
                           ("stat-price", f"{r[1]} {r[2]} at {_band(r[4], PRICE_BANDS)}")):
            cells.setdefault((kind, name), []).append((r[8], r[4]))
    base = record([(r[8], r[4]) for _, r in graded])
    out = []
    for (kind, name), rows in cells.items():
        rec = record(rows)
        if rec["n"] >= 150:
            # judged against the average priced prop (which already pays the vig), not against the raw price
            rel = rec["lift"] - base.get("lift", 0)
            se = math.sqrt(max(1e-9, rec["need"] * (1 - rec["need"]) / rec["n"]))
            out.append({"kind": kind, "cell": name, **rec, "rel": round(rel, 4), "z_rel": round(rel / se, 2)})
    out.sort(key=lambda x: x["z_rel"])
    return {"base": base, "worst": out[:6], "best": [x for x in out[::-1][:6] if x["z_rel"] > 0], "cells": len(out), "rows": len(graded),
            "note": "every cell is compared with the average priced prop (lift vs price " + (f"{base.get('lift', 0) * 100:+.1f} pts" if base.get("n") else "n/a") + "), so the vig alone does not make a cell look bad"}


# ------------------------------------------------------------------ 6. Victory Index
def victory(arch, now):
    g = _graded(arch)
    c14 = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    v = {"props_14": record([(r[8], r[4]) for _, r in g if r[0] >= c14]), "props_all": record([(r[8], r[4]) for _, r in g])}
    st = (_load("state.json", {}) or {}).get("stats") or {}
    v["agent"] = {"bets": st.get("bets"), "roi": st.get("roi"), "clv": st.get("clv"), "clv_n": st.get("clv_n")}
    sb = (_load("scoreboard.json", {}) or {}).get("all") or {}
    if sb.get("n"):
        v["model_vs_market_ll"] = round(sb["model"]["ll"] - sb["market"]["ll"], 4)
    lt = ((_load("live_track.json", {}) or {}).get("edge") or {}).get("all") or {}
    if lt.get("huge"):
        v["live_huge"] = _wl(lt["huge"])
    p = v["props_14"]
    clv = v["agent"].get("clv")
    v["line"] = (f"Last 14 days: priced props hit {p.get('hit', 0) * 100:.1f}% vs the {p.get('need', 0) * 100:.1f}% the price needs "
                 f"({p.get('lift', 0) * 100:+.1f} pts, {p.get('n', 0)} props). " if p.get("n") else "") + \
                (f"Agent book CLV {clv * 100:+.1f}%." if clv is not None else "")
    return v


# ------------------------------------------------------------------ 7. proposals and self-improvement
def _prop(st, now, pid, kind, target, title, evidence, n=None, z=None, needs_owner=False):
    props = st.setdefault("proposals", [])
    if any(p["id"] == pid for p in props):
        return False
    props.append({"id": pid, "kind": kind, "target": target, "title": title[:200], "evidence": evidence[:400], "n": n, "z": z,
                  "needs_owner": needs_owner, "by": "sentinel", "at": store.iso(now), "status": "pending"})
    return True


def make_proposals(st, att, vrec, cards, intel, tn, now):
    made = 0
    for x in (att or {}).get("ledger", []):
        v = x["verdict"]
        if v == "costing":
            made += _prop(st, now, f"study-{x['id']}", "study", x["name"], f"Study removing or down-weighting '{x['name']}' as a reason FOR a bet",
                          f"bets it backs hit {x['hit'] * 100:.1f}% vs {x['need'] * 100:.1f}% needed on {x['n']} props; with every other reason held fixed it lowers the hit chance (z {x['z_coef']})", x["n"], x["z_coef"])
        elif v in ("adds edge", "beats the books"):
            made += _prop(st, now, f"press-{x['id']}", "press", x["name"], f"Lean harder on '{x['name']}'",
                          f"bets it backs hit {x['hit'] * 100:.1f}% vs {x['need'] * 100:.1f}% needed on {x['n']} props; marginal z {x['z_coef']}", x["n"], x["z_coef"])
        elif v == "warning misleads":
            made += _prop(st, now, f"study-{x['id']}", "study", x["name"], f"The warning '{x['name']}' is pointing the wrong way",
                          f"props carrying it as a risk hit MORE often ({x['hit'] * 100:.1f}% vs {x['need'] * 100:.1f}% needed, {x['n']} props, z {x['z_coef']})", x["n"], x["z_coef"])
    for c in (intel or {}).get("worst", [])[:3]:
        if c["z_rel"] <= -tn["z_verdict"] and c["n"] >= tn["min_n"]:
            made += _prop(st, now, f"avoid-{c['kind']}-{c['cell']}", "avoid", c["cell"], f"The books beat us on {c['cell']}",
                          f"hit {c['hit'] * 100:.1f}% vs {c['need'] * 100:.1f}% needed, ROI {c['roi'] * 100:+.1f}% on {c['n']} props, {c['rel'] * 100:+.1f} pts worse than the average priced prop (z {c['z_rel']})", c["n"], c["z_rel"])
    va = (vrec or {}).get("all") or {}
    v, ev = va.get("veto") or {}, va.get("every") or {}
    if v.get("n", 0) >= 300 and ev.get("n") and v.get("roi", 0) < ev.get("roi", 0) - 0.05 and v.get("z", 0) <= -2:
        made += _prop(st, now, "veto-live", "veto-live", "Sentinel veto", "Let the Sentinel's veto actually skip bets",
                      f"vetoed props ROI {v['roi'] * 100:+.1f}% vs {ev['roi'] * 100:+.1f}% for every priced prop over {v['n']} graded calls (z {v['z']})", v["n"], v.get("z"), needs_owner=True)
    losers = [c for c in cards if c.get("grade") == "losing to the books" and c.get("id") != "sentinel"]
    for w in losers[:2]:
        made += _prop(st, now, f"runbook-{w['id']}-{et_day(now)[:7]}", "runbook", w["id"], f"{w['name']} is losing to the books: review its approach",
                      f"{w.get('n')} graded, z {w.get('z')}, {w.get('note', '')}", w.get("n"), w.get("z"))
    return made


def self_check(st, att, now, tn):
    """Grade its own verdicts 14 days on: a verdict holds if the ingredient still carries it on today's data."""
    hist = st.setdefault("verdicts", {})
    checks = st.setdefault("checks", [])
    cur = {x["id"]: x for x in (att or {}).get("ledger", [])}
    events = []
    for fid, x in cur.items():
        v = x["verdict"]
        if v in ("too early", "unclear", "dead weight"):
            continue
        h = hist.get(fid)
        if not h or h["verdict"] != v:
            hist[fid] = {"verdict": v, "since": store.iso(now), "z": x["z_coef"], "n": x["n"]}
            events.append(f"{x['name']} ({x['side']}): now '{v}' (z {x['z_coef']}, {x['n']} props)")
    for fid, h in list(hist.items()):
        if h.get("checked"):
            continue
        age = (now - store.parse(h["since"])).days
        if age < CHECK_AFTER_D:
            continue
        x = cur.get(fid)
        held = bool(x and x["verdict"] == h["verdict"])
        h["checked"] = store.iso(now)
        checks.append({"id": fid, "verdict": h["verdict"], "since": h["since"], "at": store.iso(now), "held": held})
    st["checks"] = checks[-200:]
    done = st["checks"]
    if len(done) >= 10:
        rate = sum(c["held"] for c in done[-30:]) / len(done[-30:])
        st["hold_rate"] = round(rate, 3)
        lo, hi = TUNE["z_verdict"][1:]
        if rate < 0.5 and tn["z_verdict"] < hi:
            _prop(st, now, f"self-zup-{et_day(now)}", "self", "z_verdict", f"Raise my own verdict bar to {min(hi, tn['z_verdict'] + 0.25):.2f}",
                  f"only {rate * 100:.0f}% of my verdicts held 14 days later (last {len(done[-30:])}): I am calling luck an edge", len(done), None)
        elif rate > 0.85 and len(done) >= 20 and tn["z_verdict"] > lo:
            _prop(st, now, f"self-zdown-{et_day(now)}", "self", "z_verdict", f"Lower my own verdict bar to {max(lo, tn['z_verdict'] - 0.25):.2f}",
                  f"{rate * 100:.0f}% of my verdicts held 14 days later: I can afford to call them sooner", len(done), None)
    return events


def apply_decided(st, now):
    """Carry out what the Overseer approved. Only the Sentinel's own settings, guidance notes and study items; nothing
    that touches a bet, code or config (those went to the owner)."""
    applied = []
    guide = st.setdefault("guidance", {})
    for p in st.get("proposals", []):
        if p.get("status") != "approved":
            continue
        k = p["kind"]
        if k == "self":
            t = st.setdefault("tune", {})
            key = p["target"]
            if key in TUNE:
                d, lo, hi = TUNE[key]
                cur = t.get(key, d)
                step = 0.25 if "Raise" in p["title"] else -0.25
                t[key] = round(min(hi, max(lo, cur + step)), 3)
        elif k == "press":
            guide.setdefault("strategist", []).append({"at": store.iso(now), "text": p["title"] + ": " + p["evidence"]})
        elif k in ("study", "avoid"):
            guide.setdefault("professor", []).append({"at": store.iso(now), "text": p["title"] + ": " + p["evidence"]})
            if k == "avoid":
                guide.setdefault("briefing", []).append({"at": store.iso(now), "text": p["title"] + ": " + p["evidence"]})
        elif k == "runbook":
            # Claude agents read their own guidance; a program has no runbook, so its review goes to the Professor as a study
            guide.setdefault(p["target"] if p["target"] in RUNBOOK_ROLES else "professor", []).append({"at": store.iso(now), "text": p["title"] + ": " + p["evidence"] + (" | " + p["note"] if p.get("note") else "")})
        p["status"] = "applied"
        p["applied"] = store.iso(now)
        applied.append(p["id"])
    for k in guide:
        guide[k] = guide[k][-8:]
    st["proposals"] = st.get("proposals", [])[-150:]
    return applied


# ------------------------------------------------------------------ the pass
def run_pass(now=None, force=False, mode="auto"):
    now = now or store.now()
    st = _load(STATE, {}) or {}
    tn = tune(st)
    arch = _load(ARCH, {"rows": {}}) or {"rows": {}}
    vdb = _load(VETO, {"calls": {}}) or {"calls": {}}
    log = _load(LOG, {"daily": {}, "events": []}) or {"daily": {}, "events": []}
    events = []
    new = update_archive(arch)
    att = st.get("attribution")
    due = force or not att or new > 0 and (now - store.parse(att["at"])).total_seconds() >= FIT_EVERY_H * 3600 \
        or (att and (now - store.parse(att["at"])).total_seconds() >= 24 * 3600)
    if due and mode != "live":
        try:
            a = attribution(arch, tn, now)
            if a:
                att = a
                st["attribution"] = a
                events += [{"at": store.iso(now), "kind": "verdict", "text": t} for t in self_check(st, a, now, tn)]
        except Exception as e:
            print(f"[sentinel] attribution failed: {type(e).__name__}: {e}")
    made = veto_calls(vdb, att, tn, now)
    graded = grade_calls(vdb, arch)
    vrec = veto_record(vdb)
    cards = report_card(vrec, att)
    intel = market_intel(arch, now)
    intel["last_30"] = market_intel(arch, now, days=30)
    vic = victory(arch, now)
    applied = apply_decided(st, now)
    n_prop = make_proposals(st, att, vrec, cards, intel, tn, now) + ingest_mind(st, now)
    for pid in applied:
        events.append({"at": store.iso(now), "kind": "applied", "text": f"applied {pid} (the Overseer approved it)"})
    led = (att or {}).get("ledger", [])
    counts = {}
    for x in led:
        counts[x["verdict"]] = counts.get(x["verdict"], 0) + 1
    st.update(updated=store.iso(now), rules=RULES, tune=tn, archive_rows=arch.get("n", 0), veto=vrec, report=cards, intel=intel,
              victory=vic, counts=counts, last={"new_rows": new, "calls": made, "graded_calls": graded, "applied": applied, "proposals": n_prop})
    st["headline"] = headline(st)
    day = et_day(now)
    log.setdefault("daily", {})[day] = {"victory": {k: vic.get(k) for k in ("props_14", "agent", "model_vs_market_ll")},
                                        "counts": counts, "veto": {k: (vrec["all"].get(k) or {}).get("roi") for k in ("back", "veto", "every")},
                                        "oos": ((att or {}).get("oos") or {}).get("gain_vs_base"), "hold_rate": st.get("hold_rate")}
    for k in sorted(log["daily"])[:-180]:
        log["daily"].pop(k)
    log["events"] = (log.get("events", []) + events)[-400:]
    if arch.pop("_dirty", False):                  # only rewrite the archive when a game was graded
        store.save(ARCH, arch, compact=True)
    store.save(VETO, vdb, compact=True)
    store.save(STATE, st, compact=True)
    store.save(LOG, log, compact=True)
    alerts = [(f"sentinel-{e['text'][:70]}", "SENTINEL " + e["text"]) for e in events if e["kind"] == "verdict"]
    if alerts:
        try:
            from . import alerts as al
            al.send(alerts[:5], title="Sentinel")
        except Exception as e:
            print(f"[sentinel] alert failed: {e}")
    return st


def headline(st):
    c = st.get("counts") or {}
    v = (st.get("victory") or {}).get("props_14") or {}
    bits = []
    if v.get("n"):
        bits.append(f"props {v['hit'] * 100:.1f}% vs {v['need'] * 100:.1f}% needed (14d)")
    good = c.get("adds edge", 0) + c.get("beats the books", 0) + c.get("warning works", 0)
    bad = c.get("costing", 0) + c.get("warning misleads", 0)
    bits.append(f"{good} inputs earning, {bad} costing, {c.get('dead weight', 0)} dead weight")
    pend = [p for p in st.get("proposals", []) if p["status"] == "pending"]
    if pend:
        bits.append(f"{len(pend)} proposal{'s' if len(pend) > 1 else ''} with the Overseer")
    return " · ".join(bits)


def tick(mode="auto"):
    try:
        return run_pass(mode=mode)
    except Exception as e:
        print(f"[sentinel] pass failed: {type(e).__name__}: {e}")
        return None


# ------------------------------------------------------------------ the Claude side (the Sentinel's mind)
def brief():
    st = _load(STATE, {}) or {}
    att = st.get("attribution") or {}
    log = _load(LOG, {"daily": {}}) or {"daily": {}}
    mind = _load("agents/sentinel.json", None)
    days = sorted(log.get("daily", {}))[-14:]
    return {
        "headline": st.get("headline"), "victory": st.get("victory"), "tune": st.get("tune"), "tune_bounds": {k: [lo, hi] for k, (_, lo, hi) in TUNE.items()},
        "input_ledger": {"rows": att.get("rows"), "days": att.get("days"), "base": att.get("base"), "out_of_sample": att.get("oos"),
                         "ledger": att.get("ledger", [])[:80]},
        "veto_record": st.get("veto"), "report_card": st.get("report"), "market_intel": st.get("intel"),
        "proposals": st.get("proposals", [])[-40:], "own_verdict_checks": st.get("checks", [])[-30:], "hold_rate": st.get("hold_rate"),
        "guidance_in_force": st.get("guidance"), "daily_series": {d: log["daily"][d] for d in days},
        "your_last_report": mind,
        "overseer_headline": (_load("overseer.json", {}) or {}).get("headline"),
        "professor_summary": ((_load("agents/professor.json", {}) or {}).get("summary") or "")[:600],
        "schema": {
            "summary": "three to five plain sentences: are we beating the books, which inputs earn and cost, what changed. Numbers from this brief only.",
            "proposals": [{"kind": "study|press|avoid|runbook|self", "target": "ingredient name, agent id from report_card, market cell, or a tune key",
                           "title": "one line", "evidence": "the numbers from this brief in one sentence", "n": "sample size", "z": "z from the brief or null",
                           "note": "for runbook: the concrete change to that agent's approach (plain words)"}],
            "agent_notes": [{"agent": "report_card id", "note": "one or two sentences on what it should do differently, from the numbers"}],
            "self_review": "one or two sentences: where you (the Sentinel) were wrong or slow, and what you will watch next"}}


def save_mind(path):
    """Check the Claude side's file. Its proposals are only validated here; the engine files them with the Overseer at its
    next tick (so this never touches sentinel.json, which the agent's own runs rewrite)."""
    with open(path) as f:
        doc = json.load(f)
    if not isinstance(doc, dict):
        raise SystemExit("expected a JSON object")
    now = store.now()
    keep = []
    for p in (doc.get("proposals") or [])[:5]:
        if not isinstance(p, dict) or p.get("kind") not in ("study", "press", "avoid", "runbook", "self") or not p.get("title"):
            continue
        if p["kind"] == "self" and p.get("target") not in TUNE:
            continue
        keep.append({"id": f"mind-{p['kind']}-{str(p.get('target', ''))[:40]}-{et_day(now)}", "kind": p["kind"],
                     "target": str(p.get("target", ""))[:60], "title": str(p["title"])[:200], "evidence": str(p.get("evidence", ""))[:400],
                     "n": p.get("n") if isinstance(p.get("n"), (int, float)) else None,
                     "z": p.get("z") if isinstance(p.get("z"), (int, float)) else None, "note": str(p.get("note", ""))[:400]})
    doc["proposals"] = keep
    doc["agent_notes"] = [a for a in (doc.get("agent_notes") or []) if isinstance(a, dict) and a.get("agent") and a.get("note")][:12]
    doc["summary"] = str(doc.get("summary", ""))[:1200]
    doc["self_review"] = str(doc.get("self_review", ""))[:500]
    return doc


def ingest_mind(st, now):
    mind = _load("agents/sentinel.json", None) or {}
    n = 0
    for p in mind.get("proposals") or []:
        if _prop(st, now, p["id"], p["kind"], p.get("target", ""), p["title"], p.get("evidence", ""), p.get("n"), p.get("z")):
            st["proposals"][-1].update(by="sentinel (mind)", note=p.get("note", ""))
            n += 1
    return n


def guidance_for(role):
    """What the Overseer approved for an agent, shown in that agent's brief (the recursive layer)."""
    g = (_load(STATE, {}) or {}).get("guidance") or {}
    mind = _load("agents/sentinel.json", {}) or {}
    notes = [a["note"] for a in mind.get("agent_notes", []) if a.get("agent") == role]
    items = [x["text"] for x in g.get(role, [])][-5:]
    return {"approved": items, "notes": notes} if items or notes else None


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "brief":
        print(json.dumps(brief(), indent=1, default=str))
        raise SystemExit
    s = run_pass(force=True, mode="manual")
    print(s["headline"])
    a = s.get("attribution") or {}
    print("out of sample:", (a.get("oos") or {}))
    for x in a.get("ledger", [])[:8] + a.get("ledger", [])[-8:]:
        print(f"  {x['verdict']:16} {x['side']:7} {x['name']:20} n={x['n']:5} hit {x['hit']:.3f} need {x['need']:.3f} coef {x['coef']:+.3f} z {x['z_coef']:+.2f}")
