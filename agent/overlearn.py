"""The Overseer's learning layer (Dec 5 2026): how it watches the model improve itself, and learns about its own alarms.

  1. Alarm grading   every alarm is graded when it clears: a real problem (it lasted, or a fix cleared it) or a blip (gone
                     within two pulses). A part that cries wolf gets a longer leash (limit x1.25 steps, max 2.5x); one that
                     only raised real alarms gets it back. Bounded, daily at most, every change logged in the ledger.
  2. Ledger          every change to the model is written down with the headline numbers from before it, and reviewed 14 days
                     later against the same numbers (7 for the Overseer's own thresholds): improved / no clear change / worse,
                     with how many other changes overlapped (so a verdict is never sold as cleaner than it is).
                     Sources: merged code (GitHub commits that are not the agent's own saves), promotions (Conviction switch,
                     agents.LIVE), the learning loop's own tuning (settings drifting), calibration refits, thresholds, experiments.
  3. Experiments     the queue of ideas, shadows and tests with their gate and progress (the Professor's backlog).
  4. Series          one point a day (and one a pulse for the last 48 hours) per headline number, drawn on the Health tab.
  5. Weekly review   `python3 -m agent.overseer brief` / `review <file>` for the scheduled Claude review (agent/team/OVERSEER.md).

Files (docs/data): overseer_series.json, overseer_ledger.json, overseer_experiments.json, overseer_review.json.
Never changes a setting, a bet or code. It records, grades and proposes."""
import json
import subprocess

from . import config, store

SERIES, LEDGER, EXPS, REVIEW = "overseer_series.json", "overseer_ledger.json", "overseer_experiments.json", "overseer_review.json"
REVIEW_DAYS, REVIEW_DAYS_FAST = 14, 7
KEEP_SERIES_DAYS, KEEP_PULSES = 120, 192
BLIP_PULSES = 2
TUNE_MIN_ALARMS, TUNE_STEP, TUNE_MAX, TUNE_EVERY = 8, 0.25, 2.5, 4
COMMIT_EVERY_MIN = 60

# name -> label, which way is better, tolerance for "a real move", whether it counts in verdicts
META = {
    "cal_gap": ("Calibrated sim vs market (game log loss)", "lower", 0.001, True),
    "model_gap": ("Prop model vs market (log loss gap)", "lower", 0.003, True),
    "conv_gap": ("Conviction model vs market (log loss gap)", "lower", 0.0005, True),
    "book_clv": ("Agent bets: closing-line value", "higher", 0.01, True),
    "book_roi": ("Agent bets: ROI", "higher", 0.04, True),
    "live_sim_roi": ("Live edges priced by the sim ($1)", "higher", 0.03, True),
    "live_script_roi": ("Live edges priced by game script ($1)", "higher", 0.03, True),
    "equity": ("Agent bankroll", "higher", 0, False),
    "agents_ok": ("Agents reporting on time", "higher", 0, False),
}


def _load(name, default):
    try:
        return json.loads((config.DATA / name).read_text())
    except Exception:
        return default


# ------------------------------------------------------------------ the headline numbers
def metrics(perf=None):
    """Today's headline numbers from the model's own files (None where not available)."""
    m = {}
    try:
        s = (_load("calibration.json", {}) or {}).get("score") or {}
        m["cal_gap"] = round(s["cal"] - s["market"], 5) if s.get("cal") is not None and s.get("market") is not None else None
    except Exception:
        m["cal_gap"] = None
    try:
        a = (_load("scoreboard.json", {}) or {}).get("all") or {}
        m["model_gap"] = round(a["model"]["ll"] - a["market"]["ll"], 5)
    except Exception:
        m["model_gap"] = None
    try:
        ll = ((_load("conv_switch.json", {}) or {}).get("latest") or {}).get("ll") or {}
        m["conv_gap"] = round(ll["current"] - ll["market"], 5)
    except Exception:
        m["conv_gap"] = None
    stats = (_load("state.json", {}) or {}).get("stats") or {}
    m["book_clv"] = stats.get("clv") if (stats.get("clv_n") or 0) >= 30 else None
    m["book_roi"] = stats.get("roi") if (stats.get("bets") or 0) >= 30 else None
    m["equity"] = stats.get("equity")
    perf = perf or {}
    m["live_sim_roi"] = (perf.get("live_sim") or {}).get("roi")
    m["live_script_roi"] = (perf.get("live_script") or {}).get("roi")
    return m


def verdict(before, after):
    """Compare two metric snapshots on the verdict metrics: (verdict, deltas)."""
    ups = downs = 0
    deltas = {}
    for k, (label, better, tol, counts) in META.items():
        if not counts or before.get(k) is None or after.get(k) is None:
            continue
        d = after[k] - before[k]
        d = -d if better == "lower" else d
        deltas[k] = round(d, 5)
        if d > tol:
            ups += 1
        elif d < -tol:
            downs += 1
    v = "improved" if ups > downs else "worse" if downs > ups else "no clear change"
    return v, deltas


# ------------------------------------------------------------------ series (the lines on the Health tab)
def update_series(now, m, agents_ok, day):
    ser = _load(SERIES, None)
    first = ser is None
    ser = ser or {"days": [], "pulses": [], "meta": {k: [v[0], v[1], v[2]] for k, v in META.items()}}
    pt = {**{k: v for k, v in m.items() if v is not None}, "agents_ok": agents_ok}
    if first:                                           # backfill what the model's own files already know
        try:
            by = {}
            from . import nba_data
            for r in _load("history.json", []) or []:
                by[store.parse(r["ts"]).astimezone(nba_data.ET).date().isoformat()] = r.get("a")
            for d in ((_load("conv_switch.json", {}) or {}).get("latest") or {}).get("by_day") or []:
                by.setdefault(d["d"], None)
            conv = {d["d"]: round(d["current"] - d["market"], 5) for d in ((_load("conv_switch.json", {}) or {}).get("latest") or {}).get("by_day") or []}
            for d in sorted(set(by) | set(conv)):
                row = {"d": d}
                if by.get(d) is not None:
                    row["equity"] = by[d]
                if d in conv:
                    row["conv_gap"] = conv[d]
                ser["days"].append(row)
        except Exception:
            pass
    row = next((r for r in ser["days"] if r["d"] == day), None)
    if row is None:
        row = {"d": day}
        ser["days"].append(row)
    row.update(pt)
    ser["days"] = sorted(ser["days"], key=lambda r: r["d"])[-KEEP_SERIES_DAYS:]
    ser["pulses"] = (ser["pulses"] + [{"t": store.iso(now), **pt}])[-KEEP_PULSES:]
    ser["updated"] = store.iso(now)
    store.save(SERIES, ser, compact=True)
    return ser


# ------------------------------------------------------------------ ledger
def _led():
    return _load(LEDGER, None) or {"entries": [], "seen_commits": [], "snap": {}, "last_commit_check": None}


def add_entry(led, now, kind, what, m, fast=False, ref=None):
    eid = f"{store.iso(now)[:10]}-{len(led['entries']) + 1}"
    days = REVIEW_DAYS_FAST if fast else REVIEW_DAYS
    led["entries"].append({"id": eid, "at": store.iso(now), "kind": kind, "what": what[:160], "ref": ref,
                           "before": {k: v for k, v in m.items() if v is not None},
                           "review_at": store.iso(now + __import__("datetime").timedelta(days=days)), "after": None, "verdict": None})
    led["entries"] = led["entries"][-300:]
    return led["entries"][-1]


def _drift(prev, cur, tol=0.03):
    out = []
    for k, v in cur.items():
        o = prev.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not isinstance(o, (int, float)) or isinstance(o, bool):
            continue
        if o and abs(v - o) / abs(o) >= tol:
            out.append(f"{k} {o:g} to {v:g}")
    return out


def watch_changes(now, m, st, day):
    """Detect what changed in the model since the last pulse and write it down with the numbers from before."""
    led = _led()
    snap = led.get("snap") or {}
    cur = {}
    state = _load("state.json", {}) or {}
    cur["params"] = state.get("params") or {}
    cur["weights"] = state.get("weights") or {}
    cur["conv"] = (_load("conv_switch.json", {}) or {}).get("mode")
    cal = _load("calibration.json", {}) or {}
    cur["cal_cal"] = (cal.get("score") or {}).get("cal")
    from . import agents
    cur["live"] = sorted(agents.LIVE)
    new = []
    if snap:
        if snap.get("conv") != cur["conv"] and cur["conv"]:
            new.append(("promotion", f"Conviction model switched from {snap.get('conv')} to {cur['conv']}", False))
        if snap.get("live") != cur["live"]:
            new.append(("promotion", f"Claude agents live: {', '.join(cur['live']) or 'none'} (was {', '.join(snap.get('live') or []) or 'none'})", False))
        if snap.get("day") != day:                      # tuning is summed once a day, not every run
            d = _drift(snap.get("params") or {}, cur["params"], 0.03) + _drift(snap.get("weights") or {}, cur["weights"], 0.05)
            if d:
                new.append(("tuning", "Learning loop moved settings: " + "; ".join(d[:6]) + (f" (+{len(d) - 6} more)" if len(d) > 6 else ""), True))
            if cur["cal_cal"] is not None and snap.get("cal_cal") is not None and abs(cur["cal_cal"] - snap["cal_cal"]) >= 0.0005:
                new.append(("calibration", f"Calibration refit moved its score from {snap['cal_cal']:.4f} to {cur['cal_cal']:.4f}", True))
    for kind, what, fast in new:
        add_entry(led, now, kind, what, m, fast)
    if not snap or snap.get("day") != day:
        cur["day"] = day
        led["snap"] = {**cur}
    else:
        led["snap"] = {**snap, "conv": cur["conv"], "live": cur["live"]}
    # merged code: commits on main that are not the agent's own saves
    last = led.get("last_commit_check")
    if not last or (now - store.parse(last)).total_seconds() / 60 >= COMMIT_EVERY_MIN:
        r = store._gh("GET", "/commits?per_page=30")
        if isinstance(r, list):
            seen = set(led.get("seen_commits") or [])
            first = not seen
            for c in reversed(r):
                sha = c.get("sha", "")[:9]
                msg = ((c.get("commit") or {}).get("message") or "").split("\n")[0]
                if sha in seen:
                    continue
                seen.add(sha)
                if not first and not msg.startswith("agent:") and not msg.startswith("Merge"):
                    add_entry(led, now, "code", msg, m, False, ref=sha)
            led["seen_commits"] = sorted(seen)[-80:]
        led["last_commit_check"] = store.iso(now)
    # reviews that are due
    for e in led["entries"]:
        if e["verdict"] is None and e["review_at"] <= store.iso(now):
            v, deltas = verdict(e["before"], {k: x for k, x in m.items() if x is not None})
            overlap = sum(1 for o in led["entries"] if o is not e and o["at"] <= store.iso(now) and o["review_at"] >= e["at"])
            e.update(after={k: x for k, x in m.items() if x is not None}, verdict=v, deltas=deltas, overlap=overlap, reviewed=store.iso(now))
            st.setdefault("review_events", []).append(f"{e['what'][:80]}: {v}")
    store.save(LEDGER, led, compact=True)
    return led


def note(now, kind, what, m, fast=True):
    """Any part of the model (or the Overseer) writes a change into the ledger."""
    led = _led()
    add_entry(led, now, kind, what, m, fast)
    store.save(LEDGER, led, compact=True)


# ------------------------------------------------------------------ alarm grading and bounded tuning
def grade_alarms(st, log, issues, fixes, now, m):
    """Open alarms are issues at warn/red. When one clears it is graded; a component's leash is tuned from its record."""
    open_ = st.get("open_alarms") or {}
    cur = {i["id"]: i for i in issues if i["sev"] in ("warn", "red")}
    fixed = {f["for"] for f in st.get("fixes") or []}
    graded = log.setdefault("alarms", [])
    for iid, i in cur.items():
        o = open_.get(iid)
        if o:
            o["pulses"] += 1
            o["sev"] = "red" if "red" in (o["sev"], i["sev"]) else i["sev"]
        else:
            open_[iid] = {"comp": i["component"], "title": i["title"], "family": i["family"], "sev": i["sev"], "first": store.iso(now), "pulses": 1}
    for iid in [k for k in open_ if k not in cur]:
        o = open_.pop(iid)
        real = o["pulses"] > BLIP_PULSES or iid in fixed
        graded.append({"id": iid, "comp": o["comp"], "title": o["title"], "family": o["family"], "sev": o["sev"], "first": o["first"],
                       "cleared": store.iso(now), "pulses": o["pulses"], "verdict": "real" if real else "blip"})
    log["alarms"] = graded[-300:]
    st["open_alarms"] = open_
    stats = {}
    for a in log["alarms"]:
        if a["id"].startswith(("stale-",)) or a["id"].startswith("errors-"):
            x = stats.setdefault(a["comp"], {"real": 0, "blip": 0})
            x[a["verdict"]] += 1
    st["alarm_stats"] = stats
    tune = st.setdefault("tune", {})
    day = store.iso(now)[:10]
    for comp, x in stats.items():
        n = x["real"] + x["blip"]
        cur_m = tune.get(comp, {"mult": 1.0})
        if n < TUNE_MIN_ALARMS or cur_m.get("day") == day or n - cur_m.get("n_at", 0) < TUNE_EVERY:
            continue
        mult, new = cur_m["mult"], cur_m["mult"]
        if x["blip"] / n >= 0.6:
            new = min(TUNE_MAX, mult + TUNE_STEP)
        elif x["blip"] / n <= 0.1 and mult > 1.0:
            new = max(1.0, mult - TUNE_STEP)
        if new != mult:
            note(now, "threshold", f"Overseer changed {comp}'s lateness limit x{mult:g} to x{new:g}: {x['blip']} of {n} alarms were blips", m)
        tune[comp] = {"mult": new, "day": day, "n_at": n}
    return st


# ------------------------------------------------------------------ experiments
SEED = [
    ("newsroom-shadow", "Newsroom (news holds), shadow", "shadow", "calls", "150 graded calls where its held bets did worse than the rest", 4),
    ("skeptic-shadow", "Skeptic (stale or correlated bets), shadow", "shadow", "calls", "150 graded calls where its held bets did worse than the rest", 4),
    ("strategist-shadow", "Strategist (setting proposals), shadow", "shadow", None, "proposals graded against what happened after", 3),
    ("conviction-line", "Conviction model with a line feature", "backtest", "conv", "beats the current model by 0.001 log loss for 3 days in a row", 5),
    ("calibration-shadow", "Calibration shadow (raw vs calibrated)", "shadow", "cal", "calibrated score beats raw and the market over enough games", 4),
    ("sharp-live", "Sharp books' live prices vs DraftKings live", "shadow", "sharp", "100 graded sharp closes, then CLV against the sharp close", 4),
    ("halftime-script", "Halftime Script Shadow (2H-Comeback repo)", "shadow", None, "learning engine graded over a full month", 3),
    ("live-stack", "Live stack learner: market + sim + script in one nightly fit", "idea", None, "leave-one-day-out beats each part alone, with a promotion gate", 5),
    ("sharp-props", "Sharp props sweeps (about 65 credits a sweep)", "idea", None, "sharp prop prices beat the soft books' lines at close", 3),
    ("half-quarter", "Half and quarter markets", "idea", None, "a priced edge on a market with enough volume", 2),
    ("epm-layer", "EPM / free impact-rating layer", "rejected", None, "Dec 3 experiment: no net benefit over the Game Score layer", 1),
]


def experiments(now, st):
    ex = _load(EXPS, None)
    first = ex is None
    ex = ex or {"items": [], "updated": None}
    have = {x["id"] for x in ex["items"]}
    for eid, title, status, key, gate, prio in SEED:
        if eid not in have:
            ex["items"].append({"id": eid, "title": title, "status": status, "gate": gate, "prio": prio, "key": key, "by": "overseer",
                                "added": store.iso(now), "history": [{"at": store.iso(now), "status": status}], "progress": None, "note": ""})
    sh = (_load("agents.json", {}) or {}).get("shadow") or {}
    cs = (_load("conv_switch.json", {}) or {}).get("latest") or {}
    cal = _load("calibration.json", {}) or {}
    sharp_n = 0
    try:
        for f in (config.DATA / "sharp").glob("20*.json"):
            d = json.loads(f.read_text())
            sharp_n += sum(1 for g in (d.get("games") or {}).values() if g.get("close"))
    except Exception:
        pass
    moved = []
    for x in ex["items"]:
        k = x.get("key")
        if k == "calls":
            c = (sh.get(x["id"].split("-")[0]) or {}).get("calls")
            x["progress"] = {"n": c or 0, "of": 150, "text": f"{c or 0} of 150 graded calls"}
        elif k == "conv" and cs:
            gate = cs.get("gate") or {}
            ck = cs.get("checks") or []
            x["progress"] = {"n": sum(1 for c in ck if c.get("ok")), "of": len(ck) or 4, "text": f"{sum(1 for c in ck if c.get('ok'))} of {len(ck) or 4} checks pass; streak {(_load('conv_switch.json', {}) or {}).get('streak', 0)} of {gate.get('streak', 3)}"}
        elif k == "cal":
            s = cal.get("score") or {}
            if s:
                x["progress"] = {"text": f"sim {s.get('sim')}, calibrated {s.get('cal')}, market {s.get('market')} (lower is better)"}
        elif k == "sharp":
            x["progress"] = {"n": sharp_n, "of": 100, "text": f"{sharp_n} of 100 sharp closes saved"}
    ex["updated"] = store.iso(now)
    store.save(EXPS, ex, compact=True)
    return ex, first


def set_experiment(ex, now, eid, status=None, note_="", **fields):
    x = next((i for i in ex["items"] if i["id"] == eid), None)
    if x is None:
        return None
    if status and status != x["status"]:
        x["status"] = status
        x["history"] = (x.get("history") or []) + [{"at": store.iso(now), "status": status, "note": note_[:120]}]
    x.update({k: v for k, v in fields.items() if v is not None})
    return x


def next_up(ex):
    ideas = [x for x in ex["items"] if x["status"] == "idea"]
    ideas.sort(key=lambda x: -x.get("prio", 0))
    return ideas[0] if ideas else None


# ------------------------------------------------------------------ the weekly review (brief + save)
def _trend(ser, key, days):
    pts = [(r["d"], r[key]) for r in ser.get("days", []) if r.get(key) is not None]
    if len(pts) < 2:
        return None
    last = pts[-1][1]
    ref = next((v for d, v in reversed(pts[:-1]) if d <= store.iso(store.now() - __import__("datetime").timedelta(days=days))[:10]), pts[0][1])
    return {"now": last, "then": ref, "change": round(last - ref, 5)}


def brief():
    st = _load("overseer.json", {}) or {}
    ser = _load(SERIES, {}) or {}
    led = _load(LEDGER, {}) or {}
    ex = _load(EXPS, {}) or {}
    log = _load("overseer_log.json", {}) or {}
    return {
        "role": "overseer-review",
        "now": store.iso(store.now()),
        "status": st.get("status"), "headline": st.get("headline"),
        "metrics": {k: {"label": META[k][0], "better": META[k][1], "tolerance": META[k][2], "today": next((r[k] for r in reversed(ser.get("days") or []) if r.get(k) is not None), None),
                       "7d": _trend(ser, k, 7), "30d": _trend(ser, k, 30)} for k in META},
        "ledger": {"open": [e for e in led.get("entries", []) if e["verdict"] is None][-25:], "reviewed": [e for e in led.get("entries", []) if e["verdict"]][-25:]},
        "experiments": ex.get("items", []),
        "alarms": {"stats": st.get("alarm_stats"), "tune": st.get("tune"), "recent": (log.get("alarms") or [])[-25:]},
        "issues": st.get("issues"), "holds": st.get("holds"), "approvals": st.get("approvals"), "fixes": (st.get("fixes") or [])[-10:],
        "credits": {"per_day": st.get("credit_per_day")},
        "schema": {"summary": "3-5 plain sentences for the owner: is the model improving itself, with numbers from this brief",
                   "recommendations": [{"kind": "approve|rollback|retune|investigate", "target": "ledger id, experiment id or agent", "why": "one sentence with the numbers", "evidence": "metric names from this brief"}],
                   "experiments": [{"id": "kebab-case", "title": "", "hypothesis": "", "metric": "one of the brief's metrics", "gate": "what result promotes it", "prio": "1-5"}],
                   "experiment_moves": [{"id": "existing experiment id", "status": "idea|backtest|shadow|promoted|rejected|shelved", "note": ""}],
                   "ledger_notes": [{"id": "ledger id", "note": "why the verdict may be misleading, or what else changed"}]},
    }


def save_review(path):
    """Validate the weekly review and file it (only overseer_review.json: the next run applies it, so the Claude task never
    writes a file a run also writes)."""
    with open(path) as f:
        doc = json.load(f)
    if not isinstance(doc, dict):
        raise SystemExit("expected a JSON object")
    now = store.now()
    doc["at"] = store.iso(now)
    doc["recommendations"] = [r for r in doc.get("recommendations", []) if isinstance(r, dict) and r.get("kind") in ("approve", "rollback", "retune", "investigate") and r.get("why")][:10]
    doc["experiments"] = [e for e in doc.get("experiments", []) if isinstance(e, dict) and e.get("id") and e.get("title")][:3]
    doc["experiment_moves"] = [m for m in doc.get("experiment_moves", []) if isinstance(m, dict) and m.get("status") in ("idea", "backtest", "shadow", "rejected", "shelved")][:10]
    doc["ledger_notes"] = [n for n in doc.get("ledger_notes", []) if isinstance(n, dict) and n.get("id") and n.get("note")][:20]
    prev = _load(REVIEW, {}) or {}
    store.save(REVIEW, {"latest": doc, "history": (prev.get("history") or []) + [{"at": doc["at"], "summary": str(doc.get("summary", ""))[:400]}]}, compact=True)
    print(f"saved {REVIEW}: {len(doc['recommendations'])} recommendation(s), {len(doc['experiments'])} experiment(s)")


def ingest_review(st, ex, now):
    """Apply the newest weekly review once: new experiments join the queue as ideas, status moves apply (never to promoted:
    that is the owner's), notes attach to ledger entries, approve/rollback recommendations become approvals for the owner."""
    rv = (_load(REVIEW, {}) or {}).get("latest")
    if not rv or st.get("review_ingested") == rv.get("at"):
        return []
    for e in rv.get("experiments", []):
        if any(i["id"] == e["id"] for i in ex["items"]):
            continue
        try:
            prio = max(1, min(5, int(e.get("prio", 3))))
        except Exception:
            prio = 3
        ex["items"].append({"id": str(e["id"])[:40], "title": str(e["title"])[:120], "status": "idea", "gate": str(e.get("gate", ""))[:160],
                            "hypothesis": str(e.get("hypothesis", ""))[:240], "metric": str(e.get("metric", ""))[:40], "prio": prio, "key": None,
                            "by": "weekly review", "added": store.iso(now), "history": [{"at": store.iso(now), "status": "idea"}], "progress": None, "note": ""})
    for mv in rv.get("experiment_moves", []):
        set_experiment(ex, now, mv.get("id"), mv["status"], mv.get("note", ""))
    notes = {n["id"]: n["note"] for n in rv.get("ledger_notes", [])}
    if notes:
        led = _led()
        for e in led["entries"]:
            if e["id"] in notes:
                e["note"] = str(notes[e["id"]])[:240]
        store.save(LEDGER, led, compact=True)
    st["review_ingested"] = rv.get("at")
    st["review_summary"] = str(rv.get("summary", ""))[:600]
    return [r for r in rv.get("recommendations", []) if r["kind"] in ("approve", "rollback")]
