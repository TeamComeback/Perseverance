"""Line gate: prop trends that depend on a GAME line (the game total, the spread size) are tested at the opening line,
because that is how they were backtested. Before such a trend can be Consider or Confident today, its game-line rule must
still hold at the CURRENT line.

The data decides whether the gate stays. Every past bet of the trend is split by whether the rule still held at the
closing game line ("held") or the line moved off it ("moved"). If the moved bets beat the market on their own
(at least MIN_MOVED of them, shrunk hit rate above the market's no-vig chance), the edge lives in the situation, not the
number, and the gate lifts for that trend. Otherwise the gate stays on.
"""
from . import engine as E
from . import registry as R
from .stats import nv, shrink

GAME_FEATS = ("total", "team_sp_abs")
MIN_MOVED = 25


def line_conds(t):
    return [w for w in t.get("when") or [] if w[0] in GAME_FEATS] if t.get("mkt") in R.PROP_MARKETS else []


def now_of(g):
    sp = g.get("sp")
    return {"total": g.get("tot"), "team_sp_abs": None if sp is None else abs(sp)}


def broken(t, now):
    """The first game-line condition today's line no longer meets, as plain words; None if every condition holds (or is unknown)."""
    for f, op, v in line_conds(t):
        x = (now or {}).get(f)
        if x is not None and not R.OPS[op](x, float(v)):
            rule = f"{float(v):g} or {'less' if op == 'le' else 'more' if op == 'ge' else 'exactly'}"
            return f"{'game total' if f == 'total' else 'spread'} is now {x:g}; the rule ({rule}) only held at the opening line"
    return None


def _grp():
    return {"n": 0, "w": 0, "pf": 0.0}


def _out(g):
    if not g["n"]:
        return {"n": 0, "hit": None, "mkt": None, "edge": None}
    p0 = g["pf"] / g["n"]
    h = shrink(g["w"], g["n"], p0)
    return {"n": g["n"], "hit": round(g["w"] / g["n"], 3), "mkt": round(p0, 3), "edge": round(h - p0, 4)}


def study(trends, rows_by_mkt):
    """For each gated trend: held vs moved records and whether the gate is on or lifted."""
    out = {}
    for t in trends:
        if not line_conds(t):
            continue
        G = {"held": _grp(), "moved": _grp()}
        mode = "close" if R.needs_close(t) else "open"
        for r in rows_by_mkt.get(t["mkt"]) or []:
            if r.get("actual") is None or r.get("dnp"):
                continue
            F = (r.get("F") or {}).get(mode)
            if not E.fires(t, F):
                continue
            L = F["_L"]
            if r["actual"] == L[0]:
                continue
            po = nv(L[1], L[2])
            pf = po if t["bet"] == "over" else 1 - po
            win = int(r["actual"] > L[0]) if t["bet"] == "over" else int(r["actual"] < L[0])
            gc = r.get("gclose") or {}
            k = "moved" if broken(t, gc) else "held"
            G[k]["n"] += 1; G[k]["w"] += win; G[k]["pf"] += pf
        held, moved = _out(G["held"]), _out(G["moved"])
        lifted = moved["n"] >= MIN_MOVED and (moved["edge"] or 0) > 0
        out[t["id"]] = {"label": t["label"], "mkt": t["mkt"], "held": held, "moved": moved, "gate": "lifted" if lifted else "on",
                        "why": (f"bets where the line moved off the rule still beat the market ({moved['n']} bets)" if lifted else
                                f"only {moved['n']} past bets where the line moved off the rule (needs {MIN_MOVED})" if moved["n"] < MIN_MOVED else
                                f"bets where the line moved off the rule did not beat the market ({moved['n']} bets)")}
    return out
