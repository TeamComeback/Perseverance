"""Form ladder study: does a player's recent-form shape (L5/L10/L15/L20) say anything DraftKings hasn't priced?

For every graded DraftKings prop in dk_recent.json it rebuilds his last 20 games from the game store using only games
BEFORE that night, labels the shape, and records whether the prop went over or under the closing line:
  Role up / Role down              minutes in his last 5 moved 4+ vs his last 20
  Heater / Slump                   per-minute rate in his last 5 moved 15%+ vs his last 20, minutes steady
  Soft-schedule heater / Tough-schedule slump   ...and the last 5 came against defenses that give up 4%+ more / less
  Rising / Falling                 L5 > L10 > L20 averages (or the reverse), 8%+ apart end to end
  Steady                           none of the above
plus tonight's defense against the defenses in his last 10 ("easier" / "tougher" by 5%+).

Opponent factor here = what that team allowed in this stat to all opponents this season before the night (per game,
shrunk 10 games to league average), so it is position-blind; the player card uses defense vs position instead.
The same rules live in docs/form.js (the card); tests/test_form.py checks both agree.

Writes docs/data/form_study.json. Tracked, not applied: no projection, probability or pick reads it. The card colors a
label green/red only where the study has 80+ props and a 3+ point lean; games from LIVE_FROM on are kept separately as
the out-of-sample record.
"""
import json
from collections import defaultdict

from . import config
from . import nba_data as nd

LIVE_FROM = "2026-12-11"
STATS = ("pts", "reb", "ast", "tpm", "pra", "ra")
COMP = {"pts": ("pts",), "reb": ("reb",), "ast": ("ast",), "tpm": ("tpm",), "pra": ("pts", "reb", "ast"), "ra": ("reb", "ast")}
IDX = {"pts": nd.P_PTS, "reb": nd.P_REB, "ast": nd.P_AST, "tpm": nd.P_TPM}


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def label(games):
    """games: newest last, each (minutes, value, opp_factor). Returns (label, sched10) or (None, None)."""
    if len(games) < 12:
        return None, None
    w = lambda n: games[-n:]
    mins = lambda n: _mean([g[0] for g in w(n)])
    avg = lambda n: _mean([g[1] for g in w(n)])
    rate = lambda n: (sum(g[1] for g in w(n)) / sum(g[0] for g in w(n))) if sum(g[0] for g in w(n)) else 0.0
    sched = lambda n: _mean([g[2] for g in w(n)])
    m5, m20 = mins(5), mins(20)
    a5, a10, a20 = avg(5), avg(10), avg(20)
    r5, r20 = rate(5), rate(20)
    dr = r5 / r20 - 1 if r20 else 0.0
    s5 = sched(5)
    if m5 - m20 >= 4:
        lab = "Role up"
    elif m5 - m20 <= -4:
        lab = "Role down"
    elif a20 >= 1 and dr >= 0.15:
        lab = "Soft-schedule heater" if s5 >= 1.04 else "Heater"
    elif a20 >= 1 and dr <= -0.15:
        lab = "Tough-schedule slump" if s5 <= 0.96 else "Slump"
    elif a20 > 0 and a5 > a10 > a20 and a5 / a20 - 1 >= 0.08:
        lab = "Rising"
    elif a20 > 0 and a5 < a10 < a20 and a5 / a20 - 1 <= -0.08:
        lab = "Falling"
    else:
        lab = "Steady"
    return lab, sched(10)


def tonight_vs(sched10, f):
    if not sched10:
        return "Similar"
    d = f / sched10 - 1
    return "Easier" if d >= 0.05 else "Tougher" if d <= -0.05 else "Similar"


def _val(p, s):
    return sum(float(p[IDX[c]] or 0) for c in COMP[s])


def build(dk=None, seasons=None):
    dk = dk if dk is not None else json.load(open(config.DATA / "dk_recent.json"))
    if not seasons:
        yrs = sorted(int(f.stem.split("-")[1]) for f in (config.ROOT / "data" / "nba").glob("games-*.json"))
        seasons = yrs[-2:]
    games = nd.all_games(seasons)
    by_p = defaultdict(list)            # pid -> [(date, team, opp, min, {stat: v})]
    allowed = defaultdict(list)         # (season, team) -> [(date, {stat: total allowed})]
    for season, _, g in games:
        if g.get("st", 2) not in (2, 3) or len(g["teams"]) != 2:
            continue
        ab = list(g["teams"])
        tot = {t: defaultdict(float) for t in ab}
        for p in g["players"]:
            if not p[nd.P_MIN] or p[nd.P_MIN] < 1:
                continue
            t = p[nd.P_TEAM]
            if t not in tot:
                continue
            o = ab[1] if t == ab[0] else ab[0]
            vals = {s: _val(p, s) for s in STATS}
            for s, v in vals.items():
                tot[t][s] += v
            by_p[p[nd.P_ID]].append((g["d"], season, o, float(p[nd.P_MIN]), vals))
        for t in ab:
            o = ab[1] if t == ab[0] else ab[0]
            allowed[(season, o)].append((g["d"], dict(tot[t])))       # o's defense allowed t's totals
    league = defaultdict(list)
    for (season, _), xs in allowed.items():
        for d, v in xs:
            league[season].append((d, v))

    def factor(season, team, s, d):
        xs = [v[s] for dd, v in allowed.get((season, team), []) if dd < d]
        lg = [v[s] for dd, v in league.get(season, []) if dd < d]
        if len(lg) < 40:
            return 1.0
        mu = _mean(lg)
        return ((sum(xs) + mu * 10) / (len(xs) + 10)) / mu if mu else 1.0

    cache = {}

    def fac(season, team, s, d):
        k = (season, team, s, d)
        if k not in cache:
            cache[k] = factor(season, team, s, d)
        return cache[k]

    rec = lambda: {"over": 0, "under": 0}
    out = {"labels": defaultdict(rec), "tonight": defaultdict(rec), "by_stat": defaultdict(lambda: defaultdict(rec)),
           "live": {"labels": defaultdict(rec), "tonight": defaultdict(rec)}}
    n = 0
    for key, rows in dk.items():
        pid, s = key.split("|")
        if s not in STATS or pid not in by_p:
            continue
        hist = by_p[pid]
        for r in rows:
            d, res, opp = r[0], r[6], r[7]
            if res not in ("over", "under"):
                continue
            prior = [h for h in hist if h[0] < d][-20:]
            lab, s10 = label([(h[3], h[4][s], fac(h[1], h[2], s, h[0])) for h in prior])
            if not lab:
                continue
            season = prior[-1][1]
            tv = tonight_vs(s10, fac(season, opp, s, d))
            out["labels"][lab][res] += 1
            out["tonight"][tv][res] += 1
            out["by_stat"][s][lab][res] += 1
            if d >= LIVE_FROM:
                out["live"]["labels"][lab][res] += 1
                out["live"]["tonight"][tv][res] += 1
            n += 1
    out["n"] = n
    out["live_from"] = LIVE_FROM
    return json.loads(json.dumps(out))


def run():
    st = build()
    (config.DATA / "form_study.json").write_text(json.dumps(st, separators=(",", ":")))
    print(f"[form] {st['n']} graded props; " + ", ".join(f"{k} {v['over']}-{v['under']}" for k, v in st["labels"].items()))
    return st


if __name__ == "__main__":
    run()
