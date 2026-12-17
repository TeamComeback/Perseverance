"""Evening NBA props run: find the matchup spots, buy prop odds only where they matter, bet, and grade.

Flow:
 1. Free: refresh box scores (ESPN), build the matchup model, read tonight's slate and injuries.
 2. Free: project every rotation player in every stat; rank spots by how far the matchup moves him.
 3. Paid: pull player-prop odds only for the games holding the strongest spots, within the credit share.
 4. Price every line we paid for: model probability blended with the market's no-vig price.
 5. Bet the best overs and unders. Grade later from ESPN box scores (no credits).
"""
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta

from . import book as bk
from . import scoreboard as sbm
from . import anchor, brain, config, market, store
from . import nba_data as nd
from . import nba_model as nm

SPORT = "basketball_nba"
MIN_MINUTES = 18
SKIP_STATUS = {"Out", "Doubtful", "Suspension"}
LAST = {}          # the last run's priced candidates (tests and the board)


def norm(name):
    s = re.sub(r"[.'’\-]", "", name.lower())
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def nick(team_name):
    return team_name.split()[-1].lower()


# ---------------- grading (free, from ESPN box scores) ----------------
def grade(book):
    """Settle player-prop legs from box scores. Returns settled bets."""
    cut = store.now() - timedelta(hours=config.GRADE_AFTER_H)
    void_cut = store.now() - timedelta(days=config.VOID_AFTER_D)
    boxes, settled = {}, []
    for b in bk.open_bets(book):
        for l in b["legs"]:
            if l["result"] is not None or not str(l.get("market", "")).startswith("player_"):
                continue
            if store.parse(l["commence"]) > cut:
                continue
            eid = l.get("espn_id")
            if eid and eid not in boxes:
                try:
                    boxes[eid] = nd.parse_summary(eid)
                except Exception as e:
                    print(f"[props] box {eid} failed: {e}")
                    boxes[eid] = None
            g = boxes.get(eid)
            if g:
                tm = list(g["teams"].values())
                hh = next((t for t in tm if t["home"]), None)
                aa = next((t for t in tm if not t["home"]), None)
                if hh and aa:
                    l["final"] = {"home": hh["score"], "away": aa["score"]}
                row = next((p for p in g["players"] if p[nd.P_ID] == l.get("player_id")), None)
                if row is None:
                    row = next((p for p in g["players"] if norm(p[nd.P_NAME]) == norm(l.get("player", ""))), None)
                if row is None:
                    l["result"] = "void"          # did not play: books void the bet
                else:
                    v = nm._val(row, l["stat"])
                    l["actual"] = v
                    l["box"] = {"min": row[nd.P_MIN], "pts": row[nd.P_PTS], "reb": row[nd.P_REB], "ast": row[nd.P_AST],
                                "tpm": row[nd.P_TPM], "tpa": row[nd.P_TPA], "fga": row[nd.P_FGA], "fta": row[nd.P_FTA],
                                "tov": row[nd.P_TOV]}
                    over = l["side"] == "Over"
                    diff = (v - l["point"]) if over else (l["point"] - v)
                    l["result"] = "win" if diff > 0 else "loss" if diff < 0 else "push"
            elif store.parse(l["commence"]) < void_cut:
                l["result"] = "void"
        if bk.settle(book, b):
            settled.append(b)
    return settled


# ---------------- pricing ----------------
def parse_props(ev_odds):
    """{(player_norm, market, point): {"name", "books": {book: {"Over": p, "Under": p}}}}"""
    out = {}
    for bkm in ev_odds.get("bookmakers", []):
        if not config.book_ok(bkm.get("key")):     # owner rule: allowed books only
            continue
        for m in bkm.get("markets", []):
            if not m["key"].startswith("player_"):
                continue
            for o in m.get("outcomes", []):
                who, side, pt, price = o.get("description"), o.get("name"), o.get("point"), o.get("price")
                if not who or side not in ("Over", "Under") or pt is None or not price or price <= 1:
                    continue
                price = config.net_price(bkm["key"], price)
                if price <= 1:
                    continue
                k = (norm(who), m["key"], float(pt))
                e = out.setdefault(k, {"name": who, "books": {}})
                e["books"].setdefault(bkm["key"], {})[side] = price
    return out


def price_line(entry):
    """Market no-vig over probability and the best price on each side."""
    fair = []
    best = {"Over": (0, None), "Under": (0, None)}
    for bkey, sides in entry["books"].items():
        for side, pr in sides.items():
            if pr > best[side][0]:
                best[side] = (pr, bkey)
        if "Over" in sides and "Under" in sides:
            io, iu = 1 / sides["Over"], 1 / sides["Under"]
            fair.append(io / (io + iu))
    if fair:
        p_mkt = sum(fair) / len(fair)
    elif best["Over"][0]:
        p_mkt = (1 / best["Over"][0]) / 1.045       # one-sided: strip a typical vig
    else:
        p_mkt = 1 - (1 / best["Under"][0]) / 1.045
    return p_mkt, best, len(entry["books"])


def only_market(ev, key):
    """A copy of an event that keeps only one market (team totals go to the value engine)."""
    return {**ev, "bookmakers": [{**b, "markets": [m for m in b.get("markets", []) if m["key"] == key]}
                                 for b in ev.get("bookmakers", [])]}


# ---------------- the run ----------------
SB, FOCUS = {}, {}


def run(state, manual, client, budget, ctx=None, only=None, look=None):
    from . import research
    p = state["params"]
    global SB, FOCUS
    SB = store.load("scoreboard.json", {}) or {}
    FOCUS = SB.get("focus") or sbm.focus(SB.get("by_stat"))
    if ctx is None:
        ctx = research.context()
        research.build_players(ctx)          # sets conviction (ctx["cv"]) and slate flags
    today, model = ctx["day"], ctx["model"]
    games = [g for g in ctx["games"] if g["state"] == "pre" and store.parse(g["start"]) > store.now() + timedelta(minutes=15)
             and (only is None or g["espn_id"] in only)]          # `only`: a per-game look prices just those games (run.prop_waves_due)
    if not games:
        write_board(ctx, {}, [], {}, [])
        return {"games": [], "spots": [], "note": "No NBA games left to bet today."}
    live_ids = {g["espn_id"] for g in games}

    # 1) every rotation player's projection on the slate (free), for the markets the owner wants
    spots, by_game = [], defaultdict(list)
    for e in ctx["entries"]:
        if e["game"] not in live_ids or e["out"] or e["minutes"] < MIN_MINUTES:
            continue
        if model.players[e["pid"]]["games"] < 8:
            continue
        for s in config.PROP_STATS:
            pr = dict(e["proj"][s])
            if pr["base"] < (0.8 if s == "tpm" else 2.0):
                continue
            pr.update(game=e["game"], status=e["status"], strength=abs(math.log(pr["mult"])))
            spots.append(pr)
            by_game[e["game"]].append(pr)
    spots.sort(key=lambda x: -x["strength"])

    # 2) map ESPN games to Odds API events (free) and choose which to price
    try:
        evs = client.events(SPORT)
    except Exception as ex:
        evs = []
        brain.note(state, "error", f"Couldn't list NBA events: {ex}")
    ev_by_pair = {frozenset((nick(e["home_team"]), nick(e["away_team"]))): e for e in evs}
    plan = []
    for g in games:
        e = ev_by_pair.get(frozenset((g["home_nick"].lower(), g["away_nick"].lower())))
        if not e:
            continue
        top = sorted(by_game[g["espn_id"]], key=lambda x: -x["strength"])[:8]
        if not top:
            continue
        stats = []
        for x in top:
            if x["stat"] not in stats:
                stats.append(x["stat"])
        # spend prop credits where the model has shown an edge on the market first; stats the market wins come last
        rank = {"edge": 0, "watch": 1, "skip": 2}
        edge_first = [st for st in nm.ODDS_KEY if FOCUS.get(st, {}).get("status") == "edge" and any(x["stat"] == st for x in by_game[g["espn_id"]])]
        stats = sorted(dict.fromkeys(edge_first + stats), key=lambda st: rank.get(FOCUS.get(st, {}).get("status", "watch"), 1))
        if config.boost_on():                       # Dec 17 boost window: every stat market the model prices, projected-strong ones first
            stats = list(dict.fromkeys(stats + [st for st in nm.ODDS_KEY if any(x["stat"] == st for x in by_game[g["espn_id"]])]))
        plan.append({"g": g, "e": e, "score": sum(x["strength"] for x in top[:5]), "stats": stats[:config.prop_stats_per_game()]})
    plan.sort(key=lambda x: -x["score"])

    lines, bought, tt_events = {}, [], []
    if p.get("props_enabled", True):
        for item in plan:
            left = budget.allowance - budget.spent_this_run
            if left < 1:
                break
            stats = item["stats"][:max(1, min(len(item["stats"]), left))]
            markets = [nm.ODDS_KEY[s] for s in stats]
            if left >= len(markets) + 1:
                markets.append(config.TEAM_TOTALS)        # team totals ride along when there's a credit for them
            if not budget.can(len(markets)):
                continue
            try:
                od = client.event_odds(SPORT, item["e"]["id"], markets)
            except Exception as ex:
                brain.note(state, "error", f"Prop odds failed for {item['e']['away_team']} @ {item['e']['home_team']}: {ex}")
                if "422" in str(ex) or "401" in str(ex):
                    break
                continue
            lines[item["g"]["espn_id"]] = (item["e"], parse_props(od))
            if config.TEAM_TOTALS in markets:
                tt_events.append(only_market({**item["e"], **od}, config.TEAM_TOTALS))
            bought.append(f"{item['g']['away']}@{item['g']['home']} ({', '.join(stats)}"
                          + (", team totals" if config.TEAM_TOTALS in markets else "") + ")")

    # 3) price every line we paid for
    key_stat = {v: k for k, v in nm.ODDS_KEY.items()}
    cands, skipped, gaps = [], {}, []
    A = anchor.load()
    anchored = anchor.ready(A)
    for eid, (e, props) in lines.items():
        g = next(x for x in games if x["espn_id"] == eid)
        projs = {(norm(x["name"]), x["stat"]): x for x in by_game[eid]}
        for (who, mkey, pt), entry in props.items():
            s = key_stat.get(mkey)
            pr = projs.get((who, s))
            if not pr:
                continue
            p_model = nm.p_over(pr, pt)
            p_mkt, best, nbooks = price_line(entry)
            if anchored:
                # model audit Nov 22: start from the market's price; the model moves it only as far as graded history
                # supports (anchor.json). An extreme disagreement is missing news, not value: flag it, don't bet it.
                gp_ = anchor.gap(p_model, p_mkt)
                if abs(gp_) > anchor.GAP_CAP:
                    gaps.append({"pid": pr["pid"], "name": pr["name"], "team": pr["team"], "opp": pr["opp"], "game": g["espn_id"],
                                 "start": g["start"], "stat": s, "line": pt, "model_side": "Over" if gp_ > 0 else "Under",
                                 "p_model": round(p_model, 3), "p_mkt": round(p_mkt, 3), "proj": pr["proj"],
                                 "minutes": pr["minutes"], "status": pr.get("status") or ""})
                    continue
                p_fin = anchor.prob(s, p_mkt, p_model, A)
            else:
                if FOCUS.get(s, {}).get("status") == "skip":
                    skipped[s] = skipped.get(s, 0) + 1          # the market alone has beaten the model here: don't pay the vig
                    continue
                w = sbm.stat_weight(SB, s, p["prop_model_weight"])
                p_fin = w * p_model + (1 - w) * p_mkt
            for side, pf, pm in (("Over", p_fin, p_model), ("Under", 1 - p_fin, 1 - p_model)):
                price, bkey = best[side]
                if not price:
                    continue
                ev = pf * price - 1
                agrees = (pr["proj"] > pt) if side == "Over" else (pr["proj"] < pt)
                sp = sorted(v[side] for v in entry["books"].values() if side in v)
                med = sp[len(sp) // 2] if len(sp) % 2 else (sp[len(sp) // 2 - 1] + sp[len(sp) // 2]) / 2
                cands.append({"pr": pr, "g": g, "e": e, "side": side, "point": pt, "price": price, "book": bkey,
                              "shop": {"median": round(med, 3), "gain": round(price / med - 1, 4), "n": len(sp)},
                              "p": pf, "p_model": pm, "p_mkt": p_mkt if side == "Over" else 1 - p_mkt, "ev": ev,
                              "agrees": agrees, "nbooks": nbooks, "market": mkey})
    cands.sort(key=lambda c: -c["ev"])
    LAST["cands"] = cands
    if anchored:
        save_gaps(ctx, gaps)
    if skipped:
        brain.note(state, "focus", "Skipped " + ", ".join(f"{n} {nm.STATS[k]} lines" for k, n in skipped.items())
                   + ": on the graded record the market alone beats the model in those stats, so the agent only bets "
                   + (", ".join(nm.STATS[k] for k, v in FOCUS.items() if v["status"] == "edge") or "stats still being measured") + ".")

    # keep a record of every line we saw, so line vs result history builds up
    try:
        from . import lines as linedb
        ldb = linedb.load()
        seen, infos = [], {}
        for eid, (e, props) in lines.items():
            g = next(x for x in games if x["espn_id"] == eid)
            projs = {(norm(x["name"]), x["stat"]): x for x in by_game[eid]}
            for (who, mkey, pt), entry in props.items():
                s_ = key_stat.get(mkey)
                pr = projs.get((who, s_))
                if not pr:
                    continue
                p_mkt, best, nbooks = price_line(entry)
                seen.append({"pid": pr["pid"], "stat": s_, "point": pt, "p_mkt": p_mkt, "p_model": nm.p_over(pr, pt),
                             "dk": entry["books"].get("draftkings"),
                             "w": p["prop_model_weight"], "over": best["Over"][0],
                             "under": best["Under"][0], "over_book": best["Over"][1], "under_book": best["Under"][1], "n": nbooks})
                infos[pr["pid"]] = {"name": pr["name"], "team": pr["team"], "opp": pr["opp"], "espn_id": eid, "start": g["start"],
                                    "cv": (ctx.get("cv") or {}).get(pr["pid"], {}),
                                    "lean": {**infos.get(pr["pid"], {}).get("lean", {}), s_: "Over" if pr["mult"] > 1 else "Under"}}
        if seen:
            linedb.record(ldb, ctx["day"].isoformat(), seen, infos)
            store.save(linedb.FILE, ldb, compact=True)
        # phone alert: high-conviction priced plays (the lean, with a real edge at the best price)
        from . import alerts, conviction as cvm
        best = {}
        for c in cands:
            k = (c["pr"]["pid"], c["pr"]["stat"])
            lean = "Over" if c["pr"]["proj"] > c["point"] else "Under"     # the side vs the line, not the matchup direction
            if c["side"] == lean and (k not in best or c["ev"] > best[k]["ev"]):
                best[k] = c
        items = []
        for (pid, st_), c in best.items():
            cvb = (ctx.get("cv") or {}).get(pid, {}).get(st_)
            if not cvb or c["ev"] < 0.04 or c["ev"] > config.MAX_EV:
                continue
            e0 = ldb["entries"].get(f"{ctx['day'].isoformat()}|{pid}|{st_}", {})
            n, why = cvm.final(cvb[0], cvb[1].split(" · "), ev=c["ev"], open_line=e0.get("first"), line=e0.get("line"),
                               lean_over=c["side"] == "Over")
            if n >= 4:
                items.append((f"play|{ctx['day']}|{pid}|{st_}|{c['side']}|{c['point']}",
                              f"{n}/5 {c['pr']['name']} {c['side'].upper()} {c['point']:g} {cvm.STATNAME[st_]} "
                              f"{market.to_american(c['price']):+d} {config.BOOK_NAMES.get(c['book'], c['book'])} "
                              f"({c['ev'] * 100:.0f}% edge; {', '.join(why[:3])})"))
        alerts.send(sorted(items, key=lambda x: x[1], reverse=True)[:6], "High-conviction plays")
    except Exception as ex:
        brain.note(state, "error", f"Line history failed: {ex}")

    # 4) bet: matchup must point the same way as the bet, edge must clear the bar
    placed, used = [], {l.get("player_id") for b in bk.open_bets(state["book"]) for l in b["legs"]}
    for c in cands:
        if len(placed) >= p["prop_max_bets"]:
            break
        pr = c["pr"]
        bar = config.ANCHOR_MIN_EDGE if anchored else p["prop_min_edge"]      # anchored edges are honest, so smaller
        need = bar * (1.5 if "question" in (pr["status"] or "").lower() or pr["status"] == "GTD" else 1)
        if not c["agrees"] or c["ev"] < need or c["ev"] > config.MAX_EV or pr["pid"] in used:
            continue
        pb = "matchup_over" if c["side"] == "Over" else "matchup_under"
        arm = state["arms"].setdefault(pb, brain._blank())
        if brain.benched(arm) and __import__("random").random() > 0.15:
            continue
        stake = brain.size(state, c["p"], c["price"], brain.arm_weight(arm))
        if stake < config.MIN_STAKE:
            continue
        leg = {"event_id": c["e"]["id"], "sport": SPORT, "commence": c["e"]["commence_time"],
               "home": c["e"]["home_team"], "away": c["e"]["away_team"], "market": c["market"],
               "outcome": f"{pr['name']} {c['side']}", "side": c["side"], "player": pr["name"],
               "player_id": pr["pid"], "stat": pr["stat"], "espn_id": c["g"]["espn_id"], "point": c["point"],
               "price": round(c["price"], 3), "book": c["book"], "fair_p": round(c["p_mkt"], 4),
               "close_p": None, "result": None, "shop": c.get("shop"), "look": look,
               "model": {"proj": pr["proj"], "base": pr["base"], "minutes": pr["minutes"], "mult": pr["mult"],
                         "sd": round(math.sqrt(max(pr.get("var") or 0, 0)), 2), "p_model": round(c["p_model"], 4),
                         "p_mkt": round(c["p_mkt"], 4),
                         "signals": [{"k": sg["k"], "v": sg.get("v"), "txt": sg["txt"]} for sg in pr["signals"] if sg["k"] != "ha"][:4]}}
        why = " · ".join(sg["txt"] for sg in pr["signals"][:3])
        b = bk.place(state["book"], [leg], stake, pb, ev=c["ev"], p=c["p"],
                     note=f"Proj {pr['proj']:.1f} vs line {c['point']:g} (norm {pr['base']:.1f}, {pr['minutes']:.0f} min). "
                          f"Model {c['p_model']:.0%} vs market {c['p_mkt']:.0%}. {why}")
        if b:
            placed.append(b)
            used.add(pr["pid"])

    # 5) team totals: value against the multi-book consensus, like the main board
    if tt_events:
        placed += brain.bet_on_board(state, tt_events)
        market.closing_update(bk.open_bets(state["book"]) + bk.open_bets(manual["book"]), tt_events)

    write_board(ctx, lines, cands, {e["id"]: e for e in tt_events}, bought, plan=plan)
    return {"games": games, "spots": spots, "bought": bought, "placed": placed, "cands": len(cands)}


def save_gaps(ctx, gaps):
    """Extreme model-vs-market disagreements (|logit gap| > anchor.GAP_CAP). These usually mean news the inputs don't
    have (a role change, a teammate out, a minutes limit), so they go to the Newsroom and Skeptic to check instead of
    being bet. agents/gaps.json keeps today's list (newest run wins for a player-stat)."""
    day = ctx["day"].isoformat()
    db = store.load("agents/gaps.json", {}) or {}
    items = {f"{x['pid']}|{x['stat']}": x for x in (db.get("items") or []) if db.get("day") == day}
    for x in gaps:
        items[f"{x['pid']}|{x['stat']}"] = {**x, "seen": store.iso(store.now())}
    rows = sorted(items.values(), key=lambda x: -abs(anchor.gap(x["p_model"], x["p_mkt"])))
    store.save("agents/gaps.json", {"day": day, "updated": store.iso(store.now()), "cap": anchor.GAP_CAP, "items": rows})


def write_board(ctx, lines, cands, tt_events, bought, plan=()):
    """props.json: the matchup board for the dashboard. Lines priced earlier today are kept when the
    morning or afternoon research run rebuilds the projections."""
    prev = store.load("props.json", {})
    same_day = prev.get("date") == ctx["day"].isoformat()
    priced = dict(prev.get("priced") or {}) if same_day else {}
    events_map = dict(prev.get("events") or {}) if same_day else {}
    tt = dict(prev.get("team_totals") or {}) if same_day else {}
    lhist = store.load("lines.json", {"entries": {}}).get("entries", {})
    for c in cands:
        k = f"{c['pr']['pid']}|{c['pr']['stat']}"
        cur = {"line": c["point"], "side": c["side"], "price": round(c["price"], 3), "am": market.to_american(c["price"]),
               "book": c["book"], "ev": round(c["ev"], 4), "p_model": round(c["p_model"], 3), "p_mkt": round(c["p_mkt"], 3),
               "event_id": c["e"]["id"], "market": c["market"], "nbooks": c["nbooks"], "at": store.iso(store.now())}
        le = (lhist.get(f"{ctx['day'].isoformat()}|{k}") or {})
        if le.get("first") is not None:
            cur["open"] = le["first"]
        if k not in priced or priced[k].get("at") != cur["at"] or cur["ev"] > priced[k]["ev"]:
            priced[k] = cur          # newest pricing wins; within one run keep the best side
    for eid, (e, _) in lines.items():
        events_map[e["id"]] = {"espn_id": eid, "commence": e["commence_time"], "home": e["home_team"], "away": e["away_team"]}
    for item in plan:
        events_map.setdefault(item["e"]["id"], {"espn_id": item["g"]["espn_id"], "commence": item["e"]["commence_time"],
                                                "home": item["e"]["home_team"], "away": item["e"]["away_team"]})
    for eid, ev in tt_events.items():
        rows = []
        for line in market.analyse_event(ev):
            if line["market"] != config.TEAM_TOTALS:
                continue
            rows.append({"team": line["outcomes"][0].get("desc"), "outcomes": [
                {"name": o["name"], "point": o["point"], "price": round(o["best"], 3), "am": market.to_american(o["best"]),
                 "book": o["book"], "fair_p": round(o["fair_p"], 4), "ev": round(o["fair_p"] * o["best"] - 1, 4)}
                for o in line["outcomes"]]})
        if rows:
            tt[eid] = {"home": ev["home_team"], "away": ev["away_team"], "commence": ev["commence_time"], "lines": rows}
    board = []
    for e in ctx["entries"]:
        if e["out"]:
            continue
        for s in config.PROP_STATS:
            pr = e["proj"][s]
            if pr["base"] < (0.8 if s == "tpm" else 2.0):
                continue
            item = {"pid": e["pid"], "name": e["name"], "team": e["team"], "opp": e["opp"], "home": e["home"],
                    "role": e["role"], "stat": s, "stat_name": nm.STATS[s], "proj": pr["proj"], "base": pr["base"],
                    "mult": pr["mult"], "minutes": e["minutes"], "status": e["status"], "start": e["start"],
                    "espn_id": e["game"], "lean": "Over" if pr["mult"] > 1 else "Under",
                    "strength": round(abs(math.log(pr["mult"])), 4),
                    "starter": (e["rw"] or {}).get("starter"),
                    "signals": [x for x in pr["signals"] if x["k"] != "ha"][:4]}
            item.update(priced.get(f"{e['pid']}|{s}", {}))
            board.append(item)
    board.sort(key=lambda x: -x["strength"])
    players = {norm(e["name"]): e["pid"] for e in ctx["entries"]}
    store.save("props.json", {"updated": store.iso(store.now()), "date": ctx["day"].isoformat(),
                              "priced_date": ctx["day"].isoformat() if cands else (prev.get("priced_date") if same_day else None),
                              "games": [{"home": g["home"], "away": g["away"], "start": g["start"], "espn_id": g["espn_id"],
                                         "state": g["state"]} for g in ctx["games"]],
                              "spots": board[:160], "priced": priced, "events": events_map, "players": players,
                              "team_totals": tt, "bought": bought or (prev.get("bought") if same_day else []),
                              "teams": ctx["model"].teams})


# ---------------- Closer: closing prices for open props (multi-agent framework, Nov 17) ----------------
def close_props(state, manual, client, budget, legs):
    """Buy the closing price for open player props about to tip (only their markets, one call per game), so every
    prop bet gets a closing-line value. If the book moved the line off our number, the new number is kept as
    close_line instead. Returns how many legs got a closing price."""
    now = store.now()
    todo = {}
    for l in legs:
        eid = l.get("event_id") or ""
        if not eid or ":" in eid:                      # logged from ESPN (no Odds API id): nothing to buy
            continue
        if l.get("close_at") and (now - store.parse(l["close_at"])).total_seconds() < 480:
            continue
        todo.setdefault(eid, set()).add(l["market"])
    n = 0
    for eid, mk in todo.items():
        mk = sorted(mk)
        if not budget.can(len(mk), essential=True):
            break
        try:
            od = client.event_odds(SPORT, eid, mk)
        except Exception as e:
            print(f"[closer] {eid}: {e}")
            continue
        props = parse_props(od)
        for l in legs:
            if l.get("event_id") != eid:
                continue
            who = norm(l.get("player") or l.get("outcome", "").rsplit(" ", 1)[0])
            entry = props.get((who, l["market"], float(l["point"])))
            if not entry:
                alts = [pt for (w, m, pt) in props if w == who and m == l["market"]]
                if alts:
                    l["close_line"] = min(alts, key=lambda x: abs(x - l["point"]))
                continue
            p_over, _best, _n = price_line(entry)
            l["close_p"] = round(p_over if l.get("side") == "Over" else 1 - p_over, 4)
            l["close_at"] = store.iso(now)
            l["close_mins"] = int((store.parse(l["commence"]) - now).total_seconds() // 60)
            n += 1
    return n
