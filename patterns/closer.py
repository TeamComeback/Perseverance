"""The Closer: matches today's slate to the live trends, checks today's context, stacks agreeing trends, flags conflicts."""
import json
from datetime import datetime, timezone

from agent import config

from . import data as D, gate as GT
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


def todays_matches(H, trends, stats, day, now=None, research=False, gate=None):
    """Every trend that fires on today's slate, fully scored. research=True also includes trends still under the
    testing minimum (Watching): they carry no score and can never be a pick, they only show what fits."""
    now = now or datetime.now(timezone.utc)
    lines = D.latest_game_lines(day)
    out_names = D.out_players()
    by = {t["id"]: t for t in trends}
    live = [t for t in trends if stats[t["id"]]["status"] != "Retired" and (research or stats[t["id"]].get("tested"))]
    cards = []

    def card(t, st, key, game, text, parts, extra):
        tested = bool(st.get("parts"))
        score = round(sum(st["parts"].values()) + sum(parts.values()), 1) if tested else None
        tier = E.tier_of(score, st, st["bh"]) if tested else "Pass"
        why, risk = R.MECH.get(t["mech"], ("", ""))
        cards.append({"trend": t["id"], "mkt": t["mkt"], "bet": t["bet"], "label": t["label"], "mech": t["mech"], "key": key,
                      "eid": game, "text": text, "score": score, "tier": tier, "parts": {**st["parts"], **parts} if tested else {},
                      "why": why, "risk": risk, "n": st["n"], "hit": st.get("hit"), "roi": st.get("roi"), "live_n": (st.get("live") or {}).get("n", 0),
                      "bh": st["bh"], "lean": bool(st.get("lean")), "status": st["status"], **extra})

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
                diff = pf - st.get("p0", pf)
                pm = row.get("pm")
                ag = E.NEUTRAL["agree"] if pm is None else 5 * E.clamp(((pm - 0.5) if t["bet"] == "over" else (0.5 - pm)) / 0.05)
                parts = {"market": round(15 * E.clamp((0.04 - diff) / 0.03), 1),
                         "context": 0 if out else (3 if stale else 7), "agree": round(ag, 1)}
                moved = GT.broken(t, GT.now_of(g)) if g else None
                gst = (gate or {}).get(t["id"], {}).get("gate") if moved else None
                card(t, st, row["key"], row.get("eid"), f"{row['name']} {t['bet']} {L[0]:g} {mkt.upper()}", parts,
                     {"line": L[0], "price": odds, "game": (f"{g['away']}@{g['home']}" if g.get("home") else f"{row['opp']} vs {row['team']}"), "player": row["name"],
                      "stale": stale, "out": out, "pid": row["pid"], "stat": mkt, "pmo": round(po, 4),
                      "now": ((row.get("F") or {}).get("close") or {}).get("_L"), "moved": moved, "gate": gst})
                cd = cards[-1]
                if moved and gst != "lifted" and cd["tier"] != "Pass":
                    cd["tier0"], cd["tier"], cd["lean"] = cd["tier"], "Pass", False     # line gate: research only until the line comes back
    cards.sort(key=lambda c: (TIER_ORDER[c["tier"]], -(c["score"] or 0)))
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


def script_of(c):
    """Which game script a fit points at: 'high' (fast, more scoring/volume), 'low', or None (a side bet has none)."""
    if c["mkt"] == "total":
        return "high" if c["bet"] == "over" else "low"
    if c["mkt"] in R.PROP_MARKETS or c["mkt"] in ("pts", "ast", "reb"):
        return "high" if c["bet"] == "over" else "low"
    return None


def fits(cards, lines):
    """Research view: EVERY trend that fits today's slate, grouped by game (nothing here is a play).
    Retired trends and players RotoWire lists as unlikely to play are left out. Compact on purpose: the page looks up
    each trend's label, record and reasons by id from the trends list.
    A conflict is the same player-and-stat (or the game total) with trends pointing both over and under."""
    games, players, dirs = {}, {}, {}
    for c in cards:
        if c.get("out") or c["status"] == "Retired":
            continue
        eid = c.get("eid") or c["key"]
        g = games.setdefault(eid, {"eid": eid, "game": c.get("game"), "start": (lines.get(eid) or {}).get("start"), "fits": []})
        status = "Leaning" if c.get("lean") else c["status"]
        g["fits"].append({"t": c["trend"], "x": c["text"], "m": c["mkt"], "b": c["bet"], "l": c.get("line"), "s": status,
                          "sc": c["score"], "stale": bool(c.get("stale")), **({"p": c["player"]} if c.get("player") else {})})
        if c.get("player"):
            players.setdefault(c["player"], set()).add(c["trend"])
        if c["mkt"] != "side":
            dirs.setdefault((eid, c.get("player") or "TOTAL", c["mkt"]), set()).add(c["bet"])
    out = []
    for g in games.values():
        g["n"] = len(g["fits"])
        g["lean"] = sum(1 for f_ in g["fits"] if f_["s"] == "Leaning")
        g["conflicts"] = sum(1 for k, v in dirs.items() if k[0] == g["eid"] and len(v) > 1)
        g["fits"].sort(key=lambda f_: ({"Leaning": 0, "Building": 1, "Watching": 2}.get(f_["s"], 3), -(f_["sc"] or 0)))
        out.append(g)
    out.sort(key=lambda g: (-g["lean"], -g["n"]))
    return {"games": out, "players": {k: len(v) for k, v in players.items() if len(v) >= 2},
            "total": sum(g["n"] for g in out)}
