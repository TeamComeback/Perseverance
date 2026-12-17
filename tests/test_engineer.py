from datetime import datetime, timedelta, timezone

from agent import engineer as E


def test_scope_auto_for_monitoring_and_saving_code():
    s, why = E.scope(["agent/store.py", "tools/orgmap.js", "tests/test_x.py"], "+    tmp.parent.mkdir(parents=True, exist_ok=True)")
    assert s == "auto" and not why


def test_scope_needs_owner_for_core_model_files_and_protected_words():
    assert E.scope(["agent/nba_model.py"])[0] == "approval"
    assert E.scope(["agent/props.py"])[0] == "approval"
    assert E.scope(["agent/unknown_new_file.py"])[0] == "approval"
    s, why = E.scope(["agent/store.py"], "-ALLOWED_BOOKS = (...)\n+ALLOWED_BOOKS = (..., 'pinnacle')")
    assert s == "approval" and "ALLOWED_BOOKS" in why[0]
    assert E.scope(["agent/synapse.py"], "+    W0 = {'w_dvp': 0.9}")[0] == "approval"


def test_queue_takes_long_open_pipeline_issues_with_no_rerun(monkeypatch):
    st = {"issues": [
        {"id": "stale-planner", "family": "A", "title": "City Planner: stopped", "detail": "x", "sev": "red", "streak": 300, "fix": None},
        {"id": "perf-book", "family": "C", "title": "Agent bets vs the closing line", "detail": "x", "sev": "warn", "streak": 900, "fix": None},
        {"id": "hold-sharp", "family": "B", "title": "Sharp Watch flags held", "detail": "x", "sev": "red", "streak": 50, "fix": None},
        {"id": "stale-research", "family": "A", "title": "Research: stopped", "detail": "x", "sev": "red", "streak": 20, "fix": "research"},
        {"id": "errors-dk", "family": "A", "title": "DK errors", "detail": "x", "sev": "warn", "streak": 3, "fix": None},
    ]}
    monkeypatch.setattr(E, "_load", lambda n, d: {"events": []})
    assert [q["id"] for q in E.queue(st)] == ["stale-planner"]


def test_escalates_after_two_tries(monkeypatch):
    st = {"issues": [{"id": "errors-dk", "family": "A", "title": "t", "detail": "d", "sev": "warn", "streak": 30, "fix": None}]}
    ev = [{"kind": "fix", "issue": "errors-dk", "status": "tried"}, {"kind": "fix", "issue": "errors-dk", "status": "tried"}]
    monkeypatch.setattr(E, "_load", lambda n, d: {"events": ev})
    assert E.queue(st)[0]["escalate"] is True


def test_pending_approvals_drop_once_owner_decides(monkeypatch):
    ev = [{"kind": "fix", "issue": "a", "title": "A", "pr": 7, "status": "needs_approval", "why": "core"},
          {"kind": "fix", "issue": "b", "title": "B", "pr": 8, "status": "needs_approval", "why": "core"},
          {"kind": "decided", "pr": 7}]
    monkeypatch.setattr(E, "_load", lambda n, d: {"events": ev})
    assert [a["id"] for a in E.pending_approvals()] == ["eng-8"]


def test_failing_sample_test_becomes_an_issue(monkeypatch):
    ev = [{"kind": "hunt", "passed": False, "gate": {"unit_tests": {"ok": True}, "city_run": {"ok": False, "detail": "TypeError"}}}]
    monkeypatch.setattr(E, "_load", lambda n, d: {"events": ev})
    assert [i["id"] for i in E.hunt_issues()] == ["hunt-city_run"]
    ev.append({"kind": "hunt", "passed": True, "gate": {}})
    assert E.hunt_issues() == []


def test_merged_fix_that_did_not_hold_is_reopened(monkeypatch):
    now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    ev = [{"kind": "fix", "issue": "stale-planner", "merged": True, "at": "2026-12-15T07:00:00Z", "why": "x"}]
    saved = {}
    monkeypatch.setattr(E, "_load", lambda n, d: {"events": ev})
    monkeypatch.setattr(E.store, "save", lambda n, o, compact=False: saved.update(o))
    E.grade({"stale-planner"}, now)
    assert ev[0]["graded"] == "reopened" and ev[0]["status"] == "escalated"


def test_store_save_creates_subfolders(tmp_path, monkeypatch):
    from agent import config, store
    monkeypatch.setattr(config, "DATA", tmp_path)
    store.save("shadowmk/2026-12-15.json", {"a": 1})
    assert (tmp_path / "shadowmk" / "2026-12-15.json").exists()


# ---- Dec 15: stale "could not fix" cards
def _evs(monkeypatch, evs):
    from agent import engineer as E
    monkeypatch.setattr(E, "_load", lambda n, d=None: {"events": evs} if n == E.LOG else d)
    return E


def test_one_card_per_issue_and_none_after_it_closes(monkeypatch):
    evs = [{"kind": "fix", "issue": "errors-synapse", "title": "Synapse: repeated errors", "status": "escalated", "why": "a", "at": "2026-12-15T05:00:00Z"},
           {"kind": "fix", "issue": "errors-synapse", "title": "Synapse: repeated errors", "status": "escalated", "why": "b", "at": "2026-12-15T07:00:00Z"}]
    E = _evs(monkeypatch, evs)
    assert len(E.pending_approvals({"errors-synapse"})) == 1          # duplicates collapse
    assert E.pending_approvals(set()) == []                            # the issue cleared on its own: the card goes away


def test_not_a_bug_is_silent_and_left_alone(monkeypatch):
    from agent import store
    evs = [{"kind": "fix", "issue": "stale-scan", "title": "t", "status": "no_fix_needed", "why": "paced cap",
            "at": store.iso(store.now())}]
    E = _evs(monkeypatch, evs)
    assert E.pending_approvals({"stale-scan"}) == []
    st = {"issues": [{"id": "stale-scan", "family": "A", "sev": "warn", "title": "t", "detail": "d", "streak": 99}]}
    assert E.queue(st) == []                                           # not re-queued for 24h


def test_ui_check_that_never_finishes_is_not_a_pass():
    from agent import engineer
    assert engineer._finished("  ok   x\n\nall checks passed\n")
    assert engineer._finished("  FAIL x\n\n2 check(s) failed\n")
    assert not engineer._finished("timed out")
    assert not engineer._finished("  ok   x\nError: page crashed\n    at main\n")


def test_gate_keeps_uncommitted_city_map_edits(monkeypatch):
    """The gate tidies up after its real run, but must not throw away a hand edit to the city map that is being tested."""
    calls = []
    monkeypatch.setattr(E, "_run", lambda cmd, *a, **k: (calls.append(cmd), (0, "all checks passed"))[1])
    E.gate()
    restores = [c for c in calls if c.startswith("git checkout --")]
    assert restores and all("docs/city " not in c and "cast.json" not in c for c in restores)
