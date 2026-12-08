"""Small statistics helpers for Patterns (stdlib only)."""
import math

PRICE = 1.909          # -110: the price assumed for historical game sides and totals, which are saved without juice
PRIOR_N = 40           # pseudo-bets of "the market is right" that every hit rate is pulled toward


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def nv(over, under):
    """No-vig probability of the over from the two decimal prices."""
    a, b = 1 / over, 1 / under
    return a / (a + b)


def p2(z):
    return math.erfc(abs(z) / math.sqrt(2))


def bh(ps, q):
    """Benjamini-Hochberg: ids whose p-value survives a false discovery rate of q."""
    s = sorted(ps, key=lambda t: t[1])
    m, k = len(s), 0
    for i, (_, p) in enumerate(s, 1):
        if p <= q * i / m:
            k = i
    return {hid for hid, _ in s[:k]}


def shrink(wins, n, p0, k=PRIOR_N):
    """Hit rate pulled toward the market's own price: 8-2 does not read as 80%."""
    return (wins + k * p0) / (n + k)


def judge(bets, reg):
    """bets: dicts with day, win (0/1), odds, pf (fair probability of this side), home (1/0/None), fav (1/0/None).
    Returns every number a trend is judged on. Excess = profit beyond what a fair price would have paid."""
    n = len(bets)
    out = {"n": n}
    if not n:
        return out
    prof = [(b["odds"] - 1) if b["win"] else -1.0 for b in bets]
    x = [p - (b["pf"] * b["odds"] - 1) for p, b in zip(prof, bets)]
    mx = sum(x) / n
    sd = math.sqrt(sum((v - mx) ** 2 for v in x) / (n - 1)) if n > 1 else 0
    z = mx / (sd / math.sqrt(n)) if sd else 0.0
    wins = sum(b["win"] for b in bets)
    avg_odds = sum(b["odds"] for b in bets) / n
    p0 = sum(b["pf"] for b in bets) / n
    days = sorted({b["day"] for b in bets})
    out.update({"wins": wins, "hit": wins / n, "roi": sum(prof) / n, "excess": mx, "z": z, "p": p2(z), "days": len(days),
                "breakeven": 1 / avg_odds, "p0": p0, "shrunk": shrink(wins, n, p0), "avg_odds": avg_odds})
    out["edge"] = out["shrunk"] - out["breakeven"]
    mid = days[len(days) // 2] if len(days) >= 6 else None

    def part(sel):
        s = [(p, b) for p, b in zip(prof, bets) if sel(b)]
        if len(s) < 8:
            return None
        return {"n": len(s), "hit": sum(b["win"] for _, b in s) / len(s), "roi": sum(p for p, _ in s) / len(s)}
    out["splits"] = {k: v for k, v in {
        "first half": part(lambda b: mid and b["day"] < mid), "second half": part(lambda b: mid and b["day"] >= mid),
        "home": part(lambda b: b.get("home") == 1), "road": part(lambda b: b.get("home") == 0),
        "favorite": part(lambda b: b.get("fav") == 1), "underdog": part(lambda b: b.get("fav") == 0)}.items() if v}
    f = [(p, v, b) for p, v, b in zip(prof, x, bets) if b["day"] > reg]
    nf = len(f)
    live = {"n": nf}
    if nf:
        fx = [v for _, v, _ in f]
        fm = sum(fx) / nf
        fsd = math.sqrt(sum((v - fm) ** 2 for v in fx) / (nf - 1)) if nf > 1 else 0
        fw = sum(b["win"] for _, _, b in f)
        fp0 = sum(b["pf"] for _, _, b in f) / nf
        live.update({"wins": fw, "hit": fw / nf, "roi": sum(p for p, _, _ in f) / nf, "excess": fm,
                     "z": fm / (fsd / math.sqrt(nf)) if fsd else 0.0, "days": len({b["day"] for _, _, b in f}),
                     "shrunk": shrink(fw, nf, fp0)})
        live["edge"] = live["shrunk"] - 1 / (sum(b["odds"] for _, _, b in f) / nf)
    out["live"] = live
    cum, run, byday = [], 0.0, {}
    for p, b in zip(prof, bets):
        byday[b["day"]] = byday.get(b["day"], 0.0) + p
    for d in days:
        run += byday[d]
        cum.append([d[5:], round(run, 2)])
    out["cum"] = cum[-40:]
    # the 10 most recent games this trend fired on, newest first, so a reader can see what it actually did lately.
    # live = played after the trend was registered (those are the games that count toward conviction).
    if any("info" in b for b in bets):
        out["recent"] = [{"d": b["day"], "w": int(b["win"]), "live": b["day"] > reg, **b["info"]}
                         for b in sorted(bets, key=lambda b: b["day"])[-10:][::-1] if "info" in b]
    return out
