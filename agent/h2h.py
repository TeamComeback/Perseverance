"""Head to head history (Dec 6 2026): every meeting of every pair of teams on record, with the score, DraftKings' opening and
closing spread and total where we have them, and whether a key player was missing. Context for the game card plus an honest
test of whether a pair's record against the spread predicts anything the closing line misses.

Costs no Odds API credits. Reads data/nba/games-*.json (box scores, and the DraftKings pregame line ESPN recorded since
Nov 24 2025), docs/data/dk/<day>.json (opening and closing lines since Nov 5 2026) and ESPN's free odds feed, which still serves
DraftKings' opening and closing lines for games back to Dec 5 2025 (nothing before that; 2024-25 has no lines anywhere free).
ESPN answers are cached in docs/data/h2h_lines.json so each game is asked about once.

Line sources, best first: ESPN open+close, the dk/ file's open+close, the box-score file's single pregame line (close only).
Spread is the HOME team's spread (negative = home favoured), the same as everywhere else in the model.

Writes docs/data/h2h.json (nightly, run.py nightly -> build()). Nothing here touches a bet."""
import json
import math
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from . import config, store

FILE, LINES = "h2h.json", "h2h_lines.json"
LOGS = config.ROOT / "data" / "nba"
BACKFILL_FROM = "2025-10-01"          # ESPN has nothing earlier; games before Dec 5 2025 answer empty once and are never asked again
NIGHT_MAX = 300                       # ESPN lookups per run (0.4s each); the first nights catch up on anything new
KEY_MIN_AVG = 22.0                    # a "key player" averages this many minutes for his team that season, top two only
LOPSIDED_N, LOPSIDED_Z = 6, 1.5       # a pair is listed once it has this many lined meetings and a record this far from 50%
SIGNAL_MIN_PRIOR = 3                  # prior lined meetings needed before a game can be scored in the signal test


def season_of(day):
    y = int(day[:4])
    y = y if int(day[5:7]) >= 8 else y - 1
    return f"{y % 100:02d}-{(y + 1) % 100:02d}"


def load_games():
    out = []
    for f in sorted(LOGS.glob("games-*.json")):
        try:
            db = json.load(open(f))
        except Exception:
            continue
        for eid, g in (db.get("games") or {}).items():
            if g.get("d") and len(g.get("teams") or {}) == 2 and g.get("st") != 1:       # preseason is not a meeting
                if all(t.get("score") is not None for t in g["teams"].values()):
                    out.append(dict(g, eid=eid))
    out.sort(key=lambda g: (g["d"], g["eid"]))
    return out


def _dk_files():
    """eid -> (open spread, close spread, open total, close total) from the agent's own daily DraftKings files."""
    out = {}
    for f in sorted((config.DATA / "dk").glob("*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        for eid, g in (d.get("games") or {}).items():
            o, c = g.get("open") or {}, g.get("close") or {}
            if c.get("sp") is not None or o.get("sp") is not None:
                out[eid] = (o.get("sp"), c.get("sp"), o.get("tot"), c.get("tot"))
    return out


def _ask(eid):
    from . import espn_odds as eo
    try:
        r = eo.game_odds(eid)
    except Exception:
        return "err"
    if not r or not (r.get("open") or r.get("close")):
        return None
    o, c = r.get("open") or {}, r.get("close") or {}
    return [o.get("sp"), c.get("sp"), o.get("tot"), c.get("tot")]


def backfill(games, cache, today, limit=NIGHT_MAX, log=print):
    """Ask ESPN for the lines of games not yet in the cache. null means asked and ESPN has none (kept, except for the last 3 days)."""
    recent = (store.parse(today + "T00:00:00Z") - timedelta(days=3)).strftime("%Y-%m-%d")
    todo = [g["eid"] for g in games if g["d"] >= BACKFILL_FROM and g["d"] < today
            and (g["eid"] not in cache or (cache[g["eid"]] is None and g["d"] >= recent))][:limit]
    if not todo:
        return 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(_ask, todo))
    n = 0
    for eid, r in zip(todo, res):
        if r != "err":
            cache[eid] = r
            n += 1
    log(f"[h2h] asked ESPN about {len(todo)} games, {sum(1 for r in res if isinstance(r, list))} had lines")
    return n


def _missing(games):
    """eid -> {team: [names]}: the team's top two minutes players (that season, 22+ mpg) who did not play, while on that team."""
    tot = defaultdict(lambda: defaultdict(lambda: [0.0, 0, "", "9", ""]))       # (season, team) -> pid -> [min, g, name, first day, last day]
    for g in games:
        s = season_of(g["d"])
        for p in g.get("players") or []:
            pid, name, team, mins = p[0], p[1], p[2], p[4]
            if mins and mins > 0:
                r = tot[(s, team)][pid]
                r[0] += mins; r[1] += 1; r[2] = name
                r[3] = min(r[3], g["d"]); r[4] = max(r[4], g["d"])
    key = {}
    for k, pl in tot.items():
        top = sorted(pl.items(), key=lambda kv: -kv[1][0])[:2]
        key[k] = [(pid, r[2], r[3], r[4]) for pid, r in top if r[1] and r[0] / r[1] >= KEY_MIN_AVG and r[1] >= 8]
    out = {}
    for g in games:
        s = season_of(g["d"])
        played = {(p[2], p[0]) for p in g.get("players") or [] if p[4] and p[4] > 0}
        miss = {}
        for team in g["teams"]:
            m = [name for pid, name, first, last, in key.get((s, team), []) if first <= g["d"] <= last and (team, pid) not in played]
            if m:
                miss[team] = m
        if miss:
            out[g["eid"]] = miss
    return out


def _cover(hs, as_, sp):
    """Home cover margin: positive = the home team covered. None without a line."""
    return None if sp is None else (hs - as_) + sp


def build(log=print, now=None, limit=NIGHT_MAX):
    now = now or store.now()
    today = now.strftime("%Y-%m-%d")
    games = load_games()
    cache = store.load(LINES, {}) or {}
    n = backfill(games, cache, today, limit=limit, log=log)
    if n:
        store.save(LINES, cache, compact=True)
    dkf = _dk_files()
    miss = _missing(games)
    pairs, withc, witho = defaultdict(list), 0, 0
    for g in games:
        h = next(t for t, v in g["teams"].items() if v.get("home"))
        a = next(t for t in g["teams"] if t != h)
        hs, as_ = g["teams"][h]["score"], g["teams"][a]["score"]
        L = cache.get(g["eid"]) or dkf.get(g["eid"])
        if not L:
            ln = g.get("line") or {}
            L = (None, ln.get("spread"), None, ln.get("total")) if ln.get("spread") is not None else (None, None, None, None)
        osp, csp, otot, ctot = L
        withc += csp is not None
        witho += osp is not None
        m = miss.get(g["eid"]) or {}
        pairs["|".join(sorted((h, a)))].append([g["d"], h, a, int(hs), int(as_), osp, csp, otot, ctot, 1 if g.get("st") in (3, 5) else 0,
                                                 {t: v for t, v in m.items()}])
    sig = signal(pairs)
    lop = lopsided(pairs, now)
    doc = {"updated": store.iso(now), "seasons": sorted({season_of(g["d"]) for g in games}), "games": len(games),
           "coverage": {"close": withc, "open_and_close": witho, "espn_cached": sum(1 for v in cache.values() if v), "first": games[0]["d"] if games else None},
           "cols": ["day", "home", "away", "home_score", "away_score", "open_spread", "close_spread", "open_total", "close_total", "playoff", "missing"],
           "pairs": pairs, "signal": sig, "lopsided": lop}
    store.save(FILE, doc, compact=True)
    log(f"[h2h] {len(games)} games, {withc} with a closing line, {witho} with an opening line; {len(lop['list'])} lopsided pairs of {lop['pairs_tested']}; signal n={sig['spread']['n']}")
    return doc


# ------------------------------------------------------------------ what the history says
def _z(w, n):
    return 0.0 if n < 1 else (w - n / 2) / math.sqrt(n / 4)


def lopsided(pairs, now):
    """Pairs whose record against the spread (closing line, last three seasons, meetings with a line) sits far from 50%.
    Honest count of how many pairs were looked at, since a few always look lopsided by luck alone."""
    cut = (now - timedelta(days=365 * 3 + 30)).strftime("%Y-%m-%d")
    lst, tested = [], 0
    for key, rows in pairs.items():
        a, b = key.split("|")
        w = l = ou_o = ou_u = 0
        mar = []
        for d, h, aw, hs, as_, osp, csp, otot, ctot, po, _m in rows:
            if d < cut or csp is None:
                continue
            c = _cover(hs, as_, csp)
            if c == 0:
                continue
            ca = c > 0 if h == a else c < 0
            w += ca; l += not ca
            mar.append(c if h == a else -c)
            if ctot is not None and hs + as_ != ctot:
                ou_o += hs + as_ > ctot; ou_u += hs + as_ < ctot
        n = w + l
        if n < LOPSIDED_N:
            continue
        tested += 1
        z = _z(w, n)
        if abs(z) >= LOPSIDED_Z:
            lst.append({"a": a, "b": b, "n": n, "a_cover": w, "b_cover": l, "z": round(z, 2), "avg_margin": round(sum(mar) / len(mar), 1),
                        "over": ou_o, "under": ou_u})
    lst.sort(key=lambda x: -abs(x["z"]))
    return {"list": lst[:16], "pairs_tested": tested, "flagged": len(lst), "expected_by_luck": round(tested * 0.134, 1), "since": cut,
            "min_n": LOPSIDED_N, "z": LOPSIDED_Z}


def signal(pairs):
    """Walk forward through every lined game: does the home team's average cover margin in the pair's PRIOR meetings (this and the three
    prior seasons, 3+ lined meetings) predict this game's cover margin, and would betting the side that covered more have paid at
    -110 (52.4% needed)? Only games before the one scored are used, so no look-ahead. Same for the total."""
    out = {}
    for mk in ("spread", "total"):
        xs, ys, bets = [], [], [0, 0]
        for key, rows in pairs.items():
            seen = []
            for d, h, a, hs, as_, osp, csp, otot, ctot, po, _m in rows:
                if mk == "spread":
                    y = _cover(hs, as_, csp)
                    prior = [(_cover(r[3], r[4], r[6]) if r[1] == h else -_cover(r[3], r[4], r[6])) for r in seen if r[6] is not None]
                else:
                    y = None if ctot is None else hs + as_ - ctot
                    prior = [r[3] + r[4] - r[8] for r in seen if r[8] is not None]
                if y is not None and len(prior) >= SIGNAL_MIN_PRIOR and not po:
                    x = sum(prior) / len(prior)
                    xs.append(x); ys.append(y)
                    if x != 0 and y != 0:
                        bets[0] += (x > 0) == (y > 0); bets[1] += 1
                seen.append([d, h, a, hs, as_, osp, csp, otot, ctot])
        n = len(xs)
        if n < 30:
            out[mk] = {"n": n, "corr": None, "z": None, "hit": None, "bets": bets[1], "verdict": "too few lined meetings yet"}
            continue
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs); syy = sum((y - my) ** 2 for y in ys)
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        r = sxy / math.sqrt(sxx * syy) if sxx and syy else 0.0
        z = r * math.sqrt(n - 2)
        hit = bets[0] / bets[1] if bets[1] else None
        be = 0.524
        zb = (bets[0] - be * bets[1]) / math.sqrt(bets[1] * be * (1 - be)) if bets[1] else 0
        verdict = ("it has predictive power" if z >= 2.5 and (hit or 0) > be else
                   "no sign it predicts anything the line misses" if abs(z) < 1.65 else "worth watching, not enough to use")
        out[mk] = {"n": n, "corr": round(r, 3), "z": round(z, 2), "hit": None if hit is None else round(hit, 3), "bets": bets[1], "bet_z": round(zb, 2), "verdict": verdict}
    return out
