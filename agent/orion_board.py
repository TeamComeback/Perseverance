"""Orion's live board (owner, Dec 14 2026): start from tonight's pregame work, reprice live, compare with the live
prices, and call a live prop "worth taking" only when it clears every check. Paper only: nothing here places a bet.

What five nights of shadow calls taught (Dec 10-14, 2,721 graded): Kalshi's live player prices were close to right
(said 47.1%, hit 47.5%) and Orion's raw live model was 15-20 points too confident (said 65.7%). So:

  * the chance Orion shows or sends is CALIBRATED: the live model blended with Kalshi's live price in log-odds, the
    weight learned nightly from every graded call (by minutes played). Where Kalshi has no market (PRA, R+A, steals,
    blocks) the reference is the book's own no-vig price at a fixed, cautious weight until Orion's picks grade;
  * the edge has to come from a book you can bet that is slower than that reference (DraftKings and the other
    allowed books), not from the model alone.

A live prop is worth taking only when all hold (owner, Dec 14):
  1. a stat he bets: points, rebounds, assists, threes, PRA, R+A, steals, blocks (never turnovers);
  2. calibrated chance >= 55% to hit, or a longshot (25-55%) that fits tonight's live game script;
  3. the calibrated chance beats the book's price by the bar (pick_edge, Overseer-tuned; longshots need 3 pts more);
  4. the pregame read does not say the other side (watchlist side, or the sims' chance of this side >= 45%);
  5. the player has played 6+ minutes or it is past the 1st quarter (the 6-12 minute calls were Orion's worst);
  6. it qualified on two looks in a row (not a stale or thin quote).

Phone alerts (owner, Dec 14-15): when a pick first qualifies, an update when its chance moves 10+ points, and a
halftime and end-of-Q3 roundup per game with every pick's chance now. Nightly cap on new picks.
Any prop on the board can qualify, in three kinds: "Your bet" (a leg he holds), "Pregame pick" (on tonight's pregame
list, same side) and "Orion's find" (anything else). A find needs 60%+ to hit, the pregame sims at 50%+ on that side
AND the live game script backing it (the other kinds keep the 55% bar). Just a few alerts a game, spread through it:
1 by the end of Q1, 2 by the end of Q2, 3 after, 6+ game minutes apart, at most 2 chance-moved updates a game; his own
bets and pregame picks take a slot before a find does. Cards are laid out like the 2H-Comeback halftime alerts.

The live re-sim (tools/orion_resim.js, the dashboard's possession engine run from the live score, clock and each
player's minutes so far) is scored in SHADOW next to the calibrated chance; it does not move a pick until it beats it.
"""
import json
import math
import os
import subprocess
from datetime import timedelta

from . import config, store

ARCH = "orion_graded.json"
OWNER_STATS = ("pts", "reb", "ast", "tpm", "pra", "ra", "stl", "blk")
KALSHI_STATS = ("pts", "reb", "ast", "tpm")
PARTS = {"pra": ("pts", "reb", "ast"), "ra": ("reb", "ast")}
STAT_NAME = {"pts": "pts", "reb": "reb", "ast": "ast", "tpm": "3PM", "pra": "PRA", "ra": "R+A", "stl": "stl", "blk": "blk"}
MIN_PCT = 0.55
LONG_MIN = 0.25
W_PRIOR = 0.10            # live model's weight vs Kalshi before enough graded calls (learned: ~0.05 on 2,638)
W_NO_KALSHI = 0.25        # weight vs the book's own no-vig price where Kalshi has no market (cautious, fixed)
BUCKETS = ((0, 6, "0-6"), (6, 12, "6-12"), (12, 24, "12-24"), (24, 99, "24+"))
ARCH_MAX = 20000
MOVE_ALERT = 0.10
FIND_MIN = 0.60            # owner, Dec 15: a prop he has NOT bet or been told about is an "Orion's find" and needs 60%+
FIND_PRE_MIN = 0.50        # ... with the pregame sims at 50%+ on that side, and tonight's game script backing it
GAME_ALERTS = 3            # owner, Dec 15: just a few phone alerts a game
PACE = {1: 1, 2: 2}        # new-pick alerts allowed by the end of each quarter (3 from the 3rd on): never all three in the 1st
PACE_GAP = 6.0             # and at least 6 game minutes between two of them
MOVE_CAP = 2               # chance-moved updates a game
KIND_NAME = {"bet": "Your bet", "pregame": "Pregame pick", "find": "Orion's find"}
BOOK_SHORT = {"draftkings": "DK", "fanduel": "FD", "williamhill_us": "Caesars", "betmgm": "MGM", "kalshi": "Kalshi"}


def elapsed(period, clock):
    """Game minutes played, from the period and the clock (seconds left in it)."""
    period = int(period or 1)
    if period <= 4:
        return (period - 1) * 12 + (12 - (clock or 0) / 60.0)
    return 48 + (period - 5) * 5 + (5 - (clock or 0) / 60.0)


def held_keys():
    """The owner's open legs as (player id or name, stat, side)."""
    from . import orion as O
    ks = set()
    try:
        for h in O.held_bets():
            sd = str(h.get("side") or "").lower()
            if h.get("stat") in OWNER_STATS and sd in ("over", "under"):
                for x in (h.get("player_id"), h.get("player")):
                    if x:
                        ks.add((str(x).lower(), h["stat"], sd))
    except Exception:
        pass
    return ks


def kind_of(r, WL, HK):
    """bet = a leg he holds; pregame = on tonight's pregame list on this side; find = Orion's own."""
    if (str(r["pid"]).lower(), r["stat"], r["side"]) in HK or (str(r.get("name") or "").lower(), r["stat"], r["side"]) in HK:
        return "bet"
    wl = WL.get(f"{r['pid']}|{r['stat']}")
    if wl and not wl.get("conflict") and wl["side"] == r["side"]:
        return "pregame"
    return "find"


def _L(p):
    p = min(max(p, 0.005), 0.995)
    return math.log(p / (1 - p))


def _S(x):
    return 1 / (1 + math.exp(-x))


def bucket(mins):
    for lo, hi, lab in BUCKETS:
        if lo <= (mins or 0) < hi:
            return lab
    return "24+"


# ----------------------------------------------------------------------------------------------- calibration
def calibrated(cal, pm, pk=None, nv=None, mins=0):
    """Calibrated chance of OVER. pk: Kalshi's live chance over at this line; nv: the book's no-vig over."""
    if pk is not None:
        w = ((cal or {}).get("w") or {}).get(bucket(mins), (cal or {}).get("w_all", W_PRIOR))
        return _S(w * _L(pm) + (1 - w) * _L(pk)), "kalshi"
    if nv is not None:
        return _S(W_NO_KALSHI * _L(pm) + (1 - W_NO_KALSHI) * _L(nv)), "book"
    return None, None


def _ll(rows, w):
    t = 0.0
    for r in rows:
        p = _S(w * _L(r["pm"]) + (1 - w) * _L(r["pk"]))
        p = min(max(p, 0.005), 0.995)
        t -= math.log(p) if r["won"] else math.log(1 - p)
    return t / max(1, len(rows))


def fit(arch):
    """Learn the live model's weight against Kalshi from every graded Kalshi call (side-adjusted: pm, pk are the
    chances of the side that was called). Per minutes bucket when it has 150+ rows, otherwise the overall weight."""
    rows = [{"pm": r[3], "pk": r[4], "won": r[7], "min": r[5]} for r in arch if r[9] == "k" and r[3] is not None and r[4] is not None]
    grid = [i / 20 for i in range(21)]
    out = {"n": len(rows), "w": {}, "fit": store.iso(store.now())}
    if len(rows) < 300:
        out.update(w_all=W_PRIOR, note=f"prior until 300 graded calls ({len(rows)} so far)")
        return out
    best = min(grid, key=lambda w: _ll(rows, w))
    out["w_all"] = best
    for lo, hi, lab in BUCKETS:
        rr = [r for r in rows if lo <= (r["min"] or 0) < hi]
        out["w"][lab] = min(grid, key=lambda w: _ll(rr, w)) if len(rr) >= 150 else best
    out["ll"] = {"model": round(_ll(rows, 1.0), 4), "kalshi": round(_ll(rows, 0.0), 4), "calibrated": round(_ll(rows, best), 4)}
    n = len(rows)
    out["said"] = {"model": round(sum(r["pm"] for r in rows) / n, 4), "kalshi": round(sum(r["pk"] for r in rows) / n, 4),
                   "hit": round(sum(1 for r in rows if r["won"]) / n, 4)}
    return out


# ----------------------------------------------------------------------------------------------- graded archive
# Compact rows, all nights: [day, stat, side, p_model, p_price, min, period, won, p_resim, src, p_cal, units, label, kind]
#   src: "k" Kalshi shadow call, "pick" a worth-taking pick (p_price = the book's implied chance at the price taken)
def archive_add(rows):
    db = store.load(ARCH, None) or {"rows": [], "ids": []}
    have = set(db.get("ids") or [])
    for rid, r in rows:
        if rid in have:
            continue
        db["rows"].append(r); db["ids"].append(rid); have.add(rid)
    db["rows"] = db["rows"][-ARCH_MAX:]; db["ids"] = db["ids"][-ARCH_MAX:]
    db["updated"] = store.iso(store.now())
    store.save(ARCH, db, compact=True)
    return db


def call_row(c):
    won = c.get("graded") == "won"
    return (c["id"], [c["id"][:10], c["stat"], c["side"], c.get("p"), c.get("price_p"), c.get("min"), c.get("period"), won,
                      c.get("p_rs"), "k", c.get("p_cal"), c.get("u_k"), None])


def pick_row(k):
    won = k.get("graded") == "won"
    return ("pick:" + k["id"], [k["id"][:10], k["stat"], k["side"], k.get("p_model"), round(1 / k["dec"], 4), k.get("min"), k.get("period"),
                                won, k.get("p_rs"), "pick", k.get("p"), k.get("units"), k.get("label"), k.get("kind") or "pregame"])


def _agg(rows, price_i=4, units_i=11):
    rows = [r for r in rows if r[units_i] is not None]
    n = len(rows)
    if not n:
        return {"n": 0}
    w = sum(1 for r in rows if r[7])
    u = sum(r[units_i] for r in rows)
    need = sum(r[price_i] for r in rows) / n
    hit = w / n
    z = (hit - need) / math.sqrt(max(1e-9, need * (1 - need) / n))
    return {"n": n, "w": w, "l": n - w, "units": round(u, 2), "roi": round(u / n, 4), "hit": round(hit, 4), "need": round(need, 4), "z": round(z, 2)}


def records(db):
    """Every graded call across all nights (not just the last 600), the first-rung-only record, and Orion's picks."""
    arch = db.get("rows") or []
    kk = [r[:4] + [r[4] + 0.02] + r[5:] for r in arch if r[9] == "k" and r[4] is not None]     # need includes the 2 cent cost
    first, seen = [], set()
    for rid, r in zip(*_ids_rows(db, "k")):
        if r[4] is None:
            continue
        a = rid.split("|")
        key = "|".join(a[:3] + a[4:])                                     # day|pid|stat|side (the line dropped)
        if key in seen:
            continue
        seen.add(key); first.append(r[:4] + [r[4] + 0.02] + r[5:])
    P = [r for r in arch if r[9] == "pick"]
    out = {"all": _agg(kk), "first": _agg(first), "picks": _agg(P), "by_label": {}, "by_period": {}, "by_stat": {}, "by_bucket": {},
           "nights": len({r[0] for r in kk})}
    for lab in ("Confident", "Consider"):
        out["by_label"][lab] = _agg([r for r in P if (r[12] or "").startswith(lab)])
    out["by_kind"] = {kd: _agg([r for r in P if (r[13] if len(r) > 13 else "pregame") == kd]) for kd in ("bet", "pregame", "find")}
    for q in (1, 2, 3, 4):
        out["by_period"][f"q{q}"] = _agg([r for r in kk if min(r[6] or 4, 4) == q])
    for st_ in KALSHI_STATS:
        out["by_stat"][st_] = _agg([r for r in kk if r[1] == st_])
    for lo, hi, lab in BUCKETS:
        out["by_bucket"][lab] = _agg([r for r in kk if lo <= (r[5] or 0) < hi])
    # live re-sim (shadow): log loss next to the raw model and the calibrated chance, on calls that carry all three
    R = [r for r in arch if r[8] is not None and r[3] is not None and r[10] is not None]
    if R:
        def ll(i):
            t = 0.0
            for r in R:
                p = min(max(r[i], 0.005), 0.995)
                t -= math.log(p) if r[7] else math.log(1 - p)
            return round(t / len(R), 4)
        out["resim"] = {"n": len(R), "ll_resim": ll(8), "ll_model": ll(3), "ll_cal": ll(10)}
    return out


def _ids_rows(arch_db, src):
    ids, rows = [], []
    for i, r in zip(arch_db.get("ids") or [], arch_db.get("rows") or []):
        if r[9] == src:
            ids.append(i); rows.append(r)
    return ids, rows


# ----------------------------------------------------------------------------------------------- pregame watchlist
def watchlist(day):
    """Tonight's pregame reads, by player and stat: which side, from where, and how strongly."""
    W = {}

    def add(pid, stat, side, line, src, tier=None, note=None):
        if not pid or stat not in OWNER_STATS or side not in ("over", "under"):
            return
        e = W.setdefault(f"{pid}|{stat}", {"side": side, "line": line, "src": [], "tier": None, "note": note})
        if e["side"] != side:
            e["conflict"] = True
            return
        if src not in e["src"]:
            e["src"].append(src)
        if tier and (e["tier"] is None or tier == "Confident"):
            e["tier"] = tier
        e["note"] = e["note"] or note
    b = store.load("best.json", {}) or {}
    for p in ((b.get("days") or {}).get(day) or {}).get("props") or []:
        add(str(p.get("pid")), p.get("stat"), str(p.get("side") or "").lower(), p.get("point"), "Best Bets", p.get("tier"), p.get("verdict"))
    for f, key, lab in (("simtop.json", "picks", "Sim top 5"), ("matchtop.json", "soft", "Matchup top 5"), ("matchtop.json", "tough", "Matchup top 5")):
        d = store.load(f, {}) or {}
        if d.get("day") != day:
            continue
        for p in d.get(key) or []:
            add(str(p.get("pid")), p.get("stat"), str(p.get("side") or "").lower(), p.get("line"), lab)
    return W


def pre_chance(sp, stat, line, side):
    """The pregame sims' chance of this side at this line (exact counts when the sims kept them)."""
    if not sp:
        return None
    h = ((sp.get("h") or {}).get(stat)) if isinstance(sp.get("h"), dict) else None
    if h:
        tot = sum(h.values()) or 1
        po = sum(c for v, c in h.items() if float(v) > line) / tot
    else:
        s = (sp.get("s") or {}).get(stat)
        if not s:
            return None
        sd = (s[-1] - s[1]) / 2.563 if len(s) >= 10 and s[-1] > s[1] else math.sqrt(max(s[0], 0.1))
        po = 1 - 0.5 * (1 + math.erf((line - s[0]) / max(0.4, sd) / math.sqrt(2)))
    return po if side == "over" else 1 - po


_SHADOW = {}


def shadow_pre(pid, stat, mins):
    """Steals and blocks have no pregame sims: the player's last 15 games' rate per minute times tonight's minutes."""
    if (pid, stat) in _SHADOW:
        m = _SHADOW[(pid, stat)]
    else:
        m = None
        try:
            from . import nba_data as nd
            db = nd.load(nd.season_of(store.now().date()))
            idx = nd.P_STL if stat == "stl" else nd.P_BLK
            rows = []
            for g in sorted((db.get("games") or {}).values(), key=lambda g: g.get("d") or "", reverse=True):
                for p in g.get("players") or []:
                    if str(p[nd.P_ID]) == str(pid) and (p[nd.P_MIN] or 0) > 0 and nd.pv(p, idx) is not None:
                        rows.append((p[nd.P_MIN], nd.pv(p, idx)))
                if len(rows) >= 15:
                    break
            if len(rows) >= 5:
                m = sum(v for _, v in rows) / max(1.0, sum(mn for mn, _ in rows))
        except Exception:
            m = None
        _SHADOW[(pid, stat)] = m
    if m is None:
        return None
    mean = max(0.05, m * (mins or 24))
    return {"mean": mean, "sd": math.sqrt(mean * 1.15), "min": mins or 24}


# ----------------------------------------------------------------------------------------------- game script
def script_fits(side, gl, pre_tot, mins_ratio):
    """Longshots only when tonight's live script backs them (owner). Overs: the game is running at or above its
    pregame total, no blowout coming, and he is playing his minutes. Unders: the game is slower than expected or a
    blowout is on the way."""
    proj_tot, proj_mar = gl["tot_mu"], abs(gl["mar_mu"])
    if side == "over":
        ok = proj_tot >= pre_tot - 2 and proj_mar <= 12 and mins_ratio >= 0.95
        why = f"game on pace for {proj_tot:.0f} (pregame {pre_tot:.0f}), projected margin {proj_mar:.0f}, minutes on pace"
    else:
        ok = proj_tot <= pre_tot - 4 or proj_mar >= 14
        why = f"game on pace for {proj_tot:.0f} (pregame {pre_tot:.0f}), projected margin {proj_mar:.0f}"
    return ok, why


# ----------------------------------------------------------------------------------------------- live re-sim (shadow)
def resim(live, log=print, n=2000):
    """Run the possession engine for the rest of every live game. Returns {eid: {pid: {stat: {final value: count}}}}."""
    games = []
    for eid, L in live.items():
        bx = L["box"]
        games.append({"eid": eid, "period": bx["period"], "clock": bx["clock"], "home": bx["hs"], "away": bx["as"],
                      "players": {pid: {k: b.get(k, 0) for k in ("min", "pts", "reb", "ast", "tpm", "pf")} for pid, b in bx["players"].items()}})
    if not games:
        return {}
    try:
        r = subprocess.run(["node", str(config.ROOT / "tools" / "orion_resim.js")], input=json.dumps({"games": games, "n": n}),
                           capture_output=True, text=True, timeout=120, env={**os.environ, "PERSEVERANCE_DATA": str(config.DATA)})
        out = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {}
        if r.returncode:
            log(f"[orion] re-sim exit {r.returncode}: {r.stderr[-300:]}")
        return out.get("games") or {}
    except Exception as e:
        log(f"[orion] re-sim failed: {type(e).__name__}: {e}")
        return {}


def p_hist(h, line):
    if not h:
        return None
    tot = sum(h.values())
    return sum(c for v, c in h.items() if float(v) > line) / tot if tot else None


# ----------------------------------------------------------------------------------------------- the books (credits)
def _names(G):
    from .props import norm
    out = {}
    for pid, sp in (G.get("players") or {}).items():
        nm = sp.get("name") or ""
        out[norm(nm)] = pid
        parts = norm(nm).split()
        if len(parts) >= 2:
            out.setdefault(f"{parts[0][0]} {' '.join(parts[1:])}", pid)          # "d wolf" style
            out.setdefault("last:" + parts[-1] + ":" + (sp.get("team") or ""), pid)
    return out


def book_scan(client, budget, live, wants, st, P, D, now, log=print):
    """Buy live prop prices for the most promising game/market pairs, paced through the night inside the Overseer's
    allowance. Each pair at most once per dk_gap_s. Returns the credits used. Prices land in st["books"]."""
    st.setdefault("books", {})
    if not client or not budget or P["credits_day"] <= 0 or P["dk_checks"] <= 0:
        return 0
    left = P["credits_day"] - D["credits"]
    hour = now.strftime("%H")
    H = D.setdefault("hours", {})
    hour_cap = max(10, P["credits_day"] // 4)
    left = min(left, hour_cap - H.get(hour, 0))
    if left < 1:
        return 0
    from . import nba_model as nm
    from .props import nick, norm, parse_props
    try:
        evs = client.events("basketball_nba")
    except Exception as e:
        log(f"[orion] events failed: {e}"); return 0
    from . import orion as O
    slate = {g["espn_id"]: g for g in O.live_slate(log)}
    used = 0
    for (eid, s), _score in sorted(wants.items(), key=lambda kv: -kv[1]):
        if used >= min(left, P["dk_checks"]) or s not in nm.ODDS_KEY:
            break
        key = f"{eid}|{s}"
        prev = st["books"].get(key)
        if prev and (now - store.parse(prev["at"])).total_seconds() < P.get("dk_gap_s", 360):
            continue
        g = slate.get(eid)
        if not g:
            continue
        ev = next((e for e in evs if {nick(e["home_team"]), nick(e["away_team"])} == {g["home_nick"].lower(), g["away_nick"].lower()}), None)
        if not ev:
            continue
        if not budget.can(1):
            break                                       # the budget says no (reserve floor, today's allowance): stop buying
        try:
            before = budget.spent_this_run
            data = client.event_odds("basketball_nba", ev["id"], [nm.ODDS_KEY[s]])
            used += max(1, budget.spent_this_run - before)
        except Exception as e:
            log(f"[orion] book check stopped: {type(e).__name__}: {e}"); break
        names = _names(live[eid]["G"])
        team_of = {pid: (sp.get("team") or "") for pid, sp in (live[eid]["G"].get("players") or {}).items()}
        rows = {}
        for (who, mk, pt), e in parse_props(data).items():
            pid = names.get(who)
            if not pid:
                parts = who.split()
                pid = next((p for p, t in team_of.items() if names.get("last:" + (parts[-1] if parts else "") + ":" + t) == p), None)
            if not pid:
                continue
            rows.setdefault(pid, []).append([pt, {b: v for b, v in e["books"].items()}])
        st["books"][key] = {"at": store.iso(now), "rows": rows}
    D["credits"] += used
    H[hour] = H.get(hour, 0) + used
    D["dk_checks"] += used
    # forget prices more than 20 minutes old
    st["books"] = {k: v for k, v in st["books"].items() if (now - store.parse(v["at"])).total_seconds() < 1200}
    return used


# ----------------------------------------------------------------------------------------------- one look
def run(live, K, st, P, client, budget, now, day_key, D, log=print):
    """live: {eid: {"box", "G", "lbl"}} for every game in progress. Builds the live board, makes and updates picks,
    sends alerts. Returns (board rows, alerts sent)."""
    from . import orion as O
    from .kalshi import interp as KI
    if not live:
        return [], 0
    cal = st.get("calib") or {}
    W = st.get("watch") if (st.get("watch") or {}).get("day") == day_key else None
    if not W:
        W = {"day": day_key, "props": watchlist(day_key)}
        st["watch"] = W
    WL = W["props"]
    RS = resim(live, log) if P.get("resim", True) else {}
    for eid in live:
        live[eid]["rs"] = RS.get(eid) or {}
    st["resim_at"] = store.iso(now) if RS else st.get("resim_at")
    states, wants = {}, {}
    for eid, L in live.items():
        box, G = L["box"], L["G"]
        margin = box["hs"] - box["as"]
        pre_mar, pre_tot = O.pre_game(G)
        gl = O.game_live(pre_mar, pre_tot, box["hs"], box["as"], box["period"], box["clock"])
        L["gl"], L["pre_tot"] = gl, pre_tot
        for pid, b in box["players"].items():
            sp = (G.get("players") or {}).get(pid)
            if not sp:
                continue
            for s in OWNER_STATS:
                pre = O.pre_of(sp, s) if s not in ("stl", "blk") else shadow_pre(pid, s, sp.get("min"))
                if not pre:
                    continue
                cur = sum(b.get(x, 0) for x in PARTS[s]) if s in PARTS else b.get(s, 0)
                stl = O.player_live(pre, cur, b["min"], box["period"], box["clock"], b.get("pf", 0), margin if b["team"] == "home" else -margin)
                m0 = max(1.0, pre.get("min") or 24.0)
                e = 1 - stl["tl"]
                ratio = (b["min"] / (m0 * e)) if m0 * e > 4 else 1.0
                states[(eid, pid, s)] = {"st": stl, "cur": cur, "sp": sp, "b": b, "ratio": ratio,
                                         "rs": ((RS.get(eid) or {}).get(pid) or {}).get(s)}
                w = 0
                wl = WL.get(f"{pid}|{s}")
                if wl:
                    w += 3
                kk = K.get(f"{pid}|{s}") if s in KALSHI_STATS else None
                if kk and kk.get("ladder"):
                    for line, pk in kk["ladder"]:
                        if pk is None or not (0.05 < pk < 0.95) or line <= cur:
                            continue
                        pm = O.p_over(stl, line)
                        pc, _ = calibrated(cal, pm, pk, mins=b["min"])
                        if max(pc, 1 - pc) >= 0.5 and abs(pm - pk) >= 0.06:
                            w += 1; break
                elif s not in KALSHI_STATS and wl:
                    w += 1
                if w:
                    wants[(eid, s)] = wants.get((eid, s), 0) + w
    # the owner's held bets get their game/market looked at first
    for h in O.held_bets():
        if h.get("stat") in OWNER_STATS and str(h.get("espn_id") or "") in live:
            wants[(str(h["espn_id"]), h["stat"])] = wants.get((str(h["espn_id"]), h["stat"]), 0) + 5
    used = book_scan(client, budget, live, wants, st, P, D, now, log)
    # price every line we can bet: the books' lines (bought), and Kalshi's own ladder
    board = []
    for (eid, pid, s), X in states.items():
        L = live[eid]; box = L["box"]; stl = X["st"]; b = X["b"]; cur = X["cur"]
        kk = K.get(f"{pid}|{s}") if s in KALSHI_STATS else None
        lad = (kk or {}).get("ladder") or []
        offers = []                                        # (line, side, book, dec)
        for pt, books in ((st.get("books") or {}).get(f"{eid}|{s}") or {}).get("rows", {}).get(pid, []):
            for side in ("over", "under"):
                best = max(((bk, v.get("Over" if side == "over" else "Under")) for bk, v in books.items() if v.get("Over" if side == "over" else "Under")),
                           key=lambda t: t[1], default=(None, None))
                if best[0]:
                    nv = None
                    o, u = (books.get("draftkings") or {}).get("Over"), (books.get("draftkings") or {}).get("Under")
                    if not (o and u):
                        bo = next((v for v in books.values() if v.get("Over") and v.get("Under")), None)
                        o, u = (bo or {}).get("Over"), (bo or {}).get("Under")
                    if o and u:
                        nv = (1 / o) / (1 / o + 1 / u)
                    offers.append((float(pt), side, best[0], best[1], nv))
        for line, pk in lad:
            if pk is None or not (0.04 < pk < 0.96):
                continue
            for side, pp in (("over", pk), ("under", 1 - pk)):
                offers.append((float(line), side, "kalshi", round(1 / min(0.99, pp + O.KALSHI_COST), 3), None))
        for line, side, bk, dec, nv in offers:
            if line < cur:
                continue                                    # already decided (over won / under lost)
            pm = O.p_over(stl, line)
            pk = KI(lad, line) if lad else None
            pc, ref = calibrated(cal, pm, pk, nv, b["min"])
            if pc is None:
                continue
            p_side = pc if side == "over" else 1 - pc
            pm_side = pm if side == "over" else 1 - pm
            prs = p_hist(X["rs"], line)
            prs_side = None if prs is None else (prs if side == "over" else 1 - prs)
            implied = 1 / dec
            board.append({"eid": eid, "pid": pid, "name": X["sp"].get("name") or b.get("name"), "team": X["sp"].get("team"), "stat": s,
                          "side": side, "line": line, "book": bk, "dec": dec, "p": round(p_side, 4), "p_model": round(pm_side, 4),
                          "p_kalshi": None if pk is None else round(pk if side == "over" else 1 - pk, 4), "p_rs": None if prs_side is None else round(prs_side, 4),
                          "ref": ref, "edge": round(p_side - implied, 4), "cur": cur, "min": b["min"], "period": box["period"], "clock": round(box["clock"]),
                          "game": L["lbl"], "ratio": round(X["ratio"], 2)})
    # judge every priced line
    ok_rows = []
    HK = held_keys()
    for r in board:
        r["kind"] = kind_of(r, WL, HK)
        why, fail = judge(r, WL, live, states, P)
        r["why"], r["fail"] = why, fail
        if not fail:
            ok_rows.append(r)
    # one per player/stat/side: the best edge
    best = {}
    for r in ok_rows:
        k = f"{day_key}|{r['pid']}|{r['stat']}|{r['side']}"
        if k not in best or r["edge"] > best[k]["edge"]:
            best[k] = r
    picks = st.setdefault("picks", {})
    pend = st.setdefault("pend", {})
    new_alerts, made = [], 0                              # alerts: (key, title, body lines, priority), like the 2H cards
    today_n = sum(1 for k in picks if k.startswith(day_key))
    slots = st.setdefault("slots", {})
    # his own bets and pregame picks first, then Orion's finds, each by edge
    for k, r in sorted(best.items(), key=lambda kv: (kv[1]["kind"] == "find", -kv[1]["edge"])):
        if k in picks:
            continue
        first = pend.get(k)
        if not first or (now - store.parse(first)).total_seconds() > 600:
            pend[k] = store.iso(now); continue             # first look: wait for a second one
        if (now - store.parse(first)).total_seconds() < P["gap_s"] * 0.6:
            continue
        if today_n + made >= P.get("pick_cap", 20):
            continue
        # a few alerts a game, spread through it: 1 by the end of Q1, 2 by the end of Q2, 3 after, 6+ game minutes apart
        S = slots.setdefault(f"{day_key}|{r['eid']}", {"n": 0, "last": None, "moves": 0})
        el = elapsed(r["period"], r["clock"])
        if S["n"] >= min(GAME_ALERTS, PACE.get(r["period"], GAME_ALERTS)):
            continue
        if S["last"] is not None and el - S["last"] < PACE_GAP:
            continue
        r["label"] = label(r)
        pk_ = dict(r, id=k, at=store.iso(now), at_first=first, p_alerted=r["p"], p_now=r["p"], am=O.am(r["dec"]))
        picks[k] = pk_; made += 1
        S["n"] += 1; S["last"] = round(el, 2)
        new_alerts.append((f"orion-pick-{k}",) + pick_card(pk_, live))
    st["pend"] = {k: v for k, v in pend.items() if k in best and k not in picks}
    cut_ = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    st["slots"] = {k: v for k, v in slots.items() if k[:10] >= cut_}
    # open picks: chance now, 10+ point moves, roundups
    for k, pk_ in picks.items():
        if pk_.get("graded") or pk_["eid"] not in live:
            continue
        X = states.get((pk_["eid"], pk_["pid"], pk_["stat"]))
        if not X:
            continue
        lad = ((K.get(f"{pk_['pid']}|{pk_['stat']}") or {}).get("ladder") or []) if pk_["stat"] in KALSHI_STATS else []
        pm = O.p_over(X["st"], pk_["line"])
        pkk = KI(lad, pk_["line"]) if lad else None
        nv = None
        if pkk is None:
            nv = _nv_now(st, pk_)
        pc, _ = calibrated(cal, pm, pkk, nv, X["b"]["min"])
        if pc is None:
            pc = _S(_L(pm) * 0.5 + _L(pk_["p"] if pk_["side"] == "over" else 1 - pk_["p"]) * 0.5)
        p_now = pc if pk_["side"] == "over" else 1 - pc
        pk_.update(p_now=round(p_now, 4), cur_now=X["cur"], clock_now=round(live[pk_["eid"]]["box"]["clock"]), period_now=live[pk_["eid"]]["box"]["period"])
        H = pk_.setdefault("trail", [])
        H.append([store.iso(now)[:16], round(p_now, 3), X["cur"]])
        pk_["trail"] = H[-60:]
        if abs(p_now - pk_["p_alerted"]) >= MOVE_ALERT:
            S = slots.setdefault(f"{day_key}|{pk_['eid']}", {"n": 0, "last": None, "moves": 0})
            if S.get("moves", 0) >= MOVE_CAP:
                continue                                    # a few alerts a game: the board still shows the chance
            S["moves"] = S.get("moves", 0) + 1
            arrow = "▲" if p_now > pk_["p_alerted"] else "▼"
            bx = live[pk_["eid"]]["box"]
            new_alerts.append((f"orion-move-{k}-{round(p_now * 20)}", f"{arrow} {pk_['name']} {pk_['side'].title()} {pk_['line']:g} {STAT_NAME[pk_['stat']]}: {round(p_now * 100)}% now",
                               [f"{bx['away']} {bx['as']} @ {bx['home']} {bx['hs']} · {bx['detail']}",
                                f"{round(p_now * 100)}% to hit now (was {round(pk_['p_alerted'] * 100)}%) · {X['cur']:g} so far"], 3))
            pk_["p_alerted"] = round(p_now, 4)
    new_alerts += roundups(live, picks, st, day_key)
    sent = 0
    if new_alerts:
        try:
            from . import alerts as AL
            sent = AL.send_cards(new_alerts)
        except Exception as e:
            log(f"[orion] alert failed: {e}")
        seen = {x.get("key") for x in st.get("alerts") or []}
        st["alerts"] = ((st.get("alerts") or []) + [{"at": store.iso(now), "key": a, "text": f"{t} · " + " · ".join(b), "kind": "board"} for a, t, b, _ in new_alerts if a not in seen])[-80:]
    # the board shown on the tab: every line that passes, then the closest misses at 55%+
    ok_sorted = sorted(best.values(), key=lambda r: -r["edge"])
    near = sorted([r for r in board if r["fail"] and r["p"] >= MIN_PCT and r["edge"] > 0], key=lambda r: -r["edge"])[:10]
    st["board"] = {"at": store.iso(now), "ok": [_slim(r) for r in ok_sorted[:25]], "near": [_slim(r) for r in near],
                   "priced": len(board), "credits": used, "watch_n": len(WL)}
    D["picks"] = D.get("picks", 0) + made
    return board, sent


def _nv_now(st, pk_):
    rows = ((st.get("books") or {}).get(f"{pk_['eid']}|{pk_['stat']}") or {}).get("rows", {}).get(pk_["pid"], [])
    for pt, books in rows:
        if abs(float(pt) - pk_["line"]) < 1e-9:
            v = books.get("draftkings") or next(iter(books.values()), {})
            if v.get("Over") and v.get("Under"):
                return (1 / v["Over"]) / (1 / v["Over"] + 1 / v["Under"])
    return None


def _slim(r):
    return {k: r.get(k) for k in ("eid", "pid", "name", "team", "stat", "side", "line", "book", "dec", "p", "p_model", "p_kalshi", "p_rs", "ref",
                                   "edge", "cur", "min", "period", "clock", "game", "why", "fail", "kind")}


def judge(r, WL, live, states, P):
    """The worth-taking checks. Returns (reasons for, first failed check or None)."""
    why = []
    s, side = r["stat"], r["side"]
    if s not in OWNER_STATS:
        return why, "not a stat you bet"
    if r["book"] not in config.ALLOWED_BOOKS:
        return why, "not an allowed book"
    long_ = r["p"] < MIN_PCT
    bar = P.get("pick_edge", 0.04) + (0.03 if long_ else 0)
    kind = r.get("kind") or "pregame"
    if r["p"] < LONG_MIN:
        return why, f"only {round(r['p'] * 100)}% to hit"
    if kind == "find" and r["p"] < FIND_MIN:
        return why, f"a find needs {round(FIND_MIN * 100)}%+ (has {round(r['p'] * 100)}%)"
    if r["edge"] < bar:
        return why, f"edge {r['edge'] * 100:+.0f} pts, needs {bar * 100:.0f}"
    why.append(f"{round(r['p'] * 100)}% to hit vs {round(100 / r['dec'])}% in the price")
    wl = WL.get(f"{r['pid']}|{s}")
    X = states.get((r["eid"], r["pid"], s))
    pc = pre_chance(X["sp"], s, r["line"], side) if X and s not in ("stl", "blk") else None
    if wl and not wl.get("conflict"):
        if wl["side"] != side:
            return why, f"pregame says {wl['side']} ({', '.join(wl['src'])})"
        why.append(f"pregame {side} ({', '.join(wl['src'])}{' · ' + wl['tier'] if wl.get('tier') else ''})")
    elif pc is not None:
        if pc < (FIND_PRE_MIN if kind == "find" else 0.45):
            return why, f"pregame sims {round(pc * 100)}% on this side"
        why.append(f"pregame sims {round(pc * 100)}% on this side")
    elif kind == "find":
        return why, "no pregame read on this prop"
    if r["min"] < 6 and r["period"] <= 1:
        return why, "too early (under 6 minutes played)"
    if long_ or kind == "find":
        L = live[r["eid"]]
        ok, sw = script_fits(side, L["gl"], L["pre_tot"], r.get("ratio", 1.0))
        if not ok:
            return why, ("longshot, game script doesn't back it" if long_ else "game script doesn't back it")
        why.append(("longshot that fits the script: " if long_ else "game script backs it: ") + sw)
    if r["ref"] == "book":
        why.append("no Kalshi market: checked against the book's own fair price")
    elif r.get("p_kalshi") is not None:
        why.append(f"Kalshi {round(r['p_kalshi'] * 100)}%")
    if r.get("p_rs") is not None:
        why.append(f"live re-sim {round(r['p_rs'] * 100)}% (shadow)")
    return why, None


def label(r):
    strong = r["p"] >= 0.60 and r["edge"] >= 0.06 and r["ref"] == "kalshi" and any(w.startswith("pregame") for w in r["why"])
    return "Confident" if strong else "Consider"


def pick_text(k, live):
    bx = live[k["eid"]]["box"]
    bk = BOOK_SHORT.get(k["book"], k["book"])
    pre = next((w for w in k["why"] if w.startswith("pregame")), "")
    return (f"{k['label']} · {bx['away']} @ {bx['home']} {bx['detail']} · {k['name']} {k['side'].title()} {k['line']:g} {STAT_NAME[k['stat']]} · "
            f"{round(k['p'] * 100)}% to hit · {bk} {k['am']} ({round(100 / k['dec'])}%) · {k['cur']:g} so far" + (f" · {pre}" if pre else ""))


def pick_card(k, live):
    """The phone card, laid out like the 2H halftime alerts: a short headline, then one fact per line."""
    bx = live[k["eid"]]["box"]
    bk = BOOK_SHORT.get(k["book"], k["book"])
    kn = KIND_NAME.get(k.get("kind") or "pregame", "Pick")
    title = f"{kn}: {k['name']} {k['side'].title()} {k['line']:g} {STAT_NAME[k['stat']]}"
    lines = [f"{bx['away']} {bx['as']} @ {bx['home']} {bx['hs']} · {bx['detail']}",
             f"{round(k['p'] * 100)}% to hit · {bk} {k['am']} ({round(100 / k['dec'])}% in the price) · edge +{k['edge'] * 100:.0f} pts · {k['label']}",
             f"{k['cur']:g} so far in {round(k['min'])} min"]
    lines += [w[0].upper() + w[1:] for w in k["why"] if w.startswith(("pregame", "game script", "longshot"))]
    return title, lines, 4


def roundups(live, picks, st, day_key):
    """Halftime and end-of-Q3 roundup per game: every open pick in that game with its chance now."""
    out = []
    R = st.setdefault("roundups", {})
    for eid, L in live.items():
        bx = L["box"]
        det = (bx.get("detail") or "").lower()
        stage = None
        if "half" in det or (bx["period"] == 3 and not R.get(f"{day_key}|{eid}|half")):
            stage = "half"
        if "end of 3rd" in det or (bx["period"] == 4 and not R.get(f"{day_key}|{eid}|q3")):
            stage = "q3"
        if not stage or R.get(f"{day_key}|{eid}|{stage}"):
            continue
        mine = [k for k in picks.values() if k["eid"] == eid and k["id"].startswith(day_key) and not k.get("graded")]
        R[f"{day_key}|{eid}|{stage}"] = store.iso(store.now())
        if not mine:
            continue
        lines = [f"{k['name']} {k['side'].title()} {k['line']:g} {STAT_NAME[k['stat']]}: {round(k['p_now'] * 100)}% now "
                 f"({k.get('cur_now', k['cur']):g} so far, was {round(k['p'] * 100)}%)" for k in mine]
        out.append((f"orion-roundup-{day_key}-{eid}-{stage}", f"{'Halftime' if stage == 'half' else 'End of Q3'} · {bx['away']} {bx['as']} @ {bx['home']} {bx['hs']}",
                    lines, 3))
    st["roundups"] = {k: v for k, v in R.items() if k[:10] >= (store.now() - timedelta(days=3)).strftime("%Y-%m-%d")}
    return out


# ----------------------------------------------------------------------------------------------- grading picks
def grade_picks(st, finals):
    """Settle picks from final box scores. finals: {eid: box}. Returns archive rows."""
    rows = []
    for k, p in (st.get("picks") or {}).items():
        if p.get("graded"):
            continue
        bx = finals.get(p["eid"])
        if not bx or bx["state"] != "post":
            continue
        pl = bx["players"].get(p["pid"])
        if not pl:
            p["graded"] = "void"; continue
        v = sum(pl.get(x, 0) for x in PARTS[p["stat"]]) if p["stat"] in PARTS else pl.get(p["stat"])
        if v is None:
            p["graded"] = "void"; continue
        if v == p["line"]:
            p.update(graded="push", final=v, units=0.0); continue
        won = v > p["line"] if p["side"] == "over" else v < p["line"]
        p.update(graded="won" if won else "lost", final=v, units=round(p["dec"] - 1 if won else -1.0, 4))
        rows.append(pick_row(p))
    cut = (store.now() - timedelta(days=4)).strftime("%Y-%m-%d")
    st["picks"] = {k: v for k, v in (st.get("picks") or {}).items() if k[:10] >= cut or not v.get("graded")}
    return rows
