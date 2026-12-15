"""Orion: the live-props agent (owner, Dec 9 2026). Reports to the Overseer.

Unrelenting about one thing: beating the books live. While NBA games are in progress, every tick Orion
  1. reads each live game's box score, score and clock (ESPN, free),
  2. reprices every player's points / rebounds / assists / threes from tonight's pregame sims plus what has
     happened so far (the live wavefunction: current stat + a negative-binomial for the rest, sized by the
     minutes left, foul trouble and blowouts), and game totals and spreads from the pregame script,
  3. compares that with Kalshi's live player ladders (free) and, inside the credit allowance the Overseer sets,
     DraftKings' live prop prices (Odds API, ~1 credit per player market),
  4. records every gap at or above the bar as a SHADOW call, frozen at first sight and graded after the final
     (paper only: nothing here places, changes or holds a bet),
  5. watches the owner's open NBA bets (orion_watch.json, written by the dashboard, plus slips in manual.json)
     and sends a phone alert when a better live number shows up on the same player/side or team that the live
     model still likes. Plain tracking alerts are off (owner: "I won't forget the number").

Cadence: as often as the Overseer allows. Inside each 15-minute live run Orion ticks every `gap_s` seconds for up
to `loop_min` minutes (both set by the Overseer, docs/data/overseer.json "orion"), so a game is looked at about
every 2-3 minutes for free; Odds API credits only go to confirming the best gaps and the owner's held bets.

Files: docs/data/orion.json (state, params in force, today's calls, graded record), orion_live.json (live
probability history per watched bet and per Best Bets trace, for the live cards and the wavefunction)."""
import json
import math
import time
import urllib.request
from datetime import timedelta

from . import config, store

FILE, LIVE = "orion.json", "orion_live.json"
WATCH = "orion_watch.json"
STATS = ("pts", "reb", "ast", "tpm")
SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
KALSHI_COST = 0.02          # fee + spread allowance on Kalshi's mid
DEFAULTS = {"credits_day": 0, "gap_s": 150, "loop_min": 9, "edge_min": 0.08, "alert_edge": 0.05, "dk_checks": 6, "on": True,
            "pick_edge": 0.04, "pick_cap": 20, "dk_gap_s": 360, "resim": True}
BOUNDS = {"gap_s": (60, 600), "loop_min": (0, 11), "edge_min": (0.05, 0.2), "alert_edge": (0.03, 0.15), "dk_checks": (0, 12),
          "pick_edge": (0.02, 0.12), "pick_cap": (0, 40), "dk_gap_s": (120, 1200)}
KEEP_GRADED = 600
PSEUDO_MIN = 60.0           # Dec 14: replay of 2,638 graded calls: 20 -> 60 cut the live model's log loss 0.723 -> 0.682
                            # (it was chasing hot and cold starts). docs/livewave.js uses the same number.
HIST_MAX = 200


# ----------------------------------------------------------------------------------------------- the live model
def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def remaining_frac(period, clock_s):
    """Share of regulation still to play (0..1); overtime counts its own 5 minutes against 48."""
    if period <= 0:
        return 1.0
    if period > 4:
        return max(0.0, clock_s) / 2880.0
    el = (period - 1) * 720 + (720 - max(0.0, clock_s))
    return max(0.0, (2880 - el) / 2880.0)


def nb_tail(mean, disp, k):
    """P(X >= k) for a negative binomial with this mean and variance = mean * disp (Poisson when disp ~ 1)."""
    if k <= 0:
        return 1.0
    if mean <= 1e-9:
        return 0.0
    if disp <= 1.02:
        p, c = math.exp(-mean), 0.0
        for i in range(int(k)):
            c += p
            p *= mean / (i + 1)
        return max(0.0, 1 - c)
    r = mean / (disp - 1)
    q = r / (r + mean)                      # success prob
    p = q ** r                             # P(0)
    c = 0.0
    for i in range(int(k)):
        c += p
        p *= (i + r) / (i + 1) * (1 - q)
    return max(0.0, min(1.0, 1 - c))


def player_live(pre, cur, mp, period, clock_s, pf=0, margin=0):
    """pre: {"mean", "min", "sd"} from tonight's sims; cur/mp: stat and minutes so far.
    Returns {"lam": expected rest, "disp", "ml": minutes left, "cur"}."""
    m0 = max(1.0, pre.get("min") or 24.0)
    mu = max(0.05, pre.get("mean") or 0.1)
    tl = remaining_frac(period, clock_s)
    e = 1 - tl
    r = 1.0
    if m0 * e > 4:
        r = min(1.4, max(0.5, mp / (m0 * e)))          # playing more or less than projected so far
    if pf >= 5 and tl > 0.08:
        r *= 0.7
    elif pf >= 4 and period <= 3:
        r *= 0.85
    if period >= 4 and abs(margin) >= 20:
        r *= 0.55                                      # garbage time: starters sit
    ml = m0 * tl * r
    if period > 4:
        ml = min(ml + 0.0, 5.0 * tl * 2880 / 300)       # in OT at most the minutes left in the period
    w = mp / (mp + PSEUDO_MIN)                         # the in-game rate is noisy: PSEUDO_MIN minutes of the pregame rate
    rate = (1 - w) * (mu / m0) + w * (cur / mp if mp > 0 else mu / m0)
    lam = max(0.0, rate * ml)
    sd = pre.get("sd") or math.sqrt(mu)
    disp = max(1.0, min(4.0, sd * sd / mu))
    return {"lam": lam, "disp": disp, "ml": ml, "cur": cur, "tl": tl}


def p_over(st, line):
    """P(final > line) given player_live() state."""
    need = math.floor(line - st["cur"]) + 1
    return nb_tail(st["lam"], st["disp"], need)


def game_live(pre_mar, pre_tot, home, away, period, clock_s):
    """Final home margin and total from the pregame script (agent/script.py's normal model)."""
    tl = remaining_frac(period, clock_s)
    tl = max(tl, 0.005)
    return {"mar_mu": (home - away) + pre_mar * tl, "mar_sd": 12 * math.sqrt(tl),
            "tot_mu": (home + away) + pre_tot * tl, "tot_sd": 17 * math.sqrt(tl), "tl": tl}


def pre_game(G):
    """Pregame expected home margin and total: DraftKings' close (the market script, as agent/script.py), else the sims."""
    v = G.get("vegas") or {}
    avg = G.get("avg") or {}
    mar = -v["spread_home"] if v.get("spread_home") is not None else (G.get("margin") if isinstance(G.get("margin"), (int, float)) else (avg.get("home", 110) - avg.get("away", 110)))
    tot = v.get("total") or (avg.get("home", 110) + avg.get("away", 110))
    return float(mar), float(tot)


def pre_of(sim_player, stat):
    """Mean, sd and minutes from the sims file entry: s[stat] = [mean, p10..p90]."""
    s = (sim_player.get("s") or {}).get(stat)
    if not s:
        return None
    mean = s[0]
    sd = (s[-1] - s[1]) / 2.563 if len(s) >= 10 and s[-1] > s[1] else math.sqrt(max(mean, 0.1))
    return {"mean": mean, "sd": max(0.4, sd), "min": sim_player.get("min") or 24}


def imp(dec):
    return 1 / dec if dec and dec > 1 else None


def am(dec):
    if not dec or dec <= 1:
        return "?"
    return f"+{round((dec - 1) * 100)}" if dec >= 2 else f"{round(-100 / (dec - 1))}"


# ----------------------------------------------------------------------------------------------- data
def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _clock(s):
    s = str(s or "0")
    try:
        return int(s.split(":")[0]) * 60 + float(s.split(":")[1]) if ":" in s else float(s)
    except ValueError:
        return 0.0


def live_box(eid):
    """{"state", "period", "clock", "home", "away", "hs", "as", "players": {pid: {min, pts, reb, ast, tpm, pf, team}}}"""
    d = _get(f"{SITE}/summary?event={eid}")
    comp = d["header"]["competitions"][0]
    st = comp["status"]
    side, out = {}, {"state": st["type"].get("state"), "period": st.get("period", 0), "clock": _clock(st.get("displayClock")),
                     "detail": st["type"].get("shortDetail", ""), "players": {}}
    for c in comp["competitors"]:
        side[str((c.get("team") or {}).get("id") or c.get("id"))] = c["homeAway"]
        out[c["homeAway"]] = (c.get("team") or {}).get("abbreviation")
        out["hs" if c["homeAway"] == "home" else "as"] = int(c.get("score") or 0)
    for t in ((d.get("boxscore") or {}).get("players") or []):
        s = side.get(str((t.get("team") or {}).get("id")))
        for grp in t.get("statistics") or []:
            L = grp.get("labels") or []
            for a in grp.get("athletes") or []:
                if a.get("didNotPlay") or not a.get("stats"):
                    continue
                def num(k):
                    try:
                        return float(str(a["stats"][L.index(k)]).split("-")[0] or 0) if k in L else 0.0
                    except (ValueError, IndexError):
                        return 0.0
                try:
                    out["players"][str(a["athlete"]["id"])] = {"min": num("MIN"), "pts": num("PTS"), "reb": num("REB"), "ast": num("AST"),
                                                               "tpm": num("3PT"), "pf": num("PF"), "stl": num("STL"), "blk": num("BLK"),
                                                               "team": s, "name": a["athlete"].get("shortName")}
                except (ValueError, IndexError):
                    pass
    return out


def live_slate(log=print):
    """Today's (and last night's late) NBA games that are in progress."""
    from . import research
    out = []
    for d in (research.et_today(), research.et_today() - timedelta(days=1)):
        try:
            out += [dict(g, day=d.isoformat()) for g in research.slate_all(d) if g.get("state") == "in"]
        except Exception as e:
            log(f"[orion] slate {d} failed: {e}")
    return out


def params():
    p = dict(DEFAULTS)
    ov = (store.load("overseer.json", {}) or {}).get("orion") or {}
    p.update({k: v for k, v in ov.items() if k in DEFAULTS})
    for k, (lo, hi) in BOUNDS.items():
        p[k] = max(lo, min(hi, p[k]))
    return p


def held_bets():
    """The owner's open NBA legs: the dashboard's watch file plus slips logged into manual.json."""
    out = []
    w = store.load(WATCH, {}) or {}
    for b in w.get("bets") or []:
        for i, l in enumerate(b.get("legs") or []):
            out.append({"bet": b.get("id"), "leg": i, **l})
    man = (store.load("manual.json", {}) or {}).get("book") or {}
    seen = {x["bet"] for x in out}
    for b in man.get("bets") or []:
        if b.get("status") != "open" or b.get("id") in seen:
            continue
        for i, l in enumerate(b.get("legs") or []):
            if l.get("sport") == "basketball_nba":
                out.append({"bet": b["id"], "leg": i, "market": l.get("market"), "stat": l.get("stat"), "side": l.get("side"),
                            "point": l.get("point"), "dec": l.get("price") or b.get("dec"), "player_id": l.get("player_id"),
                            "espn_id": l.get("espn_id"), "outcome": l.get("outcome"), "home": l.get("home"), "away": l.get("away"),
                            "player": l.get("player")})
    return out


# ----------------------------------------------------------------------------------------------- one tick
def tick(client=None, budget=None, log=print, P=None, now=None):
    """One look at every live game. Returns a short summary string."""
    P = P or params()
    now = now or store.now()
    st = store.load(FILE, None) or {"calls": {}, "graded": [], "record": {}, "alerts": [], "days": {}}
    st.setdefault("calls", {}); st.setdefault("days", {})
    hist = store.load(LIVE, None) or {"bets": {}}
    day_key = (now - timedelta(hours=5)).strftime("%Y-%m-%d")
    D = st["days"].setdefault(day_key, {"ticks": 0, "calls": 0, "credits": 0, "dk_checks": 0, "alerts": 0})
    st.update(updated=store.iso(now), params=P)
    if not P.get("on", True):
        st["status"] = "held by the Overseer"; store.save(FILE, st, compact=True); return "held"
    games = live_slate(log)
    if not games:
        st["status"] = "no NBA games live"; st["checked"] = store.iso(now)
        store.save(FILE, st, compact=True)
        return "no games live"
    sims = store.load("sims.json", {}) or {}
    sg = sims.get("games") or {}
    # Kalshi: one free look at every live game's player ladders
    K = {}
    try:
        from . import kalshi, dk
        pj = store.load("players.json", None) or {}
        for day in sorted({g["day"] for g in games}):
            gs = [g for g in games if g["day"] == day]
            players = (pj.get("players") or {}) if pj.get("date") == day else {}
            _, props = kalshi.look(gs, players, dk.load(day), __import__("datetime").date.fromisoformat(day), log=log)
            K.update(props)
    except Exception as e:
        log(f"[orion] Kalshi look failed: {type(e).__name__}: {e}")
    held = held_bets()
    traces = [t for t in ((store.load("city_trace.json", {}) or {}).get("traces") or []) if t.get("kind") == "best" and t.get("status") == "open"]
    gaps, alerts, n_live, live = [], [], 0, {}
    for g in games:
        eid = g["espn_id"]
        try:
            box = live_box(eid)
        except Exception as e:
            log(f"[orion] box {eid} failed: {e}"); continue
        if box["state"] != "in":
            continue
        n_live += 1
        G = sg.get(eid) or {}
        margin = box["hs"] - box["as"]
        lbl = f"{box['away']} @ {box['home']} {box['detail']}"
        live[eid] = {"box": box, "G": G, "lbl": lbl}
        # players
        for pid, b in box["players"].items():
            sp = (G.get("players") or {}).get(pid)
            if not sp:
                continue
            for s in STATS:
                pre = pre_of(sp, s)
                if not pre:
                    continue
                stl = player_live(pre, b[s], b["min"], box["period"], box["clock"], b["pf"], margin if b["team"] == "home" else -margin)
                k = K.get(f"{pid}|{s}")
                for line, pk in (k or {}).get("ladder") or []:
                    if line <= b[s] or pk is None or pk < 0.03 or pk > 0.97:
                        continue                              # already decided, or no real price
                    pm = p_over(stl, line)
                    for side, pmod, price_p in (("over", pm, pk), ("under", 1 - pm, 1 - pk)):
                        edge = pmod - price_p - KALSHI_COST
                        if edge >= P["edge_min"]:
                            gaps.append({"id": f"{day_key}|{pid}|{s}|{line}|{side}", "eid": eid, "pid": pid, "name": b.get("name") or k.get("name"),
                                         "stat": s, "line": line, "side": side, "p": round(pmod, 4), "price_p": round(price_p, 4), "src": "kalshi",
                                         "edge": round(edge, 4), "cur": b[s], "min": b["min"], "ml": round(stl["ml"], 1), "period": box["period"],
                                         "clock": round(box["clock"]), "game": lbl})
        # history for Best Bets traces in this game (free): their live chance, every tick
        for t in traces:
            tid = t["id"]; parts = tid.split("-")
            if tid.endswith(("spread", "total")):
                if parts[-2] != eid:
                    continue
                gl = game_live(*pre_game(G), box["hs"], box["as"], box["period"], box["clock"])
                p = _trace_game_p(t, gl, box)
            else:
                pid, s = parts[-2], parts[-1]
                b = box["players"].get(pid); sp = (G.get("players") or {}).get(pid)
                if not b or not sp or s not in STATS + ("pra", "ra"):
                    continue
                p = _trace_prop_p(t, sp, b, s, box, margin)
            if p is not None:
                _hist(hist, "t:" + tid, now, p, box)
        # the owner's held bets in this game
        for h in held:
            if str(h.get("espn_id") or "") != eid and not _same_game(h, box):
                continue
            res = _held_live(h, G, box, margin, K)
            if not res:
                continue
            _hist(hist, f"b:{h['bet']}:{h['leg']}", now, res["p"], box, res.get("cur"))
            for alt in res.get("better") or []:
                alerts.append(alt)
    # the live board (owner, Dec 14): pregame watchlist, books' live prices inside the credit allowance, calibrated
    # chance, worth-taking picks, alerts and roundups. It buys the books' prices (the old DraftKings check is folded in).
    from . import orion_board as OB
    d0 = D["dk_checks"]
    try:
        _, board_sent = OB.run(live, K, st, P, client, budget, now, day_key, D, log)
    except Exception as e:
        import traceback
        log(f"[orion] board failed: {type(e).__name__}: {e} {traceback.format_exc()[-400:]}"); board_sent = 0
    dk_used = D["dk_checks"] - d0
    cal = st.get("calib") or {}
    for x in gaps:                                  # shadow calls carry the calibrated chance and the re-sim (scored later)
        pk_side = x["price_p"]
        pc, _ = OB.calibrated(cal, x["p"], pk_side, mins=x["min"])
        x["p_cal"] = round(pc, 4)
        h = ((live.get(x["eid"]) or {}).get("rs") or {}).get(x["pid"], {}).get(x["stat"])
        pr = OB.p_hist(h, x["line"])
        if pr is not None:
            x["p_rs"] = round(pr if x["side"] == "over" else 1 - pr, 4)
    # freeze new shadow calls at first sight
    new = 0
    for x in sorted(gaps, key=lambda x: -x["edge"]):
        if x["id"] in st["calls"]:
            continue
        x["at"] = store.iso(now)
        st["calls"][x["id"]] = x
        new += 1
    for x in gaps:                                  # every gap carries the time Orion first found it (for the log)
        x["at"] = (st["calls"].get(x["id"]) or {}).get("at") or store.iso(now)
    # better-number alerts (once each)
    sent = 0
    if alerts:
        try:
            from . import alerts as AL
            sent = AL.send([(a["key"], a["text"]) for a in alerts], title="Orion · better live number")
        except Exception as e:
            log(f"[orion] alert failed: {e}")
    seen = {x.get("key") for x in st.get("alerts") or []}
    st["alerts"] = ((st.get("alerts") or []) + [{"at": store.iso(now), "key": a["key"], "text": a["text"]} for a in alerts if a["key"] not in seen])[-60:]
    D["ticks"] += 1; D["calls"] += new; D["alerts"] += sent + board_sent
    st["days"] = dict(sorted(st["days"].items())[-21:])
    st.update(status=f"{n_live} game{'s' if n_live != 1 else ''} live", checked=store.iso(now), live_games=n_live,
              last_gaps=sorted(gaps, key=lambda x: -x["edge"])[:12])
    _prune_calls(st, now)
    store.save(FILE, st, compact=True)
    hist["updated"] = store.iso(now)
    store.save(LIVE, hist, compact=True)
    msg = f"{n_live} live, {len(gaps)} gaps ({new} new shadow calls), {len(alerts)} better numbers, {dk_used} DraftKings checks"
    log(f"[orion] {msg}")
    return msg


def _same_game(h, box):
    return bool(h.get("home")) and (str(h.get("home")).upper().startswith(str(box.get("home") or "?")) or str(box.get("home") or "") in str(h.get("home") or ""))


def _hist(hist, key, now, p, box, cur=None):
    H = hist["bets"].setdefault(key, [])
    row = [store.iso(now)[:16], round(p, 4), box["period"], round(box["clock"]), box["hs"], box["as"]] + ([cur] if cur is not None else [])
    if H and H[-1][0] == row[0]:
        H[-1] = row
    else:
        H.append(row)
    hist["bets"][key] = H[-HIST_MAX:]


def _side_line(label):
    import re
    side = "under" if re.search(r"\bUnder\b", label, re.I) else "over" if re.search(r"\bOver\b", label, re.I) else None
    m = re.findall(r"[+-]?\d+(?:\.\d+)?", label)
    return side, float(m[-1]) if m else None


def _trace_prop_p(t, sp, b, s, box, margin):
    side, line = _side_line(t.get("label") or "")
    if side is None or line is None:
        return None
    if s in ("pra", "ra"):
        parts = ("pts", "reb", "ast") if s == "pra" else ("reb", "ast")
        pre = pre_of(sp, s)
        cur = sum(b[x] for x in parts)
    else:
        pre, cur = pre_of(sp, s), b[s]
    if not pre:
        return None
    stl = player_live(pre, cur, b["min"], box["period"], box["clock"], b["pf"], margin if b["team"] == "home" else -margin)
    p = p_over(stl, line)
    return p if side == "over" else 1 - p


def _trace_game_p(t, gl, box):
    import re
    lab = t.get("label") or ""
    if t["id"].endswith("total"):
        side, line = _side_line(lab)
        if line is None:
            return None
        p = 1 - _phi((line - gl["tot_mu"]) / max(0.5, gl["tot_sd"]))
        return p if side == "over" else 1 - p
    m = re.search(r"@\s*\w+\s+(\w+)\s+([+-]?\d+(?:\.\d+)?)", lab)
    if not m:
        return None
    team, sl = m.group(1), float(m.group(2))
    mu = gl["mar_mu"] if team == box.get("home") else -gl["mar_mu"]
    return _phi((mu + sl) / max(0.5, gl["mar_sd"]))


def _held_live(h, G, box, margin, K):
    """Live chance of a held leg, and better numbers on the same player/side (Kalshi, free) the model still likes."""
    mk = h.get("market") or ""
    P = params()
    if h.get("stat") in STATS + ("pra", "ra") or mk.startswith("player_"):
        pid, s = str(h.get("player_id") or ""), h.get("stat")
        b = box["players"].get(pid); sp = (G.get("players") or {}).get(pid)
        if not b or not sp or s not in STATS + ("pra", "ra"):
            return None
        side = str(h.get("side") or "").lower()
        line = float(h.get("point") or 0)
        cur = sum(b[x] for x in (("pts", "reb", "ast") if s == "pra" else ("reb", "ast"))) if s in ("pra", "ra") else b[s]
        pre = pre_of(sp, s)
        if not pre:
            return None
        stl = player_live(pre, cur, b["min"], box["period"], box["clock"], b["pf"], margin if b["team"] == "home" else -margin)
        po = p_over(stl, line)
        out = {"p": po if side == "over" else 1 - po, "cur": cur, "better": []}
        k = K.get(f"{pid}|{s}")
        for L, pk in (k or {}).get("ladder") or []:
            if pk is None or not (0.04 < pk < 0.96):
                continue
            better = (side == "over" and L < line) or (side == "under" and L > line)
            if not better or (side == "over" and L <= cur):
                continue
            pm = p_over(stl, L)
            pmod, pp = (pm, pk) if side == "over" else (1 - pm, 1 - pk)
            if pmod - pp - KALSHI_COST >= P["alert_edge"]:
                nm = b.get("name") or h.get("player") or "your player"
                out["better"].append({"key": f"orion-{h['bet']}-{h['leg']}-k-{L}", "text":
                    f"{nm} {side.title()} {L:g} {('pts reb ast 3PM PRA R+A'.split()[list(STATS + ('pra', 'ra')).index(s)])} on Kalshi at {round(pp * 100)}¢ "
                    f"· live model {round(pmod * 100)}% · you hold {side.title()} {line:g} · {box['away']} @ {box['home']} {box['detail']} ({cur:g} so far)"})
        return out
    if mk in ("spreads", "totals"):
        gl = game_live(*pre_game(G), box["hs"], box["as"], box["period"], box["clock"])
        if mk == "totals":
            over = str(h.get("outcome") or h.get("side") or "").lower().startswith("over")
            line = float(h.get("point") or 0)
            p = 1 - _phi((line - gl["tot_mu"]) / gl["tot_sd"])
            return {"p": p if over else 1 - p, "cur": box["hs"] + box["as"], "better": []}
        team = str(h.get("outcome") or "").split(" ")[0]
        home = team and (team == box.get("home") or team in str(h.get("home") or ""))
        mu = gl["mar_mu"] if home else -gl["mar_mu"]
        return {"p": _phi((mu + float(h.get("point") or 0)) / gl["mar_sd"]), "cur": margin if home else -margin, "better": []}
    return None


def _prune_calls(st, now):
    cut = store.iso(now - timedelta(days=3))
    st["calls"] = {k: v for k, v in st["calls"].items() if v.get("at", "") >= cut or not v.get("graded")}


# ----------------------------------------------------------------------------------------------- grading
def grade(log=print, now=None):
    """Grade shadow calls and live picks whose games are final, from ESPN's box score (free). Nightly and on every quiet
    run. Every graded call and pick goes into the all-nights archive (orion_graded.json): the record and the live
    calibration are learned from all of it, not just the latest 600."""
    from . import orion_board as OB
    now = now or store.now()
    st = store.load(FILE, None) or {"calls": {}, "graded": [], "record": {}, "alerts": [], "days": {}, "status": "waiting for the first live game"}
    st["checked"] = store.iso(now)
    finals, n, rows = {}, 0, []

    def fin(eid):
        if eid not in finals:
            try:
                finals[eid] = live_box(eid)
            except Exception:
                finals[eid] = None
        return finals[eid]
    for cid, c in list((st.get("calls") or {}).items()):
        if c.get("graded"):
            continue
        bx = fin(c["eid"])
        if not bx or bx["state"] != "post":
            continue
        pl = bx["players"].get(c["pid"])
        v = pl[c["stat"]] if pl else None
        if v is None:
            c["graded"] = "void"; continue
        won = v > c["line"] if c["side"] == "over" else v < c["line"]
        c.update(graded="won" if won else "lost", final=v)
        # paper units at Kalshi's price (+ cost) and at DraftKings' where Orion saw it
        cost = c["price_p"] + KALSHI_COST
        c["u_k"] = round((1 - cost) / cost if won else -1.0, 4)
        if c.get("dk"):
            c["u_dk"] = round(c["dk"] - 1 if won else -1.0, 4)
        st["graded"] = (st.get("graded") or []) + [c]
        rows.append(OB.call_row(c))
        n += 1
    for p in (st.get("picks") or {}).values():
        if not p.get("graded"):
            fin(p["eid"])
    rows += OB.grade_picks(st, finals)
    db = store.load(OB.ARCH, None)
    if db is None:                                  # first time: seed the archive with every graded call still on file
        seed = {x["id"]: x for x in (st.get("graded") or []) if x.get("graded") in ("won", "lost")}
        seed.update({k: v for k, v in (st.get("calls") or {}).items() if v.get("graded") in ("won", "lost")})
        rows = [OB.call_row(x) for x in seed.values()] + rows
    for _, r in rows:                               # older calls have no u_k: rebuild it from the price
        if r[9] == "k" and r[11] is None and r[4] is not None:
            cost = r[4] + KALSHI_COST
            r[11] = round((1 - cost) / cost if r[7] else -1.0, 4)
    db = OB.archive_add(rows)
    st["graded"] = (st.get("graded") or [])[-KEEP_GRADED:]
    st["calib"] = OB.fit(db["rows"])
    st["record"] = OB.records(db)
    store.save(FILE, st, compact=True)
    if n or rows:
        log(f"[orion] graded {n} shadow calls, archive {len(db['rows'])} rows, live weight {st['calib'].get('w_all')}")
    return n


def record(G):
    def agg(xs, key="u_k"):
        xs = [x for x in xs if x.get(key) is not None]
        n = len(xs)
        if not n:
            return {"n": 0}
        w = sum(1 for x in xs if x["graded"] == "won")
        u = sum(x[key] for x in xs)
        need = sum(x["price_p"] + (KALSHI_COST if key == "u_k" else 0) for x in xs) / n if key == "u_k" else sum(1 / x["dk"] for x in xs) / n
        hit = w / n
        z = (hit - need) / math.sqrt(max(1e-9, need * (1 - need) / n))
        return {"n": n, "w": w, "l": n - w, "units": round(u, 2), "roi": round(u / n, 4), "hit": round(hit, 4), "need": round(need, 4), "z": round(z, 2)}
    G = [x for x in G if x.get("graded") in ("won", "lost")]
    out = {"all": agg(G), "dk": agg(G, "u_dk"), "by_stat": {}, "by_period": {}, "by_edge": {}}
    for s in STATS:
        out["by_stat"][s] = agg([x for x in G if x["stat"] == s])
    for q in (1, 2, 3, 4):
        out["by_period"][f"q{q}"] = agg([x for x in G if min(x.get("period", 4), 4) == q])
    for lo, hi, lab in ((0, .12, "8-12%"), (.12, .2, "12-20%"), (.2, 9, "20%+")):
        out["by_edge"][lab] = agg([x for x in G if lo <= x["edge"] < hi])
    return out


# ----------------------------------------------------------------------------------------------- loop
def run_live(client=None, budget=None, log=print):
    """Tick, then keep ticking every gap_s for up to loop_min minutes while games are live (the Overseer's limits)."""
    P = params()
    t0 = time.time()
    try:
        grade(log)
    except Exception as e:
        log(f"[orion] grading failed: {type(e).__name__}: {e}")
    msg = tick(client, budget, log, P)
    if msg in ("no games live", "held"):
        return msg
    while P["loop_min"] > 0 and time.time() - t0 + P["gap_s"] < P["loop_min"] * 60:
        time.sleep(P["gap_s"])
        try:
            msg = tick(client, budget, log, P)
        except Exception as e:
            log(f"[orion] tick failed: {type(e).__name__}: {e}"); break
        if msg == "no games live":
            break
    return msg
