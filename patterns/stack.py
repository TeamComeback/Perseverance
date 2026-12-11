"""Game stacks: for each game, which prop bets have the most DISTINCT reasons behind them, what game script those
reasons add up to, and which 2-3 prop legs make the best same-game parlay (SGP) if you want one.

Research only. Everything here uses files the agent already saves (sims.json, the trend fits) and spends no credits.

How a bet's pattern score works
  Trends that share a mechanism (form, minutes, matchup, fatigue, pace, market ...) count once: "cleared the line 8 of 10"
  and "line below his average" are the same reason said twice. Each mechanism counts by its best trend's standing
  (Confident/Consider 1.2, leaning 1.0, building 0.6, watching 0.3). Trends pointing the other way subtract.

How an SGP is priced
  Marginals: the average of Perseverance's sim chance at the line and the market's no-vig chance (neither is trusted alone).
  Correlation: the sim's saved game correlations (pts, reb, ast; R+A is built from reb and ast). Where the sim saved none
  (3PM, or a player outside the game's top eight) a one-factor game-pace model stands in. Joint chance = Gaussian copula,
  simulated. Fair odds = 1 / joint chance. DraftKings' SGP price is not available from the Odds API: compare it by hand.
"""
import json
import random
from itertools import combinations
from statistics import NormalDist, median

from agent import config

from . import closer as C
from . import data as D
from . import registry as R

ND = NormalDist()
W_STATUS = {"Confident": 1.2, "Consider": 1.2, "Leaning": 1.0, "Building": 0.6, "Watching": 0.3}
SCRIPT_MECHS = {"environment", "blowout"}     # game-wide reasons: they set the script (and the fit), they don't make one player stand out
MIN_DISTINCT = 2          # a bet needs two different reasons (or one leaning trend) to be a stack candidate
MAX_LEGS = 3
N_DRAWS = 6000
POOL = 8                  # legs considered per game
MIN_JOINT = {2: 0.20, 3: 0.10}
DEFAULT_LOAD = {"pts": 0.25, "reb": 0.12, "ast": 0.15}     # fallback loading on the game total when the sim saved none


def american(dec):
    if not dec or dec <= 1:
        return None
    return round((dec - 1) * 100) if dec >= 2 else round(-100 / (dec - 1))


def fmt_am(dec):
    a = american(dec)
    return None if a is None else (f"+{a}" if a > 0 else str(a))


# ---------------------------------------------------------------- the game's script
def script_of_game(eid, lines, sims, cards):
    g = lines.get(eid) or {}
    sg = (sims.get(eid) or {})
    T, sp = g.get("tot"), g.get("sp")
    pts, facts = 0, []
    if T is not None:
        if T >= 229:
            pts += 1; facts.append(f"book total {T:g} (high)")
        elif T <= 218:
            pts -= 1; facts.append(f"book total {T:g} (low)")
        else:
            facts.append(f"book total {T:g}")
    ov = sg.get("over")
    if ov is not None:
        if ov >= 0.55:
            pts += 1; facts.append(f"sim leans over ({round(ov * 100)}%)")
        elif ov <= 0.45:
            pts -= 1; facts.append(f"sim leans under ({round((1 - ov) * 100)}%)")
    pace = sg.get("pace")
    if pace:
        if pace >= 101.5:
            pts += 1; facts.append(f"fast pace ({pace:g})")
        elif pace <= 98:
            pts -= 1; facts.append(f"slow pace ({pace:g})")
    tt = [c for c in cards if c["eid"] == eid and c["mkt"] == "total" and c["status"] not in ("Retired", "Watching")]
    o = sum(1 for c in tt if c["bet"] == "over")
    u = sum(1 for c in tt if c["bet"] == "under")
    if o != u:
        pts += 1 if o > u else -1
        facts.append(f"{max(o, u)} total trend{'s' if max(o, u) > 1 else ''} point {'over' if o > u else 'under'}")
    tempo = "fast" if pts >= 2 else "slow" if pts <= -2 else "fast-leaning" if pts == 1 else "slow-leaning" if pts == -1 else "neutral"
    margin = "neutral"
    mh = sg.get("mh") or {}
    nmh = sum(mh.values()) or 0
    blow = sum(v for k, v in mh.items() if abs(float(k)) >= 15) / nmh if nmh else None
    if sp is not None:
        a = abs(sp)
        margin = "blowout risk" if a >= 10 or (blow is not None and blow >= 0.35) else "tight" if a <= 3.5 else "moderate"
        if blow is not None and blow >= 0.35:
            facts.append(f"blowout (15+) in {round(blow * 100)}% of sims")
        fav = g.get("home") if sp < 0 else g.get("away")
        facts.append(f"{fav} -{a:g}" if a else "pick'em")
    label = {"fast": "Script points to a faster, higher-scoring game", "fast-leaning": "Leans fast", "slow": "Script points to a slow, low-scoring game",
             "slow-leaning": "Leans slow", "neutral": "No clear tempo"}[tempo]
    if margin == "blowout risk":
        label += " with blowout risk (starters may sit late)"
    elif margin == "tight":
        label += ", tight spread (starters play full minutes)"
    return {"tempo": tempo, "margin": margin, "label": label, "facts": facts}


def fit_of(bet, tempo, margin, starter):
    """Does the bet agree with the script? Overs want pace and minutes; unders want a slow game (or a blowout for starters)."""
    if tempo.startswith("fast"):
        f = 1 if bet == "over" else -1
    elif tempo.startswith("slow"):
        f = 1 if bet == "under" else -1
    else:
        f = 0
    if margin == "blowout risk" and starter:
        f = f + (1 if bet == "under" else -1)
    return "fits" if f > 0 else "fights" if f < 0 else "neutral"


# ---------------------------------------------------------------- one bet = one player/stat/side, all of its trends
def bets_of_game(eid, cards, tempo, margin, sims_g, trends_by_id):
    groups = {}
    for c in cards:
        if c["eid"] != eid or c["mkt"] not in R.PROP_MARKETS or c["status"] == "Retired" or c.get("out"):
            continue
        groups.setdefault((c["pid"], c["stat"]), []).append(c)
    out = []
    for (pid, stat), cs in groups.items():
        side = {}
        for c in cs:
            st = "Leaning" if c.get("lean") else c["status"]
            d = side.setdefault(c["bet"], {})
            m = c["mech"]
            if m in SCRIPT_MECHS:
                continue
            d[m] = max(d.get(m, 0), W_STATUS.get(st, 0.3))
        sc = {b: round(sum(v.values()), 2) for b, v in side.items()}
        if not sc:
            continue
        bet = max(sc, key=sc.get)
        other = [b for b in sc if b != bet]
        against = sc[other[0]] if other else 0.0
        c0 = next(c for c in cs if c["bet"] == bet)
        mine = [c for c in cs if c["bet"] == bet]
        by_mech = {}
        for c in sorted(mine, key=lambda c: -W_STATUS.get("Leaning" if c.get("lean") else c["status"], 0.3)):
            if c["mech"] not in SCRIPT_MECHS:
                by_mech.setdefault(c["mech"], c)
        pl = (sims_g.get("players") or {}).get(pid) or {}
        starter = (pl.get("min") or 0) >= 24
        net = round(sc[bet] - against, 2)
        line, price, pmo, line0, price0 = c0["line"], c0["price"], c0.get("pmo"), None, None
        now = c0.get("now")
        if now and len(now) >= 3 and now[0] is not None:
            # Dec 11: compare the line, and the price on the BET's side only. The old check compared the over
            # price to the bet price, so every under showed "moved from X" with the line unchanged.
            p_now = now[1] if bet == "over" else now[2]
            if now[0] != line or (p_now is not None and p_now != c0["price"]):
                from .stats import nv
                if now[0] != line:
                    line0 = line
                elif p_now is not None:
                    price0 = c0["price"]
                line, price = now[0], (p_now if p_now is not None else price)
                pmo = nv(now[1], now[2])
        out.append({"pid": pid, "player": c0["player"], "team": c0.get("team"), "stat": stat, "bet": bet, "line": line, "line0": line0, "price0": price0, "price": price,
                    "key": c0["key"], "pmo": pmo, "moved": c0.get("moved") if c0.get("gate") != "lifted" else None, "score": sc[bet], "against": against, "net": net,
                    "contested": against >= 0.6 * sc[bet], "mechs": sorted(by_mech), "starter": starter, "stale": c0.get("stale"),
                    "fit": fit_of(bet, tempo, margin, starter),
                    "trends": [{"id": c["trend"], "label": c["label"], "mech": c["mech"], "status": "Leaning" if c.get("lean") else c["status"],
                                "n": c.get("n"), "hit": c.get("hit")} for c in by_mech.values()]})
    return out


# ---------------------------------------------------------------- probabilities
def sim_p_over(sp, stat, line):
    h = (sp or {}).get("h", {}).get(stat)
    if not h:
        return None
    tot = ov = push = 0
    for v, n in h.items():
        tot += n
        if float(v) > line:
            ov += n
        elif float(v) == line:
            push += n
    return ov / (tot - push) if tot - push > 0 else None


def hist_sd(sp, stat):
    h = (sp or {}).get("h", {}).get(stat)
    if not h:
        return None
    tot = sum(h.values())
    m = sum(float(v) * n for v, n in h.items()) / tot
    return (sum(n * (float(v) - m) ** 2 for v, n in h.items()) / tot) ** 0.5 or None


def build_corr(legs, sims_g):
    """Correlation matrix between the legs' raw stats (over direction)."""
    corr = sims_g.get("corr") or {}
    cols = corr.get("cols") or []
    idx = {c: i for i, c in enumerate(cols)}
    tri = corr.get("tri") or []

    def r(a, b):
        if a == b:
            return 1.0
        hi, lo = max(a, b), min(a, b)
        k = hi * (hi - 1) // 2 + lo
        return tri[k] if k < len(tri) else None
    P = sims_g.get("players") or {}
    # default loadings on the game total: this game's own median where the sim saved them
    load = dict(DEFAULT_LOAD)
    tcol = idx.get("total")
    if tcol is not None:
        for st in ("pts", "reb", "ast"):
            v = [r(i, tcol) for c, i in idx.items() if c.endswith("|" + st)]
            v = [x for x in v if x is not None]
            if v:
                load[st] = median(v)
    load["ra"] = (load["reb"] + load["ast"]) / 2
    load["tpm"] = load["pts"] * 0.8
    load["pra"] = load["pts"]

    def parts(leg):
        pid, st = leg["pid"], leg["stat"]
        if st in ("pts", "reb", "ast"):
            return [(f"{pid}|{st}", 1.0)]
        if st == "ra":
            return [(f"{pid}|reb", 1.0), (f"{pid}|ast", 1.0)]
        return None

    def sd_of(pid, base):
        return hist_sd(P.get(pid), base.split("|")[1])

    def cov(pa, pb, la, lb):
        t = 0.0
        for ca, wa in pa:
            for cb, wb in pb:
                if ca not in idx or cb not in idx:
                    return None
                sa, sb = sd_of(la["pid"], ca), sd_of(lb["pid"], cb)
                rr = r(idx[ca], idx[cb])
                if not (sa and sb) or rr is None:
                    return None
                t += wa * wb * sa * sb * rr
        return t

    def lam(leg):
        pa = parts(leg)
        if pa and tcol is not None and all(c in idx for c, _ in pa):
            v = [r(idx[c], tcol) for c, _ in pa]
            if all(x is not None for x in v):
                return sum(v) / len(v)
        return load.get(leg["stat"], 0.15)
    n = len(legs)
    M = [[1.0] * n for _ in range(n)]
    src = {}
    for i in range(n):
        for j in range(i + 1, n):
            a, b = legs[i], legs[j]
            pa, pb = parts(a), parts(b)
            val = None
            if pa and pb:
                cab, caa, cbb = cov(pa, pb, a, b), cov(pa, pa, a, a), cov(pb, pb, b, b)
                if cab is not None and caa and cbb and caa > 0 and cbb > 0:
                    val = cab / (caa * cbb) ** 0.5
                    src[(i, j)] = "sim"
            if val is None:
                val = lam(a) * lam(b)
                src[(i, j)] = "model"
            M[i][j] = M[j][i] = max(-0.6, min(0.6, val))
    return M, src


def cholesky(M):
    n = len(M)
    for ridge in (0.0, 0.05, 0.1, 0.2, 0.4):
        A = [[(M[i][j] * (1 - ridge) + (ridge if i == j else 0.0)) for j in range(n)] for i in range(n)]
        L = [[0.0] * n for _ in range(n)]
        ok = True
        for i in range(n):
            for j in range(i + 1):
                s = A[i][j] - sum(L[i][k] * L[j][k] for k in range(j))
                if i == j:
                    if s <= 1e-9:
                        ok = False
                        break
                    L[i][j] = s ** 0.5
                else:
                    L[i][j] = s / L[j][j]
            if not ok:
                break
        if ok:
            return L
    return [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]


def hit_masks(legs, M, seed):
    """Bitmask per leg: which of the simulated draws the leg cashes. Same draws for every combination."""
    n = len(legs)
    L = cholesky(M)
    rnd = random.Random(seed)
    masks = [0] * n
    thr = [ND.inv_cdf(min(0.995, max(0.005, 1 - lg["p_over"]))) for lg in legs]       # X > thr  <=>  the stat goes over
    for d in range(N_DRAWS):
        z = [rnd.gauss(0, 1) for _ in range(n)]
        for i in range(n):
            x = sum(L[i][k] * z[k] for k in range(i + 1))
            over = x > thr[i]
            if over == (legs[i]["bet"] == "over"):
                masks[i] |= 1 << d
    return masks


def leg_prob(bet, p_over):
    return p_over if bet == "over" else 1 - p_over


# ---------------------------------------------------------------- one game's SGP ideas
def game_sgps(eid, bets, sims_g, script):
    P = sims_g.get("players") or {}
    legs = []
    for b in bets:
        if b["contested"] or b["fit"] == "fights" or b["stale"] or b.get("moved"):
            continue
        if len(b["mechs"]) < MIN_DISTINCT and not any(t["status"] in ("Leaning", "Consider", "Confident") for t in b["trends"]):
            continue
        ps = sim_p_over(P.get(b["pid"]), b["stat"], b["line"])
        pm = b.get("pmo")
        if ps is None and pm is None:
            continue
        p_over = (ps + pm) / 2 if ps is not None and pm is not None else (ps if ps is not None else pm)
        edge = 0.0 if ps is None or pm is None else (ps - pm) * (1 if b["bet"] == "over" else -1)
        rank = b["net"] + (0.4 if b["fit"] == "fits" else 0.0) + max(-0.5, min(0.5, edge * 8))
        legs.append({**b, "p_over": p_over, "p_leg": leg_prob(b["bet"], p_over), "p_sim": None if ps is None else leg_prob(b["bet"], ps),
                     "p_mkt": None if pm is None else leg_prob(b["bet"], pm), "rank": round(rank, 2)})
    legs.sort(key=lambda x: -x["rank"])
    pool = legs[:POOL]
    if len(pool) < 2:
        return [], pool
    M, src = build_corr(pool, sims_g)
    masks = hit_masks(pool, M, int(eid) if str(eid).isdigit() else 7)
    out = {}
    full = (1 << N_DRAWS) - 1
    for k in (2, 3):
        best = None
        for combo in combinations(range(len(pool)), k):
            if len({pool[i]["pid"] for i in combo}) < k:
                continue                                    # one leg per player: books often refuse two legs on one player
            m = full
            for i in combo:
                m &= masks[i]
            joint = m.bit_count() / N_DRAWS
            prod = 1.0
            for i in combo:
                prod *= pool[i]["p_leg"]
            if joint < MIN_JOINT[k] or joint < prod * 1.0:
                continue                                    # correlation must help, or the stack is just a parlay
            lift = joint / prod
            q = sum(pool[i]["rank"] for i in combo) / k + 3.0 * min(0.6, lift - 1) + 0.15 * (k - 2)
            if best is None or q > best["quality"]:
                dec = 1.0
                for i in combo:
                    dec *= pool[i]["price"]
                srcs = [src[(a, b)] for a, b in combinations(combo, 2)]
                best = {"k": k, "legs": [{"pid": pool[i]["pid"], "player": pool[i]["player"], "stat": pool[i]["stat"],
                                          "bet": pool[i]["bet"], "line": pool[i]["line"], "price": pool[i]["price"], "key": pool[i]["key"],
                                          "p": round(pool[i]["p_leg"], 3), "net": pool[i]["net"], "mechs": pool[i]["mechs"]} for i in combo],
                        "joint": round(joint, 4), "product": round(prod, 4), "lift": round(lift, 3), "quality": round(q, 2),
                        "fair": round(1 / joint, 2), "fair_am": fmt_am(1 / joint), "straight": round(dec, 2), "straight_am": fmt_am(dec),
                        "corr_src": "sim" if all(s == "sim" for s in srcs) else "mixed" if "sim" in srcs else "model", "tempo": script["tempo"]}
        if best:
            out[k] = best
    return [out[k] for k in sorted(out)], pool


# ---------------------------------------------------------------- the board (what the pages show) and the SGP paper record
def p_pair(b, sims_g):
    ps = sim_p_over((sims_g.get("players") or {}).get(b["pid"]), b["stat"], b["line"])
    pm = b.get("pmo")
    f = lambda p: None if p is None else round(leg_prob(b["bet"], p), 3)
    return f(ps), f(pm)


def build_board(day, cards, lines, sims_doc, trend_status=None):
    """Per game: the script, the bets with the most distinct reasons, and the best 2- and 3-leg prop stacks."""
    sims = (sims_doc or {}).get("games") or {}
    sims_ok = (sims_doc or {}).get("date") == day
    games = []
    for eid, g in lines.items():
        script = script_of_game(eid, lines, sims, cards)
        sg = sims.get(eid) or {}
        bets = bets_of_game(eid, cards, script["tempo"], script["margin"], sg, None)
        if not bets:
            continue
        bets.sort(key=lambda b: (-b["net"], -len(b["mechs"])))
        sgps, pool = game_sgps(eid, bets, sg, script) if sims_ok and sg else ([], [])
        started = C._started(g.get("start"), __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
        top = []
        for b in bets[:6]:
            ps, pm = p_pair(b, sg) if sims_ok else (None, b.get("pmo"))
            top.append({"pid": b["pid"], "player": b["player"], "stat": b["stat"], "bet": b["bet"], "line": b["line"], "line0": b["line0"],
                        "am": fmt_am(b["price"]), "am0": fmt_am(b["price0"]) if b.get("price0") else None, "score": b["score"], "against": b["against"], "net": b["net"], "contested": b["contested"],
                        "mechs": b["mechs"], "fit": b["fit"], "p_sim": ps, "p_mkt": pm, "trends": b["trends"]})
        tt = [{"x": c["text"], "label": c["label"], "status": "Leaning" if c.get("lean") else c["status"], "bet": c["bet"]}
              for c in cards if c["eid"] == eid and c["mkt"] == "total" and c["status"] != "Retired"]
        games.append({"eid": eid, "game": f"{g['away']}@{g['home']}", "start": g.get("start"), "started": started, "script": script,
                      "bets": top, "n_bets": len(bets), "total_trends": tt[:6], "sgps": sgps,
                      "pool": [{"player": p["player"], "stat": p["stat"], "bet": p["bet"], "line": p["line"], "rank": p["rank"], "p": round(p["p_leg"], 3)} for p in pool],
                      "best": top[0]["net"] if top else 0})
    games.sort(key=lambda g: -g["best"])
    return games


def lock_sgps(sgps, games, day):
    have = {(s["day"], s["eid"], s["k"]) for s in sgps}
    for g in games:
        if g["started"]:
            continue
        for s in g["sgps"]:
            if (day, g["eid"], s["k"]) in have:
                continue
            sgps.append({"day": day, "eid": g["eid"], "game": g["game"], "k": s["k"], "legs": [dict(l) for l in s["legs"]], "joint": s["joint"],
                         "product": s["product"], "lift": s["lift"], "fair": s["fair"], "straight": s["straight"], "corr_src": s["corr_src"],
                         "tempo": s["tempo"], "result": None})
    return sgps


def grade_sgps(sgps):
    for s in sgps:
        if s.get("result") is not None:
            continue
        f = config.DATA / "dk" / f"{s['day']}.json"
        if not f.exists():
            continue
        try:
            props = json.load(open(f)).get("props") or {}
        except Exception:
            continue
        res, pending = [], False
        for lg in s["legs"]:
            r = props.get(lg["key"]) or {}
            if r.get("actual") is None:
                pending = True
                break
            if r.get("res") == "dnp":
                res.append("void")
            elif r["actual"] == lg["line"]:
                res.append("push")
            else:
                res.append("win" if (r["actual"] > lg["line"]) == (lg["bet"] == "over") else "loss")
        if pending:
            continue                                        # settle only once every leg is final
        s["legs_res"] = res
        s["result"] = "loss" if "loss" in res else ("win" if res and all(x == "win" for x in res) else "void")
    return sgps


def sgp_ledger(sgps):
    out = {}
    for k in (2, 3):
        done = [s for s in sgps if s["k"] == k and s.get("result") in ("win", "loss")]
        w = sum(1 for s in done if s["result"] == "win")
        single = 0.0
        legs_w = legs_n = 0
        for s in done:
            for lg, r in zip(s["legs"], s.get("legs_res") or []):
                if r in ("win", "loss"):
                    legs_n += 1
                    legs_w += r == "win"
                    single += (lg["price"] - 1 if r == "win" else -1.0) / s["k"]
        out[str(k)] = {"stacks": len([s for s in sgps if s["k"] == k]), "graded": len(done), "wins": w,
                       "expected": round(sum(s["joint"] for s in done), 2), "expected_indep": round(sum(s["product"] for s in done), 2),
                       "units_straight": round(sum((s["straight"] - 1) if s["result"] == "win" else -1.0 for s in done), 2),
                       "units_fair": round(sum((s["fair"] - 1) if s["result"] == "win" else -1.0 for s in done), 2),
                       "units_singles": round(single, 2), "legs": f"{legs_w}-{legs_n - legs_w}"}
    return out


# ---------------------------------------------------------------- game Overview: which high-conviction trends fit this game's script
OVERVIEW_TIERS = ("Confident", "Consider")


def _fit_reason(c, fit, tempo, margin, team_fav=None, starter=False):
    if c["mkt"] == "side":
        if fit == "neutral":
            return "side bet; the script does not lean either way"
        return f"{'favorite' if team_fav else 'underdog'} in a {'likely blowout' if margin == 'blowout risk' else 'tight game'}"
    what = c["bet"]
    pace = "fast" if tempo.startswith("fast") else "slow" if tempo.startswith("slow") else None
    pace_says = None if pace is None else ("over" if pace == "fast" else "under")
    blow = margin == "blowout risk" and starter and c["mkt"] != "total"
    if pace and blow and pace_says == "over":
        return f"{what}: the {pace} pace says over, the blowout risk says starters sit; they cancel" if fit == "neutral" else \
               f"{what}: {'fast pace helps it' if what == 'over' else 'blowout risk helps it'}"
    if pace and blow:
        return f"{what}: slow pace and blowout risk both point under"
    if blow:
        return f"{what}: no clear tempo, and starters may sit late in a blowout"
    if pace:
        return f"{what} in a {pace} game"
    return f"{what}: the script has no clear tempo"


def game_overview(cards, lines, sims_doc, day, gate=None):
    """Per game (keyed by ESPN id): the script, and every Confident/Consider trend card on that game marked fits / fights / neutral."""
    sims = (sims_doc or {}).get("games") or {} if (sims_doc or {}).get("date") == day else {}
    out = {}
    for eid, g in lines.items():
        script = script_of_game(eid, lines, sims, cards)
        tempo, margin = script["tempo"], script["margin"]
        sg = sims.get(eid) or {}
        items = []
        for c in cards:
            tier = c.get("tier0") or c.get("tier")
            if c.get("eid") != eid or tier not in OVERVIEW_TIERS or c.get("status") == "Retired" or c.get("out"):
                continue
            fav, starter = None, False
            if c["mkt"] == "side":
                fav = (c.get("line") or 0) < 0
                fit = ("fits" if fav else "fights") if margin == "blowout risk" else ("fits" if not fav else "neutral") if margin == "tight" else "neutral"
            elif c["mkt"] == "total":
                fit = fit_of(c["bet"], tempo, "neutral", False)
            else:
                pl = (sg.get("players") or {}).get(c.get("pid")) or {}
                starter = (pl.get("min") or 0) >= 24
                fit = fit_of(c["bet"], tempo, margin, starter)
            moved = c.get("moved") if c.get("tier0") else None          # gated: the rule no longer holds at today's line
            lifted = None
            if c.get("moved") and c.get("gate") == "lifted":
                m = ((gate or {}).get(c["trend"]) or {}).get("moved") or {}
                lifted = (f"{c['moved'].split(';')[0]}, off the rule. In {m.get('n')} past bets like that it still hit "
                          f"{round((m.get('hit') or 0) * 100)}% (market {round((m.get('mkt') or 0) * 100)}%), so it stays")
            items.append({"moved": moved, "lifted": lifted,
                          "x": c["text"], "label": c["label"], "tier": tier, "score": c.get("score"), "mkt": c["mkt"], "mech": c["mech"],
                          "fit": fit, "fit_why": _fit_reason(c, fit, tempo, margin, fav, starter), "why": c.get("why"), "risk": c.get("risk"),
                          "n": c.get("n"), "hit": c.get("hit"), "live_n": c.get("live_n"), "stale": c.get("stale")})
        order = {"fits": 0, "neutral": 1, "fights": 2}
        items.sort(key=lambda i: (bool(i["moved"]), order[i["fit"]], -(i["score"] or 0)))
        out[eid] = {"game": f"{g['away']}@{g['home']}", "script": script, "items": items,
                    "fits": sum(i["fit"] == "fits" and not i["moved"] for i in items), "fights": sum(i["fit"] == "fights" and not i["moved"] for i in items),
                    "moved": sum(bool(i["moved"]) for i in items)}
    return out
