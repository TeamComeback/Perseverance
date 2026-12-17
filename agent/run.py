"""Entry point.  python -m agent.run cycle | nightly | manual-issue"""
import json
import os
import re
import sys
from datetime import timedelta

from . import book as bk
from . import citynow
from . import brain, config, market, store
from . import props as nba_props
from . import saved
from .odds import Budget, OddsClient, OutOfBudget


def load_all():
    state = store.load("state.json", None) or brain.new_state()
    for k, v in config.DEFAULT_PARAMS.items():
        state["params"].setdefault(k, v)
    for k in config.PLAYBOOKS:
        state["arms"].setdefault(k, brain._blank())
    for k, a in state["arms"].items():
        a["clv_gate"] = k in config.CLV_GATED
    ask = config.END_RUNS.get(state["book"]["run"])
    if ask and not state["book"].get("wind_down"):
        bk.request_end(state["book"], ask)
        brain.note(state, "race", f"Run #{state['book']['run']} is winding down: no new bets, open bets settle, then run "
                                  f"#{state['book']['run'] + 1} starts at ${config.START_BANKROLL:.0f}.")
    manual = store.load("manual.json", None) or {"book": bk.new_book("Your book")}
    try:                                    # Backtester: closing prices bought from historical odds for past bets
        from . import backtest
        n = backtest.merge_backfill([state["book"], manual["book"]], state)
        if n:
            brain.note(state, "research", f"Backtester: {n} past bet(s) got their closing price from historical odds.")
    except Exception as e:
        print(f"[backtest] merge failed: {e}")
    return state, manual


def save_all(state, manual, budget=None):
    state["updated"] = store.iso(store.now())
    try:                                    # agent team: shadow calls on open bets (Newsroom, Skeptic)
        from . import agents
        agents.tag(state)
    except Exception as e:
        print(f"[agents] tagging failed: {e}")
    state["stats"] = bk.record_stats(state["book"])
    state["weights"] = {k: round(brain.arm_weight(v), 3) for k, v in state["arms"].items()}
    state["paused"] = [k for k, v in state["arms"].items() if brain.benched(v)]
    state["scorecard"] = bk.playbook_scorecard(state["book"], state["paused"])
    manual["updated"] = state["updated"]
    manual["stats"] = bk.record_stats(manual["book"])
    store.save("state.json", state)
    store.save("manual.json", manual)
    if budget:
        budget.save()
    try:                                    # agent team scorecard (Model > Health)
        from . import agents
        agents.scorecard(state, budget)
    except Exception as e:
        print(f"[agents] scorecard failed: {e}")


def history_point(state, manual):
    h = store.load("history.json", [])
    h.append({"ts": store.iso(store.now()), "a": bk.equity(state["book"]),
              "m": bk.equity(manual["book"]), "run": state["book"]["run"]})
    store.save("history.json", h[-3000:])


def signed(v):
    return f"{'+' if v > 0 else '-' if v < 0 else ''}${abs(v):.2f}"


def describe(bet):
    l = bet["legs"][0]
    if len(bet["legs"]) > 1:
        return f"{len(bet['legs'])}-leg parlay @ {market.to_american(bet['dec']):+d}"
    pt = "" if l.get("point") is None else (f" {l['point']:+g}" if l["market"] == "spreads" else f" {l['point']:g}")
    team = f"{l['team']} team total " if l.get("team") else ""
    return f"{team}{l['outcome']}{pt} @ {market.to_american(l['price']):+d} ({config.BOOK_NAMES.get(l.get('book'), l.get('book') or 'manual')})"


def recaps(state, manual, fresh=(), limit=10):
    """Game stories for settled bets (free ESPN play-by-play). New results first, then a few older
    results that don't have one yet."""
    from . import recap
    todo = list(fresh)
    for bkobj in (state["book"], manual["book"]):
        for b in reversed(bkobj["bets"]):
            rcs = (b.get("review") or {}).get("recaps")
            need = not rcs or any(x and x.get("kind") == "basketball" and not x.get("leg") and not x.get("error") for x in rcs)
            if b["status"] in ("won", "lost", "push") and need \
                    and not b.get("recap_tried", 0) >= 3 and b not in todo:
                todo.append(b)
    n = 0
    for b in todo[:limit]:
        try:
            if recap.attach(b):
                n += 1
            else:
                b["recap_tried"] = b.get("recap_tried", 0) + 1
        except Exception as e:
            b["recap_tried"] = b.get("recap_tried", 0) + 1
            print(f"[recap] {b['id']} failed: {e}")
    return n


def _pt(p):
    return "" if p is None else ("%g" % p)


def save_closes(events):
    """The consensus fair price on every line, refreshed each scan until tip-off. The last one before the
    game is the closing line your logged bets are measured against (CLV)."""
    from datetime import timedelta
    cl = store.load("closes.json", {})
    now = store.now()
    for ev in events:
        if store.parse(ev["commence_time"]) <= now:
            continue
        o = {}
        for line in market.analyse_event(ev):
            for x in line["outcomes"]:
                o[f"{line['market']}|{x['name']}|{_pt(x['point'])}"] = round(x["all_fair"], 4)
        if o:
            cl[ev["id"]] = {"commence": ev["commence_time"], "at": store.iso(now), "o": o}
    cut = now - timedelta(days=10)
    cl = {k: v for k, v in cl.items() if store.parse(v["commence"]) > cut}
    store.save("closes.json", cl, compact=True)


def grade(state, manual, client):
    citynow.mark("settle", "Grading finished bets against the final scores")
    try:
        from . import lines as linedb
        ldb = linedb.load()
        if linedb.grade(ldb):
            store.save(linedb.FILE, ldb, compact=True)
    except Exception as e:
        brain.note(state, "error", f"Line history grading failed: {e}")
    try:
        from . import dk
        dk.grade()
    except Exception as e:
        brain.note(state, "error", f"DraftKings grading failed: {e}")
    try:
        from . import kalshi
        kalshi.grade()
    except Exception as e:
        brain.note(state, "error", f"Kalshi grading failed: {e}")
    try:
        from . import ourbook
        ourbook.grade()
        ourbook.prune()
    except Exception as e:
        brain.note(state, "error", f"Our Book grading failed: {e}")
    try:
        from . import sostrack
        sostrack.grade()
    except Exception as e:
        brain.note(state, "error", f"Schedule tracking grade failed: {e}")
    try:
        from . import simtrack
        sdb = simtrack.load()
        if simtrack.grade(sdb):
            store.save(simtrack.FILE, sdb, compact=True)
    except Exception as e:
        brain.note(state, "error", f"Sim grading failed: {e}")
    try:
        from . import track
        tdb = track.load()
        if track.grade(tdb):
            store.save(track.FILE, tdb, compact=True)
    except Exception as e:
        brain.note(state, "error", f"Track record grading failed: {e}")
    settled = []
    try:
        done = nba_props.grade(state["book"])
        settled += done
        brain.learn_from(state, done)
        for b in done:
            brain.note(state, "result", f"{b['status'].upper()} {signed(b['profit'])}: {describe(b)} — {b['review']['headline']}"
                       + (f" [{', '.join(b['review']['tags'])}]" if b["review"].get("tags") else ""))
        mdone = nba_props.grade(manual["book"])
        settled += mdone
        for b in mdone:
            if b.get("issue"):
                store.gh_comment(b["issue"], f"**{b['status'].upper()}** {signed(b['profit'])}. "
                                 f"Your bankroll: ${bk.equity(manual['book']):.2f}")
                store.gh_close(b["issue"])
    except Exception as e:
        brain.note(state, "error", f"Prop grading failed: {e}")
    sports = bk.due_sports([state["book"], manual["book"]])
    for sport in sorted(sports):
        try:
            games = client.scores(sport)
        except OutOfBudget:
            brain.note(state, "budget", f"Held off grading {sport}: credits are at the reserve floor.")
            break
        except Exception as e:
            brain.note(state, "error", f"Scores for {sport} failed: {e}")
            continue
        done = bk.apply_scores(state["book"], sport, games)
        settled += done
        brain.learn_from(state, done)
        for b in done:
            brain.note(state, "result", f"{b['status'].upper()} {signed(b['profit'])}: {describe(b)} — {b['review']['headline']}"
                       + (f" [{', '.join(b['review']['tags'])}]" if b["review"].get("tags") else ""))
        mdone = bk.apply_scores(manual["book"], sport, games)
        settled += mdone
        for b in mdone:
            if b.get("issue"):
                store.gh_comment(b["issue"], f"**{b['status'].upper()}** {signed(b['profit'])}. "
                                 f"Your bankroll: ${bk.equity(manual['book']):.2f}")
                store.gh_close(b["issue"])
    try:
        recaps(state, manual, settled)
    except Exception as e:
        brain.note(state, "error", f"Game recaps failed: {e}")
    try:
        saved.grade()
    except Exception as e:
        brain.note(state, "error", f"Saved-prop grading failed: {e}")
    for name, bkobj in (("Perseverance", state["book"]), ("Your book", manual["book"])):
        r = bk.check_race(bkobj, name)
        if r:
            brain.note(state, "race", f"{name} run #{r['run']} {r['result'].upper()} at ${r['final']:.2f} "
                                      f"(peak ${r['peak']:.2f}, {r['bets']} bets). "
                                      + ("New run started from $100; lessons carry over." if config.AUTO_RESTART else ""))


def _scan(state, manual, client, budget, want=None):
    """Buy boards for the sports worth the credits now, bet what clears the bar, keep the board and closing lines.
    want(sport) -> False (skip), True (scan if the allowance allows) or "close" (closing line: essential)."""
    events, scanned = [], []
    for score, sport, n in brain.pick_sports(state, client, budget, want=want):
        cost = len(config.markets_for(sport).split(","))
        essential = bool(want) and want(sport) == "close"
        if config.thin_other(sport, essential):          # Dec 17 split: non-NBA boards every other run
            continue
        if not budget.can(cost, essential):
            continue
        try:
            evs = client.odds(sport)
        except OutOfBudget:
            break
        except Exception as e:
            brain.note(state, "error", f"Odds for {sport} failed: {e}")
            continue
        events += evs
        scanned.append(f"{sport} ({len(evs)})")
        state["sports"].setdefault(sport, {})["last_scanned"] = store.iso(store.now())

    try:                                                        # the movement tape records every NBA board scan (research only)
        from . import tape
        tape.soft_scan([e for e in events if e.get("sport_key") == "basketball_nba"])
    except Exception as e:
        print(f"[tape] soft scan failed: {e}")
    market.closing_update(bk.open_bets(state["book"]) + bk.open_bets(manual["book"]), events)
    citynow.mark("trader", f"Reading {len(events)} games for bets that clear the bar", quiet=not events)
    placed = brain.bet_on_board(state, events) if events else []
    citynow.mark("bookkeeper", f"Placed {len(placed)} paper bets; updating the books" if placed else "Nothing cleared the bar; updating the books", quiet=not placed)
    brain.drought(state, scanned, placed)

    if events:
        board = store.load("board.json", {"events": []})
        fresh = market.board_summary(events)
        fresh_sports = {e["sport_key"] for e in events}
        keep = [e for e in board.get("events", [])
                if e["sport"] not in fresh_sports and market.window_ok({"commence_time": e["commence"]})]
        store.save("board.json", {"updated": store.iso(store.now()),
                                  "events": sorted(fresh + keep, key=lambda e: e["commence"])})
        save_closes(events)
    return events, scanned, placed


def cycle():
    budget = Budget()
    client = OddsClient(budget)
    state, manual = load_all()
    try:
        client.sports()                      # free: refreshes the credit count
    except Exception as e:
        brain.note(state, "error", f"Odds API unreachable: {e}")
        save_all(state, manual, budget)
        return
    budget.start_run()                       # this run's share of the remaining credits

    grade(state, manual, client)
    brain.adapt(state)
    citynow.mark("buyer", "Choosing which boards are worth the credits and buying the odds")
    events, scanned, placed = _scan(state, manual, client, budget)

    eq = bk.equity(state["book"])
    if scanned:
        brain.note(state, "scan", f"Scanned {', '.join(scanned)} for {budget.spent_this_run} credits. "
                   + (f"Placed {len(placed)}: " + "; ".join(describe(b) for b in placed) if placed
                      else "Nothing cleared the bar.") + f" Equity ${eq:.2f}.")
    elif budget.locked():
        brain.note(state, "budget", "No scan: the odds secret still holds the old free key, whose credits belong to the "
                                    "2H-Comeback bot now. Waiting for the paid key.")
    else:
        brain.note(state, "scan", f"No scan this run (allowance {budget.allowance} credits, "
                                  f"{budget.b.get('remaining')} left this cycle).")
    history_point(state, manual)
    save_all(state, manual, budget)
    print(state["journal"][-1]["text"])


def _mins_to(ts, now):
    return (store.parse(ts) - now).total_seconds() / 60


def scout_run(games):
    """Scout + Closer (every 15 minutes from the outside timer). NBA boards every run in the last few hours before
    the first tip, every other board at most hourly; any sport with an open bet about to tip gets a closing-line
    scan, and open player props about to tip get their closing price bought too. Paced by the day's budget."""
    budget = Budget()
    client = OddsClient(budget)
    state, manual = load_all()
    try:
        client.sports()
    except Exception as e:
        print(f"[scout] Odds API unreachable: {e}")
        return
    if budget.locked():
        print("[scout] the odds secret still holds the old free key (2H-Comeback's now): nothing bought")
        budget.save()
        return
    budget.start_run(job="scan")
    now = store.now()
    nba_pre = [g for g in games if g["state"] == "pre"]
    first = min((store.parse(g["start"]) for g in nba_pre), default=None)
    nba_hot = first is not None and (first - now).total_seconds() / 3600 <= config.SCOUT_PRE_H
    legs = [l for b in bk.open_bets(state["book"]) + bk.open_bets(manual["book"]) for l in b["legs"]
            if l.get("result") is None and l.get("commence") and 0 < _mins_to(l["commence"], now) <= config.CLOSER_MIN]
    closing = {l["sport"] for l in legs if not str(l.get("market", "")).startswith("player_")}

    def want(sport):
        last = state["sports"].get(sport, {}).get("last_scanned")
        mins = (now - store.parse(last)).total_seconds() / 60 if last else 1e9
        if sport in closing and mins >= 8:
            return "close"
        if sport == "basketball_nba" and nba_hot:
            return mins >= 10
        return mins >= config.SCOUT_EVERY_MIN

    events, scanned, placed = _scan(state, manual, client, budget, want=want)
    if scanned:
        citynow.mark("scout", f"Scout bought {', '.join(s.split(' (')[0].split('_')[-1].upper() for s in scanned)} "
                              f"for {budget.spent_this_run} credits" + (f", placed {len(placed)} bet(s)" if placed else ""))
    else:
        citynow.mark("scout", "Scout: no board due this run", quiet=True)
    budget.job = "closer"
    closed = 0
    try:
        closed = nba_props.close_props(state, manual, client, budget, [l for l in legs if str(l.get("market", "")).startswith("player_")])
    except Exception as e:
        print(f"[closer] prop closing lines failed: {e}")
    if closing or closed:
        citynow.mark("closer", f"Closing prices for {len(closing)} board(s) and {closed} prop(s) about to tip")
    msg = (f"Scout: {', '.join(scanned) or 'nothing due'} for {budget.spent_this_run} credits"
           + (f"; closing lines for {', '.join(sorted(closing))}" if closing else "")
           + (f"; {closed} prop closing price(s)" if closed else ""))
    print("[scout] " + msg)
    if placed:
        brain.note(state, "scan", msg + f". Placed {len(placed)}: " + "; ".join(describe(b) for b in placed)
                   + f". Equity ${bk.equity(state['book']):.2f}.")
        history_point(state, manual)
    save_all(state, manual, budget)


def prop_waves_due(games, now):
    """Prop Pricer (Dec 15 2026): buy prices only when they can have changed, once per game per reason.
      day     10am and 1pm ET: every game still to play.
      inj     30-50 min before a game's own tip: after the final injury report (out 45-60 min before tip).
      late    15-30 min before its own tip: the sharp money has come in; the last look before tip. Covers `inj` if that was missed.
    Replaces the old "1h before the next tip" wave, which re-bought every game still to play each time a game tipped.
    Returns {"slot": hour or None, "only": set of ESPN game ids or None for all, "look": "day" | "inj" | "late"} or None."""
    from . import research
    et = now.astimezone(nd_et())
    h = et.hour + et.minute / 60
    pre = [g for g in games if g["state"] == "pre" and store.parse(g["start"]) > now + timedelta(minutes=config.PROP_LATE_WINDOW[0])]
    if not pre:
        return None
    ran = store.load("props_ran.json", {}) or {}
    same = ran.get("date") == research.et_today().isoformat()
    done = ran.get("slots", []) if same else []
    per = (ran.get("games") or {}) if same else {}
    due = [x for x in config.PROP_REFRESH_ET if x <= h < x + 2.5 and x not in done]
    if due:
        return {"slot": max(due), "only": None, "look": "day"}
    ids, looks = set(), set()
    ilo, ihi = config.PROP_INJ_WINDOW
    llo, lhi = config.PROP_LATE_WINDOW
    for g in pre:
        mins = (store.parse(g["start"]) - now).total_seconds() / 60
        st = per.get(g["espn_id"]) or {}
        elo, ehi = config.PROP_EARLY_WINDOW
        if config.boost_on() and elo <= mins <= ehi and "early" not in st:
            ids.add(g["espn_id"]); looks.add("early")           # boost window: 70-100 min out, before the injury report
        elif ilo < mins <= ihi and "inj" not in st:
            ids.add(g["espn_id"]); looks.add("inj")
        elif llo <= mins <= lhi and "late" not in st:
            ids.add(g["espn_id"]); looks.add("late")
    return {"slot": None, "only": ids, "look": "+".join(sorted(looks))} if ids else None


SIM_REASON = None      # why the next sims run (shown in the dashboard's run log)


def run_sims():
    """Simulate every game on the slate 10,000 times (tools/sim_all.js, the dashboard's own engine)."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        print("[sims] node not found; skipping")
        return
    citynow.mark("foreman", "Simulating every game on the slate 10,000 times" + (f" ({SIM_REASON})" if SIM_REASON else ""))
    try:
        r = subprocess.run(["node", str(config.ROOT / "tools" / "sim_all.js")], capture_output=True, text=True, timeout=900,
                           env={**os.environ, "PERSEVERANCE_DATA": str(config.DATA), "SIM_REASON": SIM_REASON or os.environ.get("SIM_REASON", "scheduled refresh")})
        print(r.stdout[-2000:], r.stderr[-2000:])
        try:                                   # strength vs weakness: log tonight's gold/red per prop, grade past days (tracked only)
            r2 = subprocess.run(["node", str(config.ROOT / "tools" / "svw_log.js")], capture_output=True, text=True, timeout=120,
                                env={**os.environ, "PERSEVERANCE_DATA": str(config.DATA)})
            print(r2.stdout[-400:], r2.stderr[-400:])
        except Exception as e:
            print(f"[svw] failed: {e}")
        try:                                   # the game behind the game: schedule/streak/standings spots, measured 4 ways (tracked only)
            from . import spots
            spots.run()
        except Exception as e:
            print(f"[spots] failed: {e}")
        try:                                   # form ladder study: L5-L20 shapes vs DraftKings closing lines (tracked only)
            from . import form
            form.run()
        except Exception as e:
            print(f"[form] failed: {e}")
        citynow.mark("editor", "Re-ranked the board from the new simulations")
        citynow.mark("picker", "Rechecked Best Bets against the new numbers")
        citynow.mark("setter", "Set our own lines from the simulations")
    except Exception as e:
        print(f"[sims] failed: {e}")


def live_run():
    """Every 15 minutes during games (free): DraftKings' live line, score and clock, then the sim from there.
    Also watches the injury report for games that haven't tipped yet (late West Coast games)."""
    from . import dk
    injwatch_run()
    citynow.mark("dk", "Taking DraftKings' live lines, scores and game clocks")
    try:
        days = dk.live_snapshot()
        print(f"[live] snapshots for {days or 'no games in progress'}")
    except Exception as e:
        print(f"[live] snapshot failed: {e}")
        return
    if days:
        import shutil, subprocess
        if shutil.which("node"):
            citynow.mark("liveop", "Re-running the simulations from the live score and clock")
            r = subprocess.run(["node", str(config.ROOT / "tools" / "live_sim.js")], capture_output=True, text=True, timeout=600,
                               env={**os.environ, "PERSEVERANCE_DATA": str(config.DATA), "SIM_REASON": SIM_REASON or os.environ.get("SIM_REASON", "scheduled refresh")})
            print(r.stdout[-1500:], r.stderr[-1500:])
        orion_run()


def orion_run():
    """Orion, the live-props agent: ticks every couple of minutes for most of this run while games are live (the
    Overseer sets the cadence and the credits). Free except DraftKings live checks inside its allowance."""
    try:
        from . import orion
        citynow.mark("orion", "Orion: repricing every live prop against Kalshi and DraftKings")
        budget = Budget()
        budget.start_run(job="orion")
        orion.run_live(OddsClient(budget), budget, log=print)
        budget.save()
    except Exception as e:
        print(f"[orion] failed: {type(e).__name__}: {e}")


def injwatch_run(and_live=False):
    """Every 20-30 minutes in the afternoon and evening (free): if a rotation player's status flips (ruled out,
    or cleared to play) before tip-off, alert and re-price the whole slate right away instead of waiting
    for the next scheduled refresh."""
    from . import research, alerts
    citynow.mark("doctor", "Checking the injury report for status changes", quiet=True)
    try:
        ch = research.injury_watch()
    except Exception as e:
        print(f"[injwatch] failed: {e}")
        return False
    if not ch:
        print("[injwatch] no status changes")
        return False
    txt = [(f"inj|{pid}|{new}", f"{name} ({team}) now {new.lower()} (was {old.lower()}), {mins:.0f} projected min. Projections and sims re-priced.")
           for pid, name, team, old, new, mins in ch]
    print("[injwatch] " + "; ".join(t for _, t in txt))
    citynow.mark("messenger", f"Sending the injury alert: {len(ch)} status change" + ("s" if len(ch) != 1 else ""))
    try:
        alerts.send(txt, title="Injury news")
    except Exception as e:
        print(f"[injwatch] alert failed: {e}")
    global SIM_REASON
    SIM_REASON = "injury news: " + "; ".join(f"{name} {new.lower()}" for pid, name, team, old, new, mins in ch)[:160]
    research_run()
    return True


def line_moves(log=print):
    """Free: compare DraftKings' current pregame line (ESPN) for each game still to tip with the line the last sims used.
    Returns a list of 'BOS@TOR total 223.5 → 225' for any spread moved 1+ point or total moved 1.5+."""
    from . import espn_odds as eo
    citynow.mark("historian", "Comparing DraftKings' lines now with the ones the last simulations used", quiet=True)
    sims = store.load("sims.json", None) or {}
    pj = store.load("players.json", None) or {}
    if sims.get("date") != pj.get("date"):
        return []
    out = []
    watch = store.load("line_watch.json", {}) or {}
    if watch.get("date") != pj.get("date"):
        watch = {"date": pj.get("date"), "games": {}}
    for g in pj.get("games") or []:
        if g.get("state") != "pre":
            continue
        sv = ((sims.get("games") or {}).get(g["espn_id"]) or {}).get("vegas") or {}
        try:
            o = eo.game_odds(g["espn_id"])
        except Exception:
            continue
        cur = (o or {}).get("current") or {}
        # hold rule: DraftKings flips a line back and forth (TOR@PHI went -6.5/-7.5 five times on Nov 12, each one a
        # re-sim); a move only counts once the new number has shown on two checks in a row
        prev = watch["games"].get(g["espn_id"]) or {}
        watch["games"][g["espn_id"]] = {"sp": cur.get("sp"), "tot": cur.get("tot")}
        if prev.get("sp") != cur.get("sp") or prev.get("tot") != cur.get("tot"):
            continue
        if sv.get("spread_home") is not None and cur.get("sp") is not None and abs(cur["sp"] - sv["spread_home"]) >= 1:
            out.append(f"{g['away']}@{g['home']} spread {sv['spread_home']:+g} → {cur['sp']:+g}")
        if sv.get("total") and cur.get("tot") and abs(cur["tot"] - sv["total"]) >= 1.5:
            out.append(f"{g['away']}@{g['home']} total {sv['total']:g} → {cur['tot']:g}")
    store.save("line_watch.json", watch, compact=True)
    return out


def edgelab_run(state):
    """Edge Lab (points props + Kalshi trial): reads files the agent already saves, spends no credits, never bets."""
    try:
        citynow.mark("edgelab", "Testing points-prop rules against the market's prices", quiet=True)
        from . import edgelab
        edgelab.run()
    except Exception as e:
        brain.note(state, "error", f"Edge Lab failed: {e}")


def patterns_run(state, why="research", only_if_stale=False):
    """Patterns (named game and prop trends): reads files the agent already saves, spends no credits, never bets.
    GitHub's own schedule for patterns.yml ran hours late or not at all (Dec 2-7), so the outside timer's runs keep it
    current too. only_if_stale: skip when the Patterns file is already today's and under 3 hours old."""
    try:
        from . import research
        today = research.et_today().isoformat()
        cur = store.load("patterns/patterns.json", None) or {}
        if only_if_stale:
            age_h = (store.now() - store.parse(cur["updated"])).total_seconds() / 3600 if cur.get("updated") else 99
            if cur.get("day") == today and age_h < 3:
                return
        from patterns import run as _pr
        _pr.run("daily", day=today)
        print(f"[patterns] refreshed for {today} ({why})")
    except Exception as e:
        if state is not None:
            brain.note(state, "error", f"Patterns failed: {e}")
        print(f"[patterns] failed: {e}")


def patterns_new_day():
    """Any run: once research has produced today's slate and Patterns still shows an earlier day, bring it up to today."""
    try:
        from . import research
        today = research.et_today().isoformat()
        pj = store.load("players.json", None) or {}
        cur = store.load("patterns/patterns.json", None) or {}
        if pj.get("date") == today and cur.get("day") != today:
            patterns_run(None, why="new day")       # no agent state is loaded or saved here: a failure is only printed (the Overseer reads it)
    except Exception as e:
        print(f"[patterns] new-day check failed: {e}")


def simtop_run(state):
    """Sim top 5 (research only): ranks tonight's props by what the sims say vs DraftKings' price, grades earlier days."""
    try:
        citynow.mark("simtop", "Ranking tonight's props by what the sims say vs the price", quiet=True)
        from . import simtop
        simtop.run()
    except Exception as e:
        brain.note(state, "error", f"Sim top 5 failed: {e}")


def carpet_run(state):
    """Carpet Bombs (shadow test of ladder plays): flags ladders from the sims and Kalshi's rung prices, grades earlier days. Paper only, no credits."""
    try:
        citynow.mark("carpet", "Looking for ladder plays where the sim and the rung prices disagree", quiet=True)
        from . import carpet
        carpet.run()
    except Exception as e:
        brain.note(state, "error", f"Carpet Bombs failed: {e}")


def matchtop_run(state):
    """Matchup top 5 (research only): the softest and toughest defense-vs-position spots tonight at -120 or better; grades earlier days."""
    try:
        citynow.mark("matchtop", "Ranking tonight's softest and toughest matchups at a fair price", quiet=True)
        from . import matchtop
        matchtop.run()
    except Exception as e:
        brain.note(state, "error", f"Matchup top 5 failed: {e}")


def research_run():
    """Free daily refresh (morning and late afternoon): box scores, lineups, projections, trends."""
    from . import research
    state, manual = load_all()
    citynow.mark("research", "Gathering box scores, lineups, injuries and trends")
    try:
        ctx = research.context()
        citynow.mark("matchup", f"Projecting {len(ctx['entries'])} players across {len(ctx['games'])} games")
        research.write_all(ctx)
        try:
            citynow.mark("team", "Rating the teams")
            from . import team_model
            team_model.build(log=lambda m: None)                       # ratings only; the backtest runs nightly
        except Exception as e:
            print(f"[team] {e}")
        nba_props.write_board(ctx, {}, [], {}, [])
        brain.note(state, "research", f"Research refresh for {ctx['day']:%a %b %-d}: {len(ctx['games'])} games, "
                                      f"{len(ctx['entries'])} players projected, lineups for {len(ctx['rw_games'])} games.")
    except Exception as e:
        import traceback; traceback.print_exc()
        brain.note(state, "error", f"Research refresh failed: {e}")
    try:
        citynow.mark("clerk", "Grading the Chairman's saved plays")
        saved.grade()
        recaps(state, manual, limit=6)
    except Exception as e:
        print(f"[research] extras failed: {e}")
    edgelab_run(state)                      # locks today's paper picks from rules past the first stage (local files, no credits)
    patterns_run(state, why="research")     # named game and prop trends against today's slate (local files, no credits)
    run_sims()
    simtop_run(state)                       # after the sims: today's top 5 props from them (local files, no credits)
    carpet_run(state)                       # ladder plays from the same sims and Kalshi's rung prices (shadow test, local files, no credits)
    matchtop_run(state)                     # softest and toughest matchup picks at -120 or better (local files, no credits)
    save_all(state, manual)
    print(state["journal"][-1]["text"])


def props_run(backup=False, slot=None, only=None, look=None):
    """Afternoon NBA matchup run (about 2pm ET in winter). The backup run an hour later
    only does anything if the first one didn't happen (GitHub sometimes delays or drops scheduled runs)."""
    from . import research
    today = research.et_today().isoformat()
    if backup:
        pz = store.load("props.json", {})
        if pz.get("priced_date") == today or (store.load("props_ran.json", {}) or {}).get("date") == today:
            print("props already ran today; backup run skipped")
            return
    # Prop Pricer slots (11am, 2pm, 5pm ET, ~1h before first tip): this run covers every slot whose time has come
    ran = store.load("props_ran.json", {}) or {}
    same = ran.get("date") == today
    slots = ran.get("slots", []) if same else []
    gstamp = dict(ran.get("games") or {}) if same else {}
    et = store.now().astimezone(nd_et())
    h = et.hour + et.minute / 60
    if slot is not None:
        slots.append(slot)
    if only is None:
        slots += [x for x in config.PROP_REFRESH_ET if x <= h and x not in slots]
    else:                                              # a per-game look: remember which game got which look (never re-bought for the same reason)
        t_now = store.iso(store.now())
        for gid in only:
            st = dict(gstamp.get(gid) or {})
            for k in (look or "").split("+"):
                if k:
                    st[k] = t_now
            if "late" in st and "inj" not in st:
                st["inj"] = t_now                      # the last look also saw the final injury report
            if "inj" in st and "early" not in st:
                st["early"] = t_now                    # a later look makes the early one moot
            gstamp[gid] = st
    store.save("props_ran.json", {"date": today, "at": store.iso(store.now()), "slots": sorted(set(slots)), "games": gstamp})
    budget = Budget()
    client = OddsClient(budget)
    state, manual = load_all()
    try:
        client.sports()
    except Exception as e:
        brain.note(state, "error", f"Odds API unreachable: {e}")
        save_all(state, manual, budget)
        return
    budget.start_run(units=config.PROPS_UNITS, job="props")
    grade(state, manual, client)
    citynow.mark("research", "Gathering lineups and projections for the props run")
    try:
        from . import research
        ctx = research.context()
        try:
            research.write_all(ctx)          # fresh lineups and projections for the dashboard
        except Exception as e:
            brain.note(state, "error", f"Research files failed: {e}")
        citynow.mark("props", "Pricing player props against the matchup model")
        out = nba_props.run(state, manual, client, budget, ctx=ctx, only=only, look=look or "day")
    except Exception as e:
        import traceback; traceback.print_exc()
        brain.note(state, "error", f"NBA props run failed: {e}")
        save_all(state, manual, budget)
        return
    if not out["games"]:
        brain.note(state, "props", out.get("note", "No NBA games today."))
    else:
        top = out["spots"][:3]
        tops = "; ".join(f"{x['name']} {x['stat']} {(x['mult'] - 1) * 100:+.0f}% vs {x['opp']}" for x in top)
        placed = out.get("placed", [])
        brain.note(state, "props",
                   f"NBA matchups: {len(out['games'])} games, strongest spots: {tops}. "
                   + (f"Bought prop odds for {', '.join(out['bought'])} ({budget.spent_this_run} credits). " if out.get("bought")
                      else f"No credits to price props this run (allowance {budget.allowance}). ")
                   + (f"Placed {len(placed)}: " + "; ".join(describe(b) for b in placed) if placed
                      else ("Nothing cleared the bar." if out.get("bought") else "")))
    history_point(state, manual)
    run_sims()
    save_all(state, manual, budget)
    print(state["journal"][-1]["text"])
    try:                                             # Synapse (Dec 9): steals/blocks lines (own small cap) + shadow links
        citynow.mark("synapse", "Synapse: steals/blocks lines and the shadow links for tonight", quiet=True)
        from . import synapse
        synapse.shadow_pull(ctx)
        synapse.record(ctx)
    except Exception as e:
        print(f"[synapse] failed: {e}")


def backtest_run():
    """Backtester (weekly, Sunday ~3:20am ET, or on demand): historical closing lines, inside its own allotment."""
    from . import backtest
    budget = Budget()
    client = OddsClient(budget)
    state, manual = load_all()
    try:
        client.sports()
    except Exception as e:
        brain.note(state, "error", f"Odds API unreachable: {e}")
        save_all(state, manual, budget)
        return
    if budget.locked():
        print("[backtest] the odds secret still holds the old free key: nothing bought")
        save_all(state, manual, budget)
        return
    budget.start_run(job="backtest")
    citynow.mark("backtester", "Backtester: buying historical closing lines")
    rep = backtest.run(client, budget, state, manual)
    brain.note(state, "research", f"Backtester ({budget.spent_this_run} credits): " + " ".join(rep["verdict"]))
    save_all(state, manual, budget)


def sharp_run(mode="auto", games=None):
    """Sharp-book reference: Circa/Pinnacle/Novig/ProphetX/LowVig/BetOnline lines next to DraftKings and Kalshi (research only).
    mode "probe" = one cheap look at what the API returns; "auto" = a snapshot when one is due; "snap" = a snapshot now.
    Own credit ledger (config.SHARP_MONTHLY / SHARP_DAILY); a failure here never touches the rest of the run."""
    from . import sharp, research
    now = store.now()
    day = research.et_today().isoformat()
    led = store.load("sharp_state.json", {}) or {}
    if mode == "auto":
        if games is None:
            games = research.slate_all(research.et_today())
        gl = [{"start": store.parse(g["start"]) if isinstance(g.get("start"), str) else g["start"], "state": g["state"]}
              for g in games if g.get("start")]
        why = sharp.due(now, led.get("last"), gl)
        if not why:
            return
    else:
        why = mode
    budget = Budget()
    client = OddsClient(budget)
    if budget.locked():
        print("[sharp] the odds secret still holds the old free key: nothing bought")
        return
    budget.start_run(job="sharp")
    citynow.mark("sharp", f"Sharp books: {why} look at Circa, Pinnacle and the other sharp lines")
    try:
        if mode == "probe":
            rep = sharp.probe(client)
            (config.DATA / "sharp").mkdir(parents=True, exist_ok=True)
            store.save("sharp/probe.json", rep)
            print("[sharp] probe:", rep)
        else:
            n = sharp.run_snapshot(client, budget, day, now, why)
            print(f"[sharp] {why}: {n} games, {budget.spent_this_run} credits")
    except Exception as e:
        print(f"[sharp] failed: {e}")
        led["error"] = str(e)[:160]
    else:
        led.pop("error", None)
    new = sharp.bump_ledger(budget, day, now)
    led.update(new)
    led["last"] = store.iso(now)
    store.save("sharp_state.json", led)
    budget.save()


BACKTEST_EVERY_H = 156     # the Backtester is weekly: 6.5 days old counts as due, so Sunday-to-Sunday never looks "too fresh"
BACKTEST_RETRY_H = 6       # after an attempt, wait this long before trying again (a failed run can't burn the allotment)
BACKTEST_AFTER_ET = 3.4    # not before the Sunday 3:23am ET slot


def backtest_due(rep, now, hour_et):
    """Catch-up for the weekly Backtester (Nov 28 2026). GitHub's own schedule dropped the Sunday slot and the
    outside timer never ran this job, so the report went 11 days stale. Due when the report is older than
    BACKTEST_EVERY_H, it is past 3:23am ET, and there was no attempt in the last BACKTEST_RETRY_H hours."""
    if hour_et < BACKTEST_AFTER_ET:
        return False
    rep = rep or {}
    every = config.BOOST_BACKTEST_EVERY_H if config.boost_on() else BACKTEST_EVERY_H      # nightly in the 100,000-credit window
    for key, hrs in (("tried", BACKTEST_RETRY_H), ("updated", every)):
        ts = rep.get(key)
        if ts and (now - store.parse(ts)).total_seconds() < hrs * 3600:
            return False
    return True


def backtest_catchup(now, hour_et):
    """Called every 15 minutes by the timer: runs the Backtester when its report is overdue (its own credit allotment)."""
    from . import backtest
    rep = store.load(backtest.FILE, {}) or {}
    if not backtest_due(rep, now, hour_et):
        return False
    rep["tried"] = store.iso(now)
    store.save(backtest.FILE, rep)
    print(f"[auto] backtest overdue (last report {rep.get('updated') or 'never'}): running it now")
    backtest_run()
    return True


def nightly():
    try:                                     # Orion's shadow calls from last night's live games
        from . import orion
        orion.grade()
    except Exception as e:
        print(f"[orion] grading failed: {type(e).__name__}: {e}")
    budget = Budget()                       # no scan allowance: only essential grading
    client = OddsClient(budget)
    state, manual = load_all()
    try:
        client.sports()
    except Exception:
        pass
    grade(state, manual, client)
    try:
        citynow.mark("boxscore", "Collecting last night's box scores")
        from . import nba_data
        nba_data.update(log=lambda m: None)
    except Exception as e:
        brain.note(state, "error", f"NBA box-score refresh failed: {e}")
    edgelab_run(state)                      # after grading and box scores: the points-prop search reads both
    patterns_run(state, why="nightly")      # live records need last night's results
    simtop_run(state)                       # grades earlier days' top 5 and the logged props, refits the calibration weight
    carpet_run(state)                       # grades earlier days' ladders from the saved day files
    matchtop_run(state)                     # grades earlier days' matchup picks
    try:
        citynow.mark("team", "Rating the teams and re-running the walk-forward backtest")
        from . import team_model
        team_model.build(with_backtest=True, log=lambda m: None)      # ratings + walk-forward backtest vs DK lines
    except Exception as e:
        brain.note(state, "error", f"Team model failed: {e}")
    brain.adapt(state)
    try:
        citynow.mark("audit_score", "Scoring the model against the market")
        from . import scoreboard, lines as linedb
        sb = scoreboard.build(linedb.load()["entries"], state["params"].get("prop_model_weight", 0.4))
        store.save("scoreboard.json", sb)
        scoreboard.retune(state, sb, brain.note)
    except Exception as e:
        brain.note(state, "error", f"Model vs market scoreboard failed: {e}")
    try:
        citynow.mark("audit_score", "Re-fitting the market anchor (does the model move the market's price?)")
        from . import anchor
        A = anchor.build(log=lambda m: None)
        if A:
            on = [s for s, v in A["model_counts"].items() if v]
            brain.note(state, "focus", "Prop prices start from the market; the model moves them in "
                       + (", ".join(on) if on else "no stat yet") + f" (walk-forward test, {A['n']:,} graded props).")
    except Exception as e:
        brain.note(state, "error", f"Market anchor failed: {e}")
    try:
        citynow.mark("matchup_hist", "Filing how every graded prop looked on the matchup filters")
        from . import matchup_hist
        matchup_hist.build(log=lambda m: None)
    except Exception as e:
        brain.note(state, "error", f"Matchup history failed: {e}")
    try:
        citynow.mark("h2h", "Filing every meeting between every pair of teams with its opening and closing lines")
        from . import h2h
        h2h.build(log=print)
    except Exception as e:
        brain.note(state, "error", f"Head to head failed: {e}")
    try:
        citynow.mark("synapse", "Synapse: grading the shadow links, second halves, who feeds the model", quiet=True)
        from . import synapse
        synapse.nightly(log=print)
    except Exception as e:
        print(f"[synapse] nightly failed: {e}")
    try:                                             # Dec 14: measurement studies (outlier prices, bet timing)
        from . import studies
        studies.run(log=print)
    except Exception as e:
        print(f"[studies] failed: {e}")
    try:
        citynow.mark("teacher", "Night school: learning from the graded bets")
        from . import learn
        learn.run(state, brain.note)
    except Exception as e:
        brain.note(state, "error", f"Learning loop failed: {e}")
    try:
        citynow.mark("professor", "Professor's lab: testing new ideas on free data and scoring the shadows")
        from . import professor
        professor.run_engine()
    except Exception as e:
        brain.note(state, "error", f"Professor's lab failed: {e}")
    try:
        citynow.mark("designer", "Designer: checking the dashboard is still easy to read", quiet=True)
        from . import designer
        designer.run_engine()
    except Exception as e:
        print(f"[designer] failed: {e}")
    citynow.mark("trader", "Strategist review of the day")
    brain.strategist(state)
    citynow.mark("bookkeeper", "Closing the day's books")
    s = bk.record_stats(state["book"])
    brain.note(state, "daily", f"Day close — equity ${s['equity']:.2f} (run #{state['book']['run']}), "
                               f"{s['won']}-{s['lost']}-{s['push']}, ROI {s['roi']:+.1%}"
               + (f", CLV {s['clv']:+.1%}" if s["clv"] is not None else "") + ".")
    history_point(state, manual)
    save_all(state, manual, budget)


# ---- Manual bets through GitHub issues --------------------------------------
FIELDS = {"sport key": "sport", "event id": "event_id", "player": "player", "player id": "player_id",
          "stat": "stat", "side": "side", "espn game id": "espn_id", "snapshot": "snapshot", "team (team totals)": "team", "market": "market", "selection": "selection",
          "line": "point", "odds (american)": "odds", "sportsbook": "book", "stake ($)": "stake",
          "notes": "notes"}


def parse_form(body):
    out = {}
    for label, val in re.findall(r"###\s*(.+?)\s*\n+(.*?)(?=\n###|\Z)", body or "", re.S):
        key = FIELDS.get(label.strip().lower())
        val = val.strip()
        if key and val and val != "_No response_":
            out[key] = val
    return out


def _log_espn_prop(num, f, book, state, manual, stake, dec):
    """A player prop logged from the dashboard's Log a bet form: any NBA game on today's slate.
    It is graded from the ESPN box score like every other prop. Returns True if it handled the issue."""
    from datetime import timedelta
    nm_ = __import__("agent.nba_model", fromlist=["x"])
    eid = f["event_id"].split(":", 1)[1]
    pdx = store.load("players.json", {})
    g = next((x for x in pdx.get("games", []) if x["espn_id"] == eid), None)
    if not g:
        g = next((x for x in store.load("props.json", {}).get("games", []) if x["espn_id"] == eid), None)
    key_stat = {v: k for k, v in nm_.ODDS_KEY.items()}
    sel = f.get("selection", "")
    side = "Under" if sel.lower().rstrip().endswith("under") else "Over"
    who = re.sub(r"\s+(over|under)\s*$", "", sel, flags=re.I).strip()
    try:
        point = float(f["point"])
    except Exception:
        point = None
    if not g or point is None or f.get("market") not in key_stat or not who:
        store.gh_comment(num, "Couldn't match that prop to a game on today's slate, or the line is missing. "
                              "Use the Log a bet form on the dashboard, or comment `/settle won|lost|push` after a custom bet.")
        return True
    start = store.parse(g["start"])
    if start + timedelta(hours=5) < store.now():
        store.gh_comment(num, "That game is already over, so it can't be logged.")
        store.gh_close(num)
        return True
    pl = next((p for p in (pdx.get("players") or {}).values() if nba_props.norm(p["name"]) == nba_props.norm(who)), None)
    leg = {"event_id": f["event_id"], "sport": "basketball_nba", "commence": store.iso(start),
           "home": g.get("home_name") or g["home"], "away": g.get("away_name") or g["away"],
           "market": f["market"], "outcome": f"{who} {side}", "side": side, "player": (pl or {}).get("name", who),
           "player_id": (pl or {}).get("pid"), "stat": key_stat[f["market"]], "espn_id": eid, "point": point,
           "price": round(dec, 3), "book": f.get("book"), "fair_p": None, "close_p": None, "result": None}
    late = start <= store.now()
    note = (f.get("notes") or "") + (" [Logged after tip-off]" if late else "")
    b = bk.place(book, [leg], stake, "manual", note=note.strip(), source="you", issue=num)
    if not b:
        store.gh_comment(num, f"Minimum bet is ${config.MIN_STAKE:.0f}.")
        return True
    warn = "" if pl else " I couldn't find that player on today's slate, so I'll match the name when grading."
    store.gh_comment(num, f"Logged: ${stake:.2f} on {describe(b)}. I'll grade it from the box score; a player who "
                          f"doesn't play is voided.{warn} Cash left: ${book['cash']:.2f}")
    save_all(state, manual)
    return True


REFRESH_GAP_MIN = 10       # at most one asked-for refresh per 10 minutes


def refresh_issue(num):
    """You tapped "Full refresh" on Best Bets: the dashboard opened a "Refresh:" issue. Re-run research (lineups,
    projections, 10,000 sims, re-ranked picks) unless one ran in the last few minutes, then answer and close."""
    global SIM_REASON
    mark = store.load("refresh_asked.json", {}) or {}
    pj = store.load("players.json", None) or {}
    now = store.now()
    last = max([store.parse(t) for t in (mark.get("at"), pj.get("updated")) if t] or [now - timedelta(days=1)])
    mins = (now - last).total_seconds() / 60
    if mins < REFRESH_GAP_MIN:
        store.gh_comment(num, f"The picks were refreshed {mins:.0f} minutes ago, so this one was skipped (one refresh per "
                              f"{REFRESH_GAP_MIN} minutes). Reload the dashboard to see them.")
        store.gh_close(num)
        return
    store.save("refresh_asked.json", {"at": store.iso(now), "issue": num})
    SIM_REASON = "you asked for a refresh"
    research_run()
    best = store.load("best.json", {}) or {}
    day = (best.get("days") or {}).get(pj.get("date") or "", {}) or (best.get("days") or {}).get(best.get("date") or "", {})
    lvl = lambda c: "" if c is None else "Confident" if c >= 60 else "Consider" if c >= 45 else "Pass"
    top = [f"{x.get('name') or x.get('team') or x['kind']} {x['side']} {x['point']} ({lvl(x.get('conv'))})" for x in (day.get("props") or [])[:3]]
    store.gh_comment(num, "Refreshed: new lineups, projections and 10,000 sims per game, picks re-ranked."
                     + (f" Top props now: {'; '.join(top)}." if top else "") + " Reload the dashboard.")
    store.gh_close(num)


def reset_issue(num):
    """You tapped "End the AI's run": the dashboard opened a "Reset: agent" issue. The agent's run is lost now, marked as
    ended by you, and the next run starts at $100. Open bets stay in the old run and grade there."""
    state, manual = load_all()
    book = state["book"]
    if book.get("wind_down"):
        book.pop("wind_down", None)
    r = bk.check_race(book, "Perseverance", force="ended")
    brain.note(state, "race", f"Run #{r['run']} ended by you at ${r['final']:.2f} (counted as a loss). Run #{book['run']} "
                              f"starts at ${config.START_BANKROLL:.0f}; {r['open_at_end']} open bet(s) finish under the old run.")
    store.save("state.json", state)
    store.gh_comment(num, f"Run #{r['run']} is over (counted as a loss, final ${r['final']:.2f}). Run #{book['run']} "
                          f"starts at ${config.START_BANKROLL:.0f}. Reload the dashboard.")
    store.gh_close(num)


def manual_issue():
    ev = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
    issue = ev["issue"]
    num = issue["number"]
    if issue.get("title", "").lower().startswith("refresh"):
        if "comment" not in ev:
            refresh_issue(num)
        return
    if issue.get("title", "").lower().startswith("switch"):
        if "comment" not in ev:
            from . import convswitch
            convswitch.apply_issue(num, issue.get("title", ""))
        return
    if issue.get("title", "").lower().startswith(("approve", "decline")):
        if "comment" not in ev:
            from . import promotions
            promotions.apply_issue(num, issue.get("title", ""))
        return
    if issue.get("title", "").lower().startswith("reset"):
        if "comment" not in ev:
            reset_issue(num)
        return
    if issue.get("title", "").lower().startswith("save"):
        saved.from_issue(ev)
        return
    state, manual = load_all()
    book = manual["book"]
    existing = next((b for b in book["bets"] if b.get("issue") == num), None)

    if "comment" in ev:
        cmd = ev["comment"]["body"].strip().lower()
        m = re.match(r"/(settle|cancel)\s*(won|win|lost|loss|push)?", cmd)
        if not m or not existing or existing["status"] != "open":
            return
        if m.group(1) == "cancel":
            bk.settle(book, existing, "push"); existing["status"] = "cancelled"
            msg = "Cancelled, stake returned."
        else:
            res = {"win": "won", "loss": "lost"}.get(m.group(2), m.group(2))
            if not res:
                store.gh_comment(num, "Use `/settle won`, `/settle lost` or `/settle push`."); return
            bk.settle(book, existing, res)
            msg = f"**{res.upper()}** {signed(existing['profit'])}."
        store.gh_comment(num, f"{msg} Your bankroll: ${bk.equity(book):.2f}")
        store.gh_close(num)
    else:
        if existing:
            return
        f = parse_form(issue.get("body"))
        try:
            dec = market.from_american(f["odds"].replace("+", ""))
            stake = float(f.get("stake", "5").replace("$", ""))
            if stake < config.MIN_STAKE:
                store.gh_comment(num, f"Minimum bet is ${config.MIN_STAKE:.0f}. Edit the stake and open a new bet.")
                store.gh_close(num)
                return
        except Exception:
            store.gh_comment(num, "Couldn't read the odds or stake. Odds look like `-110` or `+150`.")
            return
        if stake > book["cash"]:
            store.gh_comment(num, f"Not enough fake cash: you have ${book['cash']:.2f}.")
            return
        if str(f.get("event_id", "")).startswith("espn:") and str(f.get("market", "")).startswith("player_"):
            _log_espn_prop(num, f, book, state, manual, stake, dec)
            return
        evinfo = None
        if f.get("event_id"):
            board = store.load("board.json", {"events": []})
            evinfo = next((e for e in board["events"] if e["id"] == f["event_id"]), None)
            if not evinfo:                       # team totals live on the NBA props board
                tt = (store.load("props.json", {}).get("team_totals") or {}).get(f["event_id"])
                if tt:
                    evinfo = {"id": f["event_id"], "sport": "basketball_nba", "commence": tt["commence"],
                              "home": tt["home"], "away": tt["away"]}
            if evinfo and store.parse(evinfo["commence"]) <= store.now():
                store.gh_comment(num, "That game has already started, so it can't be bet. "
                                      "Pick something else from the board.")
                store.gh_close(num)
                return
        point = float(f["point"]) if f.get("point") not in (None, "", "None") else None
        if str(f.get("market", "")).startswith("player_") and f.get("event_id"):
            # a prop from the NBA matchup board: grade it from the box score
            pb = store.load("props.json", {})
            pe = (pb.get("events") or {}).get(f["event_id"])
            sel = f.get("selection", "")
            side = "Under" if sel.lower().rstrip().endswith("under") else "Over"
            who = re.sub(r"\s+(over|under)\s*$", "", sel, flags=re.I).strip()
            key_stat = {v: k for k, v in __import__("agent.nba_model", fromlist=["x"]).ODDS_KEY.items()}
            if pe and point is not None and f["market"] in key_stat:
                if store.parse(pe["commence"]) <= store.now():
                    store.gh_comment(num, "That game has already started, so it can't be bet.")
                    store.gh_close(num)
                    return
                leg = {"event_id": f["event_id"], "sport": "basketball_nba", "commence": pe["commence"],
                       "home": pe["home"], "away": pe["away"], "market": f["market"], "outcome": f"{who} {side}",
                       "side": side, "player": who, "player_id": (pb.get("players") or {}).get(nba_props.norm(who)),
                       "stat": key_stat[f["market"]], "espn_id": pe["espn_id"], "point": point,
                       "price": round(dec, 3), "book": f.get("book"), "fair_p": None, "close_p": None, "result": None}
                b = bk.place(book, [leg], stake, "manual", note=f.get("notes", ""), source="you", issue=num)
                store.gh_comment(num, f"Logged: ${stake:.2f} on {describe(b)}. I'll grade it from the box score. "
                                      f"Cash left: ${book['cash']:.2f}")
                save_all(state, manual)
                return
        leg = {"event_id": evinfo and evinfo["id"], "sport": evinfo and evinfo["sport"],
               "commence": evinfo["commence"] if evinfo else store.iso(store.now()),
               "home": evinfo["home"] if evinfo else "", "away": evinfo["away"] if evinfo else "",
               "market": f.get("market", "custom") if evinfo else "custom",
               "outcome": f.get("selection", issue["title"]), "point": point, "price": round(dec, 3),
               "book": f.get("book"), "fair_p": None, "close_p": None, "result": None}
        if f.get("team") and evinfo:
            leg["team"] = f["team"]
            leg["outcome"] = "Under" if leg["outcome"].lower().endswith("under") else "Over"
        b = bk.place(book, [leg], stake, "manual", note=f.get("notes", ""), source="you", issue=num)
        if not b:
            store.gh_comment(num, f"Minimum bet is ${config.MIN_STAKE:.0f}."); return
        how = ("I'll grade it automatically from the final score." if evinfo else
               "Comment `/settle won`, `/settle lost` or `/settle push` when it's decided.")
        store.gh_comment(num, f"Logged: ${stake:.2f} on {describe(b)}. {how} "
                              f"Cash left: ${book['cash']:.2f}")
    save_all(state, manual)


def run_checks():
    citynow.mark("inspector", "Running the building inspection", quiet=True)
    try:
        from . import checks
        prev = store.load("checks.json", {}) or {}
        prev_fail = sorted(c["name"] for c in prev.get("checks") or [] if c["status"] == "fail")
        r = checks.run()
        fails = [c for c in r["checks"] if c["status"] == "fail"]
        # write to the journal only when a check starts failing (or recovers), not on every 15-minute run
        if sorted(c["name"] for c in fails) != prev_fail:
            state, manual = load_all()
            if fails:
                brain.note(state, "error", "Self-check failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in fails)[:400])
            else:
                brain.note(state, "research", "Self-checks pass again: " + ", ".join(prev_fail) + " recovered.")
            save_all(state, manual, None)
    except Exception as e:
        print(f"[checks] failed to run: {e}")


def auto_run():
    """One entry point for an outside timer (every 15 minutes): it works out what is due, so a skipped GitHub
    schedule can't leave the slate stale. Games in progress: live lines + injury watch. Games still to tip:
    injury watch, the props run if today's hasn't happened by 2:30pm ET, and a refresh if the last one is old
    (stricter in the last two hours before the first tip). Nothing to do: exits in a few seconds."""
    from . import research
    now = store.now()
    hour = now.astimezone(nd_et()).hour + now.astimezone(nd_et()).minute / 60
    try:
        backtest_catchup(now, hour)
    except Exception as e:
        print(f"[auto] backtest catch-up failed: {e}")
    try:
        games = research.slate_all(research.et_today())
    except Exception as e:
        print(f"[auto] slate unavailable: {e}")
        return
    live = [g for g in games if g["state"] == "in"]
    pre = [g for g in games if g["state"] == "pre"]
    yday_live = False
    if hour < 3:                                    # past midnight: last night's late games
        from datetime import timedelta as _td
        try:
            yday_live = any(g["state"] == "in" for g in research.slate_all(research.et_today() - _td(days=1)))
        except Exception:
            pass
    print(f"[auto] {hour:.2f}h ET: {len(live)} live, {len(pre)} to tip" + (", last night's games still on" if yday_live else ""))
    citynow.mark("dispatcher", f"{len(live)} games live, {len(pre)} still to tip" + (", last night's games still on" if yday_live else "") + (": nothing is due" if not (live or pre or yday_live) else ""), quiet=True)
    if pre:
        _briefing_due_refresh()
    if not live:                                    # the Professor's lab: ingest new cards, test them, score shadows (free data, a few seconds)
        try:
            from . import professor
            lab_ = professor._lab()
            if not lab_.get("updated") or (now - store.parse(lab_["updated"])).total_seconds() >= 3300:
                citynow.mark("professor", "Professor's lab: testing ideas and scoring shadows", quiet=True)
                professor.run_engine(max_eval=1, budget_s=90)
        except Exception as e:
            print(f"[professor] failed: {e}")
    if live or pre:                                 # Sharp books (research only): when a look is due, own credit ledger
        try:
            sharp_run("auto", games)
        except Exception as e:
            print(f"[sharp] failed: {e}")
    if live or pre:                                 # Kalshi: a second market's lines, free, a look every run
        citynow.mark("kalshi", "Reading the second market's lines on Kalshi", quiet=True)
        try:
            from . import kalshi
            kalshi.refresh(games)
        except Exception as e:
            print(f"[kalshi] failed: {e}")
    if yday_live:
        citynow.mark("kalshi", "Reading Kalshi's lines for last night's late games", quiet=True)
        try:
            from . import kalshi
            from datetime import timedelta as _td
            d0 = research.et_today() - _td(days=1)
            kalshi.refresh(research.slate_all(d0), day=d0)
        except Exception as e:
            print(f"[kalshi] last night failed: {e}")
    if live or yday_live:
        live_run()                                  # includes the injury watch for games not yet started
    elif pre and 9 <= hour < 24:
        if not injwatch_run():
            pass
    if pre and 14.5 <= hour < 23:
        props_run(backup=True)                      # does nothing if today's props run already happened
    if True:                                        # Scout + Closer: the boards that are due, closing prices at tip
        try:
            scout_run(games)
        except Exception as e:
            print(f"[scout] failed: {e}")
    if pre:                                         # Prop Pricer: 10am, 1pm, then each game's own injury-report and last looks
        try:
            wave = prop_waves_due(games, now)
            if wave is not None:
                what = f"slot {wave['slot']:g}h ET" if wave["slot"] is not None else f"{len(wave['only'])} game(s), {wave['look']} look"
                print(f"[auto] prop refresh due ({what})")
                citynow.mark("props", f"Prop Pricer: {what}")
                props_run(slot=wave["slot"], only=wave["only"], look=wave["look"])
        except Exception as e:
            print(f"[props] refresh failed: {e}")
    if pre:
        try:
            pj = store.load("players.json", None) or {}
            age_h = (now - store.parse(pj["updated"])).total_seconds() / 3600 if pj.get("updated") else 99
            first = min(store.parse(g["start"]) for g in pre)
            to_tip = (first - now).total_seconds() / 3600
            global SIM_REASON
            if pj.get("date") != research.et_today().isoformat() or age_h >= (1.5 if to_tip <= 2 else 4):
                print(f"[auto] last refresh {age_h:.1f}h ago, first tip in {to_tip:.1f}h: refreshing")
                SIM_REASON = SIM_REASON or (f"refresh: last one {age_h:.1f}h old" + (f", first tip in {to_tip:.1f}h" if to_tip <= 2 else ""))
                research_run()
            elif 9 <= hour < 24 and age_h >= 0.4:              # event-driven: DraftKings moved a line since the last sims
                moves = line_moves()
                if moves:
                    print("[auto] line moves: " + "; ".join(moves))
                    SIM_REASON = "line moved: " + "; ".join(moves)[:160]
                    research_run()
        except Exception as e:
            print(f"[auto] refresh check failed: {e}")
        # Our Book: freeze our lines at 9am, noon, 3pm, 6pm ET and right before each tip (after any refresh above)
        try:
            from . import ourbook
            for kind, ids in ourbook.due(games, now.astimezone(nd_et()), research.et_today().isoformat()):
                print(f"[auto] freezing our book: {kind}" + (f" ({len(ids)} games)" if ids else ""))
                citynow.mark("gatekeeper", f"Sealing our own lines ({kind})")
                ourbook.freeze(kind, ids)
        except Exception as e:
            print(f"[ourbook] freeze failed: {e}")


def briefing_run():
    """The 7am Daily Briefing (scheduled 6:57am ET): make sure today's research and sims exist and are recent, then
    publish the morning edition. The outside timer's auto runs also publish it if this schedule is dropped."""
    from . import briefing, research
    pj = store.load("players.json", None) or {}
    age_h = (store.now() - store.parse(pj["updated"])).total_seconds() / 3600 if pj.get("updated") else 99
    global SIM_REASON
    if pj.get("date") != research.et_today().isoformat() or age_h >= 3:
        SIM_REASON = SIM_REASON or "morning briefing: fresh research before the 7am edition"
        research_run()
    patterns_new_day()                              # the morning edition carries Patterns only when its file is today's
    citynow.mark("writer", "Publishing the Daily Briefing's morning edition")
    briefing.tick()


def _briefing_due_refresh():
    """For auto runs: on a game day between 6:45am and noon ET with no morning edition yet, refresh first if stale."""
    from . import briefing, research
    try:
        h = briefing.et_hour()
        if not (briefing.PUBLISH_FROM <= h < 12) or briefing.has_morning():
            return
        pj = store.load("players.json", None) or {}
        age_h = (store.now() - store.parse(pj["updated"])).total_seconds() / 3600 if pj.get("updated") else 99
        if pj.get("date") != research.et_today().isoformat() or age_h >= 3:
            global SIM_REASON
            SIM_REASON = SIM_REASON or "morning briefing due: refreshing first"
            print("[auto] morning briefing due and research is stale: refreshing")
            research_run()
    except Exception as e:
        print(f"[auto] briefing check failed: {e}")


def catch_up(mode):
    """GitHub sometimes starts scheduled runs very late or skips them. Any light run (scan, live, injury watch)
    checks whether the last full refresh is stale while games are still to come, and does it itself if so."""
    if mode not in ("cycle", "live", "injwatch"):
        return
    try:
        from . import research
        pj = store.load("players.json", None)
        now = store.now()
        et = research.et_today()
        hour = now.astimezone(nd_et()).hour
        if not pj or not (9 <= hour <= 22):
            return
        age_h = (now - store.parse(pj["updated"])).total_seconds() / 3600
        pre = [g for g in research.slate_all(et) if g["state"] == "pre"]
        if (pj.get("date") != et.isoformat() and pre) or (age_h >= 4 and pre):
            print(f"[catch-up] last refresh {age_h:.1f}h ago with {len(pre)} games still to tip: refreshing now")
            research_run()
    except Exception as e:
        print(f"[catch-up] skipped: {e}")


def score_probe():
    """Read-only check for bets stuck open: for each sport with an open bet past its grading time, ask the scores
    endpoint (2 credits a sport) and print whether the bet's game came back and whether it is marked completed.
    Settles nothing and saves nothing but the credit count. HQ item fix-ungraded-perseverance."""
    state, manual = load_all()
    budget = Budget()
    client = OddsClient(budget)
    for sport in sorted(bk.due_sports([state["book"], manual["book"]])):
        legs = [(b["id"], l) for book in (state["book"], manual["book"]) for b in bk.open_bets(book)
                for l in b["legs"] if l.get("sport") == sport and l["result"] is None]
        try:
            games = client.scores(sport)
        except Exception as e:  # noqa: BLE001
            print(f"[scoreprobe] {sport}: scores call failed: {type(e).__name__}: {str(e)[:160]}")
            continue
        by_id = {g["id"]: g for g in games}
        print(f"[scoreprobe] {sport}: endpoint returned {len(games)} games, {sum(1 for g in games if g.get('completed'))} completed")
        for bid, l in legs:
            g = by_id.get(l["event_id"])
            names = [f"{g['home_team']} v {g['away_team']}" for g in games if l["home"] in (g.get("home_team"), g.get("away_team"))]
            print(f"[scoreprobe]   bet {bid} {l['away']} @ {l['home']}: " +
                  (f"found, completed={g.get('completed')}, scores={g.get('scores')}" if g else f"event id NOT in response; same team elsewhere: {names or 'none'}"))
    budget.save()


def nd_et():
    from . import nba_data
    return nba_data.ET


if __name__ == "__main__":
    _mode = sys.argv[1]
    citynow.start(_mode)
    from . import overseer
    overseer.capture_start()                        # the Overseer files every "[agent] ... failed" line under that agent
    try:
      {"cycle": cycle, "nightly": nightly, "props": props_run, "props-backup": lambda: props_run(backup=True),
     "research": research_run, "live": live_run, "injwatch": injwatch_run, "auto": auto_run, "manual-issue": manual_issue, "backtest": backtest_run,
     "sharp": lambda: sharp_run("snap"), "sharp-probe": lambda: sharp_run("probe"),
     "briefing": briefing_run, "scoreprobe": score_probe,
     "overseer": lambda: None, "orion": orion_run, "sentinel": lambda: __import__("agent.sentinel", fromlist=["run_pass"]).run_pass(force=True, mode="sentinel"), "professor": lambda: __import__("agent.professor", fromlist=["run_engine"]).run_engine(),
     "probe": lambda: __import__("agent.probe", fromlist=["run"]).run(),
     "synapse-bt": lambda: __import__("agent.synapse", fromlist=["backtest_run"]).backtest_run()}[_mode]()
    except Exception as _e:
        overseer.crash(_mode, _e)
        raise
    catch_up(_mode)
    if _mode in ("auto", "cycle", "injwatch", "props", "props-backup", "live"):
        patterns_new_day()
    if _mode not in ("manual-issue", "probe", "briefing", "sharp-probe"):
        try:                                        # Daily Briefing: publish when due, keep current, grade (local files only)
            citynow.mark("writer", "Keeping the Daily Briefing current", quiet=True)
            from . import briefing
            briefing.tick()
        except Exception as e:
            print(f"[briefing] failed: {e}")
    if _mode in ("auto", "cycle", "injwatch", "props", "props-backup", "live", "research"):
        try:                                        # prop day log: each prop's inputs when they change (player-card wavefunction timeline)
            from . import proplog
            proplog.snap()
        except Exception as e:
            print(f"[proplog] failed: {type(e).__name__}: {e}")
    if _mode in ("research", "auto", "nightly", "injwatch", "props", "props-backup", "cycle", "manual-issue", "briefing", "backtest"):
        run_checks()
    if _mode not in ("probe", "sharp-probe", "scoreprobe", "overseer", "sentinel"):   # the Sentinel: victory against the books, every run, just before the Overseer
        citynow.mark("sentinel", "Sentinel: scoring every input against the books' price", quiet=True)
        from . import sentinel
        sentinel.tick(_mode)
    if _mode not in ("probe", "sharp-probe", "scoreprobe"):          # the Overseer: a pulse after every run (local files only, 0 credits)
        citynow.mark("overseer", "Overseer: checking every agent's report", quiet=True)
        overseer.tick(_mode)
    citynow.finish()
