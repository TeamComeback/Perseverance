"""Synapse (Dec 9 2026): new connections between data the model already has, every one in shadow first.

Owner's ask: "check every agent and data set to see if there's a new way to connect new and already existing data, like
how a synapse makes a new connection in the brain", and make sure every agent contributes. Nothing here places, sizes or
blocks a bet. Each link is projected every props run, graded every night against the box score (and the market where a
line exists), and only moves into the live model through the Overseer's approvals once its record clears the bar.

Links (kinds in synapse_log.json):
  opp_def   an opponent's rotation player (24+ min) is out: what players at this position did against that team in the
            games he missed vs the games he played (own box scores, shrunk hard). Today a teammate's absence moves
            usage; the opponent's absence moved nothing.
  refs_ft   tonight's referee crew calls more or fewer free throws (refs.py): scaled by how much of a player's
            scoring comes from the line, for points and PRA.
  ko_min    NBA Cup knockout games: starters (28+ min) played about 2.2 more minutes than normal over 117 starter-games
            (2024-2026) with the same points. Graded on minutes.
  stl, blk  steals and blocks props, projected with the same matchup engine (box scores backfilled Dec 9 2026). Lines from
            the Odds API (shadow pulls, their own small daily cap) and a one-time historical backtest.
  tov       turnovers: game-script context only (the owner can't bet them). Team totals per game in synapse.json.
  sharp_tt  the sharp books' (Pinnacle, Circa...) consensus team total vs the model's: points and PRA scaled toward it.
            Sharp books stay unbettable; this only reads their number (before Dec 9 nothing in the model read sharp.json).
  team_tt   the team model's roster-adjusted points (team_model.json, display only until now) vs the matchup model's.
  game_qual (Dec 14, replaces natl_tv) both teams in the top half by net rating: how starters' points and PRA ran against
            their usual level in those games, compared within the same opponent-defense tier so it measures game quality
            and not just who the opponent is. National TV was retired: it was a proxy (51% of national games are against
            top-10 defenses), and minutes did not change.
  dd_chase  (Dec 14) assists only: players 7.5 to 10.5 assists short of a double-double. The rebound side was retired
            (games ending at exactly 10 rebounds run 3% under the curve, no chasing).
  h2_live   second-half profiles (from our own quarter scores, plus the 2H-Comeback repo's alerts and player halves):
            the halftime live price with each team's 2H tendency added vs without, graded on the final.

Vetting standard (Dec 14): no idea gets a shadow link until it passes three checks: (1) the raw box-score distribution
shows the effect (revenge games vs a former team: 285 games, per-minute scoring 0.0%, minutes -0.9%, so no link),
(2) it survives once opponent quality is accounted for, (3) DraftKings lines do not already price it in.

Also writes the contribution map: every agent's data file, who reads it (bets, learning, display) and what reads nothing.

  python3 -m agent.synapse nightly    grade, 2H profiles, contribution map, scoreboard
  python3 -m agent.synapse brief      what the Professor and Overseer read
"""
import csv
import io
import json
import math
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import config, store
from . import nba_data as nd
from . import nba_model as nm

FILE = "synapse.json"
LOG = "synapse_log.json"
H2 = "synapse_2h.json"
HIST = "synapse_hist.json"
BT = "synapse_bt.json"
MK = "shadowmk"
SPORT = "basketball_nba"
W0 = {"w_dvp": 0.45, "w_sim": 0.40, "w_h2h": 0.25}
KEY_MIN = 24.0          # an absence that matters: 24+ projected minutes
K_OPP = 25.0            # player-games of prior on the opponent with/without gap
OPP_CAP = 0.12
KO_MIN, KO_BUMP = 28.0, 2.2
LG_FTA_GAME = 44.0      # free throws per game, both teams (league)
KEEP_DAYS = 75
SHADOW_MK_DAILY = 120   # credits a day for the live steals/blocks pulls (2 markets x ~13 games x 2 pulls fits)
H2_K = 20.0             # games of prior on a team's second-half tendency
RAW_2H = "https://raw.githubusercontent.com/TeamComeback/2H-Comeback/main/data/"


def _today():
    return datetime.now(nd.ET).date()


def _ll(p, y):
    p = min(1 - 1e-4, max(1e-4, p))
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


# ---------------------------------------------------------------------------------------------- opponent's missing man
def _played(model):
    out = defaultdict(set)
    for r in model.rows:
        out[(r["team"], r["d"])].add(r["pid"])
    return out


def opp_factor(model, team, out_pid, role, stat, played, cache):
    """How players at `role` did in `stat` against `team` when out_pid sat vs played (log-residual gap, shrunk)."""
    key = (team, out_pid)
    if key not in cache:
        seasons = {r["season"] for r in model.by_player.get(out_pid, []) if r["team"] == team}
        tab = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])          # (role, stat) -> [w_in, sum_in, w_out, sum_out]
        for r, rr, w in model.by_opp.get(team, []):
            if r["season"] not in seasons or r["pid"] not in model.players:
                continue
            ro = model.players[r["pid"]]["role"]
            sat = out_pid not in played.get((team, r["d"]), set())
            for s in nm.MODEL_STATS:
                a = tab[(ro, s)]
                if sat:
                    a[2] += w; a[3] += w * math.log(rr[s])
                else:
                    a[0] += w; a[1] += w * math.log(rr[s])
        cache[key] = tab
    a = cache[key].get((role, stat))
    if not a or a[0] <= 0 or a[2] <= 0:
        return 1.0, 0.0
    gap = a[3] / a[2] - a[1] / a[0]
    shr = a[2] / (a[2] + K_OPP)
    return max(1 - OPP_CAP, min(1 + OPP_CAP, math.exp(gap * shr))), round(a[2], 1)


# ---------------------------------------------------------------------------------------------- incentives (Dec 14)
TV_FILE = config.ROOT / "data" / "nba" / "tv.json"
NAT_SKIP = {"NBA TV", "NBATV"}
K_INC = 300.0          # player-games of prior toward "no effect"
INC_CAP = 0.06


def tv_update(days):
    """National broadcasts by day and team (ESPN scoreboard, free): {"2026-12-08": {"SA": ["Prime Video"], ...}}."""
    try:
        tv = json.load(open(TV_FILE))
    except Exception:
        tv = {}
    for d in days:
        try:
            evs = nd.scoreboard(d)
        except Exception:
            continue
        day = {}
        for e in evs or []:
            c = e["competitions"][0]
            names = [n for b in c.get("broadcasts") or [] if b.get("market") == "national" for n in b.get("names") or []]
            for x in c["competitors"]:
                day[x["team"]["abbreviation"]] = names
        if day:
            tv[d.isoformat()] = day
    TV_FILE.parent.mkdir(parents=True, exist_ok=True)
    json.dump(tv, open(TV_FILE, "w"), separators=(",", ":"), sort_keys=True)
    return tv


def _national(names):
    return any(n.replace(" ", "").upper() not in {x.replace(" ", "") for x in NAT_SKIP} for n in names or [])


def _net_rank(model):
    """team -> rank by net rating (1 = best); empty if the model has no team table."""
    T = getattr(model, "teams", None) or {}
    order = sorted(T, key=lambda t: T[t]["ortg"] - T[t]["drtg"], reverse=True)
    return {t: i + 1 for i, t in enumerate(order)}


def _both_top_half(rank, team, opp):
    n = len(rank)
    return bool(n) and rank.get(team, n + 1) <= n / 2 and rank.get(opp, n + 1) <= n / 2


def _opp_tier(model, opp):
    r = (getattr(model, "teams", {}).get(opp) or {}).get("drtg_rank", 15)
    return 0 if r <= 10 else (1 if r <= 20 else 2)


def incentive_effects(model, tv=None):
    """Shrunk log effects from history (rate x usual minutes vs what happened, so minutes count too):
    game_qual[stat] for starters (28+ min) when both teams are top half, measured inside each opponent-defense tier;
    dd_chase["ast"] for players near an assist double-double."""
    rank = _net_rank(model)
    avg = {}
    for r in model.rows:
        a = avg.setdefault((r["pid"], r["season"]), [0, 0.0, 0.0, 0.0, 0.0])
        a[0] += 1; a[1] += r["min"]; a[2] += r["pts"]; a[3] += r["reb"]; a[4] += r["ast"]
    acc = defaultdict(lambda: [0.0, 0.0])
    for r in model.rows:
        a = avg.get((r["pid"], r["season"]))
        if not a or a[0] < 8 or r["pid"] not in model.players or r["min"] < 6:
            continue
        mm, pts, ast = a[1] / a[0], a[2] / a[0], a[4] / a[0]
        good = _both_top_half(rank, r["team"], r["opp"])
        tier = _opp_tier(model, r["opp"])
        for s in ("pts", "pra", "ast"):
            e = model.rate(r["pid"], s, r["season"]) * mm
            lr = math.log((r[s] + 0.5) / (e + 0.5))
            if mm >= 28 and s in ("pts", "pra"):
                k = acc[("game_qual", s, tier, good)]; k[0] += 1; k[1] += lr
            if pts >= 10 and s == "ast":
                k = acc[("dd_chase", s, 0, 7.5 <= ast < 10.5)]; k[0] += 1; k[1] += lr
    out = {}
    for kind, stats in (("game_qual", ("pts", "pra")), ("dd_chase", ("ast",))):
        for s in stats:
            num = n_on = 0.0
            for tier in (0, 1, 2):
                on, off = acc.get((kind, s, tier, True)), acc.get((kind, s, tier, False))
                if not on or not off or on[0] < 10 or off[0] < 10:
                    continue
                num += on[0] * (on[1] / on[0] - off[1] / off[0]); n_on += on[0]
            if n_on < 30:
                continue
            gap = num / n_on                                      # gap inside each opponent tier, weighted by games
            out.setdefault(kind, {})[s] = {"effect": round(max(-INC_CAP, min(INC_CAP, gap * n_on / (n_on + K_INC))), 4),
                                           "raw": round(gap, 4), "n": int(n_on)}
    return out


# ---------------------------------------------------------------------------------------------- record (every props run)
def _ft_share(model, pid):
    rs = [r for r in model.by_player.get(pid, []) if r["season"] == model.cur][-30:]
    pts = sum(r["pts"] for r in rs)
    return min(0.5, 0.78 * sum(r["fta"] for r in rs) / pts) if pts > 0 else 0.0


def _mk_lines(day):
    """Latest steals/blocks lines pulled today: {(name_norm, stat): [line, p_mkt, best_over, best_under, n_books]}."""
    from .props import price_line
    doc = store.load(f"{MK}/{day}.json", {}) or {}
    out = {}
    for eid, g in doc.items():
        snap = g.get("close") or g.get("open") or {}
        best = {}
        for k, entry in snap.items():
            who, mkey, pt = k.split("|")
            s = {v: k_ for k_, v in nm.SHADOW_ODDS.items()}.get(mkey)
            if not s:
                continue
            pm, bst, n = price_line(entry)
            cur = best.get((who, s))
            if cur is None or abs(pm - 0.5) < abs(cur[1] - 0.5):
                best[(who, s)] = [float(pt), pm, bst["Over"][0], bst["Under"][0], n]
        out.update(best)
    return out


def record(ctx, log=print):
    """Shadow projections for today's slate. Rewrites today's rows each props run (the latest pregame read counts)."""
    from .research import norm
    model, day = ctx["model"], ctx["day"].isoformat()
    games = {g["espn_id"]: g for g in ctx["games"]}
    cards = ctx.get("slate_cards") or {}
    played, cache = _played(model), {}
    lines = _mk_lines(day)
    outs = defaultdict(list)                                  # team -> [(pid, name)] key players out tonight
    for e in ctx["entries"]:
        if e["out"] and model.minutes(e["pid"]) >= KEY_MIN:
            outs[e["team"]].append((e["pid"], e["name"]))
    rows, tov = [], defaultdict(float)
    try:
        tv = tv_update([ctx["day"]])
    except Exception:
        tv = {}
    NET = _net_rank(model)
    syn0 = store.load(FILE, {}) or {}
    INC = syn0.get("incentives") or {}
    from .research import team_projection
    sh = store.load("sharp.json", {}) or {}
    sharp_tt = {}
    sgs = sh.get("games") or []
    sgs = list(sgs.values()) if isinstance(sgs, dict) else sgs          # sharp.json keys games by ESPN id (fixed Dec 14)
    for sg in sgs if sh.get("date") == day else []:
        if not isinstance(sg, dict):
            continue
        ln = sg.get("close") or (sg.get("cons") if not sg.get("live") else None) or {}
        if ln.get("sp") is None or ln.get("tot") is None:
            continue
        hp, ap = ln["tot"] / 2 - ln["sp"] / 2, ln["tot"] / 2 + ln["sp"] / 2
        g0 = next((g for g in ctx["games"] if g["home"] == sg["home"] and g["away"] == sg["away"]), None)
        tp = team_projection(model, sg["home"], sg["away"], neutral=bool(g0 and g0.get("neutral"))) if g0 else None
        if tp:
            sharp_tt[(g0["espn_id"], sg["home"])] = (hp, tp["home"]); sharp_tt[(g0["espn_id"], sg["away"])] = (ap, tp["away"])
    team_tt = {}
    tm = (store.load("team_model.json", {}) or {})
    if tm.get("date") == day:
        for eid, x in (tm.get("tonight") or {}).items():
            g0 = games.get(eid)
            tp = team_projection(model, x["home"], x["away"], neutral=bool(g0 and g0.get("neutral"))) if g0 else None
            if tp and x.get("home_pts") and x.get("away_pts"):
                team_tt[(eid, x["home"])] = (x["home_pts"], tp["home"]); team_tt[(eid, x["away"])] = (x["away_pts"], tp["away"])
    for e in ctx["entries"]:
        g = games.get(e["game"])
        if not g or e["out"] or e["minutes"] < 12 or e["pid"] not in model.players:
            continue
        pid, opp, role = e["pid"], e["opp"], e["role"]
        base = {"day": day, "game": e["game"], "pid": pid, "name": e["name"], "team": e["team"], "opp": opp}
        # opponent's missing defenders
        for s in ("pts", "reb", "ast", "tpm", "pra", "ra"):
            pr = (e.get("proj") or {}).get(s)
            if not pr or not outs.get(opp):
                continue
            f, why = 1.0, []
            for (xp, xn) in outs[opp]:
                fx, n = opp_factor(model, opp, xp, role, s, played, cache)
                if n >= 3:
                    f *= fx; why.append(f"{xn} out ({(fx - 1) * 100:+.0f}% for {nm.ROLE_NAME[role]})")
            f = max(1 - OPP_CAP, min(1 + OPP_CAP, f))
            if why and abs(f - 1) >= 0.01:
                rows.append({**base, "kind": "opp_def", "stat": s, "base": pr["proj"], "shadow": round(pr["proj"] * f, 2),
                             "why": "; ".join(why)})
        # referee crew -> free-throw scoring
        ref = (cards.get(e["game"]) or {}).get("refs") or {}
        if ref.get("fta") is not None:
            share = _ft_share(model, pid)
            f = 1 + (float(ref["fta"]) / LG_FTA_GAME) * share
            for s in ("pts", "pra"):
                pr = (e.get("proj") or {}).get(s)
                if pr and abs(f - 1) >= 0.005:
                    k = 1.0 if s == "pts" else (e["proj"]["pts"]["proj"] / pr["proj"] if pr["proj"] else 0)
                    rows.append({**base, "kind": "refs_ft", "stat": s, "base": pr["proj"],
                                 "shadow": round(pr["proj"] * (1 + (f - 1) * k), 2),
                                 "why": f"crew {float(ref['fta']):+.1f} free throws, {share * 100:.0f}% of his points at the line"})
        # sharp books' team total
        st_ = sharp_tt.get((e["game"], e["team"]))
        if st_:
            f = max(0.92, min(1.08, (st_[0] / st_[1]) ** 0.6)) if st_[1] else 1.0
            for s in ("pts", "pra"):
                pr = (e.get("proj") or {}).get(s)
                if pr and abs(f - 1) >= 0.005:
                    k = 1.0 if s == "pts" else (e["proj"]["pts"]["proj"] / pr["proj"] if pr["proj"] else 0)
                    rows.append({**base, "kind": "sharp_tt", "stat": s, "base": pr["proj"],
                                 "shadow": round(pr["proj"] * (1 + (f - 1) * k), 2),
                                 "why": f"sharp books have {e['team']} at {st_[0]:.1f}, the model {st_[1]:.1f}"})
        # team model's points (roster-adjusted) vs the matchup model's team total
        tt = team_tt.get((e["game"], e["team"]))
        if tt:
            f = max(0.92, min(1.08, (tt[0] / tt[1]) ** 0.6)) if tt[1] else 1.0
            pr = (e.get("proj") or {}).get("pts")
            if pr and abs(f - 1) >= 0.005:
                rows.append({**base, "kind": "team_tt", "stat": "pts", "base": pr["proj"], "shadow": round(pr["proj"] * f, 2),
                             "why": f"team model has {e['team']} at {tt[0]:.1f}, the matchup model {tt[1]:.1f}"})
        # game quality (both teams top half) and assist double-double chases
        qual = _both_top_half(NET, e["team"], opp) and e.get("min_base", 0) >= 28
        for kind, stats, on in (("game_qual", ("pts", "pra"), qual), ("dd_chase", ("ast",), True)):
            if not on:
                continue
            for s in stats:
                ef = (INC.get(kind) or {}).get(s)
                pr = (e.get("proj") or {}).get(s)
                if not ef or not pr or abs(ef["effect"]) < 0.005:
                    continue
                if kind == "dd_chase":
                    pts_ = ((e.get("proj") or {}).get("pts") or {}).get("proj") or 0
                    if pts_ < 10 or not (7.5 <= pr["proj"] < 10.5):
                        continue
                rows.append({**base, "kind": kind, "stat": s, "base": pr["proj"], "shadow": round(pr["proj"] * math.exp(ef["effect"]), 2),
                             "why": ("both teams top half by net rating" if kind == "game_qual"
                                     else f"{pr['proj']:.1f} projected assists, a double-double within reach") +
                                    f": history {ef['effect'] * 100:+.1f}% over {ef['n']} games"})
        # NBA Cup knockout minutes
        if g.get("knockout") and e.get("min_base", 0) >= KO_MIN:
            rows.append({**base, "kind": "ko_min", "stat": "min", "base": e["minutes"], "shadow": round(e["minutes"] + KO_BUMP, 1),
                         "why": g.get("event") or "NBA Cup knockout"})
        # steals, blocks (shadow props) and turnovers (game script)
        home = None if g.get("neutral") else e["home"]
        for s in ("stl", "blk", "tov"):
            try:
                pr = model.project(pid, s, opp, home, W0, mins=e["minutes"])
            except Exception:
                continue
            if s == "tov":
                tov[(e["game"], e["team"])] += pr["proj"]
                continue
            row = {**base, "kind": s, "stat": s, "base": pr["proj"], "shadow": pr["proj"], "mult": pr["mult"]}
            ln = lines.get((norm(e["name"]), s))
            if ln:
                pt, pm, bo, bu, nb = ln
                row.update(line=pt, p_model=round(nm.p_over(pr, pt), 4), p_mkt=round(pm, 4), best_over=bo, best_under=bu, books=nb)
            rows.append(row)
    db = store.load(LOG, {}) or {}
    if not isinstance(db, dict):
        db = {}
    days = db.get("days") or {}
    days[day] = {"rows": rows, "at": store.iso(store.now())}
    keep = (_today() - timedelta(days=KEEP_DAYS)).isoformat()
    db["days"] = {d: v for d, v in sorted(days.items()) if d >= keep}
    store.save(LOG, db)
    syn = store.load(FILE, {}) or {}
    syn["tonight"] = {"day": day, "rows": len(rows), "by_kind": _count(rows),
                      "script_tov": [{"game": k[0], "team": k[1], "tov": round(v, 1)} for k, v in sorted(tov.items())],
                      "cup": [{"game": g["espn_id"], "home": g["home"], "away": g["away"], "event": g.get("event"),
                               "neutral": g.get("neutral"), "knockout": g.get("knockout")} for g in ctx["games"] if g.get("knockout")]}
    store.save(FILE, syn)
    log(f"[synapse] {len(rows)} shadow rows for {day}: {_count(rows)}")
    return rows


def _count(rows):
    c = defaultdict(int)
    for r in rows:
        c[r["kind"]] += 1
    return dict(c)


# ---------------------------------------------------------------------------------------------- grading
def _actual(p, stat):
    if stat == "min":
        return p[nd.P_MIN]
    return nm._val(p, stat)


def grade(log=print):
    db = store.load(LOG, {}) or {}
    if not isinstance(db, dict):
        db = {}
    today = _today().isoformat()
    n = 0
    for day, v in (db.get("days") or {}).items():
        if day >= today or v.get("graded"):
            continue
        box = {}
        for season in {nd.season_of(date.fromisoformat(day))}:
            for gid, g in nd.load(season)["games"].items():
                if g["d"] == day:
                    for p in g["players"]:
                        box[(gid, p[nd.P_ID])] = p
        if not box:
            continue
        for r in v["rows"]:
            p = box.get((r["game"], r["pid"]))
            if p is None:
                r["dnp"] = True
                continue
            r["actual"] = _actual(p, r["stat"])
            n += 1
        v["graded"] = True
    store.save(LOG, db)
    log(f"[synapse] graded {n} shadow rows")
    return db


def scoreboard(db):
    """Per link: does the shadow number beat the live one? (mean absolute miss, how often closer, market log loss)."""
    out = {}
    acc = defaultdict(lambda: {"n": 0, "ae_b": 0.0, "ae_s": 0.0, "closer": 0, "dir_n": 0, "dir_ok": 0,
                               "ln": 0, "ll_mkt": 0.0, "ll_model": 0.0, "ll_blend": 0.0, "bets": 0, "won": 0, "pl": 0.0,
                               "dn": 0, "d1": 0.0, "d2": 0.0})      # paired gains (live miss - shadow miss) for the test
    for day, v in (db.get("days") or {}).items():
        for r in v.get("rows", []):
            if "actual" not in r:
                continue
            a = acc[r["kind"]]; y = r["actual"]
            a["n"] += 1; a["ae_b"] += abs(r["base"] - y); a["ae_s"] += abs(r["shadow"] - y)
            if r["shadow"] != r["base"]:
                g_ = abs(r["base"] - y) - abs(r["shadow"] - y)
                a["dn"] += 1; a["d1"] += g_; a["d2"] += g_ * g_
                a["dir_n"] += 1
                a["dir_ok"] += (y - r["base"]) * (r["shadow"] - r["base"]) > 0
                a["closer"] += abs(r["shadow"] - y) < abs(r["base"] - y)
            if r.get("line") is not None and r.get("p_model") is not None and y != r["line"]:
                yo = 1 if y > r["line"] else 0
                a["ln"] += 1; a["ll_mkt"] += _ll(r["p_mkt"], yo); a["ll_model"] += _ll(r["p_model"], yo)
                lb = _ll(0.5 * r["p_mkt"] + 0.5 * r["p_model"], yo)
                a["ll_blend"] += lb
                g_ = _ll(r["p_mkt"], yo) - lb                            # blend beats the market by this much
                a["dn"] += 1; a["d1"] += g_; a["d2"] += g_ * g_
                for side, pm, price in (("o", r["p_model"], r.get("best_over")), ("u", 1 - r["p_model"], r.get("best_under"))):
                    if price and pm * price - 1 >= 0.05:
                        win = yo if side == "o" else 1 - yo
                        a["bets"] += 1; a["won"] += win; a["pl"] += (price - 1) if win else -1
    pv = {}
    for k, a in acc.items():
        pv[k] = _p_gain(a["dn"], a["d1"], a["d2"])
    passed = _bh([(k, p) for k, p in pv.items() if p is not None and k != "tov"], FDR_Q)
    for k, a in acc.items():
        o = {"n": a["n"], "p": None if pv[k] is None else round(pv[k], 4), "fdr_pass": k in passed, "miss_live": round(a["ae_b"] / a["n"], 3) if a["n"] else None,
             "miss_shadow": round(a["ae_s"] / a["n"], 3) if a["n"] else None,
             "moved": a["dir_n"], "right_way": round(a["dir_ok"] / a["dir_n"], 3) if a["dir_n"] else None}
        if a["ln"]:
            o.update(lines=a["ln"], ll_market=round(a["ll_mkt"] / a["ln"], 4), ll_model=round(a["ll_model"] / a["ln"], 4),
                     ll_blend=round(a["ll_blend"] / a["ln"], 4), paper_bets=a["bets"], paper_won=a["won"],
                     paper_roi=round(a["pl"] / a["bets"], 4) if a["bets"] else None)
        o["verdict"] = _verdict(k, o)
        out[k] = o
    return out


FDR_Q = 0.10     # Dec 14 2026 (owner, "game and probability theory"): the links are tested together, Benjamini-Hochberg


def _p_gain(n, s1, s2):
    """One-sided p-value that the shadow's mean gain over the live number is above zero (paired, normal approximation)."""
    if n < 20:
        return None
    m = s1 / n
    var = max(s2 / n - m * m, 1e-12) * n / (n - 1)
    z = m / math.sqrt(var / n)
    return 0.5 * math.erfc(z / math.sqrt(2))


def _bh(ps, q):
    s = sorted(ps, key=lambda t: t[1])
    m, k = len(s), 0
    for i, (_, p) in enumerate(s, 1):
        if p <= q * i / m:
            k = i
    return {x for x, _ in s[:k]}


def _verdict(k, o):
    """A link 'helps' only when its own record is good AND it survives the correction for testing every link at once:
    with seven or more links running, one would look good by luck alone."""
    if k in ("stl", "blk"):
        if (o.get("lines") or 0) < 300:
            return f"collecting ({o.get('lines') or 0} graded lines of 300 needed)"
        good = o["ll_blend"] < o["ll_market"] - 0.002
        return "beats the market" if good and o.get("fdr_pass") else "market still better" if not good else "promising, not yet beyond luck"
    if k == "tov":
        return "context only"
    if (o.get("moved") or 0) < 150:
        return f"collecting ({o.get('moved') or 0} of 150 moved projections)"
    good = o["miss_shadow"] < o["miss_live"] and (o["right_way"] or 0) > 0.52
    return "helps" if good and o.get("fdr_pass") else "promising, not yet beyond luck" if good else "no help yet"


# ---------------------------------------------------------------------------------------------- second halves
def _h2_rows():
    """Every game with quarter scores and a pregame spread: (day, home, away, h1 margin, h2 margin, expected h2)."""
    cur = nd.season_of(_today())
    out = []
    for s, gid, g in nd.all_games([cur - 1, cur]):
        ls, ln = g.get("ls") or {}, g.get("line") or {}
        if g.get("st", 2) != 2 or len(ls) != 2 or ln.get("spread") is None:
            continue
        h = next((t for t, v in g["teams"].items() if v["home"]), None)
        a = next((t for t in g["teams"] if t != h), None)
        if not h or len(ls[h]) < 4 or len(ls[a]) < 4:
            continue
        m1 = sum(ls[h][:2]) - sum(ls[a][:2])
        m2 = sum(ls[h][2:4]) - sum(ls[a][2:4])
        out.append((g["d"], gid, h, a, m1, m2, -float(ln["spread"]) / 2))
    return sorted(out)


def _h2_profile(rows, before=None):
    acc = defaultdict(lambda: [0.0, 0.0, 0, 0.0, 0])          # team -> [n, resid sum, trail10 n, trail10 resid, trail10 won 2H]
    for d, gid, h, a, m1, m2, exp in rows:
        if before and d >= before:
            break
        for t, sgn in ((h, 1), (a, -1)):
            x = acc[t]; res = sgn * (m2 - exp)
            x[0] += 1; x[1] += res
            if sgn * m1 <= -10:
                x[2] += 1; x[3] += res; x[4] += 1 if sgn * m2 > 0 else 0
    return {t: {"n": int(x[0]), "h2": round(x[1] / (x[0] + H2_K), 2), "trail10_n": x[2],
                "trail10_h2": round(x[3] / (x[2] + 8), 2) if x[2] else 0.0,
                "trail10_won2h": round(x[4] / x[2], 3) if x[2] else None} for t, x in acc.items()}


def _fetch_csv(name):
    try:
        req = urllib.request.Request(RAW_2H + name, headers={"User-Agent": "Perseverance/1"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return list(csv.DictReader(io.StringIO(r.read().decode())))
    except Exception:
        return None


def import_2h():
    """The 2H-Comeback repo's own files (public, free): alert results by team and how players split minutes by half."""
    out = {"at": store.iso(store.now())}
    al = _fetch_csv("alerts.csv")
    if al is not None:
        by = defaultdict(lambda: [0, 0])
        for r in al:
            if r.get("graded") == "1" and r.get("trailing"):
                by[r["trailing"]][0] += 1; by[r["trailing"]][1] += 1 if r.get("trail_2h_margin") and float(r["trail_2h_margin"]) > 0 else 0
        out["alerts"] = {"n": sum(v[0] for v in by.values()), "won2h": sum(v[1] for v in by.values()),
                         "by_team": {t: {"n": v[0], "won2h": v[1]} for t, v in sorted(by.items())}}
    ms = _fetch_csv("missed_alerts.csv")
    if ms is not None:
        out["missed"] = len(ms)
    sp = _fetch_csv("shadow_players.csv")
    if sp is not None:
        acc = defaultdict(lambda: [0, 0.0])
        for r in sp:
            try:
                m1, m2 = float(r["min1"]), float(r["min2"])
            except (KeyError, ValueError):
                continue
            if m1 + m2 < 10:
                continue
            k = f"{'starter' if r.get('starter') == '1' else 'bench'}|{r.get('bucket', '')}"
            acc[k][0] += 1; acc[k][1] += m2 / (m1 + m2)
        out["min2_share"] = {k: {"n": v[0], "share": round(v[1] / v[0], 3)} for k, v in sorted(acc.items())}
    return out


def h2_live_shadow():
    """Halftime live price with each team's second-half tendency (walk-forward: only games before that day) vs without.
    Graded on who won the game, from the DraftKings live snapshots we keep."""
    from . import script
    rows = _h2_rows()
    acc = {"n": 0, "ll_base": 0.0, "ll_shadow": 0.0}
    prof_cache = {}
    for f in sorted((config.DATA / "dk").glob("*.json")):
        doc = store.load(f"dk/{f.name}", {}) or {}
        day = f.stem
        for gid, g in (doc.get("games") or {}).items():
            fin, close = g.get("final"), g.get("close") or {}
            if not fin or close.get("sp") is None:
                continue
            snap = next((x for x in g.get("live") or [] if (x.get("period") == 2 and (x.get("clock") or 0) <= 90)
                         or (x.get("period") == 3 and (x.get("clock") or 0) >= 630)), None)
            if not snap or not snap.get("score"):
                continue
            if day not in prof_cache:
                prof_cache[day] = _h2_profile(rows, before=day)
            P = prof_cache[day]
            a_, h_ = snap["score"]
            fr = script.left(snap["period"], snap["clock"])
            if fr is None:
                continue
            base = script.fair(close, a_, h_, snap["period"], snap["clock"])
            adj = ((P.get(g["home"]) or {}).get("h2", 0) - (P.get(g["away"]) or {}).get("h2", 0)) * (fr / 0.5)
            p_sh = script.phi((base["mu"] + adj) / (script.SD_MARGIN * math.sqrt(fr)))
            y = 1 if fin[1] > fin[0] else 0
            lb_, ls_ = _ll(base["win"], y), _ll(p_sh, y)
            acc["n"] += 1; acc["ll_base"] += lb_; acc["ll_shadow"] += ls_
            acc["d1"] = acc.get("d1", 0.0) + (lb_ - ls_); acc["d2"] = acc.get("d2", 0.0) + (lb_ - ls_) ** 2
    if acc["n"]:
        acc["ll_base"] = round(acc["ll_base"] / acc["n"], 4); acc["ll_shadow"] = round(acc["ll_shadow"] / acc["n"], 4)
        p_ = _p_gain(acc["n"], acc.pop("d1", 0.0), acc.pop("d2", 0.0))
        acc["p"] = None if p_ is None else round(p_, 4)
        good = acc["ll_shadow"] < acc["ll_base"] - 0.002
        acc["verdict"] = ("collecting" if acc["n"] < 150 else
                          ("helps" if p_ is not None and p_ <= FDR_Q / 8 else "promising, not yet beyond luck") if good
                          else "no help yet")   # tested alongside the other links: the strictest step of the correction
    return acc, _h2_profile(rows)


# ---------------------------------------------------------------------------------------------- contribution map
BET = {"agents", "props", "conviction", "research", "book", "brain", "anchor", "market", "nba_model", "dk", "lines", "orion", "kalshi", "ourbook"}
LEARN = {"learn", "professor", "overlearn", "simtrack", "anchor", "calib", "convmodel", "convswitch", "sentinel",
         "backtest", "track", "scoreboard", "matchtop", "simtop", "edgelab", "carpet", "synapse"}
# Files consumed in ways a filename search can't see (read by role name, or the agent learns inside its own module)
KNOWN = {"agents/news.json": "learning", "agents/holds.json": "learning", "agents/audit.json": "learning",
         "agents/sentinel.json": "learning", "orion.json": "learning", "kalshi/{today}.json": "learning", "checks.json": "monitor", "city_live.json": "display"}
WHY = {"agents/news.json": "tags open bets in shadow (agents.tag), graded by the Overseer's learning layer",
       "agents/holds.json": "tags open bets in shadow (agents.tag), graded by the Overseer's learning layer",
       "agents/audit.json": "weekly promote / keep / bench scorecard for every agent",
       "agents/sentinel.json": "the Sentinel mind's proposals, scored by its own engine",
       "kalshi/{today}.json": "second-market prices compared with DraftKings by Orion and the book-consistency check",
       "orion.json": "Orion grades its own live calls and tunes its parameters from them",
       "checks.json": "the Inspector's health checks (monitoring)", "city_live.json": "the city view (display)"}
WATCH = {"overseer", "designer", "citynow", "checks", "briefing", "run", "store", "config"}   # monitor, not use


def contribution():
    """For every data file an agent writes: which modules read it (betting, learning) and whether the dashboard shows it."""
    from . import overseer
    src = {p.stem: p.read_text() for p in (config.ROOT / "agent").glob("*.py")}
    try:
        html = (config.ROOT / "docs" / "index.html").read_text()
    except Exception:
        html = ""
    out = []
    for reg in overseer.REGISTRY:
        aid, name, kind, mod, files = reg[0], reg[1], reg[2], reg[3], reg[4]
        for f in files or []:
            fn = f[0] if isinstance(f, (list, tuple)) else f
            readers = sorted(m for m, t in src.items() if m != mod and m not in WATCH and fn in t)
            use = ("bets" if any(m in BET for m in readers) else "learning" if any(m in LEARN for m in readers)
                   else "display" if fn in html else "none")
            use = KNOWN.get(fn, use)
            out.append({"agent": aid, "name": name, "file": fn, "readers": readers, "shown": fn in html, "feeds": use,
                        **({"how": WHY[fn]} if fn in WHY else {})})
    return out


# ---------------------------------------------------------------------------------------------- live shadow pulls (paid)
def shadow_pull(ctx, log=print):
    """Steals and blocks lines for today's games: once when first seen, once more inside 3 hours of tip.
    Its own small daily cap (SHADOW_MK_DAILY) inside the day's budget. Research only: nothing is bet."""
    from .odds import Budget, OddsClient
    from .props import nick, parse_props
    budget = Budget(); client = OddsClient(budget)
    budget.start_run(job="shadowmk")
    if budget.locked():
        return 0
    used = (budget.b.get("jobs_day") or {}).get("shadowmk", 0)
    try:                                                        # the credit planner may trim this (fixed range 30-120 a day)
        from . import credits as CR
        room = CR.cap("shadowmk", SHADOW_MK_DAILY) - used
    except Exception:
        room = (config.BOOST_SHADOWMK_DAILY if config.boost_on() else SHADOW_MK_DAILY) - used
    if room < 2:
        return 0
    budget.allowance = min(budget.allowance, room)
    day = ctx["day"].isoformat()
    doc = store.load(f"{MK}/{day}.json", {}) or {}
    try:
        evs = client.events(SPORT)
    except Exception as e:
        log(f"[synapse] events failed: {e}")
        return 0
    by_pair = {frozenset((nick(e["home_team"]), nick(e["away_team"]))): e for e in evs}
    markets = list(nm.SHADOW_ODDS.values())
    now = store.now()
    for g in ctx["games"]:
        if g["state"] != "pre":
            continue
        e = by_pair.get(frozenset((g["home_nick"].lower(), g["away_nick"].lower())))
        if not e:
            continue
        rec = doc.setdefault(g["espn_id"], {})
        start = store.parse(g["start"])
        want = "open" if "open" not in rec else (
            "close" if "close" not in rec and (start - now).total_seconds() <= 3 * 3600
            and (now - store.parse(rec["open_at"])).total_seconds() >= 3600 else None)
        if want is None and config.boost_on() and "late" not in rec and "close" in rec and 0 < (start - now).total_seconds() <= 40 * 60:
            want = "late"                                       # boost window: a last look 40 min out, after the injury report
        if not want or not budget.can(len(markets)):
            continue
        try:
            od = client.event_odds(SPORT, e["id"], markets)
        except Exception as ex:
            log(f"[synapse] steals/blocks odds failed: {ex}")
            continue
        rec[want] = {f"{k[0]}|{k[1]}|{k[2]}": v for k, v in parse_props(od).items()}
        rec[want + "_at"] = store.iso(now)
    store.save(f"{MK}/{day}.json", doc)
    budget.save()
    log(f"[synapse] steals/blocks lines: {budget.spent_this_run} credits")
    return budget.spent_this_run


# ---------------------------------------------------------------------------------------------- historical backtest (one-time)
def hist_pull(client, budget, start="2026-10-21", end="2026-12-08", log=print):
    """Steals and blocks closing lines for past games (10 credits a market). Stored once in synapse_hist.json, never re-bought.
    Probes one game first and stops if the feed has nothing for these markets."""
    from .backtest import hist_event_odds, hist_events
    from .props import parse_props
    H = store.load(HIST, {}) or {}
    ev = H.setdefault("events", {})
    markets = list(nm.SHADOW_ODDS.values())
    cost = 10 * len(markets)
    d = date.fromisoformat(end)
    probed = H.get("probe_ok")
    while d >= date.fromisoformat(start):
        if budget.backtest_left() < cost + 1 or budget.spent_this_run + cost + 1 > budget.allowance:
            break
        at = datetime(d.year, d.month, d.day, 16, 0, tzinfo=timezone.utc)
        try:
            lst = hist_events(client, SPORT, at)
        except Exception as e:
            log(f"[synapse] historical events {d} failed: {e}")
            d -= timedelta(days=1); continue
        for e in lst:
            ct = store.parse(e["commence_time"])
            if ct.astimezone(nd.ET).date() != d or e["id"] in ev:
                continue
            if budget.backtest_left() < cost or budget.spent_this_run + cost > budget.allowance:
                break
            try:
                ts, od = hist_event_odds(client, SPORT, e["id"], ct - timedelta(minutes=10), markets)
            except Exception as ex:
                log(f"[synapse] historical odds failed: {ex}")
                continue
            props = {f"{k[0]}|{k[1]}|{k[2]}": v for k, v in parse_props(od).items()}
            ev[e["id"]] = {"day": d.isoformat(), "home": e["home_team"], "away": e["away_team"], "at": ts, "props": props}
            if not probed:
                H["probe_ok"] = probed = bool(props)
                if not props:
                    store.save(HIST, H)
                    log("[synapse] probe: no steals/blocks lines in the historical feed; stopped after one game")
                    return H
        d -= timedelta(days=1)
    store.save(HIST, H)
    log(f"[synapse] historical steals/blocks: {len(ev)} games stored")
    return H


def hist_grade(log=print):
    """Walk-forward: the model as it stood the day before each game vs the market's closing line."""
    from .props import nick, norm, price_line
    H = store.load(HIST, {}) or {}
    cur = nd.season_of(_today())
    box = {}
    for s in (cur - 1, cur):
        for gid, g in nd.load(s)["games"].items():
            box[(g["d"], frozenset(v["name"].split()[-1].lower() for v in g["teams"].values()))] = (gid, g)
    models, rows = {}, []
    for eid, e in (H.get("events") or {}).items():
        hit = box.get((e["day"], frozenset((nick(e["home"]), nick(e["away"])))))
        if not hit:
            continue
        gid, g = hit
        if e["day"] not in models:
            models[e["day"]] = nm.Model(nd.season_of(date.fromisoformat(e["day"])), asof=e["day"])
        m = models[e["day"]]
        ppl = {norm(p[nd.P_NAME]): p for p in g["players"]}
        teams = list(g["teams"])
        best = {}
        for k, entry in e["props"].items():
            who, mkey, pt = k.split("|")
            s = {v: k_ for k_, v in nm.SHADOW_ODDS.items()}.get(mkey)
            p = ppl.get(who)
            if not s or p is None or p[nd.P_ID] not in m.players or len(p) < nd.ROW_LEN:
                continue
            pm, bst, n = price_line(entry)
            cur_ = best.get((who, s))
            if cur_ is None or abs(pm - 0.5) < abs(cur_[1] - 0.5):
                best[(who, s)] = (float(pt), pm, bst, p)
        for (who, s), (pt, pm, bst, p) in best.items():
            t = p[nd.P_TEAM]; o = teams[1] if t == teams[0] else teams[0]
            try:
                pr = m.project(p[nd.P_ID], s, o, g["teams"][t]["home"], W0)
            except Exception:
                continue
            y = _actual(p, s)
            if y == pt:
                continue
            rows.append({"day": e["day"], "stat": s, "line": pt, "p_mkt": pm, "p_model": nm.p_over(pr, pt),
                         "over": 1 if y > pt else 0, "bo": bst["Over"][0], "bu": bst["Under"][0]})
    out = {"updated": store.iso(store.now()), "games": len(H.get("events") or {}), "probe_ok": H.get("probe_ok"), "by_stat": {}}
    for s in nm.SHADOW_ODDS:
        rs = [r for r in rows if r["stat"] == s]
        if not rs:
            continue
        n = len(rs)
        llm = sum(_ll(r["p_mkt"], r["over"]) for r in rs) / n
        llp = sum(_ll(r["p_model"], r["over"]) for r in rs) / n
        llb = sum(_ll(0.5 * r["p_mkt"] + 0.5 * r["p_model"], r["over"]) for r in rs) / n
        bets = won = 0; pl = 0.0
        for r in rs:
            for side, pm, price in (("o", r["p_model"], r["bo"]), ("u", 1 - r["p_model"], r["bu"])):
                if price and pm * price - 1 >= 0.05:
                    w = r["over"] if side == "o" else 1 - r["over"]
                    bets += 1; won += w; pl += (price - 1) if w else -1
        out["by_stat"][s] = {"lines": n, "over_rate": round(sum(r["over"] for r in rs) / n, 3), "ll_market": round(llm, 4),
                             "ll_model": round(llp, 4), "ll_blend": round(llb, 4), "paper_bets": bets, "paper_won": won,
                             "paper_roi": round(pl / bets, 4) if bets else None,
                             "verdict": "model adds to the market" if llb < llm - 0.002 else "market better so far"}
    store.save(BT, out)
    log(f"[synapse] historical grade: {json.dumps(out['by_stat'])}")
    return out


def backtest_run(log=print):
    """One-time historical steals/blocks study inside the Backtester's ledger (raised for this cycle only)."""
    from .odds import Budget, OddsClient
    budget = Budget(); client = OddsClient(budget)
    try:
        client.sports()
    except Exception as e:
        log(f"[synapse] Odds API unreachable: {e}")
        return
    if budget.locked():
        return
    budget.start_run(job="backtest")
    budget.allowance = min(budget.backtest_left(), config.SYNAPSE_BT_CREDITS)
    t0 = budget.spent_this_run
    hist_pull(client, budget, log=log)
    rep = store.load("backtest.json", {}) or {}
    cyc = budget.b["month"]
    cred = rep.get("credits", {})
    cred[cyc] = cred.get(cyc, 0) + (budget.spent_this_run - t0)
    rep["credits"] = cred
    store.save("backtest.json", rep)
    budget.save()
    hist_grade(log=log)


# ---------------------------------------------------------------------------------------------- nightly + brief
def nightly(log=print):
    db = grade(log=log)
    syn = store.load(FILE, {}) or {}
    syn["scoreboard"] = scoreboard(db)
    try:
        acc, prof = h2_live_shadow()
        syn["h2_live"] = acc
        store.save(H2, {"updated": store.iso(store.now()), "teams": prof, "repo": import_2h()})
    except Exception as e:
        log(f"[synapse] second-half link failed: {e}")
    try:
        cm = contribution()
        syn["contribution"] = cm
        syn["idle"] = [x for x in cm if x["feeds"] == "none"]
    except Exception as e:
        log(f"[synapse] contribution map failed: {e}")
    try:
        from .nba_model import Model
        today = _today()
        tv = tv_update([today - timedelta(days=i) for i in range(1, 4)])
        syn["incentives"] = incentive_effects(Model(nd.season_of(today)), tv)
    except Exception as e:
        log(f"[synapse] incentives failed: {e}")
    bt = store.load(BT, None)
    if bt:
        syn["history_test"] = bt.get("by_stat")
    syn["updated"] = store.iso(store.now())
    store.save(FILE, syn)
    log(f"[synapse] scoreboard: " + ", ".join(f"{k} {v['verdict']}" for k, v in syn.get("scoreboard", {}).items()))


def brief():
    syn = store.load(FILE, {}) or {}
    return {"scoreboard": syn.get("scoreboard"), "h2_live": syn.get("h2_live"), "history_test": syn.get("history_test"),
            "idle_files": [f"{x['agent']}:{x['file']}" for x in syn.get("idle", [])],
            "note": "Shadow links (opp_def, refs_ft, sharp_tt, team_tt, ko_min, stl, blk, h2_live) graded nightly. Promote one only through an "
                    "Overseer approval once its verdict reads 'helps' / 'beats the market'."}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "nightly"
    if cmd == "brief":
        print(json.dumps(brief(), indent=1, default=str))
    elif cmd == "grade-hist":
        hist_grade()
    else:
        nightly()
