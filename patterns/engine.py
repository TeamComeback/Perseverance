"""Patterns engine: tests every registered trend against the market and scores its conviction.

How a trend is judged
  * Hit rate and profit are measured against the MARKET price (no-vig probability), never against zero.
  * The hit rate is shrunk toward the market's own price, so a small hot sample cannot masquerade as an edge.
  * p-values are corrected for every trend tried (Benjamini-Hochberg, q = 10%).
  * Only games AFTER the trend was registered count as 'live'. The older record is context, never conviction.

Conviction (0-100)                                   max
  shrunk edge over the break-even price               30
  live record (games after registration)             25
  has a mechanism (why it should exist)                8
  stable across splits (halves, home/road, fav/dog)  10
  market has not already moved to the trend's side   15   (per match, today)
  context check: player active, line current           7   (per match, today)
  agrees with Perseverance's model / Kalshi            5   (per match, today)
Confident needs 70+, 25+ live bets, a mechanism, a surviving correction, and a positive live edge.
"""
from . import registry as R
from .stats import PRICE, bh, judge, nv

FDR_Q = 0.10
MIN_N = 40               # a trend needs this many graded bets to be tested at all
LIVE_N = 25              # live bets needed for full live credit and for 'Confident'
EDGE_FULL = 0.05         # 5 percentage points above break-even (after shrinkage) earns full edge credit
CONFIDENT, CONSIDER = 70, 50
CONSIDER_P = 0.15         # Consider also needs a nominal p-value under this on the old games ...
CONSIDER_LIVE = 10        # ... and 10+ live bets that are positive (nothing is "Consider" on history alone)
NEUTRAL = {"market": 8, "context": 4, "agree": 2}      # what a trend scores before today's match is known


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def fires(t, F):
    if not F:
        return False
    for f, op, v in t["when"]:
        x = F.get(f)
        if x is None or not R.OPS[op](x, float(v)):
            return False
    return True


def collect(t, rows):
    """Graded bets this trend would have made. Rows come from data.py."""
    out = []
    mkt, bet = t["mkt"], t["bet"]
    for r in rows:
        if mkt in ("side", "total"):
            if r.get("result") is None or not fires(t, r):
                continue
            win = r["result"] if mkt == "side" or bet == "over" else 1 - r["result"]
            if mkt == "side":
                info = {"m": "side", "t": r.get("team"), "o": r.get("opp"), "h": r.get("home"), "sp": r.get("sp"), "sc": r.get("sc"), "st": r.get("start")}
            else:
                info = {"m": "total", "t": r.get("away_t"), "o": r.get("home_t"), "tot": r.get("total"), "sc": r.get("sc"), "b": bet, "st": r.get("start")}
            out.append({"day": r["day"], "win": win, "odds": PRICE, "pf": 0.5, "home": r.get("home"), "fav": r.get("fav"), "info": info})
        else:
            if r.get("actual") is None or r.get("dnp"):
                continue
            mode = "close" if R.needs_close(t) else "open"
            F = (r.get("F") or {}).get(mode)
            if not fires(t, F):
                continue
            L = F["_L"]
            if r["actual"] == L[0]:
                continue
            po = nv(L[1], L[2])
            win = int(r["actual"] > L[0]) if bet == "over" else int(r["actual"] < L[0])
            out.append({"day": r["day"], "win": win, "odds": L[1] if bet == "over" else L[2],
                        "pf": po if bet == "over" else 1 - po, "home": r.get("home"), "fav": None,
                        "info": {"m": mkt, "p": r.get("name"), "t": r.get("team"), "o": r.get("opp"), "L": L[0], "a": r["actual"], "b": bet, "st": r.get("start")}})
    return out


def base_score(st):
    """The part of conviction that does not depend on today's match."""
    edge = 30 * clamp(st["edge"] / EDGE_FULL)
    live = st.get("live") or {"n": 0}
    lv = 0.0
    if live["n"]:
        lv = 25 * clamp(live["n"] / LIVE_N) * clamp(live["edge"] / EDGE_FULL)
    sp = list((st.get("splits") or {}).values())
    stab = 10 * sum(1 for s in sp if s["roi"] > 0) / len(sp) if len(sp) >= 2 else 5.0
    return {"edge": round(edge, 1), "live": round(lv, 1), "mech": 8, "stability": round(stab, 1)}


def tier_of(score, st, passed, tagged=True):
    live = st.get("live") or {"n": 0}
    if (score >= CONFIDENT and live["n"] >= LIVE_N and tagged and passed and st["edge"] > 0 and live.get("edge", -1) > 0):
        return "Confident"
    if (score >= CONSIDER and st["n"] >= MIN_N and st["edge"] > 0 and st["p"] < CONSIDER_P
            and live["n"] >= CONSIDER_LIVE and live.get("edge", -1) > 0):
        return "Consider"
    return "Pass"


def leaning(st):
    """On the watch list: positive and nominally interesting in the old games, but no fresh-game proof yet."""
    return st.get("tested") and st["edge"] > 0 and st["p"] < CONSIDER_P


def retired(st):
    """Looked like an edge on the old games, then lost on fresh ones: retired for good."""
    live = st.get("live") or {"n": 0}
    return live["n"] >= LIVE_N and live.get("excess", 0) < 0 and st["n"] >= MIN_N and st["excess"] > 0 and st["p"] < 0.2


def evaluate(trends, rows_by_mkt, reg):
    """Test every trend. Returns {id: stats} with correction, base score, tier and status filled in."""
    res = {}
    for t in trends:
        bets = collect(t, rows_by_mkt.get(t["mkt"], []))
        st = judge(bets, reg.get(t["id"], "9999-12-31")) if bets else {"n": 0}
        st["tested"] = st["n"] >= MIN_N
        res[t["id"]] = st
    tested = [(i, s["p"]) for i, s in res.items() if s["tested"]]
    passed = bh(tested, FDR_Q) if tested else set()
    for t in trends:
        st = res[t["id"]]
        st["family_size"] = len(tested)
        if not st["tested"]:
            st.update({"bh": False, "status": "Watching", "tier": "Pass", "score": None, "parts": None})
            continue
        st["bh"] = t["id"] in passed
        parts = base_score(st)
        st["parts"] = parts
        st["score"] = round(sum(parts.values()) + sum(NEUTRAL.values()), 1)
        st["tier"] = tier_of(st["score"], st, st["bh"])
        live = st.get("live") or {"n": 0}
        if retired(st):
            st["status"] = "Retired"
        elif st["tier"] == "Confident":
            st["status"] = "Confident"
        elif st["tier"] == "Consider":
            st["status"] = "Consider"
        else:
            st["status"] = "Building"
        st["lean"] = bool(leaning(st)) and st["status"] == "Building"
    return res


def baselines(rows_by_mkt):
    """What the market does with no trend at all, so every trend is read against the right zero."""
    out = {}
    for mkt, rows in rows_by_mkt.items():
        sides = ("team",) if mkt == "side" else ("over", "under")
        for bet in sides:
            t = {"mkt": mkt, "bet": bet, "when": [], "id": "base"}
            if mkt in ("side", "total"):
                bs = []
                for r in rows:
                    if r.get("result") is None:
                        continue
                    win = r["result"] if mkt == "side" or bet == "over" else 1 - r["result"]
                    bs.append({"day": "x", "win": win, "odds": PRICE, "pf": 0.5, "home": None, "fav": None})
            else:
                bs = []
                for r in rows:
                    F = (r.get("F") or {}).get("open")
                    if r.get("actual") is None or r.get("dnp") or not F or r["actual"] == F["_L"][0]:
                        continue
                    L = F["_L"]
                    po = nv(L[1], L[2])
                    win = int(r["actual"] > L[0]) if bet == "over" else int(r["actual"] < L[0])
                    bs.append({"day": "x", "win": win, "odds": L[1] if bet == "over" else L[2],
                               "pf": po if bet == "over" else 1 - po, "home": None, "fav": None})
            if bs:
                st = judge(bs, "9999")
                out[f"{mkt}:{bet}"] = {"n": st["n"], "hit": round(st["hit"], 4), "roi": round(st["roi"], 4)}
    return out
