"""Credit planner (Dec 15 2026): proper, efficient use of the Odds API credits, always on.

Owner: "ensure proper and efficient credit allocation is always built in". The Overseer pulses this every run. It spends 0 credits.

What it does (and never does):
  1. Plan      splits what's left of the cycle into a daily plan and steers only the research and shadow jobs inside FIXED ranges
               (RANGES). The bet-placing jobs (Scout, Prop Pricer, Closer) are never capped here: they keep their paced day budget.
               The owner's caps (RESERVE_CREDITS, RUN_CAP, BACKTEST_MONTHLY, SHARP_MONTHLY, MONTHLY_CREDITS) are never read as
               tunable and never changed. A bad or missing plan file leaves every job exactly as it was.
  2. Return    credits against what they bought: bets per 100 credits and CLV by sport, Orion's graded record, steals/blocks lines
               graded, sharp's use. Research jobs that aren't earning drop to their floor; ones that are can use their ceiling.
  3. Waste     the same per-game odds call bought again and again (the Synapse save bug did this for days) is an issue the
               Overseer's engineer can fix. Credits spent on nothing are the cheapest to win back.
  4. Cycle end credits don't carry over. With 3 days or fewer left, credits the bet jobs won't need are named, and the research
               jobs' ceilings open (Orion only, never past the reserve, never while a hold is on). A short cycle is flagged early.
Sport-level trims (e.g. a board that costs credits and never produces a bet) are suggestions for the owner, not applied.

Output: docs/data/credit_plan.json. Read by overseer.py, orion_params, synapse (steals/blocks pulls) and the sharp job's daily cap.
"""
from collections import defaultdict
from datetime import timedelta

from . import config, store

FILE = "credit_plan.json"
# Per ET day (floor, ceiling) for the jobs the planner may steer. Ceilings equal today's fixed caps, so the planner can only trim.
RANGES = {"orion": (0, 250), "shadowmk": (30, 120), "sharp": (60, 150)}
# Boost window (config.boost_on, Dec 17 2026): the same jobs get ceilings sized for the 100,000-credit plan. Floors stay put.
BOOST_RANGES = {"orion": (0, 1500), "shadowmk": (30, 500), "sharp": (60, 300)}


def ranges():
    return BOOST_RANGES if config.boost_on() else RANGES
BET_JOBS = ("scan", "props", "closer")
JOB_NAMES = {"scan": "Scout", "props": "Prop Pricer", "closer": "Closer", "orion": "Orion", "sharp": "Sharp reference",
             "backtest": "Backtester", "shadowmk": "Steals/blocks lines"}
# Most times one game's odds may be bought per ET day by a job before it counts as waste.
EVENT_LIMIT = {"props": 4, "closer": 3, "shadowmk": 2, "backtest": 1}
LINES_TARGET = 300            # graded steals/blocks lines needed for a verdict (synapse.py)
SURPLUS_MIN = 150             # credits the bet jobs won't need before the cycle-end rule acts
UNUSED_SHARE = 0.25


def _load(name, default):
    try:
        return store.load(name, default)
    except Exception:
        return default


def _sport(ep):
    parts = ep.split("/")
    return parts[2] if len(parts) > 2 and parts[1] == "sports" and parts[2] else None


def plan(now=None, holds=None):
    """Build, save and return the plan; also returns issues for the Overseer in plan['issues']."""
    now = now or store.now()
    holds = holds or {}
    b = _load("budget.json", {}) or {}
    prev = _load(FILE, {}) or {}
    cyc = b.get("month") or ""
    rem = b.get("remaining")
    dl = max(1, b.get("days_left") or 1)
    day_budget = b.get("day_budget") or 0
    jc, jd = b.get("jobs_cycle") or {}, b.get("jobs_day") or {}
    try:
        days_el = max(1.0, (now - store.parse(b["cycle_start"])).total_seconds() / 86400)
    except Exception:
        days_el = 18.0
    bt_left = max(0, (b.get("backtest_cap") or 0) - (b.get("backtest_used") or 0))
    sh_left = max(0, (b.get("sharp_cap") or 0) - (b.get("sharp_used") or 0))
    out = {"updated": store.iso(now), "cycle": cyc, "issues": [], "suggest": []}
    boost = config.boost_on()
    ev_limit = dict(EVENT_LIMIT)
    if boost:                                   # the early prop look and the late steals/blocks look are by design while boosted
        ev_limit.update(props=5, shadowmk=3)
        out["boost"] = {"on": True, "plan": b.get("plan"), "ends": b.get("cycle_end"),
                        "caps": {"run": config.BOOST_RUN_CAP, "backtest": config.BOOST_BACKTEST, "sharp_day": config.BOOST_SHARP_DAILY,
                                 "orion_day": config.BOOST_ORION_DAILY, "shadowmk_day": config.BOOST_SHADOWMK_DAILY}}

    # ---- the cycle: what the bet jobs normally use, and what is left over
    if rem is not None:
        spendable = rem - config.RESERVE_CREDITS - (b.get("set_aside") or 0) - bt_left - sh_left
        bet_norm = sum(jc.get(j, 0) for j in BET_JOBS) / days_el
        surplus = spendable - bet_norm * dl
        out["cycle_view"] = {"remaining": rem, "days_left": dl, "reserve": config.RESERVE_CREDITS, "spendable": int(spendable),
                             "bet_jobs_per_day": round(bet_norm), "surplus": int(surplus), "day_budget": day_budget}
        if dl <= 3 and surplus > max(300, UNUSED_SHARE * max(1, spendable)):
            out["issues"].append(("credits-unused", "info", "Credits will expire unused",
                                  f"about {int(surplus)} of the {int(spendable)} spendable credits won't be needed by the bet jobs before the cycle ends in {dl} day(s)"))
        elif surplus < -100 and dl >= 2:
            out["issues"].append(("credits-pace", "warn", "Credits will run short before the cycle ends",
                                  f"the bet jobs' normal use ({round(bet_norm)} a day) is about {int(-surplus)} credits more than is left over {dl} days"))
    else:
        surplus = 0

    # ---- the ledger: every paid call since the last pulse, by sport; waste by game
    led = prev.get("ledger") if prev.get("cycle") == cyc and prev.get("ledger") else {"sports": {}, "since": store.iso(now), "seen": ""}
    seen = led.get("seen") or ""
    new_seen = seen
    for e in b.get("paid") or []:
        if e.get("ts", "") > seen and e.get("cost"):
            sp = _sport(e.get("ep", ""))
            if sp:
                led["sports"][sp] = led["sports"].get(sp, 0) + e["cost"]
            new_seen = max(new_seen, e["ts"])
    led["seen"] = new_seen
    out["ledger"] = led
    per_event = defaultdict(lambda: [0, 0])
    for e in b.get("paid") or []:
        job, ep = e.get("job"), e.get("ep", "")
        if job in ev_limit and "/events/" in ep and e.get("cost"):
            k = (job, ep, e["ts"][:10])
            per_event[k][0] += 1
            per_event[k][1] += e["cost"]
    waste = defaultdict(lambda: {"calls": 0, "credits": 0, "games": 0})
    for (job, ep, day), (n, cost) in per_event.items():
        if n > ev_limit[job]:
            w = waste[job]
            w["calls"] += n - ev_limit[job]
            w["credits"] += round(cost * (n - ev_limit[job]) / n)
            w["games"] += 1
    out["waste"] = {j: v for j, v in waste.items() if v["credits"] >= 10}
    for j, v in out["waste"].items():
        out["issues"].append((f"credit-waste-{j}", "warn", f"{JOB_NAMES.get(j, j)}: buying the same odds again",
                              f"{v['calls']} repeat purchases across {v['games']} game-days, about {v['credits']} credits more than a job of this kind needs"))

    # ---- return per credit
    bets = [x for x in ((_load("state.json", {}) or {}).get("book") or {}).get("bets") or []
            if (x.get("placed") or "") >= (b.get("cycle_start") or "") and x.get("legs")]
    by_sport = defaultdict(lambda: {"bets": 0, "stake": 0.0, "profit": 0.0, "clv_sum": 0.0, "clv_n": 0})
    by_job = defaultdict(lambda: {"bets": 0})
    by_look = defaultdict(lambda: {"bets": 0, "stake": 0.0, "profit": 0.0, "clv_sum": 0.0, "clv_n": 0})   # Prop Pricer looks (Dec 15)
    for x in bets:
        l = x["legs"][0]
        s = by_sport[l.get("sport") or "?"]
        s["bets"] += 1
        s["stake"] += x.get("stake") or 0
        if x.get("status") in ("won", "lost"):
            s["profit"] += x.get("profit") or 0
        if l.get("close_p") and x.get("dec"):
            s["clv_sum"] += l["close_p"] * x["dec"] - 1
            s["clv_n"] += 1
        by_job["props" if l.get("player") else "scan"]["bets"] += 1
        if l.get("player"):
            k = by_look[l.get("look") or "before Dec 15"]
            k["bets"] += 1
            k["stake"] += x.get("stake") or 0
            if x.get("status") in ("won", "lost"):
                k["profit"] += x.get("profit") or 0
            if l.get("close_p") and x.get("dec"):
                k["clv_sum"] += l["close_p"] * x["dec"] - 1
                k["clv_n"] += 1
    rows = []
    for sp in sorted(set(led["sports"]) | set(by_sport), key=lambda k: -led["sports"].get(k, 0)):
        cr, s = led["sports"].get(sp, 0), by_sport.get(sp) or {}
        row = {"sport": sp, "credits": cr, "bets": s.get("bets", 0),
               "per100": round(100 * s.get("bets", 0) / cr, 1) if cr else None,
               "clv": round(s["clv_sum"] / s["clv_n"], 4) if s.get("clv_n") else None,
               "roi": round(s["profit"] / s["stake"], 3) if s.get("stake") else None}
        rows.append(row)
        if cr >= 200 and not s.get("bets"):
            out["suggest"].append(f"{sp}: {cr} credits tracked and no bets placed. Thinning or dropping this board would save credits (your call).")
    out["sports"] = rows[:14]
    out["looks"] = [{"look": k, "bets": v["bets"], "clv": round(v["clv_sum"] / v["clv_n"], 4) if v["clv_n"] else None,
                     "roi": round(v["profit"] / v["stake"], 3) if v["stake"] else None} for k, v in sorted(by_look.items())]

    # ---- caps for the steerable jobs, each inside its fixed range
    syn = _load("synapse.json", {}) or {}
    stl = ((syn.get("scoreboard") or {}).get("stl") or {})
    lines = (stl.get("lines") or 0)
    orion = _load("orion.json", {}) or {}
    orec = ((orion.get("record") or {}).get("all")) or {}
    caps, why = {}, {}
    # Orion: today's 30% rule stays; it is trimmed to half only when 150+ graded calls say it is losing
    f = 0.5 if (orec.get("n", 0) >= 150 and orec.get("z", 0) < 0) else 1.0
    boost = bool(dl <= 2 and surplus > SURPLUS_MIN and "orion" not in holds)
    caps["orion"] = {"factor": f, "boost": boost}
    why["orion"] = ("cycle ends soon with spare credits: ceiling open" if boost else
                    "record is negative over 150+ calls: half" if f < 1 else "earning or unproven: full share")
    lo, hi = ranges()["shadowmk"]
    sm = hi
    if lines >= LINES_TARGET:
        sm, why["shadowmk"] = lo, f"{lines} lines graded (target {LINES_TARGET}): maintenance only"
    elif day_budget and day_budget < 200:
        sm, why["shadowmk"] = lo, "day budget is tight: floor"
    else:
        why["shadowmk"] = f"{lines} of {LINES_TARGET} graded lines: collecting at full cap"
    caps["shadowmk"] = {"day": sm}
    lo, hi = ranges()["sharp"]
    sh = lo if ("sharp" in holds and (holds["sharp"] or {}).get("kind") == "flags") else hi
    caps["sharp"] = {"day": sh}
    why["sharp"] = "its flags are held while the data looks wrong: floor" if sh == lo else "feeds the sharp flags and the sharp team-total link: full cap"
    out["caps"] = caps

    # ---- the job table
    jobs = []
    earn = {"scan": f"{by_job['scan']['bets']} bets this cycle" + (f", {round(jc.get('scan', 0) / by_job['scan']['bets'])} credits each" if by_job["scan"]["bets"] else ""),
            "props": f"{by_job['props']['bets']} prop bets this cycle" + (f", {round(jc.get('props', 0) / by_job['props']['bets'])} credits each" if by_job["props"]["bets"] else ""),
            "closer": "closing prices for CLV", "backtest": "owner's cycle cap",
            "orion": (f"{orec.get('n', 0)} graded calls, ROI {orec['roi'] * 100:+.1f}%, z {orec.get('z', 0):+.1f}" if orec.get("n") else "no graded calls yet"),
            "shadowmk": f"{lines} graded lines", "sharp": "reference books (never bet)"}
    for j in ("scan", "props", "closer", "orion", "sharp", "backtest", "shadowmk"):
        jobs.append({"job": j, "name": JOB_NAMES[j], "today": jd.get(j, 0), "cycle": jc.get(j, 0), "steered": j in ranges(),
                     "range": list(ranges()[j]) if j in ranges() else None, "earns": earn[j], "why": why.get(j)})
    out["jobs"] = jobs
    out["headline"] = (f"{rem} left, {dl} day(s), {out['cycle_view']['surplus']:+d} spare after the bet jobs' normal use" if rem is not None else "no budget reading yet")
    store.save(FILE, {k: v for k, v in out.items()}, compact=True)
    return out


def cap(job, base, held=False):
    """The planner's daily cap for a steerable job, always inside RANGES. `base` is what the job would use without the planner.
    Missing or unreadable plan: base, unchanged."""
    if job not in ranges():
        return base
    lo, hi = ranges()[job]
    if config.boost_on() and job != "orion":
        base = max(base if base is not None else 0, hi)      # the caller's ordinary cap is the 20,000-credit one: lift it to the ceiling
    try:
        p = ((store.load(FILE, {}) or {}).get("caps") or {}).get(job)
    except Exception:
        p = None
    if not p:
        return base
    try:
        if job == "orion":
            if held:
                return 0
            v = hi if p.get("boost") else (base or 0) * float(p.get("factor", 1.0))
            return int(max(0, min(hi, v)))
        return int(min(base if base is not None else hi, max(lo, min(hi, p["day"]))))      # only ever trims the existing cap
    except Exception:
        return base
