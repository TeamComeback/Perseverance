"""The game behind the game: look-ahead, letdown, road-trip, revenge, streak and standings spots, measured four ways.

agent/travel.py already handles rest and travel looking BACK (back-to-backs, miles, time zones, altitude). This adds
what a team is walking into and coming out of:
  Road trips     last game of a 3+ game road trip, the middle of a long one, the first game of a long one,
                 first game home after a 3+ game trip, a road game right before 3+ home games
  Look ahead     back-to-back tomorrow, next game (within 2 days) against a top-5 team
  Look back      off a win over a top-5 team, off an overtime game, off a 20+ point loss or win, 4+ game losing
                 streak, 5+ game winning streak, lost the last meeting by 15+ (revenge)
  Rest           second night of a back-to-back, 3 games in 4 nights, 3+ days of rest, 2+ more days of rest than
                 the opponent
  Standings      (50+ games played) bottom-5 record (tank race), 5th to 12th in the conference (seeding/play-in race)
  Players        first game back after missing 5+ team games, first 5 games with a new team

No spot is assumed to help or hurt. Each is measured from four angles, and each angle has both readings (follow the
spot or fade it):
  A. margin vs expectation: the team's margin against its season-to-date margins and home court (all games, 3 seasons)
  B. against the spread: the team's cover rate against DraftKings' closing spread (lines saved since Nov 2025)
  C. totals: over rate against the closing total when the team is in the spot
  D. player props: over rate for that team's players' DraftKings props that night (dk_recent.json)
plus whether angle A points the same way in every season. A spot is "proven" only when B clears 2 standard errors
and A agrees; that is the only time the page shows gold.

Writes docs/data/spots.json: the study, tonight's spots for every team on the slate, and player spots for tonight's
props. Tracked, not applied: no projection, probability or pick reads it. Games from LIVE_FROM on are also kept apart as
the out-of-sample record.
"""
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import config
from . import nba_data as nd

LIVE_FROM = "2026-12-14"
EAST = {"ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DET", "IND", "MIA", "MIL", "NY", "ORL", "PHI", "TOR", "WSH"}
HCA = 2.0

TEXT = {
    "last_leg": ("Last game of a {n}-game road trip", "Tired and thinking about home, so they let it go", "Locked in to close the trip with a win"),
    "long_trip": ("Game {n} of a long road trip, more road ahead", "Worn down by the road", "Road teams are already priced as tired"),
    "trip_start": ("First game of a long road trip", "Fresh legs, still focused", "Distracted by the trip ahead"),
    "homecoming": ("First game home after a {n}-game trip", "Happy to be home, crowd behind them", "Letdown: travel catches up the first night back"),
    "heading_home": ("Road game right before {n} straight at home", "Eyes on the homestand ahead", "Motivated to finish the road strong"),
    "b2b_tomorrow": ("Back-to-back tomorrow", "Stars' minutes managed tonight", "Tonight is the easier half to go all out"),
    "lookahead": ("Next up: {opp}, a top-5 team", "Looking past tonight", "Focused, sharpening for the big one"),
    "letdown": ("Off a win over a top-5 team ({opp})", "Letdown after a big win", "Confident and rolling"),
    "off_ot": ("Off an overtime game", "Tired legs from the extra period", "Extra minutes matter little with rest"),
    "off_big_loss": ("Off a {n}-point loss", "Bounce-back: embarrassed, play harder", "Bad teams lose big again"),
    "off_big_win": ("Off a {n}-point win", "Riding the confidence", "Complacent after a laugher"),
    "lose_streak": ("Lost {n} straight", "Desperate to stop the slide", "Something is broken"),
    "win_streak": ("Won {n} straight", "Hot team, trust the form", "Due to cool off; the market chases streaks"),
    "revenge": ("Lost the last meeting by {n}", "Revenge spot, extra motivation", "The matchup is just bad for them"),
    "b2b": ("Second night of a back-to-back", "Tired legs", "Already priced in by the books"),
    "three_in_four": ("Third game in four nights", "Fatigue builds", "Already priced in"),
    "rested": ("{n} days of rest", "Fresh and sharp", "Rusty"),
    "rest_edge": ("{n} more days of rest than {opp}", "Fresher team", "Already priced in"),
    "tank": ("Bottom-5 record late in the season", "Little reason to win (draft odds)", "Young players playing free"),
    "race": ("In the seeding / play-in race ({n}th in the {conf})", "Every game matters", "Pressure, tight play"),
    "back": ("First game back after missing {n} games", "Fresh, motivated", "Rusty, minutes limit"),
    "new_team": ("New team: game {n} with {team}", "Fresh start, eager to show", "Still learning the system"),
}


# which way the FIRST reading points for the team in the spot (+1 helps it, -1 hurts it); the second is the opposite
READ1 = {"last_leg": -1, "long_trip": -1, "trip_start": 1, "homecoming": 1, "heading_home": -1, "b2b_tomorrow": -1,
         "lookahead": -1, "letdown": -1, "off_ot": -1, "off_big_loss": 1, "off_big_win": 1, "lose_streak": 1,
         "win_streak": 1, "revenge": 1, "b2b": -1, "three_in_four": -1, "rested": 1, "rest_edge": 1, "tank": -1,
         "race": 1, "back": 1, "new_team": 1}


def _ord(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _team_games(seasons):
    """team -> chronological list of dicts for regular-season games (completed), plus per-season standings timeline."""
    tg = defaultdict(list)
    for season, gid, g in nd.all_games(seasons):
        if str(g.get("st", 2)) != "2" or len(g.get("teams", {})) != 2:
            continue
        ab = list(g["teams"])
        if any(g["teams"][t].get("score") is None for t in ab):
            continue
        home = next(t for t in ab if g["teams"][t].get("home"))
        ln = g.get("line") or {}
        ot = len((g.get("ls") or {}).get(home, [])) > 4
        for t in ab:
            o = ab[1] if t == ab[0] else ab[0]
            mar = g["teams"][t]["score"] - g["teams"][o]["score"]
            sp = ln.get("spread")
            tg[t].append({"d": g["d"], "gid": gid, "season": season, "home": t == home, "opp": o, "mar": mar, "ot": ot,
                          "tot": g["teams"][t]["score"] + g["teams"][o]["score"],
                          "spread": (sp if t == home else -sp) if sp is not None else None, "total": ln.get("total")})
    for t in tg:
        tg[t].sort(key=lambda x: x["d"])
    return tg


def _standings(tg):
    """(season, date) -> {team: (wins, games)} before that date."""
    ev = defaultdict(list)
    for t, gs in tg.items():
        for g in gs:
            ev[g["season"]].append((g["d"], t, g["mar"] > 0))
    out = {}
    for season, xs in ev.items():
        xs.sort()
        w, n = defaultdict(int), defaultdict(int)
        i = 0
        dates = sorted({d for d, _, _ in xs})
        for d in dates:
            out[(season, d)] = {t: (w[t], n[t]) for t in set(w) | set(n)}
            while i < len(xs) and xs[i][0] == d:
                _, t, won = xs[i]
                w[t] += won; n[t] += 1; i += 1
        out[(season, "end")] = {t: (w[t], n[t]) for t in n}
    return out


def _rank(st, team):
    """league rank by win% (1 = best) and conference rank."""
    pct = {t: (w / n if n else 0.5) for t, (w, n) in st.items()}
    lg = sorted(pct, key=lambda t: -pct[t])
    conf = [t for t in lg if (t in EAST) == (team in EAST)]
    return (lg.index(team) + 1 if team in lg else None), (conf.index(team) + 1 if team in conf else None), len(lg)


def team_spots(team, prev, nxt, d, home, opp, st, opp_rest=None, last_meet=None):
    """prev: this team's earlier games (dicts as in _team_games, newest last); nxt: [(date, home_bool, opp)] after d.
    Returns [(key, fmt dict)]."""
    out = []
    d0 = date.fromisoformat(d)
    last = prev[-1] if prev else None
    rest = (d0 - date.fromisoformat(last["d"])).days - 1 if last else None
    # road trip length so far (including tonight), and the trip just finished
    trip = 0
    if not home:
        trip = 1
        for g in reversed(prev):
            if g["home"] or (d0 - date.fromisoformat(g["d"])).days > 14:
                break
            trip += 1
    ahead_road = 0
    for nd_, nh, _ in nxt:
        if nh:
            break
        ahead_road += 1
    ahead_home = 0
    for nd_, nh, _ in nxt:
        if not nh:
            break
        ahead_home += 1
    if not home and trip >= 3 and nxt and nxt[0][1]:
        out.append(("last_leg", {"n": trip}))
    elif not home and trip >= 4 and ahead_road >= 1:
        out.append(("long_trip", {"n": trip}))
    if not home and trip == 1 and ahead_road >= 3:
        out.append(("trip_start", {}))
    if not home and ahead_home >= 3 and not (trip >= 3):
        out.append(("heading_home", {"n": ahead_home}))
    if home and last and not last["home"]:
        n = 0
        for g in reversed(prev):
            if g["home"]:
                break
            n += 1
        if n >= 3:
            out.append(("homecoming", {"n": n}))
    if nxt:
        nd0 = date.fromisoformat(nxt[0][0])
        if (nd0 - d0).days == 1:
            out.append(("b2b_tomorrow", {}))
        if (nd0 - d0).days <= 2 and st:
            r, _, _ = _rank(st, nxt[0][2]) if nxt[0][2] in st else (None, None, None)
            if r and r <= 5 and nxt[0][2] != opp:
                out.append(("lookahead", {"opp": nxt[0][2]}))
    if last and st:
        if last["mar"] > 0 and last["opp"] in st:
            r, _, _ = _rank(st, last["opp"])
            if r and r <= 5:
                out.append(("letdown", {"opp": last["opp"]}))
        if last["ot"] and rest is not None and rest <= 1:
            out.append(("off_ot", {}))
        if last["mar"] <= -20:
            out.append(("off_big_loss", {"n": -last["mar"]}))
        elif last["mar"] >= 20:
            out.append(("off_big_win", {"n": last["mar"]}))
    ls = ws = 0
    for g in reversed(prev):
        if g["season"] != (prev[-1]["season"] if prev else None):
            break
        if g["mar"] < 0 and not ws:
            ls += 1
        elif g["mar"] > 0 and not ls:
            ws += 1
        else:
            break
    if ls >= 4:
        out.append(("lose_streak", {"n": ls}))
    if ws >= 5:
        out.append(("win_streak", {"n": ws}))
    if last_meet is not None and last_meet <= -15:
        out.append(("revenge", {"n": -last_meet}))
    if rest == 0:
        out.append(("b2b", {}))
    elif last and sum(1 for g in prev[-3:] if 1 <= (d0 - date.fromisoformat(g["d"])).days <= 3) >= 2:
        out.append(("three_in_four", {}))
    if rest is not None and 3 <= rest <= 10:
        out.append(("rested", {"n": rest}))
    if rest is not None and opp_rest is not None and rest - opp_rest >= 2 and rest <= 10:
        out.append(("rest_edge", {"n": rest - opp_rest, "opp": opp}))
    if st and team in st and st[team][1] >= 50:
        r, cr, nteams = _rank(st, team)
        if r and r > nteams - 5:
            out.append(("tank", {}))
        elif cr and 5 <= cr <= 12:
            out.append(("race", {"n": cr, "conf": "East" if team in EAST else "West"}))
    return out


def fmt(key, f):
    t = TEXT[key]
    return t[0].format(**{**{"n": "", "opp": "", "conf": "", "team": ""}, **f})


# ------------------------------------------------------------------ study
def _z(w, n, p=0.5):
    return (w / n - p) / math.sqrt(p * (1 - p) / n) if n else 0.0


def study(tg, dk=None):
    std = _standings(tg)
    rec = lambda: {"res": [], "ats": [0, 0], "tot": [0, 0], "props": [0, 0], "by_season": defaultdict(list), "tot_season": defaultdict(lambda: [0, 0]),
                   "live_ats": [0, 0], "live_res": []}
    S = defaultdict(rec)
    spots_on = {}                                     # (team, date) -> keys, for the props angle
    for t, gs in tg.items():
        for i, g in enumerate(gs):
            season, d = g["season"], g["d"]
            prev, nxt = gs[:i], [(x["d"], x["home"], x["opp"]) for x in gs[i + 1:i + 6] if x["season"] == season]
            prev_s = [x for x in prev if x["season"] == season]
            if len(prev_s) < 10:
                continue
            og = tg.get(g["opp"], [])
            oprev = [x for x in og if x["d"] < d and x["season"] == season]
            if len(oprev) < 10:
                continue
            orest = (date.fromisoformat(d) - date.fromisoformat(oprev[-1]["d"])).days - 1 if oprev else None
            meets = [x for x in prev if x["opp"] == g["opp"] and x["season"] >= season - 1]
            st = std.get((season, d), {})
            keys = team_spots(t, prev, nxt, d, g["home"], g["opp"], st, orest, meets[-1]["mar"] if meets else None)
            if not keys:
                continue
            spots_on[(t, d)] = [k for k, _ in keys]
            nt = sum(x["mar"] for x in prev_s) / len(prev_s)
            no = sum(x["mar"] for x in oprev) / len(oprev)
            exp = nt - no + (HCA if g["home"] else -HCA)
            res = g["mar"] - exp
            for k, _ in keys:
                r = S[k]
                r["res"].append(res)
                r["by_season"][season].append(res)
                if g["spread"] is not None:
                    c = g["mar"] + g["spread"]
                    if c:
                        r["ats"][0 if c > 0 else 1] += 1
                        if d >= LIVE_FROM:
                            r["live_ats"][0 if c > 0 else 1] += 1
                if g["total"] is not None and g["tot"] != g["total"]:
                    r["tot"][0 if g["tot"] > g["total"] else 1] += 1
                    r["tot_season"][season][0 if g["tot"] > g["total"] else 1] += 1
                if d >= LIVE_FROM:
                    r["live_res"].append(res)
    # D: player props that night
    if dk:
        team_on = {}
        for season, gid, g in nd.all_games(sorted({x["season"] for gs in tg.values() for x in gs})):
            for p in g.get("players", []):
                team_on[(p[nd.P_ID], g["d"])] = p[nd.P_TEAM]
        for key, rows in dk.items():
            pid = key.split("|")[0]
            for r in rows:
                if r[6] not in ("over", "under"):
                    continue
                t = team_on.get((pid, r[0]))
                for k in spots_on.get((t, r[0]), []):
                    S[k]["props"][0 if r[6] == "over" else 1] += 1
    out = {}
    for k, r in S.items():
        n = len(r["res"])
        if not n:
            continue
        mu = sum(r["res"]) / n
        sd = math.sqrt(sum((x - mu) ** 2 for x in r["res"]) / max(1, n - 1))
        se = sd / math.sqrt(n)
        an = sum(r["ats"])
        z_ats = _z(r["ats"][0], an)
        seasons = {str(s): round(sum(v) / len(v), 2) for s, v in sorted(r["by_season"].items()) if len(v) >= 15}
        same = len(seasons) >= 2 and len({x > 0 for x in seasons.values()}) == 1
        proven = an >= 60 and abs(z_ats) >= 2 and (z_ats > 0) == (mu > 0) and same
        tn = sum(r["tot"]); pn = sum(r["props"])
        z_tot = _z(r["tot"][0], tn) if tn else 0
        tot_seasons = {str(k): round(v[0] / sum(v), 3) for k, v in sorted(r["tot_season"].items()) if sum(v) >= 15}
        tot_same = len(tot_seasons) >= 2 and len({x > 0.5 for x in tot_seasons.values()}) == 1
        proven_tot = tn >= 60 and abs(z_tot) >= 2 and tot_same
        out[k] = {"n": n, "res": round(mu, 2), "res_se": round(se, 2), "seasons": seasons, "same_sign": same,
                  "ats": r["ats"], "ats_z": round(z_ats, 2), "tot": r["tot"], "tot_z": round(z_tot, 2), "tot_seasons": tot_seasons,
                  "props": r["props"], "proven": proven, "proven_tot": proven_tot,
                  "lean": (not proven) and an >= 60 and abs(z_ats) >= 1.5 and same and (z_ats > 0) == (mu > 0),
                  "lean_tot": (not proven_tot) and tn >= 60 and abs(z_tot) >= 1.5,
                  "live": {"ats": r["live_ats"], "res": round(sum(r["live_res"]) / len(r["live_res"]), 2) if r["live_res"] else None,
                           "n": len(r["live_res"])}}
    return out, std


def player_study(tg, dk):
    """first game back after 5+ missed team games; first 5 games with a new team: prop over rates and minutes vs norm."""
    seasons = sorted({x["season"] for gs in tg.values() for x in gs})
    team_dates = {t: [g["d"] for g in gs] for t, gs in tg.items()}
    pl = defaultdict(list)
    for season, gid, g in nd.all_games(seasons):
        if str(g.get("st", 2)) != "2":
            continue
        for p in g.get("players", []):
            if p[nd.P_MIN] and p[nd.P_MIN] > 0:
                pl[p[nd.P_ID]].append((g["d"], p[nd.P_TEAM], float(p[nd.P_MIN]), season))
    flags = {}
    mins = {"back": [], "new_team": []}
    for pid, gs in pl.items():
        gs.sort()
        for i in range(1, len(gs)):
            d, t, m, s = gs[i]
            pd, pt, pm, ps = gs[i - 1]
            if ps != s:
                continue
            norm = sum(x[2] for x in gs[max(0, i - 10):i]) / min(10, i)
            if pt != t:
                k = ("new_team", 1)
            else:
                missed = sum(1 for x in team_dates.get(t, []) if pd < x < d)
                k = ("back", missed) if missed >= 5 else None
            if k:
                flags[(pid, d)] = k
                mins[k[0]].append(m - norm)
            # games 2-5 with a new team
            moved = [j for j in range(max(1, i - 4), i + 1) if gs[j][1] != gs[j - 1][1] and gs[j][3] == s]
            if moved and pt == t and (pid, d) not in flags:
                n = i - moved[-1] + 1
                if n <= 5:
                    flags[(pid, d)] = ("new_team", n)
    out = {k: {"props": [0, 0], "min_delta": round(sum(v) / len(v), 2) if v else None, "n_games": len(v)} for k, v in mins.items()}
    for key, rows in (dk or {}).items():
        pid = key.split("|")[0]
        for r in rows:
            f = flags.get((pid, r[0]))
            if f and r[6] in ("over", "under"):
                out[f[0]]["props"][0 if r[6] == "over" else 1] += 1
    for v in out.values():
        n = sum(v["props"])
        v["props_z"] = round(_z(v["props"][0], n, 0.494), 2) if n else 0
    return out, pl, team_dates


# ------------------------------------------------------------------ tonight
def _upcoming(today, days=10):
    """[(date, home, away)] from ESPN's scoreboard for the next `days` days (today included), one call per day."""
    out = []
    for i in range(days + 1):
        dd = today + timedelta(days=i)
        try:
            evs = nd.scoreboard(dd)
        except Exception:
            continue
        for e in evs:
            c = e["competitions"][0]
            h = next(x for x in c["competitors"] if x["homeAway"] == "home")["team"]["abbreviation"]
            aw = next(x for x in c["competitors"] if x["homeAway"] == "away")["team"]["abbreviation"]
            out.append((dd.isoformat(), h, aw))
    return sorted(out)


def run(log=print):
    seasons = sorted(int(f.stem.split("-")[1]) for f in (config.ROOT / "data" / "nba").glob("games-*.json"))[-3:]
    tg = _team_games(seasons)
    try:
        dk = json.load(open(config.DATA / "dk_recent.json"))
    except Exception:
        dk = {}
    S, std = study(tg, dk)
    P, pl, team_dates = player_study(tg, dk)
    out = {"study": S, "players_study": P, "text": {k: list(v) for k, v in TEXT.items()}, "read1": READ1, "live_from": LIVE_FROM, "tonight": {}, "players": {}}
    try:
        pj = json.load(open(config.DATA / "players.json"))
        today = date.fromisoformat(pj["date"])
        up = _upcoming(today)
        cur = seasons[-1]
        st = (std.get((cur, "end")) or {})
        for g in pj.get("games", []):
            gd = (g.get("start") and datetime.fromisoformat(g["start"].replace("Z", "+00:00")).astimezone(nd.ET).date().isoformat()) or today.isoformat()
            res = {}
            rests = {}
            for side in ("home", "away"):
                t = g[side]
                prev = [x for x in tg.get(t, []) if x["d"] < gd]
                rests[side] = (date.fromisoformat(gd) - date.fromisoformat(prev[-1]["d"])).days - 1 if prev else None
            for side, oside in (("home", "away"), ("away", "home")):
                t, o = g[side], g[oside]
                prev = [x for x in tg.get(t, []) if x["d"] < gd]
                nxt = [(d, h == t, aw if h == t else h) for d, h, aw in up if d > gd and t in (h, aw)][:5]
                meets = [x for x in prev if x["opp"] == o and x["season"] >= cur - 1]
                keys = team_spots(t, prev, nxt, gd, side == "home", o, st, rests[oside], meets[-1]["mar"] if meets else None)
                res[side] = [[k, fmt(k, f)] for k, f in keys]
            out["tonight"][g["espn_id"]] = res
            # player spots for tonight's props
            for pid, p in (pj.get("players") or {}).items():
                if p.get("game") != g["espn_id"]:
                    continue
                gs = pl.get(pid) or []
                if not gs:
                    continue
                ld, lt = gs[-1][0], gs[-1][1]
                if lt != p.get("team"):
                    out["players"][pid] = [["new_team", fmt("new_team", {"n": 1, "team": p.get("team")})]]
                else:
                    missed = sum(1 for x in team_dates.get(lt, []) if ld < x < gd)
                    if missed >= 5:
                        out["players"][pid] = [["back", fmt("back", {"n": missed})]]
                    else:
                        moved = [i for i in range(max(1, len(gs) - 4), len(gs)) if gs[i][1] != gs[i - 1][1] and gs[i][3] == gs[-1][3]]
                        if moved:
                            out["players"][pid] = [["new_team", fmt("new_team", {"n": len(gs) - moved[-1] + 1, "team": lt})]]
    except Exception as e:
        log(f"[spots] tonight failed: {e}")
    (config.DATA / "spots.json").write_text(json.dumps(out, separators=(",", ":")))
    proven = [k for k, v in S.items() if v["proven"]] + [k + " (total)" for k, v in S.items() if v["proven_tot"]]
    log(f"[spots] {len(S)} spots measured; proven: {', '.join(proven) or 'none'}; tonight {len(out['tonight'])} games, {len(out['players'])} player spots")
    return out


if __name__ == "__main__":
    run()
