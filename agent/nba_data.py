"""NBA box-score store built from ESPN's free public endpoints (no key).

Every completed game is saved once, compactly, in data/nba/games-<season>.json.
ESPN season ids: 2026 = the 2025-26 season, 2027 = 2026-27.
"""
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import config

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
STORE = config.ROOT / "data" / "nba"
try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")           # real Eastern time (a fixed UTC-4 was an hour off all winter)
except Exception:
    ET = timezone(timedelta(hours=-5))

# player row layout inside a game
P_ID, P_NAME, P_TEAM, P_GPOS, P_MIN, P_PTS, P_REB, P_AST, P_TPM, P_TPA, P_FGA, P_FTA, P_TOV, P_START = range(14)
P_STL, P_BLK, P_PF, P_FTM = range(14, 18)     # added Dec 9 2026 (steals/blocks props in shadow, fouls and free throws
ROW_LEN = 18                                   # for the referee link); older rows are backfilled by refresh()


def pv(p, i):
    """A player-row value that older rows may not have yet (None until backfilled)."""
    return p[i] if len(p) > i else None


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Perseverance/1"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))


def season_of(d: date) -> int:
    return d.year + 1 if d.month >= 8 else d.year


def load(season):
    p = STORE / f"games-{season}.json"
    if p.exists():
        return json.load(open(p))
    return {"season": season, "games": {}, "dates_done": []}


SHOT_SEASON_MIN = 2027      # shot charts are kept for the current season only (file size)


def load_shots(season):
    """Shots live in one small file per game day (data/nba/shots/<season>/<date>.json) so the
    nightly commit only adds new files instead of rewriting one big one."""
    out = {"season": season, "games": {}, "dates": {}}
    d = STORE / "shots" / str(season)
    if d.exists():
        for f in sorted(d.glob("*.json")):
            day = json.load(open(f))
            for gid, sh in day.items():
                out["games"][gid] = sh
                out["dates"][gid] = f.stem
    return out


def save_shots(sdb, games=None):
    """Write each day's shots file. `games` gives the date of each game id (from the games db)."""
    d = STORE / "shots" / str(sdb["season"])
    d.mkdir(parents=True, exist_ok=True)
    by_day = {}
    for gid, sh in sdb["games"].items():
        day = sdb["dates"].get(gid) or (games or {}).get(gid, {}).get("d")
        if day:
            by_day.setdefault(day, {})[gid] = sh
    for day, items in by_day.items():
        p = d / f"{day}.json"
        new = json.dumps(items, separators=(",", ":"), sort_keys=True)
        if not p.exists() or p.read_text() != new:
            p.write_text(new)


def refresh(season, workers=8, only_missing=True, log=print, limit=None):
    """Re-fetch stored games to add fields added later (linescores, pregame line, shots)."""
    db = load(season)
    sdb = load_shots(season) if season >= SHOT_SEASON_MIN else None
    ids = [gid for gid, g in db["games"].items() if not only_missing or "ls" not in g
           or (sdb is not None and gid not in sdb["games"])
           or any(len(p) < ROW_LEN for p in g.get("players", []))]
    if limit:
        ids = ids[:limit]
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda gid: (gid, _safe(parse_summary, gid)), ids))
    n = 0
    for gid, g in res:
        if not g:
            continue
        shots = g.pop("_shots", None)
        db["games"][gid] = g
        if sdb is not None and shots is not None:
            sdb["games"][gid] = shots
        n += 1
    save(db)
    if sdb is not None:
        save_shots(sdb, db["games"])
    log(f"[nba] refreshed {n}/{len(ids)} games in {season}")
    return n


def save(db):
    STORE.mkdir(parents=True, exist_ok=True)
    p = STORE / f"games-{db['season']}.json"
    tmp = p.with_suffix(".tmp")
    json.dump(db, open(tmp, "w"), separators=(",", ":"))
    tmp.replace(p)


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _ma(s):
    try:
        m, a = s.split("-")
        return float(m), float(a)
    except Exception:
        return 0.0, 0.0


def parse_summary(eid):
    d = get(f"{ESPN}/summary?event={eid}")
    comp = d["header"]["competitions"][0]
    if not comp["status"]["type"].get("completed"):
        return None
    teams = {c["team"]["abbreviation"]: {"home": c["homeAway"] == "home", "score": _num(c.get("score")),
                                         "name": c["team"]["displayName"], "nick": c["team"].get("name", "")}
             for c in comp["competitors"]}
    out = {"d": comp["date"][:10], "st": (d["header"].get("season") or {}).get("type", 2),
           "teams": teams, "tstats": {}, "players": [], "ls": {}, "ids": {}}
    for c in comp["competitors"]:
        ab = c["team"]["abbreviation"]
        out["ids"][ab] = c["team"].get("id")
        out["ls"][ab] = [_num(x.get("displayValue")) for x in (c.get("linescores") or [])]
    line = _line(d, comp)
    if line:
        out["line"] = line
    out["_shots"] = _shots(d)
    for t in d["boxscore"].get("teams", []):
        ab = t["team"]["abbreviation"]
        st = {x["label"]: x["displayValue"] for x in t.get("statistics", [])}
        fgm, fga = _ma(st.get("FG", "0-0"))
        ftm, fta = _ma(st.get("FT", "0-0"))
        out["tstats"][ab] = {"fga": fga, "fta": fta, "oreb": _num(st.get("Offensive Rebounds")),
                             "tov": _num(st.get("Total Turnovers") or st.get("Turnovers"))}
    for t in d["boxscore"].get("players", []):
        ab = t["team"]["abbreviation"]
        for grp in t.get("statistics", []):
            labels = grp.get("labels") or []
            idx = {l: i for i, l in enumerate(labels)}
            for a in grp.get("athletes", []):
                s = a.get("stats") or []
                if a.get("didNotPlay") or not s:
                    continue
                mins = _num(s[idx["MIN"]]) if "MIN" in idx else 0
                if mins <= 0:
                    continue
                tpm, tpa = _ma(s[idx["3PT"]]) if "3PT" in idx else (0, 0)
                fgm, fga = _ma(s[idx["FG"]]) if "FG" in idx else (0, 0)
                ftm, fta = _ma(s[idx["FT"]]) if "FT" in idx else (0, 0)
                ath = a["athlete"]
                out["players"].append([ath["id"], ath["displayName"], ab,
                                       (ath.get("position") or {}).get("abbreviation", ""), mins,
                                       _num(s[idx["PTS"]]), _num(s[idx["REB"]]), _num(s[idx["AST"]]),
                                       tpm, tpa, fga, fta, _num(s[idx["TO"]]) if "TO" in idx else 0,
                                       1 if a.get("starter") else 0,
                                       _num(s[idx["STL"]]) if "STL" in idx else 0, _num(s[idx["BLK"]]) if "BLK" in idx else 0,
                                       _num(s[idx["PF"]]) if "PF" in idx else 0, ftm])
    return out


def _line(d, comp):
    """Pregame line ESPN shows for the game (usually DraftKings): home spread, total, moneylines."""
    try:
        pc = (d.get("pickcenter") or [])[0]
    except IndexError:
        return None
    if pc.get("overUnder") is None and pc.get("spread") is None:
        return None
    h = pc.get("homeTeamOdds") or {}
    a = pc.get("awayTeamOdds") or {}
    spread = pc.get("spread")
    # ESPN's "spread" is from the home team's side when the home team is favored, otherwise check details
    if spread is not None and h.get("favorite") is False and a.get("favorite") is True and spread < 0:
        spread = -spread
    return {"spread": spread, "total": pc.get("overUnder"), "ml_home": h.get("moneyLine"),
            "ml_away": a.get("moneyLine"), "prov": (pc.get("provider") or {}).get("name", "")}


def _shots(d):
    """Every field-goal attempt with court coordinates: [athlete_id, x, y, made, is_three, period].
    ESPN coordinates: x 0-50 across the court, y = feet out from the basket (basket at 25, 0)."""
    out = []
    for p in d.get("plays") or []:
        if not p.get("shootingPlay") or "Free Throw" in ((p.get("type") or {}).get("text") or ""):
            continue
        c = p.get("coordinate") or {}
        x, y = c.get("x"), c.get("y")
        parts = p.get("participants") or []
        if x is None or y is None or not (0 <= x <= 50 and 0 <= y <= 47) or not parts:
            continue
        aid = (parts[0].get("athlete") or {}).get("id")
        if not aid:
            continue
        out.append([aid, x, y, 1 if p.get("scoringPlay") else 0, 1 if p.get("pointsAttempted") == 3 else 0,
                    (p.get("period") or {}).get("number", 0)])
    return out


def scoreboard(d: date):
    return get(f"{ESPN}/scoreboard?dates={d:%Y%m%d}&limit=50").get("events", [])


def ingest(start: date, end: date, workers=6, log=print):
    """Fetch every completed game between start and end (inclusive)."""
    days = [start + timedelta(n) for n in range((end - start).days + 1)]
    dbs = {}
    todo = []
    for d in days:
        s = season_of(d)
        db = dbs.setdefault(s, load(s))
        if d.isoformat() in db["dates_done"]:
            continue
        todo.append(d)
    with ThreadPoolExecutor(workers) as ex:
        boards = dict(zip(todo, ex.map(lambda d: _safe(scoreboard, d), todo)))
    jobs = []
    for d, evs in boards.items():
        db = dbs[season_of(d)]
        if evs is None:
            continue
        all_done = True
        for e in evs:
            st = e["status"]["type"]
            if st.get("completed"):
                if e["id"] not in db["games"]:
                    jobs.append((d, e["id"]))
            elif st.get("state") != "post":
                all_done = False
        if all_done and d < datetime.now(ET).date():
            db["dates_done"].append(d.isoformat())
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda j: (j, _safe(parse_summary, j[1])), jobs))
    n = 0
    shot_dbs = {}
    for (d, eid), g in res:
        if g:
            g["d"] = d.isoformat()             # the ET game day (ESPN's own timestamp is UTC: late tips land on the next day)
            shots = g.pop("_shots", None)
            season = season_of(d)
            dbs[season]["games"][eid] = g
            if shots is not None and season >= SHOT_SEASON_MIN:
                shot_dbs.setdefault(season, load_shots(season))["games"][eid] = shots
            n += 1
        else:
            db = dbs[season_of(d)]
            if d.isoformat() in db["dates_done"]:
                db["dates_done"].remove(d.isoformat())   # retry that day next time
    for db in dbs.values():
        db["dates_done"] = sorted(set(db["dates_done"]))
        save(db)
    for season, sdb in shot_dbs.items():
        save_shots(sdb, dbs[season]["games"])
    log(f"[nba] ingested {n} games across {len(todo)} days")
    return n


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        print(f"[nba] {fn.__name__}{a} failed: {e}")
        return None


def update(log=print):
    """Catch up from the last stored day through today (cheap: a few requests a day)."""
    today = datetime.now(ET).date()
    cur = season_of(today)
    try:
        fix_dates([cur - 2, cur - 1, cur], log=log)        # one-time repair per season file (skips files already done)
    except Exception as e:
        log(f"[nba] fix_dates failed: {e}")
    db = load(cur)
    if db["dates_done"]:
        start = date.fromisoformat(db["dates_done"][-1]) + timedelta(1)
    else:
        start = date(cur - 1, 10, 1)
    start = max(start, today - timedelta(days=21))
    n = ingest(start, today, log=log) if start <= today else 0
    for s_ in (cur - 1, cur):                              # steals/blocks/fouls backfill, a slice a night (free)
        try:
            refresh(s_, limit=250, log=log)
        except Exception as e:
            log(f"[nba] backfill {s_} failed: {e}")
    return n


def all_games(seasons):
    out = []
    for s in seasons:
        for gid, g in load(s)["games"].items():
            out.append((s, gid, g))
    out.sort(key=lambda x: x[2]["d"])
    return out


def injuries():
    """{athlete_id: status} for everyone on ESPN's injury report."""
    out = {}
    try:
        for t in get(f"{ESPN}/injuries").get("injuries", []):
            for i in t.get("injuries", []):
                href = (i["athlete"].get("links") or [{}])[0].get("href", "")
                aid = href.split("/id/")[1].split("/")[0] if "/id/" in href else None
                if aid:
                    out[aid] = i.get("status", "")
    except Exception as e:
        print(f"[nba] injuries failed: {e}")
    return out


def slate(d: date):
    """Tonight's games: [{espn_id, start, home, away, home_name, away_name, home_nick, away_nick}]"""
    out = []
    for e in scoreboard(d):
        c = e["competitions"][0]
        if e["status"]["type"].get("state") != "pre":
            continue
        t = {x["homeAway"]: x["team"] for x in c["competitors"]}
        out.append({"espn_id": e["id"], "start": e["date"], "home": t["home"]["abbreviation"],
                    "away": t["away"]["abbreviation"], "home_name": t["home"]["displayName"],
                    "away_name": t["away"]["displayName"], "home_nick": t["home"].get("name", ""),
                    "away_nick": t["away"].get("name", "")})
    return out


if __name__ == "__main__":
    import sys
    if sys.argv[1] == "refresh":
        refresh(int(sys.argv[2]), workers=int(sys.argv[3]) if len(sys.argv) > 3 else 8)
    else:
        a, b = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
        ingest(a, b, workers=int(sys.argv[3]) if len(sys.argv) > 3 else 6)


def fix_dates(seasons, workers=8, log=print):
    """One-time repair: stamp every stored game with its ET game day (from ESPN's daily scoreboards) instead of
    the UTC date. Back-to-backs, rest days and line history all key off this date."""
    n = 0
    for season in seasons:
        db = load(season)
        if not db["games"] or db.get("et_dates"):
            continue
        ds = sorted(date.fromisoformat(g["d"]) for g in db["games"].values())
        days = [ds[0] - timedelta(1) + timedelta(i) for i in range((ds[-1] - ds[0]).days + 2)]
        with ThreadPoolExecutor(workers) as ex:
            boards = list(zip(days, ex.map(lambda d: _safe(scoreboard, d), days)))
        if any(b is None for _, b in boards):
            log(f"[nba] fix_dates {season}: some days failed, will retry next run")
            continue
        for d, evs in boards:
            for e in evs:
                g = db["games"].get(e["id"])
                if g and g["d"] != d.isoformat():
                    g["d"] = d.isoformat(); n += 1
        db["et_dates"] = True
        save(db)
    log(f"[nba] fix_dates: {n} games re-stamped")
    return n
