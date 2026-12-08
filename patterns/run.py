"""Patterns runner: daily (light) and weekly (deep review). Reads local files only: zero Odds API credits."""
import json
from datetime import date, timedelta

from agent import config, store

from . import closer, data as D, engine as E, leads as LD, registry as R, stack as SK, gate as GT
from .stats import PRICE

VERSION = 1
START = "2026-11-30"          # the day Patterns was built; seed trends are registered on their first run
KEEP_DAYS = 60
PICK_TIERS = ("Confident", "Consider")


def _load(name, default):
    p = LD.path(name)
    return json.load(open(p)) if p.exists() else default


def _save(name, obj, compact=False):
    p = LD.path(name)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":")) if compact else json.dump(obj, f, indent=1)
    tmp.replace(p)


def _load_sims():
    p = config.DATA / "sims.json"
    try:
        return json.load(open(p))
    except Exception:
        return None


def inventory(H, rows_by_mkt):
    """How much data there is to test on, so the owner can see what a trend is standing on."""
    games = [g for g in H.games if g.get("st") == 2]
    lined = [g for g in games if (g.get("line") or {}).get("spread") is not None]
    out = {"box_scores": {"games": len(H.games), "first": H.games[0]["d"] if H.games else None,
                          "last": H.games[-1]["d"] if H.games else None, "players": len(H.P)},
           "game_lines": {"games_with_lines": len(lined), "first": min((g["d"] for g in lined), default=None),
                          "last": max((g["d"] for g in lined), default=None)}, "markets": {}}
    for m, rows in rows_by_mkt.items():
        graded = [r for r in rows if (r.get("result") is not None if m in ("side", "total") else r.get("actual") is not None)]
        days = sorted({r["day"] for r in graded})
        out["markets"][m] = {"rows": len(rows), "graded": len(graded), "days": len(days),
                             "first": days[0] if days else None, "last": days[-1] if days else None}
    return out


# ---------------------------------------------------------------- paper picks
def _final_lookup(H):
    fin = {}
    for g in H.games:
        ab = list(g["teams"])
        home = next((t for t in ab if g["teams"][t].get("home")), None)
        if not home:
            continue
        away = ab[0] if ab[1] == home else ab[1]
        fin[(g["d"], home, away)] = (g["teams"][home].get("score"), g["teams"][away].get("score"))
    return fin


def grade_picks(picks, H):
    fin = _final_lookup(H)
    for p in picks:
        if p.get("result") is not None:
            continue
        res = None
        if p["mkt"] in ("side", "total"):
            away, home = p["game"].split("@")
            d0 = date.fromisoformat(p["day"])
            sc = None
            for k in (0, 1, -1):
                sc = fin.get(((d0 + timedelta(days=k)).isoformat(), home, away))
                if sc:
                    break
            if not sc or sc[0] is None:
                continue
            if p["mkt"] == "side":
                margin = (sc[0] - sc[1]) if p["team"] == home else (sc[1] - sc[0])
                c = margin + p["line"]
                res = None if c is None else ("push" if c == 0 else ("win" if c > 0 else "loss"))
            else:
                pts = sc[0] + sc[1]
                res = "push" if pts == p["line"] else ("win" if (pts > p["line"]) == (p["bet"] == "over") else "loss")
        else:
            f = config.DATA / "dk" / f"{p['day']}.json"
            if not f.exists():
                continue
            try:
                r = (json.load(open(f)).get("props") or {}).get(p["key"]) or {}
            except Exception:
                continue
            if r.get("actual") is None:
                continue
            if r.get("res") == "dnp":
                res = "void"
            else:
                res = "push" if r["actual"] == p["line"] else ("win" if (r["actual"] > p["line"]) == (p["bet"] == "over") else "loss")
        if res:
            p["result"] = res
            p["units"] = (p["price"] - 1) if res == "win" else (-1.0 if res == "loss" else 0.0)
    return picks


def lock_picks(picks, cards, day):
    have = {(p["day"], p["trend"], p["key"]) for p in picks}
    for c in cards:
        if c["tier"] not in PICK_TIERS or c.get("stale") or c.get("out") or (day, c["trend"], c["key"]) in have:
            continue
        p = {"day": day, "trend": c["trend"], "mkt": c["mkt"], "bet": c["bet"], "key": c["key"], "text": c["text"],
             "line": c["line"], "price": round(c["price"], 3), "tier": c["tier"], "score": c["score"], "game": c.get("game"),
             "result": None}
        if c["mkt"] == "side":
            p["team"] = c["text"].split()[0]
        picks.append(p)
    return picks


def ledger(picks):
    out = {}
    for tier in PICK_TIERS:
        ps = [p for p in picks if p["tier"] == tier]
        done = [p for p in ps if p.get("result") in ("win", "loss", "push")]
        w, l = sum(1 for p in done if p["result"] == "win"), sum(1 for p in done if p["result"] == "loss")
        out[tier] = {"picks": len(ps), "graded": len(done), "wins": w, "losses": l, "units": round(sum(p.get("units", 0) for p in done), 2)}
    return out


# ---------------------------------------------------------------- the run
def run(mode="daily", day=None, log=print):
    day = day or store.et_now().date().isoformat()
    H = D.History(D.load_games())
    sides, totals = D.build_game_rows(H)
    rows = {"side": sides, "total": totals}
    for m in R.PROP_MARKETS:
        rows[m] = D.build_prop_rows(H, m)
    trends = LD.all_trends()
    state = _load("state.json", {"version": VERSION, "reg": {}, "picks": [], "days": []})
    for t in trends:
        state["reg"].setdefault(t["id"], day if day > START else START)
    stats = E.evaluate(trends, rows, state["reg"])
    try:
        gate = GT.study(trends, rows)
    except Exception as e:
        log(f"[patterns] line gate study failed: {e}")
        gate = {}
    cards = closer.todays_matches(H, trends, stats, day, research=True, gate=gate)
    lines = D.latest_game_lines(day)
    fits = closer.fits(cards, lines)
    state.setdefault("sgps", [])
    try:                                    # game stacks: bets with the most distinct reasons per game + prop SGP ideas (research only)
        sims_doc = _load_sims()
        board = SK.build_board(day, cards, lines, sims_doc, None)
        state["sgps"] = SK.lock_sgps(SK.grade_sgps(state["sgps"]), board, day)
    except Exception as e:                  # never let the stack builder take down the trend run
        log(f"[patterns] stacks failed: {e}")
        board, sims_doc = [], _load_sims()
    try:
        overview = SK.game_overview(cards, lines, sims_doc, day, gate)
    except Exception as e:
        log(f"[patterns] overview failed: {e}")
        overview = {}
    try:                                    # Trend of the game (Dec 8): every side/total trend on each game, ranked, with proof labels
        from . import game_trends as GTR
        GTR.run(H, trends, stats, cards, lines, sims_doc, day, _save, _load)
    except Exception as e:
        log(f"[patterns] game trends failed: {e}")
    stacks = closer.stack(cards)
    state["picks"] = grade_picks(state["picks"], H)
    state["picks"] = lock_picks(state["picks"], cards, day)
    state["picks"] = [p for p in state["picks"] if p["day"] >= (date.fromisoformat(day) - timedelta(days=KEEP_DAYS)).isoformat()]
    state["sgps"] = [p for p in state["sgps"] if p["day"] >= (date.fromisoformat(day) - timedelta(days=KEEP_DAYS * 2)).isoformat()]
    counts = {s: sum(1 for t in trends if stats[t["id"]]["status"] == s) for s in ("Confident", "Consider", "Building", "Watching", "Retired")}
    state["days"] = [d for d in state["days"] if d["day"] != day][-KEEP_DAYS:] + [{"day": day, "counts": counts, "cards": len(cards)}]
    state["days"].sort(key=lambda d: d["day"])
    rows_out = []
    for t in trends:
        st = stats[t["id"]]
        why, risk = R.MECH.get(t["mech"], ("", ""))
        rows_out.append({"id": t["id"], "mkt": t["mkt"], "bet": t["bet"], "label": t["label"], "mech": t["mech"], "fam": t["fam"],
                         "registered": state["reg"][t["id"]], "source": t.get("source", ""), "why": why, "risk": risk,
                         "when": [f"{f} {R.SYM[op]} {v:g}" for f, op, v in t["when"]],
                         "price": "closing" if R.needs_close(t) else ("flat -110" if t["mkt"] in ("side", "total") else "morning"),
                         **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in st.items()}})
    rows_out.sort(key=lambda r: ({"Confident": 0, "Consider": 1, "Building": 2, "Watching": 3, "Retired": 4}[r["status"]], -(r.get("score") or -1)))
    doc = {"version": VERSION, "updated": store.iso(store.now()), "day": day, "mode": mode, "start": START,
           "markets": R.MARKETS, "data": inventory(H, rows), "baselines": E.baselines(rows),
           "params": {"fdr_q": E.FDR_Q, "min_n": E.MIN_N, "live_n": E.LIVE_N, "confident": E.CONFIDENT, "consider": E.CONSIDER,
                      "prior_n": 40, "price": PRICE, "intake_day": LD.MAX_PER_DAY, "intake_week": LD.MAX_PER_WEEK},
           "counts": counts, "trends": rows_out, "today": {"cards": [c for c in cards if c["tier"] != "Pass" or c.get("lean")], "matches": len(cards), "stacks": stacks, "fits": fits, "board": board, "overview": overview},
           "gate": gate, "ledger": ledger(state["picks"]), "sgp_ledger": SK.sgp_ledger(state["sgps"]), "sgp_recent": state["sgps"][-24:], "picks": state["picks"][-80:], "history": state["days"][-30:],
           "leads": {"registered": len(LD.load()["leads"]), "recent": LD.load()["leads"][-8:]}}
    _save("patterns.json", doc, compact=True)
    _save("state.json", state)
    top = [c for c in cards if c["tier"] in PICK_TIERS][:8]
    _save("top.json", {"day": day, "updated": doc["updated"], "counts": counts, "cards": top, "stacks": stacks,
                       "note": "Patterns: only trends past the correction, with 25+ live bets and a mechanism, are Confident."})
    log(f"[patterns] {mode} {day}: {len(trends)} trends ({counts}), {len(cards)} matches today, "
        f"{sum(1 for c in cards if c['tier'] == 'Confident')} Confident / {sum(1 for c in cards if c['tier'] == 'Consider')} Consider")
    return doc
