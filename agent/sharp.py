"""Sharp-book reference (Dec 2 2026). RESEARCH ONLY: Circa, Pinnacle, Novig, ProphetX, LowVig and BetOnline are read into their
own files and compared with DraftKings, Kalshi and the other books. Nothing here is bettable, ALLOWED_BOOKS is untouched, and
no bet decision reads these numbers. Credits come out of a separate ledger (SHARP_MONTHLY per cycle, SHARP_DAILY per ET day)
that the daily pacing already subtracts, like the Backtester's.

Files: sharp/<day>.json (snapshots per game: pre, close = last look before tip, live), sharp.json (today's view for the
dashboard), sharp_state.json (credit ledger + last look), sharp/probe.json (what the API actually returned)."""
import re
from datetime import timedelta

from . import config, store

NBA = "basketball_nba"
FLAG_WIN, FLAG_SP, FLAG_TOT = 0.03, 1.0, 1.5       # how far the sharp consensus must sit from DraftKings to flag


def dec(p):
    return 1 / p if p else None


def no_vig(a, b):
    """Two decimal prices -> fair probability of the first side."""
    if not a or not b or a <= 1 or b <= 1:
        return None
    pa, pb = 1 / a, 1 / b
    return pa / (pa + pb)


def nick(name):
    return re.sub(r"[^a-z]", "", (name or "").lower().split()[-1]) if name else ""


def parse_book(ev, bk):
    """One book's game lines for an Odds API event: win prob, spread (home point + cover prob), total (point + over prob)."""
    out = {}
    for m in bk.get("markets", []):
        o = m.get("outcomes", [])
        by = {x["name"]: x for x in o}
        if m["key"] == "h2h" and ev["home_team"] in by and ev["away_team"] in by:
            p = no_vig(by[ev["home_team"]]["price"], by[ev["away_team"]]["price"])
            if p:
                out["win"] = round(p, 4)
        elif m["key"] == "spreads" and ev["home_team"] in by and ev["away_team"] in by:
            h, a = by[ev["home_team"]], by[ev["away_team"]]
            p = no_vig(h["price"], a["price"])
            if p and h.get("point") is not None:
                out["sp"], out["sp_p"] = h["point"], round(p, 4)
        elif m["key"] == "totals" and "Over" in by and "Under" in by:
            p = no_vig(by["Over"]["price"], by["Under"]["price"])
            if p and by["Over"].get("point") is not None:
                out["tot"], out["tot_p"] = by["Over"]["point"], round(p, 4)
    return out


def fair_sp(b):
    """The spread at which the home side is a coin flip, from this book's line and its price lean."""
    return None if "sp" not in b else round(b["sp"] - (b["sp_p"] - 0.5) / config.SPREAD_K, 2)


def fair_tot(b):
    return None if "tot" not in b else round(b["tot"] + (b["tot_p"] - 0.5) / config.TOTAL_K, 2)


def consensus(books):
    """Weighted mean across the sharp books of win prob, fair spread and fair total."""
    out = {}
    for key, fn in (("win", lambda b: b.get("win")), ("sp", fair_sp), ("tot", fair_tot)):
        num = den = 0.0
        for k, b in books.items():
            v = fn(b)
            if v is not None:
                w = config.SHARP_WEIGHTS.get(k, 1.0)
                num += w * v
                den += w
        if den:
            out[key] = round(num / den, 3 if key == "win" else 2)
    out["n"] = sum(1 for b in books.values() if b)
    return out


def dk_book(ev, dk):
    """DraftKings in the same shape as parse_book, so the two compare directly."""
    out = {}
    h2h = {r["name"]: r for r in (dk or {}).get("h2h", [])}
    if ev["home_team"] in h2h and ev["away_team"] in h2h:
        p = no_vig(h2h[ev["home_team"]]["price"], h2h[ev["away_team"]]["price"])
        if p:
            out["win"] = round(p, 4)
    sp = {r["name"]: r for r in (dk or {}).get("spreads", [])}
    if ev["home_team"] in sp and ev["away_team"] in sp and sp[ev["home_team"]].get("point") is not None:
        p = no_vig(sp[ev["home_team"]]["price"], sp[ev["away_team"]]["price"])
        if p:
            out["sp"], out["sp_p"] = sp[ev["home_team"]]["point"], round(p, 4)
    t = {r["name"]: r for r in (dk or {}).get("totals", [])}
    if "Over" in t and "Under" in t and t["Over"].get("point") is not None:
        p = no_vig(t["Over"]["price"], t["Under"]["price"])
        if p:
            out["tot"], out["tot_p"] = t["Over"]["point"], round(p, 4)
    return out


def compare(cons, other):
    """Sharp consensus minus another book, in game terms. Positive win = sharps like the home side more. Negative sp =
    sharps make the home side a bigger favorite. Positive tot = sharps expect more points."""
    d = {}
    if "win" in cons and "win" in other:
        d["win"] = round(cons["win"] - other["win"], 3)
    a, b = cons.get("sp"), fair_sp(other)
    if a is not None and b is not None:
        d["sp"] = round(a - b, 2)
    a, b = cons.get("tot"), fair_tot(other)
    if a is not None and b is not None:
        d["tot"] = round(a - b, 2)
    return d


def flags(d, home, away):
    """Plain-language flags for a sharp-vs-DraftKings gap. The side named is the one the sharps prefer."""
    out = []
    if d.get("sp") is not None and abs(d["sp"]) >= FLAG_SP:
        side = home if d["sp"] < 0 else away
        out.append({"mkt": "spread", "side": side, "gap": abs(d["sp"]), "txt": f"Sharps make {side} {abs(d['sp']):.1f} pts better than DraftKings does"})
    if d.get("tot") is not None and abs(d["tot"]) >= FLAG_TOT:
        side = "Over" if d["tot"] > 0 else "Under"
        out.append({"mkt": "total", "side": side, "gap": abs(d["tot"]), "txt": f"Sharps lean {side} by {abs(d['tot']):.1f} pts vs DraftKings"})
    if d.get("win") is not None and abs(d["win"]) >= FLAG_WIN:
        side = home if d["win"] > 0 else away
        out.append({"mkt": "moneyline", "side": side, "gap": abs(d["win"]), "txt": f"Sharps give {side} {abs(d['win']) * 100:.1f} pts more win chance than DraftKings"})
    return out


def sharp_ev_at_dk(cons, dk_rows, home, away):
    """Sharp-consensus win chance x DraftKings' moneyline price - 1, for each side (research number, not a bet signal)."""
    h2h = {r["name"]: r for r in dk_rows or []}
    if "win" not in cons or home not in h2h or away not in h2h:
        return None
    return {"home": round(cons["win"] * h2h[home]["price"] - 1, 3), "away": round((1 - cons["win"]) * h2h[away]["price"] - 1, 3)}


# -- mapping + snapshots ----------------------------------------------------------------------------------------------
def espn_map(day):
    """Odds API event -> ESPN game id for the day, by team nickname (the two sides name teams differently)."""
    dk = store.load(f"dk/{day}.json", {}) or {}
    out = {}
    for eid, g in (dk.get("games") or {}).items():
        out[(nick(g.get("home_name")), nick(g.get("away_name")))] = (eid, g)
    return out


def snapshot_games(events, day, now):
    """Turn a sharp_odds reply into per-game snapshot rows."""
    board = {e["id"]: e for e in (store.load("board.json", {}) or {}).get("events", []) if e.get("sport") == NBA}
    emap = espn_map(day)
    rows = []
    for ev in events:
        books = {}
        for bk in ev.get("bookmakers", []):
            pb = parse_book(ev, bk)
            if pb:
                books[bk["key"]] = pb
        hit = emap.get((nick(ev["home_team"]), nick(ev["away_team"])))
        if not hit or not books:
            continue
        eid, g = hit
        start = store.parse(ev["commence_time"])
        live = now >= start
        cons = consensus(books)
        be = board.get(ev["id"]) or {}
        dk = dk_book(ev, be.get("dk"))
        snap = {"t": store.iso(now), "books": books, "cons": cons, "dk": dk, "live": live}
        snap["vs_dk"] = compare(cons, dk) if dk else {}
        rows.append((eid, {"home": g.get("home"), "away": g.get("away"), "home_name": ev["home_team"], "away_name": ev["away_team"],
                           "start": ev["commence_time"], "ev_id": ev["id"]}, snap, be.get("dk"), live))
    return rows


def kalshi_book(day, eid):
    k = (store.load(f"kalshi/{day}.json", {}) or {}).get("games", {}).get(eid) or {}
    pre = k.get("pre") or {}
    out = {}
    if pre.get("win") is not None:
        out["win"] = pre["win"]
    return out, pre


def record(day, rows, now):
    """Fold snapshots into sharp/<day>.json: pre = first look, close = last look before tip, live = every live look (kept to 40)."""
    path = f"sharp/{day}.json"
    (config.DATA / "sharp").mkdir(parents=True, exist_ok=True)
    f = store.load(path, {}) or {}
    f.setdefault("date", day)
    games = f.setdefault("games", {})
    for eid, meta, snap, dk_rows, live in rows:
        g = games.setdefault(eid, {**meta, "pre": None, "close": None, "live": []})
        g.update(meta)
        kb, kpre = kalshi_book(day, eid)
        if kb:
            snap["kalshi"] = {**kb, "sp": kpre.get("sp"), "tot": kpre.get("tot")}
            snap["vs_kalshi"] = {"win": round(snap["cons"]["win"] - kb["win"], 3)} if "win" in snap["cons"] else {}
        if live:
            g["live"] = (g["live"] + [{k: snap[k] for k in ("t", "books", "cons", "dk", "vs_dk") if k in snap}])[-40:]
        else:
            g["pre"] = g["pre"] or snap
            g["close"] = snap                                   # overwritten until the game starts: the last look is the close
        g["flags"] = flags(snap.get("vs_dk") or {}, meta["home"], meta["away"]) if not live else g.get("flags", [])
        g["ev"] = sharp_ev_at_dk(snap["cons"], (dk_rows or {}).get("h2h"), meta["home_name"], meta["away_name"])
    f["updated"] = store.iso(now)
    store.save(path, f, compact=True)
    return f


def view(day, f):
    """docs/data/sharp.json: just what the dashboard needs for today."""
    games = {}
    try:
        from . import overseer
        hold = overseer.held("sharp")                   # the Overseer holds the flags while this feed's data looks wrong
    except Exception:
        hold = False
    for eid, g in (f.get("games") or {}).items():
        last = g["live"][-1] if g.get("live") else (g.get("close") or {})
        games[eid] = {"home": g["home"], "away": g["away"], "start": g["start"], "t": last.get("t"),
                      "cons": last.get("cons"), "dk": last.get("dk"), "vs_dk": last.get("vs_dk"), "flags": [] if hold else g.get("flags", []), "held": hold,
                      "ev": g.get("ev"), "live": bool(g.get("live")), "kalshi": (g.get("close") or g.get("pre") or {}).get("kalshi"),
                      "books": {k: {"win": v.get("win"), "sp": v.get("sp"), "tot": v.get("tot"), "fsp": fair_sp(v), "ftot": fair_tot(v)}
                                for k, v in (last.get("books") or {}).items()},
                      "open": {k: g["pre"]["cons"].get(k) for k in ("win", "sp", "tot")} if g.get("pre") else None,
                      "close": {k: g["close"]["cons"].get(k) for k in ("win", "sp", "tot")} if g.get("close") else None}
    return {"date": day, "updated": f.get("updated"), "names": config.SHARP_NAMES, "games": games}


# -- scheduling ---------------------------------------------------------------------------------------------------------
def due(now, last_ts, games):
    """Look often enough to catch the close and the live moves, rarely enough that the daily allotment lasts.
    games: [{"start": datetime, "state": "pre"|"in"|"post"}]. Returns the reason string or None."""
    gap = (now - store.parse(last_ts)).total_seconds() / 60 if last_ts else 9999
    live = any(g["state"] == "in" for g in games)
    pre = [g["start"] for g in games if g["state"] == "pre"]
    boost = config.boost_on()                                 # Dec 17: the 100,000-credit window records a sharp series into the tape
    soon = any(timedelta(0) <= s - now <= timedelta(minutes=240 if boost else 75) for s in pre)
    if live and gap >= (12 if boost else 25):
        return "live"
    if soon and gap >= (7 if boost else 12):
        return "close"
    if pre and gap >= (60 if boost else 180):
        return "pre"
    return None


def run_snapshot(client, budget, day, now, reason):
    events = client.sharp_odds(NBA)
    rows = snapshot_games(events, day, now)
    f = record(day, rows, now)
    store.save("sharp.json", view(day, f), compact=True)
    try:                                                          # the movement tape (agent/tape.py): research only, free
        from . import tape
        tape.sharp_snap(rows, now)
        tape.report(now)
    except Exception as e:
        print(f"[tape] failed: {e}")
    return len(rows)


def bump_ledger(budget, day, now):
    """Write this run's credits into the sharp ledger (cycle total + ET day)."""
    from .odds import cycle_bounds
    cyc = cycle_bounds()[0].strftime("%Y-%m-%d")
    led = store.load("sharp_state.json", {}) or {}
    led.setdefault("credits", {})[cyc] = budget.sh_before + budget.spent_this_run
    days = led.setdefault("days", {})
    days[day] = budget.sh_day_before + budget.spent_this_run
    led["days"] = dict(sorted(days.items())[-14:])
    led["cap"], led["daily_cap"] = config.sharp_monthly(), config.sharp_daily()
    return led


def probe(client):
    """One cheap look at what the API really returns for the six books: lines (3 credits) + one props market (1)."""
    now = store.now()
    rep = {"at": store.iso(now), "books_asked": list(config.SHARP_BOOKS)}
    ev = client.sharp_odds(NBA)
    rep["events"] = len(ev)
    seen, mk = {}, {}
    for e in ev:
        for bk in e.get("bookmakers", []):
            seen[bk["key"]] = seen.get(bk["key"], 0) + 1
            for m in bk.get("markets", []):
                mk.setdefault(bk["key"], set()).add(m["key"])
    rep["games_by_book"] = seen
    rep["markets_by_book"] = {k: sorted(v) for k, v in mk.items()}
    rep["live_events"] = sum(1 for e in ev if store.parse(e["commence_time"]) <= now)
    rep["missing"] = [b for b in config.SHARP_BOOKS if b not in seen]
    props = {}
    if ev:
        try:
            pe = client.sharp_event_odds(NBA, ev[0]["id"], ["player_points"])
            for bk in pe.get("bookmakers", []):
                props[bk["key"]] = sum(len(m.get("outcomes", [])) for m in bk.get("markets", []))
        except Exception as ex:
            props["error"] = str(ex)[:120]
    rep["props_player_points_outcomes_by_book"] = props
    return rep
