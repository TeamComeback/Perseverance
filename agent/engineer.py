"""The Overseer's engineer (Dec 15 2026): finds and fixes what breaks, so issues don't sit open.

Owner: "The overseer should be fixing any issue that arises or is actively looking for issues... unilateral decision making to
make sure the model is running to its fullest capabilities." and "only merge when the overseer has run sample tests...
only major model fixes need approval ... don't change how the model functions at a core level."

The Overseer (overseer.py) detects. This module is what the scheduled Claude engineer task (agent/team/ENGINEER.md) uses:

  python3 -m agent.engineer brief          the fix queue (issues with no re-run available, open 2h+), recent engineer log
  python3 -m agent.engineer gate           the sample tests: unit tests, city-map check and smoke run, UI check vs main's baseline
  python3 -m agent.engineer scope F [F..]  "auto" (may merge once the gate passes) or "approval" (owner decides), with reasons
  python3 -m agent.engineer log '<json>'   record what happened (issue, pr, merged, gate, scope); approvals reach the phone

Merge rule (code, not just policy): auto-merge only when the gate passed AND every changed file is on AUTO_OK (monitoring,
saving, display, scheduling, shadow-only agents) AND the diff touches none of PROTECTED_WORDS. Everything else (the matchup
model, pricing, bet sizing, books, stakes, calibration) opens a PR and waits for the owner's "please merge".
The hard limits (paper money, $5 minimum, ten books, sharp never bettable) are never edited by the engineer.
"""
import fnmatch
import json
from datetime import timedelta
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config, store

LOG = "engineer_log.json"
QUEUE_MIN_STREAK = 8            # pulses (about 15 min each): an issue open 2h+ with no re-run available is the engineer's
MAX_TRIES = 2                   # attempts per issue before it is escalated to the owner
MAX_PER_RUN = 3
ROOT = Path(config.ROOT) if hasattr(config, "ROOT") else Path(__file__).resolve().parent.parent

# Files the engineer may change and merge on its own (after the gate passes): none of them place, size or price a bet.
AUTO_OK = [
    "agent/store.py", "agent/overseer.py", "agent/overlearn.py", "agent/engineer.py", "agent/checks.py", "agent/alerts.py",
    "agent/dk.py", "agent/espn_odds.py", "agent/nba_data.py", "agent/roster.py", "agent/rotowire.py", "agent/injury_report.py",
    "agent/synapse.py", "agent/studies.py", "agent/slips.py", "agent/designer.py", "agent/citynow.py", "agent/recap.py",
    "agent/briefing.py", "agent/saved.py", "agent/probe.py", "agent/pbp.py", "agent/refs.py", "agent/travel.py",
    "tools/*.js", "tools/*.py", "docs/index.html", "docs/city.html", "docs/city/*", "tests/*", "agent/team/*.md",
    ".github/workflows/*.yml",
]
# Never auto: the model's core, pricing, sizing, books and stakes, calibration, conviction, the bet-placing agents.
PROTECTED_FILES = ["agent/nba_model.py", "agent/props.py", "agent/market.py", "agent/config.py", "agent/calib.py", "agent/book.py",
                   "agent/brain.py", "agent/learn.py", "agent/conviction.py", "agent/convmodel.py", "agent/team_model.py",
                   "agent/research.py", "agent/edgelab.py", "agent/orion.py", "agent/sentinel.py", "agent/promotions.py",
                   "docs/sim.js", "tools/sim_all.js"]
PROTECTED_WORDS = re.compile(r"RESERVE_CREDITS|RUN_CAP|BACKTEST_MONTHLY|SHARP_MONTHLY|SHARP_DAILY|MONTHLY_CREDITS|SHADOW_MK_DAILY|RANGES|SURPLUS_MIN|"
                             r"ALLOWED_BOOKS|MIN_STAKE|min_stake|kelly|bankroll|sharp.*bettable|paper.?money|K_INC|FDR_Q|place_bet|"
                             r"def stake|stake_for|w_dvp|w_sim|w_h2h", re.I)


def _load(name, default):
    try:
        return store.load(name, default)
    except Exception:
        return default


def _run(cmd, timeout=900, cwd=None):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=cwd or ROOT)
        return r.returncode, (r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        return 124, "timed out"


# ------------------------------------------------------------------------------------------------------------- the queue
def eligible(issue):
    """Code-fixable pipeline or data-integrity problems. Not performance (C), credits (D), holds (the guard working) or learning."""
    iid = issue.get("id", "")
    return ((issue.get("family") in ("A", "B") or iid.startswith("credit-waste-"))        # buying the same odds twice is a code bug
            and not iid.startswith(("hold-", "credit-spike", "credits-", "gh-failures", "books-changed")) and not issue.get("fix"))


def queue(st=None):
    st = st or _load("overseer.json", {}) or {}
    log = _load(LOG, {"events": []}) or {"events": []}
    tries = {}
    for e in log.get("events", []):
        if e.get("issue") and e.get("kind") == "fix":
            tries[e["issue"]] = tries.get(e["issue"], 0) + 1
    out = []
    quiet = {}                                  # judged "not a bug / already fixed" within a day: leave it alone, it clears by itself
    cut = store.iso(store.now() - timedelta(hours=24))
    for e in log.get("events", []):
        if e.get("kind") == "fix" and e.get("status") == "no_fix_needed" and e.get("at", "") >= cut:
            quiet[e.get("issue")] = True
    for i in st.get("issues") or []:
        if eligible(i) and i.get("streak", 0) >= QUEUE_MIN_STREAK and not quiet.get(i["id"]):
            n = tries.get(i["id"], 0)
            out.append({"id": i["id"], "title": i["title"], "detail": i["detail"], "sev": i["sev"], "first_seen": i.get("first_seen"),
                        "streak": i["streak"], "tries": n, "escalate": n >= MAX_TRIES})
    out.sort(key=lambda x: (x["sev"] != "red", -x["streak"]))
    return out


# ------------------------------------------------------------------------------------------------------------- the scope rule
def scope(files, diff=""):
    """('auto' | 'approval', [reasons]). Auto needs every file on AUTO_OK and no protected word in the lines the diff adds/removes."""
    reasons = []
    for f in files:
        if any(fnmatch.fnmatch(f, p) for p in PROTECTED_FILES):
            reasons.append(f"{f} is the model's core, pricing, sizing or calibration")
        elif not any(fnmatch.fnmatch(f, p) for p in AUTO_OK):
            reasons.append(f"{f} is not on the engineer's auto list")
    changed = [l for l in (diff or "").splitlines() if l[:1] in "+-" and l[:3] not in ("+++", "---")]
    hit = sorted({m.group(0) for l in changed for m in [PROTECTED_WORDS.search(l)] if m})
    if hit:
        reasons.append("the change touches protected rules: " + ", ".join(hit))
    return ("approval" if reasons else "auto"), reasons


# ------------------------------------------------------------------------------------------------------------- the sample tests
def _failures(out):
    return sorted({re.sub(r"\d+", "#", re.sub(r"\s+", " ", l.strip())) for l in out.splitlines() if re.match(r"\s*(FAIL|fail|✗|x )", l)})


def _finished(out):
    """True when tools/check.js got to its summary line. A crash or timeout prints no FAIL line, so without this it read as a pass."""
    return bool(re.search(r"^(all checks passed|\d+ check\(s\) failed)\s*$", out, re.M))


def gate():
    """The sample tests the Overseer wants green before anything merges. The UI check is compared with main's own failures
    (some checks depend on tonight's slate), so a change only fails it by adding failures."""
    res = {}
    rc, out = _run("python3 -m pytest -q tests", 600)
    res["unit_tests"] = {"ok": rc == 0, "detail": out.strip().splitlines()[-1] if out.strip() else ""}
    rc, out = _run("node tools/orgmap.js --check", 120)
    res["city_check"] = {"ok": rc == 0, "detail": out.strip().splitlines()[-1] if out.strip() else ""}
    rc, out = _run("node tools/orgmap.js", 180)                        # a real run: the crash that froze the map was in this path
    res["city_run"] = {"ok": rc == 0, "detail": ("" if rc == 0 else out.strip().splitlines()[-4:][0] if out.strip() else "")}
    _run("git checkout -- docs/data docs/city/org.json 2>/dev/null; git clean -fdq docs/data")   # only what the run writes: cast.json is hand-edited
    rc, out = _run("node tools/check.js --ui", 900)
    mine = set(_failures(out))
    base = set()
    wt = tempfile.mkdtemp(prefix="main-")
    if _run(f"git worktree add -f {wt}/m origin/main -q 2>&1 || git worktree add -f {wt}/m main -q")[0] == 0:
        _, bout = _run("node tools/check.js --ui", 900, cwd=f"{wt}/m")
        base = set(_failures(bout))
        _run(f"git worktree remove --force {wt}/m")
    new = sorted(mine - base)
    res["ui_check"] = {"ok": not new, "detail": f"{len(mine)} failing here, {len(base)} on main, {len(new)} new", "new": new[:6]}
    if not _finished(out):
        tail = " ".join(out.strip().splitlines()[-1:])[:160]
        res["ui_check"] = {"ok": False, "detail": f"UI check did not finish (exit {rc}): {tail}", "new": new[:6]}
    _run("git checkout -- docs/data 2>/dev/null; git clean -fdq docs/data")
    res["passed"] = all(v["ok"] for v in res.values() if isinstance(v, dict))
    return res


# ------------------------------------------------------------------------------------------------------------- the log
def record(entry):
    """kind: fix (issue, pr, merged, gate, scope) | hunt (gate result with no queue) . 'needs_approval' reaches the phone."""
    log = _load(LOG, {"events": []}) or {"events": []}
    entry["at"] = store.iso(store.now())
    log["events"] = (log.get("events", []) + [entry])[-120:]
    store.save(LOG, log, compact=True)
    return entry


def pending_approvals(open_ids=None):
    """Engineer PRs waiting for the owner (scope said 'approval', or an issue it could not fix in MAX_TRIES).
    Dec 15: one card per issue (the latest event), and none once the issue has closed by itself, was judged not a bug
    ('no_fix_needed') or was merged; before this the same stale 'could not fix' card appeared three times."""
    out = []
    evs = (_load(LOG, {"events": []}) or {}).get("events", [])
    done = {e.get("pr") for e in evs if e.get("kind") == "decided" and e.get("pr")}        # owner merged or closed it
    last = {}
    for e in evs[-60:]:
        if e.get("kind") == "fix" and e.get("issue"):
            last[e["issue"]] = e
    for e in last.values():
        if open_ids is not None and e.get("issue") not in open_ids:
            continue
        if e.get("status") in ("needs_approval", "escalated") and not e.get("decided") and e.get("pr") not in done:
            out.append({"id": f"eng-{e.get('pr') or e.get('issue')}", "title": ("Fix waiting for your merge: " if e["status"] == "needs_approval"
                                                                                  else "Engineer could not fix: ") + str(e.get("title") or e.get("issue"))[:120],
                        "detail": (e.get("why") or "")[:300] + (f" PR #{e['pr']}." if e.get("pr") else ""), "by": "engineer"})
    return out


def hunt_issues(now=None):
    """Issues from the engineer's own sample tests (the last hunt failing), so a silent break shows up even with nothing queued."""
    ev = [e for e in (_load(LOG, {"events": []}) or {}).get("events", []) if e.get("kind") == "hunt"]
    if not ev or ev[-1].get("passed", True):
        return []
    last = ev[-1]
    bad = [k for k, v in (last.get("gate") or {}).items() if isinstance(v, dict) and not v.get("ok")]
    return [{"id": "hunt-" + k, "family": "B", "component": "inspector", "sev": "warn", "title": f"Sample test failing: {k}",
             "detail": ((last["gate"][k].get("detail") or "")[:160])} for k in bad]


def grade(open_ids, now=None):
    """Did merged fixes hold? A fixed issue still open 3h after the merge is reopened (it then needs the owner)."""
    log = _load(LOG, {"events": []}) or {"events": []}
    now = now or store.now()
    ch = False
    for e in log.get("events", []):
        if e.get("kind") == "fix" and e.get("merged") and not e.get("graded"):
            if (now - store.parse(e["at"])).total_seconds() >= 3 * 3600:
                e["graded"] = "held" if e["issue"] not in open_ids else "reopened"
                if e["graded"] == "reopened":
                    e["status"], e["decided"] = "escalated", False
                    e["why"] = "merged fix did not clear the issue: " + str(e.get("why") or "")
                ch = True
    if ch:
        store.save(LOG, log, compact=True)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "brief"
    if cmd == "brief":
        print(json.dumps({"queue": queue(), "recent": (_load(LOG, {"events": []}) or {}).get("events", [])[-10:],
                          "limits": {"max_per_run": MAX_PER_RUN, "max_tries": MAX_TRIES}}, indent=1))
    elif cmd == "gate":
        g = gate()
        print(json.dumps(g, indent=1))
        sys.exit(0 if g["passed"] else 1)
    elif cmd == "scope":
        diff = _run("git diff origin/main...HEAD")[1] if "--diff" in sys.argv else ""
        s, why = scope([a for a in sys.argv[2:] if not a.startswith("--")], diff)
        print(json.dumps({"scope": s, "reasons": why}))
    elif cmd == "log":
        print(json.dumps(record(json.loads(sys.argv[2]))))
