"""Patterns data layer: turns files Perseverance already saves into one row per game-side, game-total and prop line.

Reads only: data/nba/games-*.json (box scores + the DraftKings game line ESPN recorded), docs/data/dk/<day>.json (prop
morning/close lines, results, game open/close), docs/data/dkh/<day>.json (today's line snapshots) and
docs/data/lineups.json. Every feature uses games BEFORE the row's day, never the game itself."""
import bisect
import json
from datetime import date, timedelta

from agent import config

LOGS = config.ROOT / "data" / "nba"
PROP_STATS = {"tpm": lambda p: p[8], "ra": lambda p: (p[6] or 0) + (p[7] or 0),
              "pts": lambda p: p[5], "ast": lambda p: p[7], "reb": lambda p: p[6]}
MIN_LOGS = 10
LEAGUE_FRAC = 0.5    # a day's league average is taken over teams' last-10 windows


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _dday(s):
    return date.fromisoformat(s)


def season_start(day):
    d = _dday(day)
    return f"{d.year if d.month >= 8 else d.year - 1}-08-01"


# ---------------------------------------------------------------- box scores and the saved game lines
def load_games(path=None):
    games = []
    for f in sorted((path or LOGS).glob("games-*.json")):
        try:
            db = json.load(open(f))
        except Exception:
            continue
        for eid, g in (db.get("games") or {}).items():
            if g.get("d") and len(g.get("teams") or {}) == 2:
                g = dict(g)
                g["eid"] = eid
                games.append(g)
    games.sort(key=lambda g: (g["d"], g["eid"]))
    return games


class History:
    """Per-team and per-player timelines built once, then sliced by date."""

    def __init__(self, games):
        self.games = games
        self.team = {}            # team -> [entry]   entry = dict(d, pf, pa, home, sp, tot, cov, ov, tpts, allowed:{stat:val})
        self.team_dates = {}
        self.player = {}          # pid -> (dates, [(min, started, {stat: value})])
        self._league = {}
        for g in games:
            ab = list(g["teams"])
            line = g.get("line") or {}
            sp_h, tot = line.get("spread"), line.get("total")
            side_stats = {ab[0]: self._side(g, ab[0]), ab[1]: self._side(g, ab[1])}
            for t, o in ((ab[0], ab[1]), (ab[1], ab[0])):
                tm, om = g["teams"][t], g["teams"][o]
                home = bool(tm.get("home"))
                sp = None if sp_h is None else (sp_h if home else -sp_h)
                pf, pa = tm.get("score"), om.get("score")
                cov = ov = None
                if sp is not None and pf is not None and pa is not None:
                    c = (pf - pa) + sp
                    cov = None if c == 0 else int(c > 0)
                if tot is not None and pf is not None and pa is not None and pf + pa != tot:
                    ov = int(pf + pa > tot)
                self.team.setdefault(t, []).append({"d": g["d"], "opp": o, "pf": pf, "pa": pa, "home": home, "sp": sp, "tot": tot,
                                                    "cov": cov, "ov": ov, "tpts": (pf or 0) + (pa or 0), "st": g.get("st"),
                                                    "allowed": side_stats[o]})
            for p in g.get("players") or []:
                if p[4] and p[4] > 0:
                    self.player.setdefault(p[0], []).append(
                        (g["d"], p[4], p[13], {k: fn(p) for k, fn in PROP_STATS.items()}, p[2]))
        for t, v in self.team.items():
            v.sort(key=lambda e: e["d"])
            self.team_dates[t] = [e["d"] for e in v]
        self.P = {}
        for pid, v in self.player.items():
            v.sort(key=lambda x: x[0])
            self.P[pid] = ([x[0] for x in v], v)

    @staticmethod
    def _side(g, team):
        """What a team's players produced in this game, by stat: the opponent's defense 'allowed' it."""
        out = {k: 0.0 for k in PROP_STATS}
        for p in g.get("players") or []:
            if p[2] == team and p[4] and p[4] > 0:
                for k, fn in PROP_STATS.items():
                    out[k] += fn(p) or 0
        return out

    # ---- team features
    def tslice(self, team, day):
        v = self.team.get(team) or []
        return v[:bisect.bisect_left(self.team_dates.get(team, []), day)]

    def team_context(self, team, day):
        h = self.tslice(team, day)
        out = {}
        if len(h) < 5:
            return out
        out["rest"] = min(7, (_dday(day) - _dday(h[-1]["d"])).days)
        lo = (_dday(day) - timedelta(days=3)).isoformat()
        out["g4"] = sum(1 for e in h[-4:] if e["d"] >= lo)
        out["last_margin"] = (h[-1]["pf"] or 0) - (h[-1]["pa"] or 0)
        last = h[-10:]
        cov = [e["cov"] for e in last if e["cov"] is not None]
        ov = [e["ov"] for e in last if e["ov"] is not None]
        out["ats10"] = _mean(cov) if len(cov) >= 6 else None
        out["ou10"] = _mean(ov) if len(ov) >= 6 else None
        out["pace10"] = _mean([e["tpts"] for e in last])
        run = 0
        for e in reversed(h):
            if e["home"] == h[-1]["home"]:
                run += 1
            else:
                break
        out["road_run"] = run if not h[-1]["home"] else 0
        st = 0                                       # win/loss streak: +3 = won 3 straight, -2 = lost 2 straight (Dec 8)
        for e in reversed(h):
            if e["pf"] is None or e["pa"] is None or e["pf"] == e["pa"]:
                break
            w = 1 if e["pf"] > e["pa"] else -1
            if st and (w > 0) != (st > 0):
                break
            st += w
        out["streak"] = st
        return out

    def meetings(self, team, opp, day, k=5, days=800):
        """The last k regular-season or playoff meetings before day (within ~2 seasons), newest last (Dec 8)."""
        lo = (_dday(day) - timedelta(days=days)).isoformat()
        return [e for e in self.tslice(team, day) if e.get("opp") == opp and e["d"] >= lo][-k:]

    # ---- player features
    def player_form(self, pid, day, stat):
        if pid not in self.P:
            return {}
        dates, v = self.P[pid]
        i = bisect.bisect_left(dates, day)
        if i < MIN_LOGS:
            return {}
        last10, last5, last20 = v[max(0, i - 10):i], v[max(0, i - 5):i], v[max(0, i - 20):i]
        j = bisect.bisect_left(dates, season_start(day))
        cur = v[j:i]
        vals10 = [x[3][stat] for x in last10]
        return {"vals10": vals10, "l10": _mean(vals10),
                "season": _mean([x[3][stat] for x in (cur if len(cur) >= 5 else last20)]),
                "min_trend": _mean([x[1] for x in last5]) - _mean([x[1] for x in last20]),
                "start_rate": _mean([x[2] for x in last10]),
                "rest": min(7, (_dday(day) - _dday(dates[i - 1])).days)}

    def opp_allowed(self, opp, day, stat):
        """Opponent's defense: what teams scored against it (per game, last 10), relative to the league average."""
        h = self.tslice(opp, day)
        if len(h) < 5:
            return None
        mine = _mean([e["allowed"][stat] for e in h[-10:]])
        key = (day, stat)
        if key not in self._league:
            vals = []
            for t in self.team:
                th = self.tslice(t, day)
                if len(th) >= 15:
                    vals.append(_mean([e["allowed"][stat] for e in th[-10:]]))
            self._league[key] = _mean(vals)
        lg = self._league[key]
        return mine / lg if lg else None


# ---------------------------------------------------------------- game rows (sides and totals)
def _dk_moves(dk_dir):
    """(day, home, away) -> (spread move, total move) from the DraftKings open to the latest saved line."""
    out = {}
    for f in sorted(dk_dir.glob("*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        for g in (d.get("games") or {}).values():
            o, c = g.get("open") or {}, g.get("close") or {}
            if o.get("sp") is not None and c.get("sp") is not None:
                out[(f.stem, g.get("home"), g.get("away"))] = (c["sp"] - o["sp"], (c.get("tot") or 0) - (o.get("tot") or 0)
                                                               if o.get("tot") is not None and c.get("tot") is not None else None)
    return out


def _dk_starts(dk_dir):
    """(day, home, away) -> scheduled tip (UTC text) for the games the agent saved a DraftKings file for. Older games have none."""
    out = {}
    for f in sorted(dk_dir.glob("*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        for g in (d.get("games") or {}).values():
            if g.get("start"):
                out[(f.stem, g.get("home"), g.get("away"))] = g["start"]
    return out


def team_row(H, day, team, opp, home, sp, tot, mv=None):
    a, b = H.team_context(team, day), H.team_context(opp, day)
    if not a or not b:
        return None
    r = {"day": day, "team": team, "opp": opp, "home": int(home), "sp": sp, "fav": None if sp is None else int(sp < 0),
         "total": tot, "rest": a["rest"], "opp_rest": b["rest"], "rest_adv": a["rest"] - b["rest"], "g4": a["g4"],
         "opp_g4": b["g4"], "last_margin": a["last_margin"], "opp_last_margin": b["last_margin"],
         "ats10": a["ats10"], "opp_ats10": b["ats10"], "road_run": a["road_run"]}
    if tot is not None and a["pace10"] and b["pace10"]:
        r["tot_gap"] = tot - (a["pace10"] + b["pace10"]) / 2
    if mv:
        r["sp_move"] = mv[0] if home else -mv[0]       # team's own spread change: negative = more favored than at the open
    r["streak"], r["opp_streak"] = a.get("streak", 0), b.get("streak", 0)
    m = H.meetings(team, opp, day)
    if m:
        r["lost_last_mtg"] = int((m[-1]["pf"] or 0) < (m[-1]["pa"] or 0))
        cov = [e["cov"] for e in m if e["cov"] is not None]
        if len(cov) >= 3:
            r["h2h_cov5"] = sum(cov) / len(cov)
    return r


def total_row(H, day, home_t, away_t, sp_home, tot, mv=None):
    a, b = H.team_context(home_t, day), H.team_context(away_t, day)
    if not a or not b or tot is None:
        return None
    r = {"day": day, "home_t": home_t, "away_t": away_t, "total": tot, "sp_abs": None if sp_home is None else abs(sp_home),
         "min_rest": min(a["rest"], b["rest"]), "any_b2b": int(min(a["rest"], b["rest"]) == 1),
         "both_rested": int(min(a["rest"], b["rest"]) >= 3), "pace_env": (a["pace10"] + b["pace10"]) / 2}
    r["tot_gap"] = tot - r["pace_env"]
    if a["ou10"] is not None and b["ou10"] is not None:
        r["ou_avg"] = (a["ou10"] + b["ou10"]) / 2
    if mv and mv[1] is not None:
        r["tot_move"] = mv[1]
    ov = [e["ov"] for e in H.meetings(home_t, away_t, day) if e["ov"] is not None]
    if len(ov) >= 3:
        r["h2h_ou5"] = sum(ov) / len(ov)              # share of the last (up to 5) lined meetings that went over
    return r


def build_game_rows(H, dk_dir=None):
    """sides: one row per team per game that has a saved line; totals: one row per game. Regular season only."""
    mv = _dk_moves(dk_dir or config.DATA / "dk")
    starts = _dk_starts(dk_dir or config.DATA / "dk")
    sides, totals = [], []
    for g in H.games:
        line = g.get("line") or {}
        if g.get("st") != 2 or line.get("spread") is None or line.get("total") is None:
            continue
        ab = list(g["teams"])
        home_t = next((t for t in ab if g["teams"][t].get("home")), None)
        if home_t is None:
            continue
        away_t = ab[0] if ab[1] == home_t else ab[1]
        m = mv.get((g["d"], home_t, away_t))
        sc = {t: g["teams"][t].get("score") for t in ab}
        if sc[home_t] is None or sc[away_t] is None:
            continue
        for t, o, home in ((home_t, away_t, True), (away_t, home_t, False)):
            sp = line["spread"] if home else -line["spread"]
            r = team_row(H, g["d"], t, o, home, sp, line["total"], m)
            if r:
                c = (sc[t] - sc[o]) + sp
                r["result"] = None if c == 0 else int(c > 0)
                r["key"] = f"{g['d']} {t}"
                r["sc"] = [sc[t], sc[o]]            # display only: team score, opponent score (used for the recent-games list)
                r["start"] = starts.get((g["d"], home_t, away_t))
                sides.append(r)
        r = total_row(H, g["d"], home_t, away_t, line["spread"], line["total"], m)
        if r:
            pts = sc[home_t] + sc[away_t]
            r["result"] = None if pts == line["total"] else int(pts > line["total"])      # 1 = over
            r["key"] = f"{g['d']} {away_t}@{home_t}"
            r["sc"] = [sc[away_t], sc[home_t]]
            r["start"] = starts.get((g["d"], home_t, away_t))
            totals.append(r)
    return sides, totals


# ---------------------------------------------------------------- prop rows
def prop_features(H, day, pid, team, opp, stat, L, game, row=None):
    """Features of one player prop at one price. L = [line, over odds, under odds]."""
    f = H.player_form(pid, day, stat)
    if not f or not L:
        return None
    line = L[0]
    out = {"line": line, "l10": f["l10"], "min_trend": f["min_trend"], "rest": f["rest"], "start_rate": f["start_rate"]}
    out["gap_pct"] = (line - f["l10"]) / max(line, 0.5)
    out["gap_season_pct"] = (line - f["season"]) / max(line, 0.5)
    v = f["vals10"]
    out["hit10"] = sum(1 for x in v if x > line) / len(v)          # share of last 10 games that cleared this line
    oa = H.opp_allowed(opp, day, stat)
    if oa is not None:
        out["opp_rel"] = oa
    if game:
        out["total"] = game.get("tot")
        sp = game.get("sp")
        if sp is not None and game.get("home"):
            out["team_sp_abs"] = abs(sp)
    return out


def build_prop_rows(H, stat, days=None, dk_dir=None):
    rows = []
    for f in sorted((dk_dir or config.DATA / "dk").glob("*.json")):
        day = f.stem
        if days and day not in days:
            continue
        try:
            d = json.load(open(f))
        except Exception:
            continue
        games = d.get("games") or {}
        for k, r in (d.get("props") or {}).items():
            if r.get("stat") != stat:
                continue
            gm = games.get(r.get("espn_id")) or {}
            gopen = dict(gm.get("open") or {})
            gopen["home"] = gm.get("home")
            row = {"day": day, "pid": str(r.get("pid")), "name": r.get("name"), "team": r.get("team"), "opp": r.get("opp"),
                   "actual": r.get("actual"), "dnp": r.get("res") == "dnp", "pm": r.get("pm"), "key": k, "game": gm.get("home"),
                   "home": None if not gm.get("home") else int(r.get("team") == gm.get("home")), "eid": r.get("espn_id"),
                   "start": gm.get("start"),
                   "gclose": {"total": (gm.get("close") or {}).get("tot"),
                              "team_sp_abs": None if (gm.get("close") or {}).get("sp") is None else abs(gm["close"]["sp"])}}
            F = {}
            for mode, L in (("open", r.get("o")), ("close", r.get("c"))):
                if L and len(L) >= 3:
                    ft = prop_features(H, day, row["pid"], row["team"], row["opp"], stat, L, gopen)
                    if ft is not None:
                        ft["_L"] = L
                        F[mode] = ft
            if "open" in F and "close" in F:
                F["close"]["line_move"] = F["close"]["line"] - F["open"]["line"]
            if F:
                row["F"] = F
                rows.append(row)
    return rows


# ---------------------------------------------------------------- today
def latest_game_lines(day):
    """Today's game lines from the newest saved snapshot (docs/data/dkh), falling back to the DraftKings open."""
    out = {}
    dk = {}
    p = config.DATA / "dk" / f"{day}.json"
    if p.exists():
        try:
            dk = json.load(open(p)).get("games") or {}
        except Exception:
            dk = {}
    dkh = {}
    p = config.DATA / "dkh" / f"{day}.json"
    if p.exists():
        try:
            dkh = json.load(open(p)).get("games") or {}
        except Exception:
            dkh = {}
    for eid, g in dk.items():
        cur = g.get("close") or g.get("open") or {}
        snaps = dkh.get(eid) or []
        sp, tot = cur.get("sp"), cur.get("tot")
        if snaps:
            last = snaps[-1]
            sp, tot = last[1], last[4]
        o = g.get("open") or {}
        out[eid] = {"home": g.get("home"), "away": g.get("away"), "start": g.get("start"), "sp": sp, "tot": tot,
                    "mv": None if o.get("sp") is None or sp is None else (sp - o["sp"], None if o.get("tot") is None or tot is None else tot - o["tot"]),
                    "final": g.get("final")}
    return out


def out_players():
    """Names RotoWire says are unlikely to play today (pct <= 25), lower-cased."""
    p = config.DATA / "lineups.json"
    names = set()
    if not p.exists():
        return names
    try:
        d = json.load(open(p))
    except Exception:
        return names

    def walk(o):
        if isinstance(o, dict):
            if "name" in o and isinstance(o.get("pct"), (int, float)) and o["pct"] <= 25:
                names.add(str(o["name"]).lower())
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(d)
    return names
