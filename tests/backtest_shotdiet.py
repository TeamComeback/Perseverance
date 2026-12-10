"""Walk-forward check of the shot-diet read (agent/shotdiet.py) against DraftKings' closing lines.

  python3 tests/backtest_shotdiet.py CACHE_DIR

CACHE_DIR holds pbpstats season totals as of a date (fetched with ToDate = the day before):
  o-YYYY-MM-DD.json / p-YYYY-MM-DD.json   Opponent / Player totals for 2026-27 through the day before that date
  o-2026.json / p-2026.json               full 2025-26 (last season, the prior)
Each graded prop in docs/data/dk/ uses the latest snapshot on or before its date, so nothing after tip leaks in.

Reads: correlation of the factor with actual vs closing line and with actual vs the model's projection, and the
record / ROI at the closing price when the factor points 3%+ (and 6%+) one way. Bootstrap CIs by day."""
import glob
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from agent import shotdiet as sd          # noqa: E402
from agent.pbp import NBA2ESPN, _key       # noqa: E402

C = sys.argv[1] if len(sys.argv) > 1 else "cache"
DK = os.path.join(os.path.dirname(__file__), "..", "docs", "data", "dk")


def load(n):
    with open(os.path.join(C, n)) as f:
        return json.load(f)


def index(rows):
    by = {}
    for r in rows:
        by.setdefault(_key(r["Name"]), []).append(r)
    return by


def pick(by, name, team):
    c = by.get(_key(name)) or []
    hit = [r for r in c if NBA2ESPN.get(r["TeamAbbreviation"], r["TeamAbbreviation"]) == team]
    return hit[0] if hit else (c[0] if len(c) == 1 else None)


def run(beta=sd.BETA):
    sd.BETA = beta
    snaps = sorted(os.path.basename(f)[2:12] for f in glob.glob(os.path.join(C, "o-2026-*.json")) if os.path.exists(os.path.join(C, "p-" + os.path.basename(f)[2:])))
    last = index(load("p-2026.json"))
    S = {}
    for d in snaps:
        o = load(f"o-{d}.json"); L = sd.league(o)
        S[d] = (L, {NBA2ESPN.get(r["TeamAbbreviation"], r["TeamAbbreviation"]): sd.defense(r, L) for r in o}, index(load(f"p-{d}.json")))
    rows = []
    for f in sorted(glob.glob(os.path.join(DK, "*.json"))):
        day = os.path.basename(f)[:10]
        use = [d for d in snaps if d <= day]
        if not use:
            continue
        L, defs, cur = S[use[-1]]
        dk = json.load(open(f))
        P = dk.get("props") or {}
        pts_line = {r["pid"]: r["c"][0] for r in P.values() if r.get("stat") == "pts" and r.get("c")}
        for r in P.values():
            st = r.get("stat")
            if st not in ("pts", "tpm", "pra") or r.get("actual") is None or not r.get("c") or r["c"][0] is None or not r["c"][1]:
                continue
            d = defs.get(r["opp"])
            D = sd.diet([(1.0, pick(cur, r["name"], r["team"])), (sd.LAST_W, pick(last, r["name"], r["team"]))], L)
            if not d or not D:
                continue
            m = sd.matchup(D, d)
            fv = m["tpm"] if st == "tpm" else m["pts"]
            if fv is None:
                continue
            if st == "pra":
                share = min(0.85, pts_line[r["pid"]] / r["c"][0]) if r["pid"] in pts_line else 0.6
                fv = 1 + (fv - 1) * share
            rows.append({"d": day, "st": st, "f": fv, "line": r["c"][0], "ov": r["c"][1], "un": r["c"][2], "act": r["actual"], "proj": r.get("proj")})
    return rows


def corr(a, b):
    n = len(a); ma, mb = sum(a) / n, sum(b) / n
    sa = math.sqrt(sum((x - ma) ** 2 for x in a)); sb = math.sqrt(sum((y - mb) ** 2 for y in b))
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb) if sa and sb else 0.0


def bets(rows, t):
    out = []
    for r in rows:
        if abs(r["f"] - 1) < t or r["act"] == r["line"]:
            continue
        over = r["f"] > 1
        win = (r["act"] > r["line"]) == over
        dec = r["ov"] if over else r["un"]
        out.append((r["d"], win, (dec - 1) if win else -1.0, 1 / dec))
    return out


def summary(b, boot=2000):
    if not b:
        return "n 0"
    n = len(b); w = sum(1 for x in b if x[1]); roi = sum(x[2] for x in b) / n; be = sum(x[3] for x in b) / n
    days = sorted({x[0] for x in b}); by = {d: [x for x in b if x[0] == d] for d in days}
    random.seed(7); sims = []
    for _ in range(boot):
        s = [x for d in random.choices(days, k=len(days)) for x in by[d]]
        sims.append(sum(x[2] for x in s) / len(s))
    sims.sort()
    return f"n {n}  won {w / n * 100:.1f}% (break-even {be * 100:.1f}%)  ROI {roi * 100:+.1f}%  90% CI {sims[int(boot * .05)] * 100:+.1f}% to {sims[int(boot * .95)] * 100:+.1f}%"


if __name__ == "__main__":
    for beta in (sd.BETA,):
        rows = run(beta)
        print(f"beta {beta}: {len(rows)} graded props, days {rows[0]['d']} to {rows[-1]['d']}")
        for st in ("pts", "tpm", "pra", "all"):
            R = [r for r in rows if st == "all" or r["st"] == st]
            if len(R) < 30:
                continue
            lf = [math.log(r["f"]) for r in R]
            y_mkt = [math.log((r["act"] + 1) / (r["line"] + 1)) for r in R]
            Rp = [r for r in R if r["proj"]]
            c_mod = corr([math.log(r["f"]) for r in Rp], [math.log((r["act"] + 1) / (r["proj"] + 1)) for r in Rp]) if len(Rp) > 30 else float("nan")
            sdv = (sum(x * x for x in lf) / len(lf)) ** 0.5
            print(f"  {st:4s} n {len(R):5d}  factor sd {sdv * 100:.1f}%  corr vs close {corr(lf, y_mkt):+.3f}  vs model {c_mod:+.3f}  (|r| > {1.645 / len(R) ** 0.5:.3f} is 90% significant)")
            ov = lambda X: f"{sum(r['act'] > r['line'] for r in X) / len(X) * 100:.1f}% of {len(X)}" if X else "n 0"
            print(f"       over rate: factor 3%+ up {ov([r for r in R if r['f'] >= 1.03 and r['act'] != r['line']])} · 3%+ down {ov([r for r in R if r['f'] <= 0.97 and r['act'] != r['line']])} · all {ov([r for r in R if r['act'] != r['line']])}")
            for t in (0.03, 0.06):
                print(f"       {int(t * 100)}%+: {summary(bets(R, t))}")
