"""Trend of the game (Dec 8 2026): for each game tonight, the trends that apply to it, ranked by how much they matter,
each written as a plain fact about THIS game with a proof label saying whether that kind of trend has beaten the line.

Built from what Patterns already computes on every run: every side and total rule that fires today (research=True cards,
Watching ones included) with its full record against the closing line. Facts carry tonight's own numbers (streak length,
the head-to-head record, how far the line moved). Proof labels:
  Holding        the rule is Confident or Consider in Patterns (past the multiple-testing correction, with live bets)
  No edge yet    tested on 40+ past games and it hasn't beaten the price
  Watching       fewer than 40 past games: a story, not evidence
Head-to-head facts also carry docs/data/h2h.json's own test (did a pair's past record predict the next meeting?).
Ranking: proof first, then how strong tonight's fact is, with a nudge for the situation and head-to-head families.
The model's own read (Perseverance's 10,000 sims) is shown beside each trend: agrees / disagrees.
Every game's headline trend is logged and graded the next day against ESPN's closing line, so the card keeps a record.
Research only: nothing here places a bet or changes the model."""
import json
from datetime import date, timedelta

from agent import config

from . import data as D

PROOF_N = 40
FAM_BONUS = {"situation": 0.6, "h2h": 0.6, "streak": 0.4, "market": 0.3, "schedule": 0.3}
TIER_W = {"Confident": 4.0, "Consider": 3.0}


def _f1(v):
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _rec(xs, word_hi, word_lo):
    """[1,0,1,1] -> '3-1' from the hi side's view."""
    hi = sum(1 for x in xs if x == 1)
    return hi, len(xs) - hi


def _facts(t, r, H, day, team, opp, g):
    """The specific numbers behind a rule firing tonight, in words."""
    out = []
    feats = {f for f, _, _ in t.get("when") or []}
    if "streak" in feats and r.get("streak"):
        s = r["streak"]
        out.append(f"{team} has {'won' if s > 0 else 'lost'} {abs(s)} straight")
    if "opp_streak" in feats and r.get("opp_streak"):
        s = r["opp_streak"]
        out.append(f"{opp} has {'won' if s > 0 else 'lost'} {abs(s)} straight")
    if ("fav" in feats or "sp" in feats) and r.get("sp") is not None:
        sp = r["sp"]
        out.append(f"{team} is a {_f1(abs(sp))}-point {'favorite' if sp < 0 else 'underdog'} tonight" if sp else f"{team} is a pick'em tonight")
    if "lost_last_mtg" in feats:
        m = H.meetings(team, opp, day)
        if m:
            e = m[-1]
            out.append(f"{team} lost the last meeting {int(e['pf'])}-{int(e['pa'])} ({e['d']})")
    if "h2h_cov5" in feats:
        cov = [e["cov"] for e in H.meetings(team, opp, day) if e["cov"] is not None]
        w, l = _rec(cov, "", "")
        out.append(f"{team} is {w}-{l} against the spread in the last {len(cov)} lined meetings")
    if "h2h_ou5" in feats:
        ms = [e for e in H.meetings(g["home"], g["away"], day) if e["ov"] is not None]
        o = sum(e["ov"] for e in ms)
        avg = sum(e["tpts"] - e["tot"] for e in ms) / len(ms) if ms else 0
        lead = f"Under is {len(ms) - o}-{o}" if o * 2 < len(ms) else f"Over is {o}-{len(ms) - o}"
        out.append(f"{lead} in the last {len(ms)} lined {g['away']}-{g['home']} meetings (avg {'+' if avg >= 0 else ''}{_f1(avg)} vs the total)")
    if "tot_move" in feats and r.get("tot_move") is not None:
        o = g["tot"] - r["tot_move"]
        out.append(f"Total moved {'up' if r['tot_move'] > 0 else 'down'} {_f1(abs(r['tot_move']))} since the open ({_f1(o)} → {_f1(g['tot'])})")
    if "sp_move" in feats and r.get("sp_move") is not None:
        out.append(f"Line moved {_f1(abs(r['sp_move']))} {'toward' if r['sp_move'] < 0 else 'away from'} {team} since the open")
    if "last_margin" in feats and r.get("last_margin") is not None:
        lm = r["last_margin"]
        out.append(f"{team} {'won' if lm > 0 else 'lost'} by {abs(lm)} last game")
    if "opp_last_margin" in feats and r.get("opp_last_margin") is not None:
        lm = r["opp_last_margin"]
        out.append(f"{opp} {'won' if lm > 0 else 'lost'} by {abs(lm)} last game")
    if "ats10" in feats and r.get("ats10") is not None:
        out.append(f"{team} covered {round(r['ats10'] * 10)} of its last 10")
    if "opp_ats10" in feats and r.get("opp_ats10") is not None:
        out.append(f"{opp} covered {round(r['opp_ats10'] * 10)} of its last 10")
    if "ou_avg" in feats and r.get("ou_avg") is not None:
        out.append(f"the two teams' last 10 went over {round(r['ou_avg'] * 100)}% of the time")
    if "tot_gap" in feats and r.get("tot_gap") is not None:
        out.append(f"the total is {_f1(abs(r['tot_gap']))} {'above' if r['tot_gap'] > 0 else 'below'} their recent scoring")
    if feats & {"rest", "opp_rest", "rest_adv", "g4", "opp_g4", "min_rest", "any_b2b", "both_rested"}:
        ra, rb = r.get("rest"), r.get("opp_rest")
        if ra is not None and rb is not None:
            rs = lambda x: "back-to-back" if x == 1 else f"{x} days rest"
            out.append(f"{team} on {rs(ra)}, {opp} on {rs(rb)}")
    return out


def _strength(t, r):
    """How far past the rule's threshold tonight's number sits (0 at the threshold, up to 1)."""
    best = 0.0
    for f, op, v in t.get("when") or []:
        x = r.get(f)
        if x is None or op == "eq":
            continue
        span = {"streak": 3, "opp_streak": 3, "h2h_cov5": 0.25, "h2h_ou5": 0.25, "tot_move": 4, "sp_move": 2, "last_margin": 15,
                "opp_last_margin": 15, "ats10": 0.3, "opp_ats10": 0.3, "ou_avg": 0.3, "tot_gap": 6}.get(f)
        if span:
            best = max(best, min(1.0, abs(x - v) / span))
    return best


def _proof(st, fam, h2h_sig):
    n, hit, tier = st.get("n") or 0, st.get("hit"), st.get("tier") or "Pass"
    live = (st.get("live") or {}).get("n", 0)
    if tier in TIER_W:
        lab, cls = f"Holding · {tier}", "pos"
    elif n >= PROOF_N:
        lab, cls = "No edge yet", "dim"
    else:
        lab, cls = "Watching · small sample", "gold"
    w = st.get("wins") if st.get("wins") is not None else round((hit or 0) * n)
    rec = f"{w}-{n - w} ({round((hit or 0) * 100)}%) in {n} past games" if n else "no past games yet"
    txt = rec + (f", {live} since it was registered" if live else "")
    if fam == "h2h" and h2h_sig:
        txt += f". Head-to-head records tested on {h2h_sig.get('n')} games: {h2h_sig.get('verdict')}"
    return {"label": lab, "cls": cls, "txt": txt, "n": n, "hit": hit}


def _model(t, r, g, sim, team, home):
    """Does Perseverance's sim agree with the trend's side? (None when there is no sim or the gap is under a point.)"""
    if not sim:
        return None
    if t["mkt"] == "total":
        tot = (sim.get("total") or [None])[0]
        if tot is None:
            return None
        gap = tot - g["tot"]
        if abs(gap) < 1:
            return {"txt": f"model total {_f1(tot)}: no lean", "agree": None}
        side = "over" if gap > 0 else "under"
        return {"txt": f"model total {_f1(tot)} leans {side}", "agree": side == t["bet"]}
    m = sim.get("margin")
    if m is None:
        return None
    mine = m if home else -m                     # team's own projected margin
    sp = r.get("sp") or 0
    edge = mine + sp
    if abs(edge) < 1:
        return {"txt": f"model has {team} by {_f1(mine)}: right on the number", "agree": None}
    return {"txt": f"model has {team} {'by' if mine >= 0 else 'losing by'} {_f1(abs(mine))} vs a {sp:+g} line", "agree": edge > 0}


def build(H, trends, stats, cards, lines, sims_doc, day, h2h_doc=None):
    by = {t["id"]: t for t in trends}
    sims = (sims_doc or {}).get("games") or {} if (sims_doc or {}).get("date") == day else {}
    sig = (h2h_doc or {}).get("signal") or {}
    out = {}
    for eid, g in lines.items():
        if g.get("tot") is None or g.get("sp") is None:
            continue
        rows = {}
        for team, opp, home in ((g["home"], g["away"], True), (g["away"], g["home"], False)):
            r = D.team_row(H, day, team, opp, home, g["sp"] if home else -g["sp"], g["tot"], g.get("mv"))
            if r:
                rows[team] = (r, opp, home)
        rt = D.total_row(H, day, g["home"], g["away"], g["sp"], g["tot"], g.get("mv"))
        items = []
        for c in cards:
            if c.get("eid") != eid or c["mkt"] not in ("side", "total") or c.get("status") == "Retired":
                continue
            t, st = by.get(c["trend"]), stats.get(c["trend"]) or {}
            if not t:
                continue
            if t["mkt"] == "side":
                team = c["key"].split(" ", 1)[1]
                if team not in rows:
                    continue
                r, opp, home = rows[team]
                bet_txt = f"{team} {r['sp']:+g}"
            else:
                if not rt:
                    continue
                r, team, opp, home = rt, g["home"], g["away"], True
                bet_txt = f"{t['bet'].capitalize()} {_f1(g['tot'])}"
            facts = _facts(t, r, H, day, team, opp, g)
            pf = _proof({**st, "tier": c.get("tier")}, t["fam"], sig.get("total" if t["mkt"] == "total" else "spread"))
            md = _model(t, r, g, sims.get(eid), team, home)
            strength = _strength(t, r)
            z = st.get("z") or 0
            # a situation that fires on a big share of all games (n 600+) and hasn't beaten the line says little about THIS game
            common = 0.8 if (st.get("n") or 0) >= 600 and c.get("tier") not in TIER_W else 0
            score = (TIER_W.get(c.get("tier"), 0) + max(-1.0, min(3.0, z)) * min(1.0, (st.get("n") or 0) / 150)
                     + strength + FAM_BONUS.get(t["fam"], 0) + (0.3 if md and md.get("agree") else 0) - common)
            items.append({"id": t["id"], "mkt": t["mkt"], "bet": t["bet"], "team": team if t["mkt"] == "side" else None, "fam": t["fam"],
                          "x": (facts[0] + (" · " + "; ".join(facts[1:3]) if len(facts) > 1 else "")) if facts else t["label"],
                          "label": t["label"], "pick": bet_txt, "proof": pf, "model": md, "score": round(score, 2)})
        # one row per fact and bet (two rules on the same line move are one trend: the stronger record speaks, the other
        # is kept as 'also'); strongest first
        items.sort(key=lambda i: -i["score"])
        seen, uniq = {}, []
        for i in items:
            k = (i["x"], i["pick"])
            if k in seen:
                seen[k].setdefault("also", []).append({"label": i["label"], "proof": i["proof"]["txt"]})
                continue
            seen[k] = i
            uniq.append(i)
        # trends that point opposite ways on the same market
        conflict = None
        for mkt in ("total", "side"):
            sides = {(i["bet"] if mkt == "total" else i["team"]) for i in uniq[:4] if i["mkt"] == mkt}
            if len(sides) > 1:
                conflict = f"Trends split on the {'total' if mkt == 'total' else 'side'}: " + " vs ".join(sorted(sides, key=str))
                break
        out[eid] = {"game": f"{g['away']}@{g['home']}", "items": uniq[:8], "n": len(uniq), "conflict": conflict,
                    "head": uniq[0] if uniq else None}
    return out


# ---------------------------------------------------------------- grading the headline trend
def grade(log, H):
    """log: {day: {eid: {id, mkt, bet, team, game}}} -> fills 'res' (1 win, 0 loss, None push) from ESPN's closing line."""
    for day, games in log.items():
        for eid, x in games.items():
            if x.get("res") is not None or x.get("void"):
                continue
            home_away = x["game"].split("@")
            team = x["team"] if x["mkt"] == "side" else home_away[1]
            hit = next((e for e in H.team.get(team, []) if e["d"] == day), None)
            if not hit:
                if date.fromisoformat(day) < date.today() - timedelta(days=3):
                    x["void"] = 1
                continue
            v = hit["cov"] if x["mkt"] == "side" else hit["ov"]
            if v is None:
                x["void"] = 1
                continue
            x["res"] = int(v == 1) if (x["mkt"] == "side" or x["bet"] == "over") else int(v == 0)
    return log


def record(log):
    w = l = 0
    fams = {}
    for games in log.values():
        for x in games.values():
            if x.get("res") is None:
                continue
            w += x["res"]
            l += 1 - x["res"]
            f = fams.setdefault(x.get("fam") or "?", [0, 0])
            f[0 if x["res"] else 1] += 1
    return {"w": w, "l": l, "fams": fams}


def run(H, trends, stats, cards, lines, sims_doc, day, save, load):
    h2h = None
    try:
        h2h = json.load(open(config.DATA / "h2h.json"))
    except Exception:
        pass
    games = build(H, trends, stats, cards, lines, sims_doc, day, h2h)
    log = load("game_trends_log.json", {})
    log.setdefault(day, {})
    for eid, gm in games.items():
        hd = gm["head"]
        if hd and (eid not in log[day] or log[day][eid].get("res") is None):
            log[day][eid] = {"id": hd["id"], "mkt": hd["mkt"], "bet": hd["bet"], "team": hd["team"], "fam": hd["fam"],
                             "game": gm["game"], "x": hd["x"]}
    log = grade({d: v for d, v in log.items() if d >= (date.fromisoformat(day) - timedelta(days=120)).isoformat()}, H)
    save("game_trends_log.json", log)
    recent = []
    for d in sorted(log, reverse=True)[:7]:
        for x in log[d].values():
            if x.get("res") is not None:
                recent.append({"day": d, "game": x["game"], "x": x["x"], "res": x["res"]})
    doc = {"day": day, "games": games, "record": record(log), "recent": recent[:10],
           "note": "Research only. Headline = the strongest trend on the game (proof first). Graded on ESPN's closing line."}
    save("game_trends.json", doc)
    return doc
