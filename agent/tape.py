"""Odds-movement tape (owner, Dec 17 2026; built for the 100,000-credit window). RESEARCH ONLY: nothing here places or changes a bet.

Question it answers: when the line moves in the last hours before tip, who moves first, who follows, and is it worth buying at the
number that is still available? The owner's reasons for late pricing were that sharp money arrives right before tip and that the
final injury report lands 45-60 minutes before tip. This file measures both on every game instead of guessing.

What is recorded (tape/<ET day of tip>.json, one entry per Odds API event):
  soft   the ten bettable books together, every Scout scan of an NBA board: fair spread, fair total, win chance (mean across
         books, no-vig) and DraftKings' own spread and total, with the minutes left to tip
  sharp  Circa/Pinnacle/Novig/ProphetX/LowVig/BetOnline weighted consensus, every sharp snapshot (every ~7 min inside 4 hours of
         tip while the boost window is on, see sharp.due)
Report (docs/data/tape.json, rebuilt each time a sharp snapshot is stored):
  late move       how far the soft consensus and the sharp consensus move from 60 minutes out to the last look
  follow rate     when the sharp books sat 0.75+ points from DraftKings an hour out, how often DraftKings closed closer to them,
                  and the points gained by buying DraftKings' number at T-60 on the sharp side (a direct value of the signal)
  steam           games where the soft spread moved 1+ point or the total 1.5+ in the last hour; how often the move kept going
Everything is graded from the numbers themselves (no results needed); the historical version of the same study is
backtest.late_move_study, bought once from the historical odds feed and merged into the same report."""
import statistics
from datetime import timedelta

from . import config, store

DIR = "tape"
KEEP_DAYS = 21
MAX_PTS = 140
FOLLOW_GAP_SP, FOLLOW_GAP_TOT = 0.75, 1.0
STEAM_SP, STEAM_TOT = 1.0, 1.5


def _et_day(ts):
    from . import nba_data as nd
    return store.parse(ts).astimezone(nd.ET).date().isoformat()


def _fair(b):
    """(fair spread, fair total, win) for one parsed book, using the sharp module's own conversion."""
    from . import sharp
    return sharp.fair_sp(b), sharp.fair_tot(b), b.get("win")


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def _add(day, eid, meta, series, point):
    path = f"{DIR}/{day}.json"
    (config.DATA / DIR).mkdir(parents=True, exist_ok=True)
    f = store.load(path, {}) or {}
    g = f.setdefault("games", {}).setdefault(eid, {**meta, "soft": [], "sharp": []})
    g.update(meta)
    pts = g.setdefault(series, [])
    if pts and pts[-1][0] == point[0]:                       # same minute: keep the later look
        pts[-1] = point
    else:
        pts.append(point)
    g[series] = pts[-MAX_PTS:]
    f["updated"] = store.iso(store.now())
    return path, f


def soft_scan(events, now=None):
    """Called by the Scout after an NBA board scan. events: Odds API events with the ten bettable books."""
    from . import sharp
    now = now or store.now()
    saved = {}
    for ev in events or []:
        if ev.get("sport_key") not in (None, "basketball_nba") or not ev.get("commence_time"):
            continue
        tip = store.parse(ev["commence_time"])
        if tip <= now:
            continue
        sp, tot, win, dk = [], [], [], {}
        for bk in ev.get("bookmakers", []):
            pb = sharp.parse_book(ev, bk)
            if not pb:
                continue
            a, b, c = _fair(pb)
            sp.append(a); tot.append(b); win.append(c)
            if bk.get("key") == "draftkings":
                dk = {"sp": pb.get("sp"), "tot": pb.get("tot")}
        if not sp:
            continue
        mins = round((tip - now).total_seconds() / 60)
        day = _et_day(ev["commence_time"])
        meta = {"home": ev.get("home_team"), "away": ev.get("away_team"), "tip": ev["commence_time"]}
        path, f = _add(day, ev["id"], meta, "soft", [mins, _mean(sp), _mean(tot), _mean(win), dk.get("sp"), dk.get("tot"), len(sp)])
        saved[path] = f
    for path, f in saved.items():
        store.save(path, f, compact=True)
    return len(saved)


def sharp_snap(rows, now=None):
    """Called by sharp.run_snapshot with its per-game rows [(espn id, meta, snap, dk rows, live)]."""
    now = now or store.now()
    saved = {}
    for eid, meta, snap, _dk, live in rows:
        if live or not meta.get("ev_id") or not meta.get("start"):
            continue
        tip = store.parse(meta["start"])
        if tip <= now:
            continue
        c = snap.get("cons") or {}
        mins = round((tip - now).total_seconds() / 60)
        day = _et_day(meta["start"])
        m = {"home": meta.get("home_name"), "away": meta.get("away_name"), "tip": meta["start"], "espn": eid}
        path, f = _add(day, meta["ev_id"], m, "sharp", [mins, c.get("sp"), c.get("tot"), c.get("win"), c.get("n")])
        saved[path] = f
    for path, f in saved.items():
        store.save(path, f, compact=True)
    return len(saved)


def _at(pts, target, tol, col):
    """The point nearest `target` minutes out (within tol) that has a value in `col`, else None. pts are [mins, ...]."""
    best = None
    for p in pts:
        if p[col] is None:
            continue
        d = abs(p[0] - target)
        if d <= tol and (best is None or d < abs(best[0] - target)):
            best = p
    return best


def _last(pts, col, max_mins=25):
    """The last look before tip (within max_mins of it) with a value in col."""
    ok = [p for p in pts if p[col] is not None and p[0] <= max_mins and p[0] >= 0]
    return min(ok, key=lambda p: p[0]) if ok else None


def game_metrics(g):
    """One game's T-60 vs last-look numbers. Spread = fair home spread (negative: home favoured); total = fair total."""
    out = {}
    soft, sharp = g.get("soft") or [], g.get("sharp") or []
    for name, col in (("sp", 1), ("tot", 2)):
        s0, s1 = _at(soft, 60, 20, col), _last(soft, col)
        h0, h1 = _at(sharp, 60, 20, col), _last(sharp, col)
        if s0 and s1 and s0 is not s1:
            out[f"soft_{name}"] = (s0[col], s1[col])
        if h0 and h1 and h0 is not h1:
            out[f"sharp_{name}"] = (h0[col], h1[col])
        d0, d1 = _at(soft, 60, 20, 4 if name == "sp" else 5), _last(soft, 4 if name == "sp" else 5)
        if d0 and d1 and d0 is not d1:
            out[f"dk_{name}"] = (d0[4 if name == "sp" else 5], d1[4 if name == "sp" else 5])
    return out


def analyze(days):
    """Fold the per-game metrics of finished games into the report. days: {day: tape file}."""
    rows = []
    for day, f in days.items():
        for eid, g in (f.get("games") or {}).items():
            m = game_metrics(g)
            if m:
                rows.append({"day": day, "eid": eid, "home": g.get("home"), "away": g.get("away"), **m})
    rep = {"games": len(rows)}
    for name, steam_at, follow_at in (("sp", STEAM_SP, FOLLOW_GAP_SP), ("tot", STEAM_TOT, FOLLOW_GAP_TOT)):
        mv_soft = [abs(r[f"soft_{name}"][1] - r[f"soft_{name}"][0]) for r in rows if f"soft_{name}" in r]
        mv_sharp = [abs(r[f"sharp_{name}"][1] - r[f"sharp_{name}"][0]) for r in rows if f"sharp_{name}" in r]
        steam = [r for r in rows if f"soft_{name}" in r and abs(r[f"soft_{name}"][1] - r[f"soft_{name}"][0]) >= steam_at]
        # follow: an hour out the sharp books and DraftKings disagree by follow_at or more; did DraftKings close nearer?
        fol = []
        for r in rows:
            if f"sharp_{name}" in r and f"dk_{name}" in r:
                gap0 = r[f"sharp_{name}"][0] - r[f"dk_{name}"][0]
                if abs(gap0) >= follow_at:
                    gap1 = r[f"sharp_{name}"][1] - r[f"dk_{name}"][1]
                    toward = abs(gap1) < abs(gap0)
                    # points gained buying DraftKings' T-60 number on the sharp side: how far DraftKings' number moved that way
                    gained = (r[f"dk_{name}"][1] - r[f"dk_{name}"][0]) * (1 if gap0 > 0 else -1)
                    fol.append({"toward": toward, "gained": gained})
        rep[name] = {
            "late_move_soft": round(statistics.mean(mv_soft), 2) if mv_soft else None, "n_soft": len(mv_soft),
            "late_move_sharp": round(statistics.mean(mv_sharp), 2) if mv_sharp else None, "n_sharp": len(mv_sharp),
            "steam_games": len(steam), "steam_share": round(len(steam) / len(mv_soft), 3) if mv_soft else None,
            "follow_n": len(fol),
            "follow_rate": round(sum(1 for x in fol if x["toward"]) / len(fol), 3) if fol else None,
            "gain_pts": round(statistics.mean(x["gained"] for x in fol), 2) if fol else None}
    rep["recent"] = sorted(rows, key=lambda r: r["day"], reverse=True)[:12]
    return rep


def report(now=None):
    """Rebuild docs/data/tape.json from the stored tape and the historical late-move study. Free."""
    now = now or store.now()
    days = {}
    for p in sorted((config.DATA / DIR).glob("*.json"))[-KEEP_DAYS:] if (config.DATA / DIR).exists() else []:
        f = store.load(f"{DIR}/{p.name}", {}) or {}
        days[p.stem] = f
    for p in sorted((config.DATA / DIR).glob("*.json"))[:-KEEP_DAYS]:
        try:
            p.unlink()
        except OSError:
            pass
    live = analyze(days)
    hist = (store.load("latemove.json", {}) or {}).get("report")
    out = {"updated": store.iso(now), "live": live, "historical": hist, "days": sorted(days)[-7:],
           "boost": config.boost_on(), "verdict": verdict(live, hist)}
    store.save("tape.json", out, compact=True)
    return out


def verdict(live, hist):
    """Plain sentences for the dashboard."""
    out = []
    for label, r in (("Live tape", live), ("History", hist)):
        if not r or not r.get("games"):
            continue
        sp = r.get("sp") or {}
        if sp.get("follow_n"):
            out.append(f"{label}, {r['games']} games: when the sharp books were {FOLLOW_GAP_SP}+ pts from DraftKings an hour out ({sp['follow_n']} games), "
                       f"DraftKings closed closer to them {sp['follow_rate'] * 100:.0f}% of the time; buying its T-60 spread on the sharp side gained {sp['gain_pts']:+.2f} pts on average.")
        elif sp.get("late_move_soft") is not None:
            out.append(f"{label}, {r['games']} games: the spread moves {sp['late_move_soft']:.2f} pts on average in the last hour; "
                       f"{(sp.get('steam_share') or 0) * 100:.0f}% of games move {STEAM_SP}+.")
    if not out:
        out.append("The tape is filling: it needs a few game nights before it can say anything.")
    return out
