"""The agent team (multi-agent framework, Nov 17 2026).

In-program agents ride the agent's own runs: Scout and Closer (run.scout_run), Prop Pricer (run.props_run slots),
Shopper (every bet's `shop` field), Backtester (backtest.py). Four Claude agents run as scheduled tasks and each
writes one file under docs/data/agents/:

  Newsroom    news.json      ~11:05am and ~5:05pm ET   injury, rest and lineup news beyond the official report
  Skeptic     holds.json     ~5:45pm and ~9:15pm ET    the day's candidates and open bets that look stale,
                                                       correlated or contradicted by news
  Strategist  strategy.json  nightly ~3:10am ET        setting changes, always inside config.BOUNDS
  Auditor     audit.json     Sundays ~9:20am ET        weekly scorecard: promote, keep or bench each agent

SHADOW FIRST (owner rule in the framework): nothing these files say changes a bet or a setting yet. Every run tags
the agent's bets with what each Claude agent would have done (`shadow` on the bet: held by the Newsroom? vetoed by the
Skeptic?), only counting calls made before the game tipped, and the scorecard compares those bets' results and
closing-line value with the rest. An agent goes live only after about 150 graded calls show it helps, and only when
the owner approves (`LIVE` below, changed by hand).

  python3 -m agent.agents brief <newsroom|skeptic|strategist|auditor>   what that agent needs, as JSON
  python3 -m agent.agents save <role> <file.json>                       check the file and put it in place
  python3 -m agent.agents shift <role> start "<what you're doing>"      on shift (shown live in the city)
"""
import json
import sys

from . import book as bk
from . import config, store

ROLES = {
    "newsroom": ("news.json", "Newsroom", "~11:05am and ~5:05pm ET"),
    "skeptic": ("holds.json", "Skeptic", "~5:45pm and ~9:15pm ET"),
    "strategist": ("strategy.json", "Strategist", "nightly ~3:10am ET"),
    "auditor": ("audit.json", "Auditor", "Sundays ~9:20am ET"),
    "professor": ("professor.json", "Professor", "daily ~5:33am ET, deep Sundays ~2:07pm ET"),
    "designer": ("designer.json", "Designer", "Sundays ~3:17pm ET"),
    "sentinel": ("sentinel.json", "Sentinel", "daily ~5:52am ET, deep Sundays ~2:27pm ET (its engine runs every run)"),
}
LIVE = set()               # kept for old imports; the real list is promotions.json (owner's one-tap approvals), see live()
PROMOTE_MIN = 150          # bets watched (context only); the gate is GATE below (Dec 12)
# Promotion gate (owner, Dec 12 2026): counts the agent's real interventions, not every bet it watched.
GATE = {"skeptic": 40, "newsroom": 30}     # graded holds needed
GATE_Z = 2.0                               # held bets' ROI below the rest by at least 2 standard errors
GATE_RECENT_D, GATE_RECENT_N = 30, 8       # and still true over the last 30 days (8+ holds there)
BENCH_N = 30                               # a live agent is offered for benching when its last 30 holds would have beaten the rest


def live():
    from . import promotions
    return promotions.live_roles() | LIVE
FLAG_STATUSES = {"out", "doubtful", "questionable", "rest", "minutes_limit", "benched"}
DIR = "agents"


def _load(role):
    return store.load(f"{DIR}/{ROLES[role][0]}", None)


def _norm(s):
    from .props import norm
    return norm(s or "")


def _nick(s):
    return (s or "").split()[-1].lower()


# ------------------------------------------------------------------ shadow tagging and scoring
def _matches(item, leg):
    """Does a Newsroom item or Skeptic hold point at this leg?"""
    if item.get("bet_id"):
        return False
    if item.get("pid") and leg.get("player_id") and str(item["pid"]) == str(leg["player_id"]):
        return not item.get("stat") or item["stat"] == leg.get("stat")
    if item.get("player") and leg.get("player") and _norm(item["player"]) == _norm(leg["player"]):
        return not item.get("stat") or item["stat"] == leg.get("stat")
    g = item.get("game")
    if g and not item.get("player") and not item.get("pid") and "@" in g:
        a, h = [x.strip() for x in g.split("@", 1)]
        return _team_is(a, leg.get("away")) and _team_is(h, leg.get("home"))
    return False


_ABBR = None


def _team_is(token, name):
    """'NY', 'Knicks' or 'New York Knicks' against a leg's full team name."""
    global _ABBR
    if _ABBR is None:
        _ABBR = {}
        for g in (store.load("players.json", {}) or {}).get("games", []):
            for side in ("home", "away"):
                if g.get(side) and g.get(side + "_name"):
                    _ABBR[g[side].lower()] = g[side + "_name"].lower()
    if not token or not name:
        return False
    t, n = token.strip().lower(), name.lower()
    return t == n or _nick(t) == _nick(n) or _ABBR.get(t) == n


def tag(state):
    """Every run: mark the agent's open bets with what the Newsroom and Skeptic would have done. Calls count only if
    the file was written before the game tipped."""
    news, holds = _load("newsroom"), _load("skeptic")
    now = store.now()
    roles_live = live()
    for b in bk.open_bets(state["book"]):
        sh = b.setdefault("shadow", {})
        for role, doc, items in (("newsroom", news, [i for i in (news or {}).get("items", []) if i.get("flag")]),
                                 ("skeptic", holds, (holds or {}).get("holds", []))):
            if not doc or role in sh and sh[role].get("final"):
                continue
            at = store.parse(doc["updated"]) if doc.get("updated") else None
            hit = None
            for l in b["legs"]:
                if not l.get("commence") or not at or at >= store.parse(l["commence"]):
                    continue
                for it in items:
                    if it.get("bet_id") == b["id"] or _matches(it, l):
                        hit = it.get("reason") or it.get("detail") or it.get("status") or "flagged"
                        break
            started = all(store.parse(l["commence"]) <= now for l in b["legs"] if l.get("commence"))
            if hit:
                sh[role] = {"hold": True, "why": str(hit)[:160], "at": doc.get("updated"), "final": started}
                # LIVE (owner-approved, promotions.json): a hold made before tip pulls the agent's own paper bet.
                # It stays in the book with its stake until the game settles (then the stake comes back and the bet
                # is graded at the result it would have had), so the agent's record keeps growing.
                if role in roles_live and b.get("source", "agent") == "agent" and not b.get("pulled") \
                        and not any(store.parse(l["commence"]) <= now for l in b["legs"] if l.get("commence")):
                    b["pulled"] = {"by": role, "why": str(hit)[:160], "at": store.iso(now)}
            elif started:
                sh.setdefault(role, {"hold": False})["final"] = True


def _res(b):
    """(status, profit) a bet ended with; a pulled bet counts at the result it would have had."""
    if b["status"] == "pulled":
        w = b.get("would") or {}
        return w.get("status"), w.get("profit", 0.0)
    return b["status"], b.get("profit") or 0.0


def _graded(state):
    return [b for b in state["book"]["bets"] if b.get("shadow") and _res(b)[0] in ("won", "lost", "push")]


def scores(state):
    """Shadow record per Claude agent: the agent's settled bets it held (or would have held) vs the rest."""
    settled = _graded(state)
    out = {}
    for role in ("newsroom", "skeptic"):
        held = [b for b in settled if (b["shadow"].get(role) or {}).get("hold")]
        rest = [b for b in settled if role in b["shadow"] and not b["shadow"][role].get("hold")]

        def summ(bs):
            clv = [l["price"] * l["close_p"] - 1 for b in bs for l in b["legs"] if l.get("close_p")]
            return {"n": len(bs), "profit": round(sum(_res(b)[1] for b in bs), 2),
                    "won": sum(_res(b)[0] == "won" for b in bs), "lost": sum(_res(b)[0] == "lost" for b in bs),
                    "clv": round(sum(clv) / len(clv), 4) if clv else None}
        out[role] = {"held": summ(held), "rest": summ(rest), "calls": len(held) + len(rest),
                     "saved": round(-sum(_res(b)[1] for b in held), 2),
                     "pulled": sum(1 for b in held if b["status"] == "pulled"), "gate": gate(role, state)}
    return out


def _roi_stats(bs):
    r = [_res(b)[1] / b["stake"] for b in bs if b.get("stake")]
    n = len(r)
    if not n:
        return 0, None, None
    m = sum(r) / n
    v = sum((x - m) ** 2 for x in r) / (n - 1) if n > 1 else 0.0
    return n, m, v


def gate(role, state):
    """Is this agent's hold record strong enough to ask the owner about going live (or, when live, about benching)?
    Ready = GATE[role]+ graded holds, the held bets' ROI below the rest's by GATE_Z+ standard errors, and still below
    over the last GATE_RECENT_D days. Returns numbers plus a one-line text."""
    need = GATE.get(role, 40)
    settled = _graded(state)
    held = [b for b in settled if (b["shadow"].get(role) or {}).get("hold")]
    rest = [b for b in settled if role in b["shadow"] and not b["shadow"][role].get("hold")]
    nh, mh, vh = _roi_stats(held)
    nr, mr, vr = _roi_stats(rest)
    z = None
    if nh >= 2 and nr >= 2:
        se = ((vh or 0) / nh + (vr or 0) / nr) ** 0.5
        z = round((mr - mh) / se, 2) if se > 0 else None
    cut = store.now().timestamp() - GATE_RECENT_D * 86400
    rec = lambda bs: [b for b in bs if b.get("settled") and store.parse(b["settled"]).timestamp() >= cut]
    rnh, rmh, _ = _roi_stats(rec(held))
    rnr, rmr, _ = _roi_stats(rec(rest))
    recent_ok = rnh >= GATE_RECENT_N and rmr is not None and rmh < rmr
    ready = nh >= need and z is not None and z >= GATE_Z and recent_ok
    # benching, for a live agent: its last BENCH_N holds would have done better than the rest over the same days
    last = sorted(held, key=lambda b: b.get("settled") or "")[-BENCH_N:]
    bench = False
    if len(last) >= BENCH_N:
        lo = min(store.parse(b["settled"]).timestamp() for b in last if b.get("settled"))
        _, lmh, _ = _roi_stats(last)
        _, lmr, _ = _roi_stats([b for b in rest if b.get("settled") and store.parse(b["settled"]).timestamp() >= lo])
        bench = lmr is not None and lmh is not None and lmh > lmr
    pct = lambda x: "–" if x is None else f"{x * 100:+.0f}%"
    text = (f"{nh} holds graded (needs {need}) · held bets ROI {pct(mh)} vs {pct(mr)} on the rest · z {z if z is not None else '–'} "
            f"(needs {GATE_Z:g}) · last {GATE_RECENT_D} days: {rnh} holds, {pct(rmh)} vs {pct(rmr)}")
    return {"ready": bool(ready), "n": nh, "need": need, "z": z, "roi_held": mh, "roi_rest": mr,
            "recent_n": rnh, "recent_ok": bool(recent_ok), "bench": bool(bench), "text": text}


# ------------------------------------------------------------------ the scorecard (docs/data/agents.json)
def _age_h(ts):
    return (store.now() - store.parse(ts)).total_seconds() / 3600 if ts else None


def scorecard(state, budget=None):
    b = (budget.b if budget else store.load("budget.json", {})) or {}
    jd, jc = b.get("jobs_day") or {}, b.get("jobs_cycle") or {}
    st = state.get("stats") or {}
    sc = scores(state)
    bt = store.load("backtest.json", {}) or {}
    pr = store.load("props_ran.json", {}) or {}
    legs = [l for x in state["book"]["bets"] if x["status"] in ("won", "lost", "push") for l in x["legs"]]
    closed = sum(1 for l in legs if l.get("close_p"))
    locked = b.get("locked")
    A = [
        {"name": "Scout", "kind": "program", "status": "off" if locked else "live", "when": "every 15 min (NBA every run 4h before tip, others hourly)",
         "detail": f"{jd.get('scan', 0)} credits today · {jc.get('scan', 0):,} this cycle"},
        {"name": "Prop Pricer", "kind": "program", "status": "off" if locked else "live", "when": "10am, 1pm ET, then each game's own looks: after the injury report (~45 min) and at ~20 min before its tip",
         "detail": f"slots done today: {', '.join(f'{x:g}h' for x in pr.get('slots', [])) or 'none'} · {jd.get('props', 0)} credits today"},
        {"name": "Closer", "kind": "program", "status": "off" if locked else "live", "when": "every run, at tip",
         "detail": f"{closed} of {len(legs)} settled legs have a closing price · {jd.get('closer', 0)} credits today"},
        {"name": "Shopper", "kind": "program", "status": "live", "when": "every bet",
         "detail": (f"best of ten books averages {st['shop_avg'] * 100:+.1f}% over the typical book ({st['shop_n']} legs)"
                    if st.get("shop_avg") is not None else "measuring from the next bet on")},
        {"name": "Backtester", "kind": "program", "status": "off" if locked else "live", "when": "Sundays ~3:23am ET",
         "detail": (" ".join(bt.get("verdict", [])[:1]) or "not run yet") + f" · {sum((bt.get('credits') or {}).values()):,} credits used"},
    ]
    for role, (fname, name, when) in ROLES.items():
        doc = _load(role)
        a = _age_h((doc or {}).get("updated"))
        limit = 26 if role in ("newsroom", "skeptic", "strategist", "professor") else 8 * 24
        status = ("live" if role in live() else "shadow") if doc else "off"
        if doc and a is not None and a > limit:
            status = "stale"
        if role in ("newsroom", "skeptic"):
            s = sc[role]
            detail = (f"held {s['held']['n']} of {s['calls']} graded bets "
                      f"({s['held']['won']}-{s['held']['lost']}, {s['held']['profit']:+.2f}) · "
                      f"{'saved' if s['saved'] >= 0 else 'cost'} ${abs(s['saved']):.2f}"
                      + (f" · pulled {s['pulled']} live" if s.get("pulled") else "")
                      + f" · promotion bar: {s['gate']['n']}/{s['gate']['need']} holds, z {s['gate']['z'] if s['gate']['z'] is not None else '–'}/{GATE_Z:g}")
        elif role == "strategist":
            props = (doc or {}).get("proposals") or []
            detail = (f"{len(props)} proposal(s) last night (shadow: recorded, not applied)" if doc else "first run tonight")
        else:
            detail = ((doc or {}).get("summary") or "first audit Sunday")[:220]
        A.append({"name": name, "kind": "claude", "status": status, "when": when,
                  "detail": (f"updated {a:.0f}h ago · " if a is not None else "") + detail})
    note = ("Claude agents start in shadow: their calls are recorded and graded, not acted on. An agent is offered for "
            f"promotion once it has {GATE['skeptic']} (Skeptic) or {GATE['newsroom']} (Newsroom) graded holds whose bets did worse than "
            f"the rest by {GATE_Z:g}+ standard errors, still true over the last {GATE_RECENT_D} days. It goes live only when the owner taps Approve.")
    store.save("agents.json", {"updated": store.iso(store.now()), "agents": A, "shadow": sc, "note": note})


# ------------------------------------------------------------------ briefs for the Claude agents
def _slate():
    pj = store.load("players.json", {}) or {}
    games = [{"game": f"{g['away']} @ {g['home']}", "names": f"{g.get('away_name')} @ {g.get('home_name')}",
              "start": g["start"], "state": g["state"]} for g in pj.get("games", [])]
    return pj, games


def _gaps(today):
    """Props where the model and the market disagree so much (agents/gaps.json, written by props.py) that it usually
    means news the model doesn't have. Not bet; listed so the Newsroom/Skeptic can find the reason."""
    g = store.load("agents/gaps.json", {}) or {}
    if g.get("day") != today:
        return []
    return [{k: x.get(k) for k in ("name", "pid", "team", "opp", "stat", "line", "model_side", "p_model", "p_mkt", "proj", "minutes", "status")}
            for x in (g.get("items") or [])[:25]]


def brief(role):
    doc = _brief(role)
    try:                                            # the Sentinel's approved guidance for this agent (the recursive layer)
        from . import sentinel
        g = sentinel.guidance_for(role)
        if g and isinstance(doc, dict):
            doc["sentinel_guidance"] = g
    except Exception:
        pass
    return doc


def _brief(role):
    pj, games = _slate()
    state = store.load("state.json", {}) or {}
    today = pj.get("date")
    if role == "newsroom":
        rot = [{"player": p["name"], "pid": p["pid"], "team": p["team"], "opp": p["opp"], "min": p.get("minutes"),
                "status": p.get("status") or "", "lineup": p.get("lineup")}
               for p in (pj.get("players") or {}).values() if (p.get("minutes") or 0) >= 18 and p.get("state") == "pre"]
        bets = [{"player": l.get("player"), "stat": l.get("stat"), "side": l.get("side"), "game": f"{l.get('away')} @ {l.get('home')}"}
                for b in bk.open_bets(state.get("book", {"bets": []})) for l in b["legs"]]
        best = store.load("best.json", {}) or {}
        picks = [{"game": x.get("game"), "player": x.get("player") or x.get("name"), "stat": x.get("stat")}
                 for x in ((best.get("days") or {}).get(today) or {}).get("props", [])]
        return {"date": today, "games": games, "rotation_players": sorted(rot, key=lambda x: -(x["min"] or 0)),
                "open_bets": bets, "best_bet_props": picks, "official_report": pj.get("injury_report"),
                "model_gaps": _gaps(today),
                "schema": {"items": [{"player": "name", "pid": "ESPN id from rotation_players", "team": "abbr",
                                      "status": "out|doubtful|questionable|probable|available|rest|minutes_limit|starting|benched|other",
                                      "detail": "one sentence", "source": "URL", "flag": "true if a bet on this player should be held"}]}}
    if role == "skeptic":
        best = store.load("best.json", {}) or {}
        day = (best.get("days") or {}).get(today) or {}
        bets = [{"bet_id": b["id"], "playbook": b["playbook"], "placed": b["placed"], "stake": b["stake"], "ev": b.get("ev"),
                 "legs": [{k: l.get(k) for k in ("player", "stat", "side", "point", "price", "book", "home", "away", "market", "outcome", "commence")}
                          for l in b["legs"]]} for b in bk.open_bets(state.get("book", {"bets": []}))]
        bt = store.load("backtest.json", {}) or {}
        return {"date": today, "games": games, "open_agent_bets": bets,
                "best_bets": [{k: x.get(k) for k in ("game", "kind", "player", "name", "stat", "side", "point", "am", "ev", "conv", "tier", "why")}
                              for x in day.get("props", []) + day.get("games", [])],
                "news": (_load("newsroom") or {}).get("items", []),
                "model_gaps": _gaps(today),
                "backtest": {"by_edge": (bt.get("props") or {}).get("by_edge"), "verdict": bt.get("verdict")},
                "schema": {"holds": [{"bet_id": "optional", "player": "optional", "pid": "optional", "stat": "optional",
                                      "game": "optional 'AWAY @ HOME' (abbr or full names), for a whole game",
                                      "kind": "stale|correlated|news|thin_edge|gap|other", "reason": "one sentence"}],
                           "notes": "optional"}}
    if role == "strategist":
        bt = store.load("backtest.json", {}) or {}
        sb = store.load("scoreboard.json", {}) or {}
        jr = [j for j in state.get("journal", [])[-120:] if j.get("kind") in ("result", "race", "focus", "budget")]
        return {"params": state.get("params"), "bounds": config.BOUNDS, "stats": state.get("stats"),
                "arms": {k: {x: v.get(x) for x in ("bets", "staked", "profit", "clv_n", "clv_sum")} for k, v in (state.get("arms") or {}).items()},
                "paused": state.get("paused"), "backtest": {k: bt.get(k) for k in ("verdict", "bets", "props")},
                "scoreboard_focus": sb.get("focus"), "recent_journal": jr[-40:], "shadow": scores(state) if state else None,
                "last": _load("strategist"),
                "professor_notes": (_load("professor") or {}).get("strategist_notes"),    # the Professor reviews you: read its guidance
                "schema": {"proposals": [{"param": "a key of bounds", "value": "number inside its bounds", "why": "one sentence with the numbers"}],
                           "summary": "two or three sentences"}}
    if role == "professor":
        from . import professor
        return professor.brief()
    if role == "designer":
        from . import designer
        return designer.brief()
    if role == "sentinel":
        from . import sentinel
        return sentinel.brief()
    if role == "auditor":
        return {"agents": store.load("agents.json", {}), "backtest": store.load("backtest.json", {}),
                "budget": {k: (store.load("budget.json", {}) or {}).get(k) for k in ("remaining", "plan", "jobs_cycle", "cycle_end", "backtest_used")},
                "stats": state.get("stats"), "strategist_last": _load("strategist"), "audit_last": _load("auditor"),
                "schema": {"summary": "three to five sentences", "recommendations": [
                    {"agent": "Scout|Prop Pricer|Closer|Shopper|Backtester|Newsroom|Skeptic|Strategist|playbook name",
                     "action": "promote|keep|bench|tune", "why": "one sentence with the numbers"}]}}
    raise SystemExit(f"unknown role {role}")


def save(role, path):
    """Check a Claude agent's file and put it in place. Strategist proposals outside the bounds are clipped."""
    with open(path) as f:
        doc = json.load(f)
    if not isinstance(doc, dict):
        raise SystemExit("expected a JSON object")
    doc["updated"] = store.iso(store.now())
    doc["by"] = role
    if role == "newsroom":
        doc["items"] = [i for i in doc.get("items", []) if isinstance(i, dict) and i.get("player")][:80]
        for i in doc["items"]:
            i["flag"] = bool(i.get("flag")) and str(i.get("status", "")).lower() in FLAG_STATUSES
    elif role == "skeptic":
        doc["holds"] = [h for h in doc.get("holds", []) if isinstance(h, dict) and h.get("reason")][:40]
    elif role == "strategist":
        ok = []
        for p in doc.get("proposals", [])[:10]:
            k = p.get("param")
            if k not in config.BOUNDS or not isinstance(p.get("value"), (int, float)):
                continue
            lo, hi = config.BOUNDS[k]
            p["value"] = min(hi, max(lo, p["value"]))
            ok.append(p)
        doc["proposals"] = ok
        hist = store.load(f"{DIR}/strategy_log.json", []) or []
        hist = (hist + [{"at": doc["updated"], "proposals": ok, "summary": doc.get("summary", "")}])[-120:]
        store.save(f"{DIR}/strategy_log.json", hist)
    elif role == "professor":
        from . import professor
        doc = professor.save(path)
    elif role == "designer":
        from . import designer
        doc = designer.save(path)
    elif role == "sentinel":
        from . import sentinel
        doc = sentinel.save_mind(path)
        doc["updated"], doc["by"] = store.iso(store.now()), role
    elif role == "auditor":
        doc["recommendations"] = [r for r in doc.get("recommendations", []) if isinstance(r, dict) and r.get("agent")][:20]
    (config.DATA / DIR).mkdir(parents=True, exist_ok=True)
    store.save(f"{DIR}/{ROLES[role][0]}", doc)
    n = {"newsroom": len(doc.get("items", [])), "skeptic": len(doc.get("holds", [])),
         "strategist": len(doc.get("proposals", [])), "auditor": len(doc.get("recommendations", [])), "professor": len(doc.get("cards", [])), "designer": len(doc.get("proposals", [])), "sentinel": len(doc.get("proposals", []))}[role]
    shift(role, done=True, summary={"newsroom": f"{n} news item(s), {sum(1 for i in doc.get('items', []) if i.get('flag'))} flagged",
                                    "skeptic": f"{n} hold(s)", "strategist": f"{n} proposal(s) (shadow)",
                                    "auditor": doc.get("summary", "")[:160] or f"{n} recommendation(s)",
                                    "professor": f"{n} new card(s): " + (doc.get("summary", "")[:120]),
                                    "designer": f"{n} layout idea(s): " + (doc.get("notes") or "")[:120],
                                    "sentinel": f"{n} proposal(s) to the Overseer: " + (doc.get("summary", "")[:120])}[role])
    print(f"saved {DIR}/{ROLES[role][0]}: " + ", ".join(f"{k} {len(v)}" for k, v in doc.items() if isinstance(v, list)))


SHIFT_ROLES = {**{k: v[1] for k, v in ROLES.items()}, "briefing": "Briefing writer"}


def shift(role, what="", done=False, summary=""):
    """Claude agents' shift log (docs/data/agents/shift.json): who is on shift now and what they're doing. Only the
    Claude agents write it (the agent's own runs never touch it), so it can't collide with a run's commit."""
    if role not in SHIFT_ROLES:
        raise SystemExit(f"unknown role {role}")
    (config.DATA / DIR).mkdir(parents=True, exist_ok=True)
    sh = store.load(f"{DIR}/shift.json", {}) or {}
    now = store.iso(store.now())
    cur = sh.get(role) or {}
    if done:
        cur.update(finished=now, summary=str(summary)[:200])
    else:
        cur = {"name": SHIFT_ROLES[role], "started": now, "doing": str(what)[:160], "finished": None, "summary": ""}
    sh[role] = cur
    log = (sh.get("log") or []) + [{"role": role, "name": SHIFT_ROLES[role], "at": now, "ev": "finished" if done else "started",
                                    "text": str(summary if done else what)[:200]}]
    sh["log"] = log[-120:]
    sh["updated"] = now
    store.save(f"{DIR}/shift.json", sh)
    print(f"{SHIFT_ROLES[role]} {'finished' if done else 'on shift'}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "brief":
        print(json.dumps(brief(sys.argv[2]), indent=1, default=str))
    elif len(sys.argv) >= 4 and sys.argv[1] == "save":
        save(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 4 and sys.argv[1] == "shift":
        shift(sys.argv[2], " ".join(sys.argv[4:]) if sys.argv[3] == "start" else "", done=sys.argv[3] == "done",
              summary=" ".join(sys.argv[4:]) if sys.argv[3] == "done" else "")
    else:
        print(__doc__)
