"""The Overseer (Dec 5 2026): one agent that watches the whole model and every agent inside it.

Mandate: make sure Perseverance works as a whole, and tell the owner when something needs approval, is a massive change
or is a new discovery. Every agent reports to it:
  - program agents and data files: freshness read from each file's own timestamp (REGISTRY below)
  - every "[tag] ... failed" line a run prints is captured (capture_start) and filed under the agent that wrote it
  - agents may call report(id, status, detail) themselves (the Claude agents do, through agents.save)
Five daily check families (A pipeline, B data integrity, C performance vs the market, D credits, E learning loop).

Hard limits it can never change (checked every pulse): paper money only, the $5 minimum stake, ALLOWED_BOOKS (fingerprinted),
sharp books never bettable. It spends 0 Odds API credits: local files, GitHub's run history and its own workflow dispatches.

Autonomy (owner: "Automatic"):
  Tier 1 fixes  re-dispatch a missed nightly / research / auto run (max once per mode per 6 hours, 3 a day). Logged.
  Tier 2 holds  stop a research feed's flags (sharp) when its data is clearly wrong, or hold a research credit job (sharp,
                backtest) when it burns credits at over twice its normal rate. Never touches bets, Scout or the Prop Pricer
                (they place bets), never deletes data. Learning and tracking go on while held. Released on its own.
  Tier 3        anything else (promotions, credit moves) goes to `approvals` and the phone.
  Engineer      (Dec 15, owner: "fix any issue that arises") issues no re-run can fix go to the scheduled engineer task
                (agent/engineer.py, agent/team/ENGINEER.md): it patches, runs the sample tests and merges on its own only when they
                pass and the change touches monitoring, saving, display or scheduling code. Core model changes wait for the owner.

Outputs (all local, committed with each run): docs/data/overseer.json (state, issues, components, holds, approvals,
morning report) and overseer_log.json (events and daily metrics, 14 days). Phone alerts go through agent/alerts.py:
red issues, fixes, holds, approvals, discoveries, and the morning report.

  python3 -m agent.run overseer      a full pass now (also the morning report if due)
"""
import hashlib
import json
import os
import re
import sys
import urllib.request
from datetime import timedelta

from . import config, store

STATE, LOG = "overseer.json", "overseer_log.json"
PULSE_GITHUB_MIN = 30             # ask GitHub for failed runs at most this often
FIX_MAX_DAY = 3
FIX_GAP_H = 6
KEEP_DAYS = 14
MORNING_HOUR = 6.5                # ET
POST_SLATE_HOUR = 2.0             # ET: confirm last night's games are graded
SPIKE_X = 2.0                     # a research job over this multiple of its normal daily credits is held
SPIKE_MIN = 120                   # ...once it has used at least this many credits today
HOLDABLE_FLAGS = {"sharp"}
HOLDABLE_CREDITS = {"sharp", "backtest", "orion"}
RULE_SET = "paper|min5|ten-books|sharp-never-bettable"

# id, name, kind, desk, [(file, fast_h, idle_h)], credit job. fast_h applies while games are still to tip or live.
REGISTRY = [
    ("research", "Research (lineups, projections)", "program", "research", [("players.json", 4.5, 30)], None),
    ("sim", "Simulations", "program", "engine", [("sims.json", 4.5, 30)], None),
    ("dk", "DraftKings lines", "program", "dk", [("dk/{today}.json", 4.5, 30)], None),
    ("kalshi", "Kalshi, second market", "program", "kalshi", [("kalshi/{today}.json", 3, 30)], None),
    ("scout", "Scout (odds board)", "program", "scout", [("board.json", 3, 30)], "scan"),
    ("sharp", "Sharp Watch", "program", "sharp", [("sharp.json", 6, 36)], "sharp"),
    ("script", "Game Script and live tracking", "program", "script", [("live_track.json", 30, 30)], None),
    ("scoreboard", "Model vs market scoreboard", "program", "audit_score", [("scoreboard.json", 36, 36)], None),
    ("team", "Team model", "program", "team", [("team_model.json", 36, 36)], None),
    ("calibrator", "Calibration", "program", "calibrator", [("calibration.json", 36, 36)], None),
    ("anchor", "Anchor", "program", "anchor", [("anchor.json", 36, 36)], None),
    ("conviction", "Conviction switch", "program", "conviction", [("conv_switch.json", 36, 36)], None),
    ("ourbook", "Our book", "program", "setter", [("ourbook_track.json", 12, 30)], None),      # graded only by scans, props and nightly: 23:35Z to 09:10Z is 9.5h
    ("briefing", "Daily Briefing", "program", "writer", [("briefing_track.json", 30, 30)], None),
    ("edgelab", "Edge Lab", "program", "edgelab", [("edgelab.json", 6, 30)], None),
    ("matchtop", "Matchup top 5", "program", "matchtop", [("matchtop.json", 6, 30)], None),
    ("backtester", "Backtester (weekly)", "program", "backtester", [("backtest.json", 192, 192)], "backtest"),
    ("newsroom", "Newsroom", "claude", "newsdesk", [("agents/news.json", 26, 26)], None),
    ("skeptic", "Skeptic", "claude", "skeptic", [("agents/holds.json", 26, 26)], None),
    ("strategist", "Strategist", "claude", "strategist", [("agents/strategy.json", 26, 26)], None),
    ("auditor", "Auditor", "claude", "auditor", [("agents/audit.json", 192, 192)], None),
    ("h2h", "Head to head history", "program", "h2h", [("h2h.json", 30, 30)], None),
    ("professor", "Professor (research director)", "claude", "professor", [("agents/professor.json", 26, 26)], None),
    ("lab", "Professor's lab (backtests and shadows)", "program", "professor", [("professor_lab.json", 30, 30)], None),
    ("designer", "Designer (dashboard readability)", "program", "designer", [("designer.json", 30, 30)], None),
    ("synapse", "Synapse (shadow links, who feeds the model)", "program", "synapse", [("synapse.json", 30, 30)], None),
    ("chief", "Chief of Staff (scorecard)", "program", "chief", [("agents.json", 6, 30)], None),
    ("inspector", "Inspector (self-checks)", "program", "inspector", [("checks.json", 6, 30)], None),
    ("bookkeeper", "Bookkeeper (ledger)", "program", "bookkeeper", [("state.json", 3, 30)], None),
    ("planner", "City Planner", "program", "planner", [("city_live.json", 3, 30)], None),
    ("sentinel", "Sentinel (victory against the books)", "program", "sentinel", [("sentinel.json", 3, 30)], None),
    ("sentinel_mind", "Sentinel's mind (daily review)", "claude", "sentinel", [("agents/sentinel.json", 26, 26)], None),
    ("orion", "Orion (live props)", "program", "orion", [("orion.json", 30, 48)], "orion"),
]
BY_ID = {r[0]: r for r in REGISTRY}
TAGS = {"github": "dispatcher", "auto": "dispatcher", "live": "dk", "injwatch": "doctor", "props": "props", "scout": "scout",
        "kalshi": "kalshi", "sharp": "sharp", "briefing": "briefing", "backtest": "backtester", "research": "research",
        "sim": "sim", "checks": "inspector", "city": "planner", "agents": "chief", "sentinel": "sentinel", "orion": "orion"}

_ERR = []                         # (tag, line) captured while a run prints
_REPORTS = {}                     # id -> {at, status, detail}: calls to report() this run


# ------------------------------------------------------------------ small helpers
def _load(name, default=None):
    try:
        return json.loads((config.DATA / name).read_text())
    except Exception:
        return default


def _ts(doc):
    if not isinstance(doc, dict):
        return None
    for k in ("updated", "ts", "at"):
        if doc.get(k):
            return doc[k]
    return None


def _age_h(ts, now):
    try:
        return (now - store.parse(str(ts).replace(".000Z", "Z").replace("+00:00", "Z"))).total_seconds() / 3600
    except Exception:
        return None


def et_hour(now):
    from . import nba_data
    e = now.astimezone(nba_data.ET)
    return e.hour + e.minute / 60


def et_day(now):
    from . import nba_data
    return now.astimezone(nba_data.ET).date().isoformat()


def books_fingerprint():
    return hashlib.sha1("|".join(sorted(config.ALLOWED_BOOKS)).encode()).hexdigest()[:12]


def held(component):
    """True while the Overseer holds this component's flags (sharp). Read by the feeds it protects; cheap and local."""
    try:
        h = (_load(STATE, {}) or {}).get("holds") or {}
        x = h.get(component)
        return bool(x and x.get("kind") == "flags")
    except Exception:
        return False


def credit_held(job):
    """True while a research credit job (sharp, backtest) is held for burning credits too fast. Never true for bet-placing jobs."""
    try:
        if job not in HOLDABLE_CREDITS:
            return False
        x = ((_load(STATE, {}) or {}).get("holds") or {}).get(job)
        return bool(x and x.get("kind") == "credits")
    except Exception:
        return False


# ------------------------------------------------------------------ reports from the agents
class _Tee:
    def __init__(self, real):
        self.real = real

    def write(self, s):
        try:
            for line in str(s).splitlines():
                m = re.match(r"\s*\[([\w-]+)\]\s*(.*)", line)
                if m and re.search(r"failed|error|traceback|exception|crash", line, re.I):
                    _ERR.append((m.group(1).lower(), line.strip()[:220]))
        except Exception:
            pass
        return self.real.write(s)

    def __getattr__(self, k):
        return getattr(self.real, k)


def capture_start():
    """Called once by the dispatcher: from here every '[tag] ... failed' line is filed under the agent that printed it."""
    try:
        if not isinstance(sys.stdout, _Tee):
            sys.stdout = _Tee(sys.stdout)
    except Exception:
        pass


def crash(mode, exc):
    _ERR.append(("dispatcher", f"{mode} run crashed: {type(exc).__name__}: {str(exc)[:160]}"))
    try:
        tick(mode)
    except Exception:
        pass


def report(component, status="ok", detail=""):
    """An agent tells the Overseer how it is doing. status: ok | warn | fail. Never raises."""
    try:
        _REPORTS[component] = {"at": store.iso(store.now()), "status": status, "detail": str(detail)[:200]}
    except Exception:
        pass


# ------------------------------------------------------------------ the checks
class _Ctx:
    def __init__(self, now):
        self.now = now
        self.today = et_day(now)
        self.pj = _load("players.json", {}) or {}
        games = self.pj.get("games") or []
        self.pre = [g for g in games if g.get("state") == "pre"]
        self.live = [g for g in games if g.get("state") == "in"]
        self.active = bool(self.pre or self.live) and self.pj.get("date") == self.today
        self.issues = []
        self.comp = {}
        self.tune = {}

    def issue(self, iid, fam, comp, sev, title, detail, fix=None):
        self.issues.append({"id": iid, "family": fam, "component": comp, "sev": sev, "title": title, "detail": detail, "fix": fix})


FIRST_REPORT_BY = {"professor": "2026-12-07T15:00:00Z", "sentinel_mind": "2026-12-10T12:30:00Z"}      # a brand-new agent is not "missing" before its first scheduled run


def check_components(c):
    """A + E: every registered agent/file reports; a stale one is an issue. The timestamp is the agent's own report."""
    for cid, name, kind, desk, files, job in REGISTRY:
        worst, detail, newest = "ok", [], None
        for f, fast, idle in files:
            f = f.format(today=c.today)
            doc = _load(f, None)
            lim = (fast if c.active else idle) * (c.tune.get(cid) or {}).get("mult", 1.0)
            if doc is None:
                if f.startswith(("dk/", "kalshi/")) and not c.active:
                    continue
                st, d = ("warn" if kind == "claude" else "red"), f"{f} is missing"
                if kind == "claude" or f in ("backtest.json",):
                    st = "warn"
                due = FIRST_REPORT_BY.get(cid)
                if due and store.iso(c.now) < due:
                    st, d = "ok", f"{f}: first report due at its first scheduled run"
            else:
                t = _ts(doc)
                a = _age_h(t, c.now) if t else None
                if a is None:
                    st, d = "ok", f"{f}: no timestamp to check"
                else:
                    newest = a if newest is None else min(newest, a)
                    st = "ok" if a <= lim else "warn" if a <= lim * 2 else "red"
                    d = f"{f} updated {a:.1f}h ago (limit {lim:g}h)"
            if st != "ok":
                detail.append(d)
                worst = "red" if "red" in (worst, st) else "warn"
        r = _REPORTS.get(cid)
        if r and r["status"] == "fail":
            worst, detail = "red", detail + [f"reported: {r['detail']}"]
        errs = [l for t, l in _ERR if TAGS.get(t, t) == cid]
        if errs:
            worst = "red" if len(errs) >= 3 else ("warn" if worst == "ok" else worst)
            detail.append(f"{len(errs)} error line(s) this run: {errs[-1]}")
        c.comp[cid] = {"name": name, "kind": kind, "desk": desk, "status": worst, "age_h": None if newest is None else round(newest, 1),
                       "detail": "; ".join(detail) if detail else "on time"}
        if worst != "ok":
            fam = "E" if cid in ("scoreboard", "team", "calibrator", "anchor", "conviction", "backtester", "newsroom", "skeptic",
                                 "strategist", "auditor", "edgelab", "matchtop") else "A"
            fix = {"research": "research", "sim": "research", "dk": "research", "scoreboard": "nightly", "team": "nightly",
                   "calibrator": "nightly", "anchor": "nightly"}.get(cid) if worst == "red" else None
            c.issue(f"stale-{cid}", fam, cid, worst, f"{name}: {'late' if worst == 'warn' else 'stopped'}", "; ".join(detail), fix)


def check_pipeline(c, st):
    """A: the 15-minute timer is alive (measured as the gap since the previous run), recent GitHub failures, repeated errors."""
    runs = (_load("city_log.json", {}) or {}).get("runs") or []
    starts = [r["started"] for r in runs if r.get("started")]
    if len(starts) >= 2:
        gap = (store.parse(starts[-1]) - store.parse(starts[-2])).total_seconds() / 60
        lim_w, lim_r = (35, 75) if c.active else (240, 600)
        st["last_gap_min"] = round(gap)
        if gap > lim_w and starts[-1] > store.iso(c.now - timedelta(hours=1)):
            c.issue("timer-gap", "A", "dispatcher", "red" if gap > lim_r else "warn", "The 15-minute timer went quiet",
                    f"{gap:.0f} minutes between the last two runs{' while games were on' if c.active else ''}", "auto" if gap > lim_r else None)
    last = _ts(st.get("gh") or {})
    if not last or (lambda a: a is None or a * 60 >= PULSE_GITHUB_MIN)(_age_h(last, c.now)):
        r = store._gh("GET", "/actions/runs?per_page=30&status=failure")
        if isinstance(r, dict):
            cut = store.iso(c.now - timedelta(hours=6))
            bad = [x for x in (r.get("workflow_runs") or []) if x.get("created_at", "") >= cut]
            st["gh"] = {"at": store.iso(c.now), "failed_6h": len(bad)}
    n = (st.get("gh") or {}).get("failed_6h", 0)
    if n >= 2:
        c.issue("gh-failures", "A", "dispatcher", "red" if n >= 5 else "warn", "GitHub runs are failing", f"{n} failed runs in the last 6 hours")
    seen, latest = {}, {}
    for e in (_load(LOG, {}) or {}).get("events", [])[-400:]:
        if e.get("kind") == "error" and e.get("at", "") >= store.iso(c.now - timedelta(hours=24)):
            seen[e["component"]] = seen.get(e["component"], 0) + 1
            latest[e["component"]] = max(latest.get(e["component"], ""), e.get("at", ""))
    for comp, n in seen.items():
        # Dec 15: still erroring, not just erroring somewhere in the last day. A fixed bug used to keep its issue open for 24h
        # on old lines, which sent the engineer chasing it and put "could not fix" cards on the owner's phone.
        if n >= 6 and comp in c.comp and latest[comp] >= store.iso(c.now - timedelta(hours=3)):
            c.issue(f"errors-{comp}", "A", comp, "warn", f"{c.comp[comp]['name']}: repeated errors", f"{n} error lines in 24 hours")


def check_data(c):
    """B: the self-checks that already exist, plus hard rules, the ledger and finished games being graded."""
    ck = _load("checks.json", {}) or {}
    for x in ck.get("checks") or []:
        if x["status"] != "ok":
            c.issue("chk-" + re.sub(r"\W+", "-", x["name"].lower()).strip("-"), "B", "inspector",
                    "red" if x["status"] == "fail" else "warn", x["name"], x["detail"])
    s = _load("state.json", {}) or {}
    bets = (s.get("book") or {}).get("bets") or []
    low = [b["id"] for b in bets if b.get("stake") is not None and b["stake"] < config.MIN_STAKE - 1e-9 and b.get("status") == "open"]
    if low:
        c.issue("rule-min-stake", "B", "bookkeeper", "red", "A bet is under the $5 minimum", f"bets {', '.join(low[:5])}")
    outside = sorted({l["book"] for b in bets if b.get("status") == "open" for l in b.get("legs", []) if l.get("book") and not config.book_ok(l["book"])})
    if outside:
        c.issue("rule-books", "B", "bookkeeper", "red", "A bet sits at a book outside the ten", f"books: {', '.join(outside)}")
    if any(b in config.ALLOWED_BOOKS for b in config.SHARP_BOOKS):
        c.issue("rule-sharp", "B", "sharp", "red", "A sharp book is in the bettable list", "sharp books must stay research only")
    try:
        stats, book = s.get("stats") or {}, s.get("book") or {}
        stakes = sum(b["stake"] for b in bets if b.get("status") == "open")
        if stats.get("equity") is not None and abs(book.get("cash", 0) + stakes - stats["equity"]) > 0.75:
            c.issue("ledger", "B", "bookkeeper", "warn", "Ledger does not add up",
                    f"cash {book.get('cash', 0):.2f} + open stakes {stakes:.2f} vs equity {stats['equity']:.2f}")
    except Exception:
        pass
    # last night's games: every finished game has a final score and enough live snapshots
    if et_hour(c.now) >= POST_SLATE_HOUR:
        y = (c.now.astimezone(__import__("agent.nba_data", fromlist=["ET"]).ET).date() - timedelta(days=1)).isoformat()
        d = _load(f"dk/{y}.json", None)
        if d:
            games = d.get("games") or {}
            nofinal = [f"{g['away']}@{g['home']}" for g in games.values() if not g.get("final")]
            thin = [f"{g['away']}@{g['home']}" for g in games.values() if g.get("final") and len(g.get("live") or []) < 4]
            if nofinal and c.now.hour >= 12:
                c.issue("grade-final", "B", "dk", "warn", "Finished games without a final", f"{y}: {', '.join(nofinal[:6])}")
            if thin:
                c.issue("grade-thin", "B", "dk", "warn", "Games with few live snapshots", f"{y}: {', '.join(thin[:6])} (under 4 snapshots)")


def check_performance(c, st):
    """C: each part against the market. Status is only red when there is enough data to be sure; chronic status is reported
    once, then only when it changes. Returns the daily metrics for the 14-day trend."""
    m = {}
    stats = (_load("state.json", {}) or {}).get("stats") or {}
    if stats.get("bets"):
        m["book"] = {"n": stats["bets"], "roi": stats.get("roi"), "clv": stats.get("clv"), "clv_n": stats.get("clv_n")}
        sev = "ok"
        if (stats.get("clv_n") or 0) >= 100 and (stats.get("clv") or 0) < -0.02:
            sev = "red"
        elif (stats.get("roi") or 0) < -0.05 and stats["bets"] >= 100:
            sev = "warn"
        c.comp["bookkeeper"]["perf"] = {"status": sev, "text": f"{stats['bets']} bets, ROI {stats.get('roi', 0) * 100:+.1f}%, CLV {(stats.get('clv') or 0) * 100:+.1f}% over {stats.get('clv_n', 0)} lines"}
        if sev != "ok":
            c.issue("perf-book", "C", "bookkeeper", sev, "Agent bets vs the closing line", c.comp["bookkeeper"]["perf"]["text"])
    try:
        from . import dk
        for src, cid in (("sim", "sim"), ("script", "script")):
            rows = (dk.edge_record(source=src) or {}).get("all") or {}
            if not rows:
                continue
            big = {k: v for k, v in rows.items() if k in ("large", "huge")}
            n = sum(v["n"] for v in big.values())
            u = sum(v["units"] for v in big.values())
            if n < 60:
                continue
            roi = u / n
            se = 1.0 / n ** 0.5            # a flat-$1 bet has sd about 1
            lo, hi = roi - 1.28 * se, roi + 1.28 * se
            m[f"live_{src}"] = {"n": n, "roi": round(roi, 3), "lo": round(lo, 3), "hi": round(hi, 3)}
            sev = "red" if (n >= 150 and hi < -0.05) else "warn" if roi < -0.03 else "ok"
            c.comp[cid]["perf"] = {"status": sev, "text": f"large/huge live edges: {n} bets, {roi * 100:+.1f}% per $1 (90% range {lo * 100:+.0f}% to {hi * 100:+.0f}%)"}
            if sev != "ok":
                c.issue(f"perf-live-{src}", "C", cid, sev, f"Live edges priced by the {src}", c.comp[cid]["perf"]["text"])
            prev = ((st.get("metrics") or {}).get(f"live_{src}") or {})
            if lo > 0 and n >= 100 and not (prev.get("lo") or 0) > 0:
                c.issue(f"disc-live-{src}", "C", cid, "info", f"New: live {src} edges now clear zero",
                        f"{n} large/huge bets at {roi * 100:+.1f}% per $1, 90% range starts at {lo * 100:+.1f}%")
    except Exception as e:
        print(f"[overseer] performance check failed: {e}")
    return m


def check_credits(c, st, holds):
    """D: forecast, per-job spikes against each job's own normal."""
    b = _load("budget.json", {}) or {}
    rem, dl = b.get("remaining"), b.get("days_left")
    if rem is not None and dl:
        aside = (b.get("set_aside") or 0) + max(0, (b.get("backtest_cap") or 0) - (b.get("backtest_used") or 0))
        per = (rem - config.RESERVE_CREDITS - aside) / max(1, dl)
        st["credit_per_day"] = round(per)
        if per < 50:
            c.issue("credits-low", "D", "scout", "red", "Credits will not last the cycle", f"{rem} left, {dl} days: {per:.0f} a day after the reserve")
        elif per < 150:
            c.issue("credits-tight", "D", "scout", "warn", "Credits are getting tight", f"{rem} left, {dl} days: {per:.0f} a day after the reserve")
    try:
        start = store.parse(b["cycle_start"])
        days = max(1.0, (c.now - start).total_seconds() / 86400)
    except Exception:
        days = 18.0
    for job, today in (b.get("jobs_day") or {}).items():
        cyc = (b.get("jobs_cycle") or {}).get(job, 0)
        normal = max(1.0, (cyc - today) / max(1.0, days - 1))
        if job == "backtest":
            continue                                  # weekly by design: its own cap
        if today >= SPIKE_MIN and today > SPIKE_X * normal and today > 1.5 * normal + 60:
            holdable = job in HOLDABLE_CREDITS
            c.issue(f"credit-spike-{job}", "D", BY_ID_JOB.get(job, "scout"), "red" if holdable else "warn", f"{job}: credits spiking",
                    f"{today} today vs about {normal:.0f} a day normally" + (": holding this research job until tomorrow" if holdable else " (bet-placing job: alert only)"))
            if holdable and job not in holds:
                holds[job] = {"kind": "credits", "since": store.iso(c.now), "day": c.today, "why": f"{today} credits today vs about {normal:.0f} normal"}
    for job in list(holds):
        if holds[job].get("kind") == "credits" and holds[job].get("day") != c.today:
            holds.pop(job)                              # released next ET day


BY_ID_JOB = {r[5]: r[0] for r in REGISTRY if r[5]}


def check_sharp_guard(c, holds):
    """Tier 2: hold Sharp Watch's flags when its data is clearly wrong (consensus far from DraftKings on many games)."""
    d = _load("sharp.json", {}) or {}
    g = [x for x in (d.get("games") or {}).values() if x.get("cons") and x.get("dk")]
    far = [x for x in g if (x["cons"].get("sp") is not None and x["dk"].get("sp") is not None and abs(abs(x["cons"]["sp"]) - abs(x["dk"]["sp"])) > 6)
           or (x["cons"].get("tot") and x["dk"].get("tot") and abs(x["cons"]["tot"] - x["dk"]["tot"]) > 12)]
    bad = len(far) >= 2 and len(far) >= 0.25 * len(g)
    on = holds.get("sharp") or {}
    if bad and on.get("kind") != "flags":
        holds["sharp"] = {"kind": "flags", "since": store.iso(c.now), "why": f"{len(far)} of {len(g)} games have a sharp consensus far from DraftKings (data looks wrong)"}
        c.issue("hold-sharp", "B", "sharp", "red", "Sharp Watch flags held", holds["sharp"]["why"])
    elif not bad and on.get("kind") == "flags":
        holds.pop("sharp")
        c.issue("release-sharp", "B", "sharp", "info", "Sharp Watch flags released", "its data is back in line with DraftKings")
    elif on.get("kind") == "flags":
        c.issue("hold-sharp", "B", "sharp", "red", "Sharp Watch flags held", on.get("why", ""))


def check_approvals(c, apps, st=None):
    """Tier 3: things only the owner can decide, found from the data. Each gets Approve / Decline buttons on the
    dashboard (agent/promotions.py); nothing here promotes or benches on its own (owner, Dec 12: one tap for everything)."""
    st = st or {}
    from . import promotions as PM
    def add(aid, title, detail):
        if aid in {a["id"] for a in apps} or PM.declined_recently(st, aid, c.now):
            return
        apps.append({"id": aid, "title": title, "detail": detail, "since": store.iso(c.now), "kind": "approval"})
    sw = _load("conv_switch.json", {}) or {}
    if sw.get("ready") and sw.get("mode") != "line":
        add("conv-switch", "Conviction model is ready to switch", "conv_switch.json says the streak target is met: Model > Health shows the details")
    want = set()                       # agent promotions / benchings the data supports right now
    try:
        from . import agents
        state = _load("state.json", {}) or {}
        live = agents.live()
        for role in ("newsroom", "skeptic"):
            g = agents.gate(role, state)
            if role not in live and g["ready"]:
                want.add(f"promote-{role}")
                add(f"promote-{role}", f"{role.title()} clears the promotion bar: its holds did clearly worse than the bets it let through",
                    g["text"] + ". Approve and its holds before tip pull that paper bet from the next run on.")
            if role in live and g["bench"]:
                want.add(f"bench-{role}")
                add(f"bench-{role}", f"{role.title()} is live but its last {agents.BENCH_N} holds would have beaten the rest",
                    g["text"] + ". Approve to put it back in shadow.")
    except Exception as e:
        print(f"[overseer] agent gate failed: {type(e).__name__}: {e}")
    cal = _load("calibration.json", {}) or {}
    if (cal.get("shadow") or {}).get("ready"):
        add("calib-shadow", "Calibration shadow looks ready to promote", "calibration.json reports the shadow ready")
    keep = []
    for a in apps:
        if a["id"] == "conv-switch" and not (sw.get("ready") and sw.get("mode") != "line"):
            continue
        if a["id"].startswith(("promote-newsroom", "promote-skeptic", "bench-")) and a["id"] not in want:
            continue                   # the evidence no longer clears the bar (Dec 12: the old 150-bets rule was dropped)
        keep.append(a)
    apps[:] = keep


def check_credit_plan(c, st, holds):
    """D: the credit planner (agent/credits.py): plan, return per credit, waste, cycle end. Spends nothing; steers only the research
    and shadow jobs inside fixed ranges; the bet-placing jobs and the owner's caps are never touched."""
    try:
        from . import credits as CR
        p = CR.plan(c.now, holds)
        for iid, sev, title, detail in p.get("issues") or []:
            c.issue(iid, "D", "scout", sev, title, detail)
        st["credit_plan"] = {"headline": p.get("headline"), "caps": p.get("caps"), "suggest": p.get("suggest")}
    except Exception as e:
        print(f"[overseer] credit plan failed: {type(e).__name__}: {e}")


def check_steps(c):
    """B: workflow steps set to 'continue on error' report here (tools/stepstat.py), so a silent failure is an issue, not a mystery.
    The city-map step crashed for 72 hours on Dec 12-15 with nobody told."""
    for name, r in ((_load("step_status.json", {}) or {}).get("steps") or {}).items():
        if r.get("rc") in (0, None):
            continue
        a = _age_h(r.get("at"), c.now)
        if a is not None and a <= 6:
            c.issue(f"step-{name}", "A", "inspector", "red" if (_age_h(r.get("first_fail"), c.now) or 0) >= 3 else "warn",
                    f"Workflow step failing: {name}", f"{(r.get('err') or 'exit ' + str(r.get('rc')))[:180]}")


def check_engineer(c, apps, st):
    """The Overseer's engineer (agent/engineer.py): its failing sample tests become issues, its waiting PRs become approvals,
    and merged fixes are graded (did the issue stay closed?)."""
    from . import engineer as E
    for i in E.hunt_issues(c.now):
        c.issue(i["id"], i["family"], i["component"], i["sev"], i["title"], i["detail"])
    have = {a["id"] for a in apps}
    open_ids = {i["id"] for i in c.issues}
    pend = E.pending_approvals(open_ids)
    for a in pend:
        if a["id"] not in have and not _declined(st, a["id"], c.now):
            apps.append({**a, "since": store.iso(c.now), "kind": "approval"})
    live = {a["id"] for a in pend}
    apps[:] = [a for a in apps if not a["id"].startswith("eng-") or a["id"] in live]
    try:                                # an approved engineer item whose issue has since cleared is no longer "waiting for a build"
        from . import promotions as PM
        P = PM.load()
        keep = [w for w in P["waiting"] if not str(w.get("id", "")).startswith("eng-") or w["id"] in live]
        if len(keep) != len(P["waiting"]):
            P["waiting"] = keep
            store.save(PM.FILE, P)
    except Exception as e:
        print(f"[overseer] waiting prune failed: {e}")
    E.grade({i["id"] for i in c.issues}, c.now)


def _declined(st, aid, now):
    from . import promotions
    return promotions.declined_recently(st, aid, now)


def propose(aid, title, detail, by="agent"):
    """Any agent can put a decision in front of the owner. Written at the next pulse."""
    st = _load(STATE, {}) or {}
    apps = st.setdefault("approvals", [])
    if aid not in {a["id"] for a in apps}:
        apps.append({"id": aid, "title": title, "detail": detail, "by": by, "since": store.iso(store.now()), "kind": "approval"})
        store.save(STATE, st)


# ------------------------------------------------------------------ the Sentinel's proposals (Overseer makes the final call)
SENTINEL_AUTO = {"self", "study", "press", "avoid", "runbook"}      # guidance, study items and its own bounded settings
SENTINEL_MIN_N = {"study": 300, "press": 300, "avoid": 300, "runbook": 30, "self": 10}
SENTINEL_MIN_Z = {"study": 2.0, "press": 2.0, "avoid": 2.0, "runbook": 2.0}


def orion_params(now, prev=None):
    """Orion's cadence and credits, set every pulse (owner, Dec 9: Orion runs as often as the credits and the Overseer
    allow). Credits: 15% of today's Odds API budget, at most 150 a day, none when the cycle is short on credits or
    when the Overseer is holding credit jobs. Edge bar: self-tuning inside 5-20% from Orion's own graded record."""
    prev = dict(prev or {})
    b = _load("budget.json", {}) or {}
    rem, day = b.get("remaining"), b.get("day_budget") or 0
    # Dec 14 (owner: "budget credits if it requires more for Orion to run live"): 30% of today's budget, at most 250,
    # held back from the paced scan so the evening still has them (odds.Budget.start_run); none when the cycle is short.
    ceil = 1500 if config.boost_on() else 250                  # Dec 17: the 100,000-credit window (config.boost_on)
    credits = int(min(ceil, 0.30 * day)) if (rem or 0) > 1200 and not credit_held("orion") else 0
    try:                                             # Dec 15: the credit planner may trim this, or open it at cycle end with spare credits
        from . import credits as CR
        credits = CR.cap("orion", credits, held=credit_held("orion"))
    except Exception:
        pass
    o = _load("orion.json", {}) or {}
    r = ((o.get("record") or {}).get("all")) or {}
    pr = ((o.get("record") or {}).get("picks")) or {}
    pe = prev.get("pick_edge", 0.04)
    if pr.get("n", 0) >= 60 and prev.get("pick_tuned_n", 0) + 30 <= pr["n"]:   # the pick bar learns from the picks
        if pr.get("z", 0) < 0:
            pe = min(0.12, round(pe + 0.01, 3))
        elif pr.get("z", 0) >= 2.5 and pe > 0.03:
            pe = max(0.03, round(pe - 0.005, 3))
        prev["pick_tuned_n"] = pr["n"]
    bar = prev.get("edge_min", 0.08)
    if r.get("n", 0) >= 150 and prev.get("tuned_n", 0) + 50 <= r["n"]:      # re-tune after every 50 new graded calls
        if r.get("z", 0) < 0:
            bar = min(0.20, round(bar + 0.01, 3))
        elif r.get("z", 0) >= 2.5 and bar > 0.05:
            bar = max(0.05, round(bar - 0.005, 3))
        prev["tuned_n"] = r["n"]
    prev.update(credits_day=credits, gap_s=prev.get("gap_s", 150), loop_min=prev.get("loop_min", 9), edge_min=bar,
                alert_edge=prev.get("alert_edge", 0.05), dk_checks=12 if config.boost_on() else 6, on=True, set=store.iso(now),
                pick_edge=pe, pick_cap=prev.get("pick_cap", 20), dk_gap_s=180 if config.boost_on() else 360,
                resim=prev.get("resim", True))
    return prev


def decide_orion(now, st):
    """Orion proposes nothing on its own: the Overseer watches its shadow record and asks the owner once it has earned
    a promotion (150+ graded calls beating the price at z >= 2 with positive ROI)."""
    o = _load("orion.json", {}) or {}
    r = ((o.get("record") or {}).get("picks")) or {}     # Dec 14: judged on its worth-taking picks, not every shadow call
    esc, al = [], []
    if r.get("n", 0) >= 150 and r.get("z", 0) >= 2 and r.get("roi", 0) > 0:
        aid = "orion-promote"
        esc.append((aid, f"Orion's live picks have earned a look: {r['n']} picks, {r['w']}-{r['l']}, ROI {r['roi'] * 100:+.1f}%, z {r['z']}",
                    "Worth-taking live picks graded at the price they were found. Approving means paper bets on them."))
        al.append((f"ov-orion-promote-{r['n'] // 50}", f"APPROVAL NEEDED (Orion): {r['n']} live picks beating the price, ROI {r['roi'] * 100:+.1f}%, z {r['z']}"))
    return esc, al


def decide_sentinel(now):
    """Decide every pending Sentinel proposal. Approve: the evidence clears the gate and the change is guidance, a study
    item or the Sentinel's own setting inside its bounds. Reject: evidence too thin, or a repeat of something already
    applied. Escalate to the owner: anything that would change a bet, code, config or the books (bylaws).
    Returns (escalations [(approval id, title, detail)], alerts [(key, text)])."""
    st = _load("sentinel.json", None)
    if not st or not st.get("proposals"):
        return [], []
    esc, alerts, decided = [], [], []
    applied = {(p["kind"], p.get("target")) for p in st["proposals"] if p.get("status") == "applied"}
    for p in st["proposals"]:
        if p.get("status") != "pending":
            continue
        k, n, z = p.get("kind"), p.get("n") or 0, p.get("z")
        if p.get("needs_owner") or k not in SENTINEL_AUTO:
            p.update(status="escalated", decided=store.iso(now), decided_by="overseer", reason="it would change bets: the owner decides")
            esc.append((f"sentinel-{p['id']}", "Sentinel: " + p["title"], p.get("evidence", "")))
            alerts.append((f"ov-sentinel-{p['id']}", f"APPROVAL NEEDED (Sentinel): {p['title']}: {p.get('evidence', '')[:160]}"))
            continue
        if (k, p.get("target")) in applied and k != "self":
            p.update(status="rejected", decided=store.iso(now), decided_by="overseer", reason="already applied")
        elif n < SENTINEL_MIN_N.get(k, 0):
            p.update(status="rejected", decided=store.iso(now), decided_by="overseer", reason=f"only {n} graded, the gate is {SENTINEL_MIN_N[k]}")
        elif k in SENTINEL_MIN_Z and (z is None or abs(z) < SENTINEL_MIN_Z[k]):
            p.update(status="rejected", decided=store.iso(now), decided_by="overseer", reason=f"z {z} is under the {SENTINEL_MIN_Z[k]} gate")
        else:
            p.update(status="approved", decided=store.iso(now), decided_by="overseer", reason="evidence clears the gate; guidance only, no bet changes")
        decided.append(f"{p['status']} {p['title'][:70]}")
    if decided or esc:
        store.save("sentinel.json", st, compact=True)
    approved = [d for d in decided if d.startswith("approved")]
    if approved:
        alerts.append((f"ov-sentinel-dec-{store.iso(now)[:13]}", "Overseer approved the Sentinel's: " + "; ".join(a[9:] for a in approved[:4])))
    return esc, alerts


# ------------------------------------------------------------------ fixes (Tier 1)
def _dispatch(mode):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return False
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/agent.yml/dispatches", method="POST",
                                 data=json.dumps({"ref": "main", "inputs": {"mode": mode}}).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print(f"[overseer] dispatch {mode} failed: {e}")
        return False


def apply_fixes(c, st, events):
    fx = st.setdefault("fixes", [])
    today = [f for f in fx if f["at"][:10] == store.iso(c.now)[:10]]
    done = []
    for i in c.issues:
        mode = i.get("fix")
        if not mode or i["sev"] != "red":
            continue
        recent = [f for f in fx if f["mode"] == mode and (lambda a: a is not None and a < FIX_GAP_H)(_age_h(f["at"], c.now))]
        if recent or len(today) + len(done) >= FIX_MAX_DAY or any(d["mode"] == mode for d in done):
            continue
        ok = _dispatch(mode)
        rec = {"at": store.iso(c.now), "mode": mode, "for": i["id"], "ok": ok, "why": i["title"] + ": " + i["detail"][:120]}
        if ok:
            fx.append(rec)
            done.append(rec)
            events.append({"at": rec["at"], "kind": "fix", "component": i["component"], "text": f"re-ran {mode} for {i['title']}"})
        else:
            events.append({"at": rec["at"], "kind": "fix-skipped", "component": i["component"], "text": f"would re-run {mode} for {i['title']} (no dispatch access here)"})
    st["fixes"] = fx[-40:]
    return done


# ------------------------------------------------------------------ the pass
def run_pass(now=None, mode="manual"):
    now = now or store.now()
    st = _load(STATE, {}) or {}
    log = _load(LOG, {"events": [], "metrics": {}}) or {"events": [], "metrics": {}}
    c = _Ctx(now)
    c.tune = st.get("tune") or {}
    events = []
    check_components(c)
    check_pipeline(c, st)
    check_data(c)
    holds = st.get("holds") or {}
    check_sharp_guard(c, holds)
    check_credits(c, st, holds)
    check_credit_plan(c, st, holds)
    m = check_performance(c, st)
    apps = st.get("approvals") or []
    check_approvals(c, apps, st)
    check_engineer(c, apps, st)
    check_steps(c)
    for tag, line in _ERR:
        events.append({"at": store.iso(now), "kind": "error", "component": TAGS.get(tag, tag), "text": line})
    for cid, r in _REPORTS.items():
        events.append({"at": r["at"], "kind": "report", "component": cid, "text": f"{r['status']}: {r['detail']}"})
    if books_fingerprint() != st.get("books_fp", books_fingerprint()):
        c.issue("books-changed", "B", "bookkeeper", "red", "The bettable book list changed", "ALLOWED_BOOKS no longer matches what the Overseer last saw: confirm this was on purpose")
    st["books_fp"] = st.get("books_fp") or books_fingerprint()
    st["rules"] = RULE_SET
    fixes = apply_fixes(c, st, events)

    # new / changed issues become alerts
    prev = {i["id"]: i for i in st.get("issues") or []}
    alerts = []
    for i in c.issues:
        p = prev.get(i["id"])
        i["first_seen"] = p["first_seen"] if p else store.iso(now)
        i["streak"] = (p.get("streak", 0) + 1) if p else 1
        if i["sev"] == "red" and (not p or p["sev"] != "red"):
            alerts.append((f"ov-red-{i['id']}-{i['first_seen'][:13]}", f"RED {i['title']}: {i['detail'][:160]}"))
        if i["sev"] == "info" and not p and st.get("metrics"):
            alerts.append((f"ov-new-{i['id']}-{et_day(now)}", f"NEW {i['title']}: {i['detail'][:160]}"))
    for f in fixes:
        alerts.append((f"ov-fix-{f['mode']}-{f['at'][:13]}", f"Overseer re-ran {f['mode']}: {f['why'][:140]}"))
    old_holds = (st.get("holds") or {})
    for k, h in holds.items():
        if k not in old_holds:
            alerts.append((f"ov-hold-{k}-{h['since'][:13]}", f"HELD {k} ({h['kind']}): {h['why'][:140]}"))
    for a in apps:
        alerts.append((f"ov-app-{a['id']}", f"APPROVAL NEEDED: {a['title']}"))
    big = _big_changes(m, st.get("metrics") or {})
    for k, t in big:
        alerts.append((f"ov-big-{k}-{et_day(now)}", f"BIG CHANGE {t}"))

    # the learning layer: grade alarms, write down what changed in the model, draw the lines, keep the experiment queue
    from . import overlearn as L
    mm = L.metrics(m)
    agents_ok = round(sum(1 for x in c.comp.values() if x["status"] == "ok") / max(1, len(c.comp)), 3)
    try:
        L.grade_alarms(st, log, c.issues, fixes, now, mm)
        L.watch_changes(now, mm, st, et_day(now))
        L.update_series(now, mm, agents_ok, et_day(now))
        ex, _first = L.experiments(now, st)
        for r in L.ingest_review(st, ex, now):
            apps.append({"id": f"review-{r['kind']}-{str(r.get('target', ''))[:30]}", "title": f"{r['kind'].title()}: {r.get('target', '')}", "detail": r["why"], "since": store.iso(now), "kind": "approval", "by": "weekly review"})
            alerts.append((f"ov-app-review-{r['kind']}-{str(r.get('target', ''))[:30]}", f"APPROVAL NEEDED (weekly review): {r['kind']} {r.get('target', '')}"))
        store.save(L.EXPS, ex, compact=True)
        for t in st.pop("review_events", []):
            if t.endswith(("improved", "worse")):
                alerts.append((f"ov-review-{t[:60]}-{et_day(now)}", f"REVIEWED a past change: {t}"))
        from . import professor as PR
        sticks = PR.sync_queue(ex, PR._lab(), now)
        keep = {f"professor-{c_[0]}" for c_ in sticks}
        apps[:] = [a for a in apps if not a["id"].startswith("professor-") or a["id"] in keep]       # decided cards leave the list
        for cid, status, text in sticks:                                                 # cards that stick need the owner's approval
            aid = f"professor-{cid}"
            if aid not in {a["id"] for a in apps} and aid not in (st.get("approved") or []) and not _declined(st, aid, now):
                apps.append({"id": aid, "title": "The Professor has an idea that sticks: " + text[:140], "detail": "Backtested out of sample and scored in shadow on days it never saw. Approving means building it in (say please build).", "since": store.iso(now), "kind": "approval", "by": "professor"})
                alerts.append((f"ov-sticks-{cid}", f"IT STICKS (Professor): {text[:200]}"))
        store.save(L.EXPS, ex, compact=True)
        st["next_up"] = (L.next_up(ex) or {}).get("id")
    except Exception as e:
        print(f"[overseer] learning layer failed: {type(e).__name__}: {e}")

    try:                                            # the Sentinel proposes, the Overseer makes the final call (owner, Dec 9)
        s_esc, s_alerts = decide_sentinel(now)
        for aid, title, detail in s_esc:
            if aid not in {a["id"] for a in apps} and aid not in (st.get("approved") or []) and not _declined(st, aid, now):
                apps.append({"id": aid, "title": title, "detail": detail, "since": store.iso(now), "kind": "approval", "by": "sentinel"})
        for key, text in s_alerts:
            alerts.append((key, text))
            events.append({"at": store.iso(now), "kind": "sentinel", "component": "sentinel", "text": text[:300]})
    except Exception as e:
        print(f"[overseer] Sentinel decisions failed: {type(e).__name__}: {e}")

    try:                                            # Orion reports to the Overseer: its cadence, credits and promotion
        st["orion"] = orion_params(now, st.get("orion"))
        o_esc, o_alerts = decide_orion(now, st)
        for aid, title, detail in o_esc:
            if aid not in {a["id"] for a in apps} and aid not in (st.get("approved") or []) and not _declined(st, aid, now):
                apps.append({"id": aid, "title": title, "detail": detail, "since": store.iso(now), "kind": "approval", "by": "orion"})
        for key, text in o_alerts:
            alerts.append((key, text))
            events.append({"at": store.iso(now), "kind": "orion", "component": "orion", "text": text[:300]})
    except Exception as e:
        print(f"[overseer] Orion decisions failed: {type(e).__name__}: {e}")

    try:
        from . import promotions
        st["promotions"] = promotions.summary()
    except Exception as e:
        print(f"[overseer] promotions summary failed: {e}")
    st.update(updated=store.iso(now), mode=mode, issues=[i for i in c.issues], components=c.comp, holds=holds, approvals=apps,
              metrics={**(st.get("metrics") or {}), **m})
    sev = "red" if any(i["sev"] == "red" for i in c.issues) else "warn" if any(i["sev"] == "warn" for i in c.issues) else "ok"
    st["status"] = sev
    st["headline"] = headline(c, sev, holds, apps)
    try:
        from . import engineer as E
        st["engineer_queue"] = E.queue(st)           # open 2h+ with no re-run available: what the engineer works on
    except Exception as e:
        print(f"[overseer] engineer queue failed: {type(e).__name__}: {e}")

    # morning report once per ET day, after MORNING_HOUR
    hr, day = et_hour(now), et_day(now)
    if hr >= MORNING_HOUR and st.get("morning_day") != day:
        st["morning"] = morning_report(c, st, log, now)
        st["morning_day"] = day
        alerts.append((f"ov-morning-{day}", "Morning report: " + st["morning"]["text"][:900]))
        events.append({"at": store.iso(now), "kind": "morning", "component": "overseer", "text": st["morning"]["text"][:300]})
        h = log.setdefault("daily", {})
        h[day] = {"status": sev, "red": sum(i["sev"] == "red" for i in c.issues), "warn": sum(i["sev"] == "warn" for i in c.issues),
                  "metrics": m, "credits_per_day": st.get("credit_per_day")}
        for k in sorted(h)[:-KEEP_DAYS]:
            h.pop(k)
    # grade yesterday's alarms: an issue that cleared within a day was real; one never confirmed is noise (for tuning later)
    for iid, p in prev.items():
        if iid not in {i["id"] for i in c.issues} and p["sev"] in ("red", "warn"):
            events.append({"at": store.iso(now), "kind": "cleared", "component": p["component"], "text": f"{p['title']} cleared after {p.get('streak', 1)} pulses"})
    log["events"] = ((log.get("events") or []) + events)[-600:]
    store.save(STATE, st, compact=True)
    store.save(LOG, log, compact=True)
    if alerts:
        try:
            from . import alerts as al
            al.send(alerts, title="Overseer")
        except Exception as e:
            print(f"[overseer] alert failed: {e}")
    return st


def _big_changes(m, old):
    out = []
    for k, v in m.items():
        o = old.get(k) or {}
        if o.get("roi") is not None and v.get("roi") is not None and v.get("n", 0) >= 60 and abs(v["roi"] - o["roi"]) >= 0.15:
            out.append((k, f"{k} moved from {o['roi'] * 100:+.0f}% to {v['roi'] * 100:+.0f}% per $1"))
    return out


def headline(c, sev, holds, apps):
    red = [i for i in c.issues if i["sev"] == "red"]
    warn = [i for i in c.issues if i["sev"] == "warn"]
    bits = []
    if red:
        bits.append(f"{len(red)} red: " + "; ".join(i["title"] for i in red[:3]))
    if warn:
        bits.append(f"{len(warn)} to watch")
    if holds:
        bits.append("holding " + ", ".join(holds))
    if apps:
        bits.append(f"{len(apps)} need your approval")
    return "Everything is working" if not bits else " · ".join(bits)


def morning_report(c, st, log, now):
    comps = c.comp
    n_ok = sum(1 for x in comps.values() if x["status"] == "ok")
    d = _load("budget.json", {}) or {}
    stats = (_load("state.json", {}) or {}).get("stats") or {}
    day_ago = store.iso(now - timedelta(hours=24))
    fixes = [f for f in st.get("fixes") or [] if f["at"] >= day_ago]
    errs = [e for e in log.get("events", []) if e.get("kind") == "error" and e["at"] >= day_ago]
    lines = [f"{n_ok} of {len(comps)} agents on time" + (f"; not on time: {', '.join(comps[k]['name'] for k, x in comps.items() if x['status'] != 'ok')}" if n_ok < len(comps) else "")]
    lines.append(f"credits {d.get('remaining', '?')} left, {d.get('days_left', '?')} days, about {st.get('credit_per_day', '?')} a day after the reserve")
    if stats.get("bets"):
        lines.append(f"agent book {stats['bets']} bets, ROI {stats.get('roi', 0) * 100:+.1f}%, CLV {(stats.get('clv') or 0) * 100:+.1f}%")
    for i in c.issues:
        if i["sev"] in ("red", "warn"):
            lines.append(f"{i['sev'].upper()} {i['title']}: {i['detail'][:110]}")
    if fixes:
        lines.append(f"fixed on its own: {', '.join(f['mode'] for f in fixes)}")
    if errs:
        lines.append(f"{len(errs)} error lines in 24h")
    if st.get("holds"):
        lines.append("holding: " + ", ".join(f"{k} ({v['kind']})" for k, v in st["holds"].items()))
    sen = _load("sentinel.json", {}) or {}
    if sen.get("headline"):
        lines.append("Sentinel: " + sen["headline"])
    for a in st.get("approvals") or []:
        lines.append("NEEDS YOU: " + a["title"])
    return {"day": et_day(now), "at": store.iso(now), "status": st.get("status"), "text": " | ".join(lines), "lines": lines}


def tick(mode="auto"):
    """Called by the dispatcher at the end of every run: a pulse (local files only, a few milliseconds)."""
    try:
        return run_pass(mode=mode)
    except Exception as e:
        print(f"[overseer] pass failed: {type(e).__name__}: {e}")
        return None


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "brief":
        from . import overlearn
        print(json.dumps(overlearn.brief(), indent=1))
        raise SystemExit
    if len(sys.argv) > 2 and sys.argv[1] == "review":
        from . import overlearn
        overlearn.save_review(sys.argv[2])
        raise SystemExit
    s = run_pass(mode="manual")
    print(s["headline"])
    for i in s["issues"]:
        print(f"  {i['sev']:5} {i['family']} {i['title']}: {i['detail'][:140]}")
