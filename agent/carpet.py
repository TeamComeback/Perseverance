"""Carpet Bombs (Dec 6 2026): a shadow test of ladder plays. Research only, paper only, zero Odds API credits.

A Carpet Bomb is a ladder: the same player stat (or the game's margin or total) bought at several lines in a row,
each one higher (or lower, for unders) than the last, so the price gets longer as the line moves out. Example:
rebounds over 4.5 at -120, over 5.5 at +110, over 6.5 at +250. When the matchup or the game script is right, the
whole range of outcomes shifts, and a book that prices the rungs off one main line misses it on the far rungs.

What it does, using only files the agent already saves:
  1. Rung prices come from Kalshi's own ladders (docs/data/kalshi/<day>.json: player pts/reb/ast/3PM, plus the spread
     and total ladders). Kalshi lists every rung as its own market, so no alt-line credits are spent.
  2. The sim's chance of each rung comes from docs/data/sims.json (10,000 simulated games: full count distributions
     for players, margin and total for the game).
  3. A ladder is flagged when 3+ rungs in a row each show the sim beating the price by RAW_EDGE after a small
     cost allowance, on the same side. It is frozen at first sight (the price you could have taken when the alert
     appeared) and graded after the game from the saved DraftKings day files (final stats and scores).
  4. Three arms are scored on the SAME total stake, which is the real question: does laddering beat just betting
     the first rung? (a) ladder, stakes tapering outward; (b) flat, equal stake on every rung; (c) first rung only.
     Also by rung position, by kind (player vs spread vs total), calibration of the sim on the far rungs, and
     closing-line value (did Kalshi move our way before tip?).

Honest part. All rungs hang on one game, so a ladder is ONE bet on the upper end of a range, not several: a broken
script (blowout, foul trouble, minutes cap) sinks every rung at once. The raw sim has been overconfident, so each rung
also carries a CALIBRATED chance (the same sim/market blend Sim top 5 learns); flags use the raw gap so the test
collects data, and the record shows whether the raw gap or the calibrated one is what pays. Nothing is applied to a
real bet or an alert. Small samples lie: no verdict is shown until MIN_VERDICT ladders have been graded.

Files: docs/data/carpet.json (what the page reads), carpet_state.json (full history by day).
    python -m agent.carpet           # run once now
"""
import math
from datetime import date, timedelta

from . import config, store

FILE, STATE = "carpet.json", "carpet_state.json"
STATS = ("pts", "reb", "ast", "tpm")
STAT_NAME = {"pts": "PTS", "reb": "REB", "ast": "AST", "tpm": "3PM"}
COST = 0.015          # added to Kalshi's mid price: roughly half the bid-ask gap plus fees, so the price is one you could get
RAW_EDGE = 0.06       # sim chance minus the price we would pay, per rung, to count as a qualifying rung
MIN_RUNGS = 3         # consecutive qualifying rungs needed to call it a ladder
MAX_RUNGS = 5
P_LO, P_HI = 0.05, 0.65   # only rungs whose market chance of cashing is in here (no coin-flip-and-better rungs, no 2% lottery tickets)
MIN_VOL = 1000        # Kalshi contracts traded on a player's ladder: below this the prices are not real
MIN_MINUTES = 15
TAPER = 0.7           # each rung out is staked this much of the one before (ladder arm)
BASE_UNITS = 1.0
MIN_VERDICT = 30      # graded ladders before the page says anything about whether it works
KEEP_DAYS = 60
PRIOR_W = 0.25        # share of the sim's chance kept in the calibrated number until Sim top 5 has learned its own weight


# ------------------------------------------------------------------ the maths
def over_prob(h, line):
    """(P(stat > line), P(stat < line)) from a sim's outcome counts {value: count}, pushes set aside. None if empty."""
    ov = un = 0
    for v, n in h.items():
        v = float(v)
        if v > line:
            ov += n
        elif v < line:
            un += n
    t = ov + un
    return (ov / t, un / t) if t else (None, None)


def units(stakes_n, taper=TAPER, base=BASE_UNITS):
    """Stakes for a ladder with n rungs, first rung largest."""
    return [round(base * taper ** i, 3) for i in range(stakes_n)]


def calib(w, stat, p_sim, p_mkt):
    k = (w or {}).get(stat, (w or {}).get("all", PRIOR_W))
    return k * p_sim + (1 - k) * p_mkt


def rung_row(line, p_mkt, p_sim, side, w=None, stat=None):
    """One rung. p_mkt is Kalshi's chance of the OVER (or of 'over' on the margin/total); we buy YES for overs, NO for unders."""
    if side == "over":
        mid, sim = p_mkt, p_sim
    else:
        mid, sim = 1 - p_mkt, p_sim
    cost = min(0.99, mid + COST)
    cal = calib(w, stat, sim, mid)
    return {"line": line, "mid": round(mid, 4), "cost": round(cost, 4), "dec": round(1 / cost, 3), "sim": round(sim, 4),
            "cal": round(cal, 4), "edge": round(sim - cost, 4), "cal_edge": round(cal - cost, 4)}


def find_ladder(rungs):
    """rungs: rung rows in ladder order (nearest the middle of the market first). The longest run of consecutive
    rungs whose raw edge clears RAW_EDGE; the first such run when two tie. Returns [] unless it has MIN_RUNGS."""
    best, cur = [], []
    for r in rungs:
        if r["edge"] >= RAW_EDGE:
            cur.append(r)
            if len(cur) > len(best):
                best = list(cur)
        else:
            cur = []
    return best[:MAX_RUNGS] if len(best) >= MIN_RUNGS else []


def order(ladder, side):
    """Rungs in ladder order: overs climb from low lines to high, unders fall from high lines to low. Only rungs
    whose price is in the useful window, half-point lines only (no pushes)."""
    pts = sorted((x, p) for x, p in ladder if abs(x - round(x)) > 1e-9)
    if side == "over":
        pts = [(x, p) for x, p in pts if P_LO <= p <= P_HI]
    else:
        pts = [(x, p) for x, p in pts if P_LO <= 1 - p <= P_HI][::-1]
    return pts


# ------------------------------------------------------------------ candidates
def build_ladders(sims, kal, w, now):
    """Every ladder the sims and Kalshi's prices support in games that have not tipped.
    Returns {id: ladder}. id is stable across runs: kind|subject|stat|side."""
    out = {}
    for eid, g in (sims.get("games") or {}).items():
        start = g.get("start")
        if start and store.parse(start) <= now:
            continue
        home, away = g.get("home"), g.get("away")
        kg = ((kal.get("games") or {}).get(eid) or {}).get("pre") or {}
        # player stats
        for pid, pl in (g.get("players") or {}).items():
            if not pl.get("h") or (pl.get("min") or 0) < MIN_MINUTES:
                continue
            for st in STATS:
                kp = (kal.get("props") or {}).get(f"{pid}|{st}")
                h = pl["h"].get(st)
                if not kp or not h or (kp.get("vol") or 0) < MIN_VOL or len(kp.get("ladder") or []) < MIN_RUNGS:
                    continue
                for side in ("over", "under"):
                    rungs = []
                    for line, p in order(kp["ladder"], side):
                        po, pu = over_prob(h, line)
                        if po is None:
                            continue
                        rungs.append(rung_row(line, p, po if side == "over" else pu, side, w, st))
                    lad = find_ladder(rungs)
                    if lad:
                        out[f"prop|{pid}|{st}|{side}"] = {"kind": "prop", "pid": pid, "name": pl.get("name") or kp.get("name"),
                                                        "team": pl.get("team"), "game": eid, "stat": st, "side": side,
                                                        "start": start, "rungs": lad, "vol": kp.get("vol")}
        # game margin (home minus away) and total
        for kind, key, dist in (("spread", "sp_ladder", g.get("mh")), ("total", "tot_ladder", g.get("th"))):
            lad_in = kg.get(key)
            if not dist or not lad_in or len(lad_in) < MIN_RUNGS:
                continue
            for side in ("over", "under"):
                rungs = []
                for line, p in order(lad_in, side):
                    po, pu = over_prob(dist, line)
                    if po is None:
                        continue
                    rungs.append(rung_row(line, p, po if side == "over" else pu, side, w, kind))
                lad = find_ladder(rungs)
                if lad:
                    out[f"{kind}|{eid}|{kind}|{side}"] = {"kind": kind, "game": eid, "home": home, "away": away, "stat": kind,
                                                        "side": side, "start": start, "rungs": lad}
    return out


def label(c):
    """Plain words for a ladder: 'Jalen Johnson REB over 6.5 / 7.5 / 8.5'. For the game margin (home minus away) an
    over is the home team laying more points and an under is the away team getting more: 'HOU -7.5 / -9.5 / -11.5'."""
    ls = " / ".join(f"{r['line']:g}" for r in c["rungs"])
    if c["kind"] == "prop":
        return f"{c['name']} {STAT_NAME.get(c['stat'], c['stat'])} {c['side']} {ls}"
    if c["kind"] == "total":
        return f"{c['away']} @ {c['home']} total {c['side']} {ls}"
    if c["side"] == "over":
        return f"{c['home']} " + " / ".join(f"{-r['line']:+g}" for r in c["rungs"])
    return f"{c['away']} " + " / ".join(f"{r['line']:+g}" for r in c["rungs"])


# ------------------------------------------------------------------ grading
def settle_rung(c, r, actual):
    """True/False, or None when ungradable. Lines are half points so there are no pushes."""
    if actual is None:
        return None
    return (actual > r["line"]) if c["side"] == "over" else (actual < r["line"])


def actual_for(c, dkday):
    if c["kind"] == "prop":
        return ((dkday.get("props") or {}).get(f"{c['pid']}|{c['stat']}") or {}).get("actual")
    fin = ((dkday.get("games") or {}).get(c["game"]) or {}).get("final")
    if not fin or fin[0] is None or fin[1] is None:
        return None
    return fin[1] - fin[0] if c["kind"] == "spread" else fin[1] + fin[0]


def close_mid(c, r, kal):
    """Kalshi's last pregame price for this rung, same side as ours: 'mid' scale."""
    if c["kind"] == "prop":
        lad = ((kal.get("props") or {}).get(f"{c['pid']}|{c['stat']}") or {}).get("ladder")
    else:
        key = "sp_ladder" if c["kind"] == "spread" else "tot_ladder"
        lad = (((kal.get("games") or {}).get(c["game"]) or {}).get("pre") or {}).get(key)
    for x, p in lad or []:
        if abs(x - r["line"]) < 1e-9:
            return p if c["side"] == "over" else 1 - p
    return None


def grade_day(day, ladders, log=print):
    """Fill in results and closing prices for one day's frozen ladders. Mutates the ladders; returns how many graded."""
    dkp = config.DATA / "dk" / f"{day}.json"
    dkday = store.load(f"dk/{day}.json", {}) if dkp.exists() else {}
    kal = store.load(f"kalshi/{day}.json", {})
    n = 0
    for c in ladders.values():
        for r in c["rungs"]:
            if r.get("close") is None:
                cm = close_mid(c, r, kal)
                if cm is not None and c.get("locked"):
                    r["close"] = round(cm, 4)
        if c.get("result") is not None:
            continue
        a = actual_for(c, dkday)
        if a is None:
            continue
        c["actual"] = a
        for r in c["rungs"]:
            r["hit"] = settle_rung(c, r, a)
        c["result"] = "graded"
        n += 1
    return n


def arm_returns(c):
    """Units won/lost on each arm for one graded ladder, all arms staking the same total.
    ladder: tapered stakes. flat: equal stakes. first: everything on the first rung."""
    rs = c["rungs"]
    st = units(len(rs))
    tot = sum(st)
    def pay(stake, r):
        return stake * (r["dec"] - 1) if r.get("hit") else -stake
    return {"stake": round(tot, 3),
            "ladder": round(sum(pay(s, r) for s, r in zip(st, rs)), 3),
            "flat": round(sum(pay(tot / len(rs), r) for r in rs), 3),
            "first": round(pay(tot, rs[0]), 3)}


def summarize(history):
    """Record across every graded ladder in the history."""
    G = [c for d in history.values() for c in d.get("ladders", {}).values() if c.get("result") == "graded"]
    out = {"n": len(G), "days": len({d for d, v in history.items() for c in v.get("ladders", {}).values() if c.get("result") == "graded"}),
           "min_verdict": MIN_VERDICT}
    if not G:
        return out
    arms = {k: {"units": 0.0, "stake": 0.0} for k in ("ladder", "flat", "first")}
    byk, byrung, hits, sim_vs, clv = {}, {}, {}, {}, []
    for c in G:
        ar = arm_returns(c)
        for k in arms:
            arms[k]["units"] += ar[k]
            arms[k]["stake"] += ar["stake"]
        b = byk.setdefault(c["kind"], {"n": 0, "ladder": 0.0, "first": 0.0, "stake": 0.0})
        b["n"] += 1
        b["ladder"] += ar["ladder"]; b["first"] += ar["first"]; b["stake"] += ar["stake"]
        h = sum(1 for r in c["rungs"] if r.get("hit"))
        hits[f"{h}/{len(c['rungs'])}"] = hits.get(f"{h}/{len(c['rungs'])}", 0) + 1
        st = units(len(c["rungs"]))
        for i, (r, s) in enumerate(zip(c["rungs"], st), 1):
            br = byrung.setdefault(i, {"n": 0, "hit": 0, "units": 0.0, "stake": 0.0, "sim": 0.0, "cal": 0.0, "need": 0.0})
            br["n"] += 1; br["hit"] += 1 if r.get("hit") else 0
            br["units"] += s * (r["dec"] - 1) if r.get("hit") else -s
            br["stake"] += s; br["sim"] += r["sim"]; br["cal"] += r["cal"]; br["need"] += r["cost"]
            if r.get("close") is not None:
                clv.append(r["close"] - r["mid"])
    out["arms"] = {k: {"units": round(v["units"], 2), "stake": round(v["stake"], 2),
                       "roi": round(v["units"] / v["stake"], 4) if v["stake"] else None} for k, v in arms.items()}
    out["by_kind"] = {k: {"n": v["n"], "ladder_roi": round(v["ladder"] / v["stake"], 4) if v["stake"] else None,
                          "first_roi": round(v["first"] / v["stake"], 4) if v["stake"] else None} for k, v in byk.items()}
    out["by_rung"] = {str(i): {"n": v["n"], "hit": round(v["hit"] / v["n"], 4), "sim": round(v["sim"] / v["n"], 4),
                               "cal": round(v["cal"] / v["n"], 4), "need": round(v["need"] / v["n"], 4),
                               "roi": round(v["units"] / v["stake"], 4) if v["stake"] else None} for i, v in sorted(byrung.items())}
    out["hit_counts"] = hits
    out["clv"] = {"n": len(clv), "avg": round(sum(clv) / len(clv), 4) if clv else None,
                  "pos": round(sum(1 for x in clv if x > 0) / len(clv), 4) if clv else None}
    out["verdict_ready"] = len(G) >= MIN_VERDICT
    return out


# ------------------------------------------------------------------ the run
def run(log=print, now=None):
    now = now or store.now()
    sims = store.load("sims.json", {})
    day = sims.get("date")
    if not day:
        return None
    kal = store.load(f"kalshi/{day}.json", {"games": {}, "props": {}})
    w = (store.load("simtop.json", {}) or {}).get("w") or {"all": PRIOR_W}
    hist = store.load(STATE, {}).get("history", {})
    # grade every earlier day first (the day files hold final stats and scores)
    for d in sorted(hist):
        if d < day:
            for c in hist[d].get("ladders", {}).values():
                c["locked"] = True
            grade_day(d, hist[d]["ladders"], log=log)
    today = hist.setdefault(day, {"ladders": {}})
    found = build_ladders(sims, kal, w, now)
    for lid, c in found.items():
        if lid not in today["ladders"]:                       # frozen at first sight: this is the price you could have taken
            c["first_seen"] = store.iso(now)
            c["still_on"] = True
            today["ladders"][lid] = c
    for lid, c in today["ladders"].items():
        st = c.get("start")
        if st and store.parse(st) <= now:
            c["locked"] = True
        if not c.get("locked"):
            c["still_on"] = lid in found                      # did the edge survive to the latest pregame look?
    grade_day(day, today["ladders"], log=log)                 # games that have finished on the day itself
    for d in sorted(hist)[:-KEEP_DAYS]:
        del hist[d]
    rec = summarize(hist)
    tonight = []
    for lid, c in today["ladders"].items():
        x = dict(c)
        x["id"] = lid
        x["label"] = label(c)
        x["units"] = units(len(c["rungs"]))
        tonight.append(x)
    tonight.sort(key=lambda c: -sum(r["edge"] for r in c["rungs"]))
    recent = {}
    for d in sorted(hist)[-7:]:
        recent[d] = [dict(c, id=lid, label=label(c), units=units(len(c["rungs"]))) for lid, c in hist[d]["ladders"].items()]
    out = {"updated": store.iso(now), "day": day, "tonight": tonight, "record": rec, "recent": recent,
           "rules": {"raw_edge": RAW_EDGE, "min_rungs": MIN_RUNGS, "max_rungs": MAX_RUNGS, "cost": COST, "taper": TAPER,
                     "window": [P_LO, P_HI], "min_vol": MIN_VOL, "min_verdict": MIN_VERDICT}, "w": w}
    store.save(STATE, {"history": hist}, compact=True)
    store.save(FILE, out, compact=True)
    log(f"[carpet] {day}: {len(tonight)} ladders flagged tonight; {rec.get('n', 0)} graded in total")
    return out


if __name__ == "__main__":
    run()
