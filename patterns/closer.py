"""The Closer: matches today's slate to the live trends, checks today's context, stacks agreeing trends, flags conflicts."""
import json
from datetime import datetime, timezone

from agent import config

from . import data as D
from . import engine as E
from . import registry as R
from .stats import PRICE, nv

TIER_ORDER = {"Confident": 0, "Consider": 1, "Pass": 2}
SCRIPT = {("total", "over"): "high", ("total", "under"): "low"}


def _kalshi_p_over(day, eid):
    p = config.DATA / "kalshi" / f"{day}.json"
    if not p.exists():
        return None
    try:
        g = (json.load(open(p)).get("games") or {}).get(eid) or {}
    except Exception:
        return None
    return (g.get("pre") or g.get("open") or {}).get("p_over")


def _adjusted(moved):
    """15 points if the line has not moved toward the trend's side, down to 0 once it has moved 2+ points."""
    return 15 * E.clamp((2.0 - moved) / 1.5)


def _started(start, now):
    try:
        return bool(start) and datetime.fromisoformat(start.replace("Z", "+00:00")) <= now
    except Exception:
        return False


def todays_matches(H, trends, stats, day, now=None):
    """Every trend that fires on today's slate, fully scored."""
    now = now or datetime.now(timezone.utc)
    lines = D.latest_game_lines(day)
    out_names = D.out_players()
    by = {t["id"]: t for t in trends}
    live = [t for t in trends if stats[t["id"]].get("tested") and stats[t["id"]]["status"] != "Retired"]
    cards = []

    def card(t, st, key, game, text, parts, extra):
        score = round(sum(st["parts"].values()) + sum(parts.values()), 1)
        tier = E.tier_of(score, st, st["bh"])
        why, risk = R.MECH.get(t["mech"], ("", ""))
        cards.append({"trend": t["id"], "mkt": t["mkt"], "bet": t["bet"], "label": t["label"], "mech": t["mech"], "key": key,
                      "eid": game, "text": text, "score": score, "tier": tier, "parts": {**st["parts"], **parts},
                      "why": why, "risk": risk, "n": st["n"], "hit": st["hit"], "roi": st["roi"], "live_n": (st.get("live") or {}).get("n", 0),
                      "bh": st["bh"], "lean": bool(st.get("lean")), **extra})

    # ---- game sides and totals
    for eid, g in lines.items():
        if g.get("tot") is None or g.get("sp") is None:
            continue
        stale = _started(g.get("start"), now)
        for team, opp, home in ((g["home"], g["away"], True), (g["away"], g["home"], False)):
            sp = g["sp"] if home else -g["sp"]
            r = D.team_row(H, day, team, opp, home, sp, g["tot"], g.get("mv"))
            if not r:
                continue
            for t in live:
                if t["mkt"] != "side" or not E.fires(t, r):
                    continue
                st = stats[t["id"]]
                moved = -(r.get("sp_move") or 0)
                parts = {"market": round(_adjusted(moved), 1) if r.get("sp_move") is not None else E.NEUTRAL["market"],
                         "context": 3 if stale else 7, "agree": E.NEUTRAL["agree"]}
                card(t, st, f"{day} {team}", eid, f"{team} {sp:+g} vs {opp}", parts,
                     {"line": sp, "price": PRICE, "game": f"{g['away']}@{g['home']}", "stale": stale})
        r = D.total_row(H, day, g["home"], g["away"], g["sp"], g["tot"], g.get("mv"))
        if r:
            ko = _kalshi_p_over(day, eid)
            for t in live:
                if t["mkt"] != "total" or not E.fires(t, r):
                    continue
                st = stats[t["id"]]
                mv = r.get("tot_move")
                moved = None if mv is None else (mv if t["bet"] == "over" else -mv)
                ag = E.NEUTRAL["agree"] if ko is None else 5 * E.clamp(((ko - 0.5) if t["bet"] == "over" else (0.5 - ko)) / 0.05)
                parts = {"market": round(_adjusted(moved), 1) if moved is not None else E.NEUTRAL["market"],
                         "context": 3 if stale else 7, "agree": round(ag, 1)}
                card(t, st, f"{day} {g['away']}@{g['home']}", eid, f"{t['bet'].capitalize()} {g['tot']:g}  {g['away']}@{g['home']}",
                     parts, {"line": g["tot"], "price": PRICE, "game": f"{g['away']}@{g['home']}", "stale": stale})
    # ---- props
    for mkt in R.PROP_MARKETS:
        for row in D.build_prop_rows(H, mkt, days={day}):
            if row.get("actual") is not None:
                continue
            g = lines.get(row.get("eid")) or {}
            stale = _started(g.get("start"), now)
            for t in live:
                if t["mkt"] != mkt:
                    continue
                mode = "close" if R.needs_close(t) else "open"
                F = (row.get("F") or {}).get(mode)
                if not E.fires(t, F):
                    continue
                st = stats[t["id"]]
                L = F["_L"]
                po = nv(L[1], L[2])
                pf, odds = (po, L[1]) if t["bet"] == "over" else (1 - po, L[2])
                out = row["name"].lower() in out_names
                diff = pf - st["p0"]
                pm = row.get("pm")
                ag = E.NEUTRAL["agree"] if pm is None else 5 * E.clamp(((pm - 0.5) if t["bet"] == "over" else (0.5 - pm)) / 0.05)
                parts = {"market": round(15 * E.clamp((0.04 - diff) / 0.03), 1),
                         "context": 0 if out else (3 if stale else 7), "agree": round(ag, 1)}
                card(t, st, row["key"], row.get("eid"), f"{row['name']} {t['bet']} {L[0]:g} {mkt.upper()}", parts,
                     {"line": L[0], "price": odds, "game": f"{row['opp']} vs {row['team']}", "player": row["name"],
                      "stale": stale, "out": out})
    cards.sort(key=lambda c: (TIER_ORDER[c["tier"]], -c["score"]))
    return cards


def stack(cards):
    """Group the playable cards by game; mark agreeing and conflicting game scripts."""
    games = {}
    for c in cards:
        if c["tier"] == "Pass":
            continue
        games.setdefault(c.get("eid") or c["key"], []).append(c)
    out = []
    for eid, cs in games.items():
        scripts = {}
        for c in cs:
            s = SCRIPT.get((c["mkt"], c["bet"])) or ("high" if c["mkt"] in R.PROP_MARKETS and c["bet"] == "over" else
                                                       "low" if c["mkt"] in R.PROP_MARKETS else None)
            if s:
                scripts.setdefault(s, []).append(c["text"])
        entry = {"eid": eid, "game": cs[0].get("game"), "cards": [c["text"] for c in cs]}
        if len(cs) >= 2:
            entry["kind"] = "conflict" if len(scripts) > 1 else "stack"
            entry["note"] = ("These point at opposite game scripts (fast vs slow); treat as a conflict, not a confirmation."
                             if len(scripts) > 1 else "More than one trend points at this game; read them as one script, not as separate edges.")
            out.append(entry)
    return out
