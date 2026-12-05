"""The Overseer (Dec 5 2026).   python -m pytest tests/test_overseer.py -q"""
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from agent import config, overseer as O, sharp, store

NOW = datetime.datetime(2026, 12, 6, 12, 0, tzinfo=datetime.timezone.utc)      # 7am ET Sunday
TODAY = "2026-12-06"


def iso(h_ago):
    return store.iso(NOW - datetime.timedelta(hours=h_ago))


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    O._ERR.clear(); O._REPORTS.clear()
    (tmp_path / "dk").mkdir()
    W = lambda n, d: (tmp_path / n).parent.mkdir(parents=True, exist_ok=True) or (tmp_path / n).write_text(json.dumps(d))
    W("players.json", {"date": TODAY, "updated": iso(1), "games": [{"state": "pre"}]})
    for f in ("sims.json", "board.json", "sharp.json", "live_track.json", "scoreboard.json", "team_model.json", "calibration.json",
              "anchor.json", "conv_switch.json", "ourbook_track.json", "briefing_track.json", "edgelab.json", "matchtop.json",
              "agents.json", "checks.json", "state.json", "city_live.json", "backtest.json"):
        W(f, {"updated": iso(1)})
    for f in ("news", "holds", "strategy", "audit"):
        W(f"agents/{f}.json", {"updated": iso(1)})
    W(f"dk/{TODAY}.json", {"updated": iso(1), "games": {}})
    W(f"kalshi/{TODAY}.json", {"updated": iso(1)})
    W("budget.json", {"remaining": 10000, "days_left": 10, "cycle_start": "2026-11-17T00:00:00Z", "jobs_day": {}, "jobs_cycle": {}})
    W("state.json", {"updated": iso(1), "book": {"cash": 50, "bets": []}, "stats": {}})
    W("city_log.json", {"runs": [{"started": iso(0.5)}, {"started": iso(0.25)}]})
    return tmp_path


def run(**kw):
    return O.run_pass(now=NOW, mode="test")


def ids(st):
    return {i["id"]: i for i in st["issues"]}


def test_healthy_model_is_green(data):
    st = run()
    assert st["status"] == "ok" and not st["issues"] and len(st["components"]) == len(O.REGISTRY)
    assert st["headline"] == "Everything is working"


def test_stale_file_is_an_issue_and_a_missed_run_is_rerun(data, monkeypatch):
    (data / "players.json").write_text(json.dumps({"date": TODAY, "updated": iso(20), "games": [{"state": "pre"}]}))
    sent = []
    monkeypatch.setattr(O, "_dispatch", lambda m: sent.append(m) or True)
    st = run()
    assert ids(st)["stale-research"]["sev"] == "red" and sent == ["research"]
    assert st["fixes"][-1]["mode"] == "research"
    st2 = run()                                                         # a second pulse inside six hours does not re-run it again
    assert sent == ["research"]


def test_fix_without_access_is_logged_not_claimed(data):
    (data / "scoreboard.json").write_text(json.dumps({"updated": iso(100)}))
    st = run()
    assert not st.get("fixes")
    log = json.loads((data / "overseer_log.json").read_text())
    assert any(e["kind"] == "fix-skipped" for e in log["events"])


def test_hard_rules(data):
    bets = [{"id": "a", "status": "open", "stake": 4.0, "legs": [{"book": "pinnacle"}]}]
    (data / "state.json").write_text(json.dumps({"updated": iso(1), "book": {"cash": 50, "bets": bets}, "stats": {}}))
    st = run()
    i = ids(st)
    assert i["rule-min-stake"]["sev"] == "red" and i["rule-books"]["sev"] == "red"


def test_book_list_change_is_red(data, monkeypatch):
    run()
    monkeypatch.setattr(config, "ALLOWED_BOOKS", config.ALLOWED_BOOKS + ("pinnacle",))
    assert ids(run())["books-changed"]["sev"] == "red"


def test_agent_error_lines_are_filed_under_the_agent(data, capsys):
    O.capture_start()
    try:
        print("[kalshi] failed: HTTP 500")
        print("[sharp] 3 games looked at")
    finally:
        sys.stdout = sys.stdout.real
    assert [t for t, _ in O._ERR] == ["kalshi"]
    st = run()
    assert "error line" in st["components"]["kalshi"]["detail"] and st["components"]["kalshi"]["status"] == "warn"


def test_agent_can_report_itself(data):
    O.report("sharp", "fail", "login rejected")
    assert run()["components"]["sharp"]["status"] == "red"


def test_sharp_flags_held_while_data_is_wrong_then_released(data):
    G = lambda s: {"cons": {"sp": s, "tot": 220}, "dk": {"sp": 5.5, "tot": 220}}
    (data / "sharp.json").write_text(json.dumps({"updated": iso(1), "games": {"1": G(15), "2": G(14), "3": G(5.6)}}))
    st = run()
    assert st["holds"]["sharp"]["kind"] == "flags" and O.held("sharp")
    f = {"games": {"1": {"home": "A", "away": "B", "start": "x", "flags": ["spread"], "live": [], "close": None}}}
    assert sharp.view("2026-12-06", f)["games"]["1"]["flags"] == []
    (data / "sharp.json").write_text(json.dumps({"updated": iso(1), "games": {"1": G(5.6), "2": G(5.4)}}))
    st = run()
    assert "sharp" not in st["holds"] and not O.held("sharp")
    assert sharp.view("2026-12-06", f)["games"]["1"]["flags"] == ["spread"]


def test_credit_spike_holds_research_jobs_only(data):
    b = {"remaining": 10000, "days_left": 10, "cycle_start": "2026-11-17T00:00:00Z",
         "jobs_day": {"sharp": 400, "scan": 3000}, "jobs_cycle": {"sharp": 600, "scan": 4000}}
    (data / "budget.json").write_text(json.dumps(b))
    st = run()
    assert st["holds"]["sharp"]["kind"] == "credits" and "scan" not in st["holds"]
    assert O.credit_held("sharp") and not O.credit_held("scan") and not O.credit_held("props")
    from agent import odds
    bu = odds.Budget.__new__(odds.Budget)


def test_morning_report_once_a_day_and_approvals(data):
    (data / "conv_switch.json").write_text(json.dumps({"updated": iso(1), "ready": True, "mode": "stack"}))
    st = run()
    assert st["morning"]["day"] == TODAY and "NEEDS YOU" in st["morning"]["text"] and st["approvals"][0]["id"] == "conv-switch"
    at = st["morning"]["at"]
    assert run()["morning"]["at"] == at


def test_nothing_in_overseer_touches_credits_or_bets():
    src = open(O.__file__).read()
    assert "client." not in src and "place_bet" not in src and "sharp_odds" not in src
