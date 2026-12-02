"""Sim top 5 (Dec 1 2026): the five props the Monte Carlo sims like most against DraftKings' price.

For every prop DraftKings has posted tonight (points, rebounds, assists, threes, pts+reb+ast, reb+ast) it reads the
player's saved sim (docs/data/sims.json: 10,000 simulated stat lines), works out how often the over and the under
cash at DraftKings' line, and compares that with what the price needs. The five biggest edges at -130 or better,
one prop per player, are the top 5. Local files only: zero Odds API credits. Research only: it never places a bet.

Honest part. The raw sim has run well above what actually happens (the Nov 22 audit found the model ~5x overconfident
and the live sim overstates its chances too), so every pick also shows a CALIBRATED chance: a blend of the sim and
the market's own no-vig number. The blend weight starts as a stated guess (PRIOR_W) and is learned from every prop
the sims have priced once enough results are in (FIT_MIN): each night all of tonight's props are logged with the
sim's chance and the market's, then graded next day from the box scores. The top 5 is graded too, so its real
record sits next to what the sim promised.

A pick locks when its game tips: picks for games already started are kept as they were before the tip."""
import json
import math

from . import config, store

FILE, STATE, LOG = "simtop.json", "simtop_state.json", "simtop_log.json"    # FILE = what the page reads; STATE = full history; LOG = every prop the sims priced
STATS = ("pts", "reb", "ast", "tpm", "pra", "ra")
PRICE_FLOOR = 1 + 100 / 130          # -130 or better (decimal 1.769)
MIN_HIT = 0.45                       # calibrated chance of cashing: the goal is bets likelier to hit, so no longshots
MIN_MINUTES = 15                     # projected minutes: below this the sim's tails are too wide to trust
PRIOR_W = 0.25                       # share of the sim's chance kept until the fit has enough results
FIT_MIN = 1500                       # graded props before the weight is learned
STAT_MIN, STAT_PRIOR = 250, 400       # per-stat weights need this many; shrunk toward the pooled weight
KEEP_DAYS = 45
TOP_N = 5
GRID = [i / 20 for i in range(21)]


def nv(a, b):
    """No-vig chance of the first side from two decimal prices."""
    x, y = 1 / a, 1 / b
    return x / (x + y)


def split(h, line):
    """(over, under, push) shares of a sim's outcome counts at a line."""
    ov = un = pu = 0
    for v, n in h.items():
        v = float(v)
        if v > line:
            ov += n
        elif v < line:
            un += n
        else:
            pu += n
    t = ov + un + pu
    return (ov / t, un / t, pu / t) if t else (None, None, None)


def _ll(p, y):
    p = min(max(p, 0.02), 0.98)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def _best_w(rows):
    return min((sum(_ll(w * r[1] + (1 - w) * r[2], r[4]) for r in rows), w) for w in GRID)[1]


def fit(rows):
    """rows: [key, sim_over, market_over, line, result(1 over / 0 under)]. Returns weights + how they were made."""
    rows = [r for r in rows if r[4] in (0, 1)]
    if len(rows) < FIT_MIN:
        return {"all": PRIOR_W, "n": len(rows), "source": "prior", **{s: PRIOR_W for s in STATS}}
    wa = _best_w(rows)
    out = {"all": wa, "n": len(rows), "source": "fit"}
    for s in STATS:
        sub = [r for r in rows if r[0].endswith("|" + s)]
        out[s] = round((len(sub) * _best_w(sub) + STAT_PRIOR * wa) / (len(sub) + STAT_PRIOR), 3) if len(sub) >= STAT_MIN else wa
    return out


def calibrated(w, stat, p_sim, p_mkt):
    k = w.get(stat, w["all"])
    return k * p_sim + (1 - k) * p_mkt


def candidates(sims, dkday, w, now):
    """Every priced prop in games that have not tipped: (entries for both sides, log row for the over)."""
    out, rows = [], {}
    for eid, g in (sims.get("games") or {}).items():
        if g.get("start") and store.parse(g["start"]) <= now:
            continue
        for pid, pl in (g.get("players") or {}).items():
            if not pl.get("h") or (pl.get("min") or 0) < MIN_MINUTES:
                continue
            for st in STATS:
                rec = (dkday.get("props") or {}).get(f"{pid}|{st}")
                h = pl["h"].get(st)
                if not rec or not h:
                    continue
                cur = rec.get("c") or rec.get("o")
                if not cur or cur[0] is None or not cur[1] or not cur[2]:
                    continue
                line, po, pu_ = cur[0], cur[1], cur[2]
                so, su, sp = split(h, line)
                if so is None:
                    continue
                mo = nv(po, pu_)
                if so + su > 0:
                    rows[f"{pid}|{st}"] = [f"{pid}|{st}", round(so / (so + su), 4), round(mo, 4), line, None]
                for side, price, ps, pm in (("Over", po, so, mo), ("Under", pu_, su, 1 - mo)):
                    if price < PRICE_FLOOR:
                        continue
                    cal = calibrated(w, st, ps / (1 - sp) if sp < 1 else ps, pm)           # chance to cash, pushes set aside
                    if cal < MIN_HIT:
                        continue
                    out.append({"pid": pid, "name": rec["name"], "team": rec["team"], "opp": rec["opp"], "game": eid, "stat": st,
                                "side": side, "line": line, "dec": price, "avg": pl["s"][st][0], "sim": round(ps / (1 - sp) if sp < 1 else ps, 4),
                                "push": round(sp, 4), "mkt": round(pm, 4), "cal": round(cal, 4),
                                "ev": round(ps * price + sp - 1, 4), "cal_ev": round(cal * (1 - sp) * price + sp - 1, 4),
                                "start": g.get("start")})
    return out, rows


def top(pool, n=TOP_N):
    """Best EV per player, best first."""
    best = {}
    for c in pool:
        if c["pid"] not in best or c["ev"] > best[c["pid"]]["ev"]:
            best[c["pid"]] = c
    return sorted(best.values(), key=lambda c: -c["ev"])[:n]


def grade_pick(c, actual):
    if actual is None:
        return None
    if actual == c["line"]:
        return "push"
    return "win" if (actual > c["line"]) == (c["side"] == "Over") else "loss"


def record(history):
    r = {"n": 0, "w": 0, "l": 0, "push": 0, "units": 0.0, "sim": 0.0, "cal": 0.0, "need": 0.0}
    for day in history.values():
        for c in day.get("picks", []):
            if c.get("result") in ("win", "loss"):
                r["n"] += 1
                r["w" if c["result"] == "win" else "l"] += 1
                r["units"] = round(r["units"] + ((c["dec"] - 1) if c["result"] == "win" else -1), 3)
                r["sim"] += c["sim"]; r["cal"] += c["cal"]; r["need"] += 1 / c["dec"]
            elif c.get("result") == "push":
                r["push"] += 1
    for k in ("sim", "cal", "need"):
        r[k] = round(r[k] / r["n"], 4) if r["n"] else None
    return r


def grade(log_db, hist, today):
    """Fill in results for earlier days from the saved DraftKings day files (they hold each prop's final stat)."""
    for day in sorted(set(log_db) | set(hist)):
        if day >= today:
            continue
        p = config.DATA / "dk" / f"{day}.json"
        if not p.exists():
            continue
        props = (json.loads(p.read_text()).get("props")) or {}
        for r in (log_db.get(day) or {}).get("rows", {}).values():
            a = (props.get(r[0]) or {}).get("actual")
            if r[4] is None and a is not None:
                r[4] = None if a == r[3] else int(a > r[3])
                r.append("done")
        for c in (hist.get(day) or {}).get("picks", []):
            if c.get("result") is None:
                a = (props.get(f"{c['pid']}|{c['stat']}") or {}).get("actual")
                c["result"] = grade_pick(c, a)


def run(log=print):
    now = store.now()
    sims = store.load("sims.json", {})
    day = sims.get("date")
    if not day:
        return None
    dkday = store.load(f"dk/{day}.json", {"props": {}})
    log_db = store.load(LOG, {})
    hist = store.load(STATE, {}).get("history", {})
    grade(log_db, hist, day)
    rows_all = [r for d in log_db.values() for r in d.get("rows", {}).values()]
    w = fit(rows_all)
    cands, rows = candidates(sims, dkday, w, now)
    prev = (hist.get(day) or {}).get("pool", [])
    kept = [c for c in prev if c.get("start") and store.parse(c["start"]) <= now]       # games that tipped keep their pre-tip picks
    pool = sorted(kept + [c for c in cands if c["pid"] not in {k["pid"] for k in kept}], key=lambda c: -c["ev"])
    picks = top(pool)
    old = {(c["pid"], c["stat"], c["side"]): c.get("result") for c in (hist.get(day) or {}).get("picks", [])}
    for c in picks:
        c["result"] = old.get((c["pid"], c["stat"], c["side"]))
    entry = log_db.setdefault(day, {"rows": {}})
    entry["rows"].update(rows)
    hist[day] = {"picks": picks, "pool": top(pool, 40)}
    for d in sorted(log_db)[:-KEEP_DAYS]:
        del log_db[d]
    for d in sorted(hist)[:-KEEP_DAYS]:
        del hist[d]
    store.save(LOG, log_db, compact=True)
    rec = record(hist)
    out = {"updated": store.iso(now), "day": day, "picks": picks, "w": w, "record": rec,
           "pool_n": len(pool), "graded_rows": sum(1 for r in rows_all if r[4] in (0, 1)), "price_floor": round(PRICE_FLOOR, 4),
           "history": {d: {"picks": hist[d]["picks"]} for d in sorted(hist)[-14:]}}
    store.save(STATE, {"history": hist})
    store.save(FILE, out)
    log(f"[simtop] {day}: {len(picks)} picks from {len(pool)} priced props; weight {w['all']} ({w['source']}, {w['n']} graded)")
    return out
