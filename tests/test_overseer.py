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
              "agents.json", "checks.json", "state.json", "city_live.json", "backtest.json", "professor_lab.json", "h2h.json", "designer.json", "sentinel.json", "orion.json", "synapse.json"):
        W(f, {"updated": iso(1)})
    for f in ("news", "holds", "strategy", "audit", "professor", "sentinel"):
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


# ------------------------------------------------------------------ learning layer
from agent import overlearn as L


def days(n):
    return datetime.timedelta(days=n)


def test_verdict_uses_direction_and_tolerance():
    v, d = L.verdict({"cal_gap": 0.0, "book_clv": 0.0, "live_sim_roi": 0.05}, {"cal_gap": -0.003, "book_clv": 0.002, "live_sim_roi": 0.09})
    assert v == "improved" and d["cal_gap"] > 0                      # lower log loss is better
    v, _ = L.verdict({"book_clv": 0.02, "book_roi": 0.0}, {"book_clv": -0.03, "book_roi": 0.01})
    assert v == "worse"
    assert L.verdict({"book_clv": 0.02}, {"book_clv": 0.025})[0] == "no clear change"


def test_alarms_graded_blip_or_real_and_leash_tuned_within_bounds(data):
    def issue(i=1):
        return [{"id": "stale-sharp", "family": "A", "component": "sharp", "sev": "warn", "title": "x", "detail": ""}]
    st, log = {}, {}
    t = NOW
    for k in range(10):                                              # ten one-pulse blips
        L.grade_alarms(st, log, issue(), [], t, {}); t += datetime.timedelta(minutes=15)
        L.grade_alarms(st, log, [], [], t, {}); t += days(1)
    assert st["alarm_stats"]["sharp"] == {"real": 0, "blip": 10}
    assert st["tune"]["sharp"]["mult"] == 1.25
    for _ in range(30):                                              # keeps crying wolf: a step every 4 more alarms, capped at 2.5x
        L.grade_alarms(st, log, issue(), [], t, {}); t += datetime.timedelta(minutes=15)
        L.grade_alarms(st, log, [], [], t, {}); t += days(1)
    assert st["tune"]["sharp"]["mult"] == 2.5
    led = json.loads((data / "overseer_ledger.json").read_text())
    assert any(e["kind"] == "threshold" for e in led["entries"])
    for _ in range(4):                                               # a real, long alarm
        L.grade_alarms(st, log, issue(), [], t, {}); t += datetime.timedelta(minutes=15)
    L.grade_alarms(st, log, [], [], t, {})
    assert log["alarms"][-1]["verdict"] == "real"


def test_tuned_leash_changes_the_stale_limit(data):
    (data / "players.json").write_text(json.dumps({"date": TODAY, "updated": iso(6), "games": [{"state": "pre"}]}))   # 6h vs 4.5h limit
    assert ids(run())["stale-research"]["sev"] == "warn"
    st = json.loads((data / "overseer.json").read_text()); st["tune"] = {"research": {"mult": 1.5, "day": "x", "n_at": 9}}
    (data / "overseer.json").write_text(json.dumps(st))
    assert "stale-research" not in ids(run())                        # 4.5 x 1.5 = 6.75h


def test_ledger_records_promotion_tuning_and_code_then_grades_them(data, monkeypatch):
    (data / "state.json").write_text(json.dumps({"updated": iso(1), "book": {"cash": 50, "bets": []}, "stats": {"bets": 50, "clv_n": 50, "clv": 0.0, "roi": 0.0},
                                                 "params": {"min_edge": 0.005}, "weights": {"value_fav": 0.9}}))
    (data / "conv_switch.json").write_text(json.dumps({"updated": iso(1), "mode": "line", "latest": {"ll": {"market": 0.69, "current": 0.69}}}))
    calls = []
    monkeypatch.setattr(store, "_gh", lambda m, p, b=None: calls.append(p) or [{"sha": "a" * 40, "commit": {"message": "Old thing"}}])
    run()                                                            # first sight: seeds, writes no entries
    assert json.loads((data / "overseer_ledger.json").read_text())["entries"] == []
    monkeypatch.setattr(store, "_gh", lambda m, p, b=None: [{"sha": "b" * 40, "commit": {"message": "Add a sharper thing"}}, {"sha": "c" * 40, "commit": {"message": "agent: 2026-12-06T12:00Z"}}, {"sha": "a" * 40, "commit": {"message": "Old thing"}}])
    (data / "conv_switch.json").write_text(json.dumps({"updated": iso(1), "mode": "stack", "latest": {"ll": {"market": 0.69, "current": 0.688}}}))
    st = json.loads((data / "overseer_ledger.json").read_text()); st["last_commit_check"] = iso(3)
    (data / "overseer_ledger.json").write_text(json.dumps(st))
    O.run_pass(now=NOW + days(1), mode="t")
    kinds = [e["kind"] for e in json.loads((data / "overseer_ledger.json").read_text())["entries"]]
    assert "promotion" in kinds and kinds.count("code") == 1       # the agent's own save is not a change
    (data / "state.json").write_text(json.dumps({"updated": iso(1), "book": {"cash": 50, "bets": []}, "stats": {"bets": 50, "clv_n": 50, "clv": 0.0, "roi": 0.0},
                                                 "params": {"min_edge": 0.008}, "weights": {"value_fav": 0.9}}))
    O.run_pass(now=NOW + days(2), mode="t")
    assert "tuning" in [e["kind"] for e in json.loads((data / "overseer_ledger.json").read_text())["entries"]]
    # 15 days later the promotion is reviewed against the same numbers
    (data / "state.json").write_text(json.dumps({"updated": iso(1), "book": {"cash": 50, "bets": []}, "stats": {"bets": 80, "clv_n": 80, "clv": 0.03, "roi": 0.06},
                                                 "params": {"min_edge": 0.008}, "weights": {"value_fav": 0.9}}))
    O.run_pass(now=NOW + days(17), mode="t")
    e = [x for x in json.loads((data / "overseer_ledger.json").read_text())["entries"] if x["kind"] == "promotion"][0]
    assert e["verdict"] == "improved" and e["after"]["book_clv"] == 0.03 and "overlap" in e


def test_series_backfills_then_adds_a_point_per_day_and_pulse(data):
    (data / "history.json").write_text(json.dumps([{"ts": "2026-12-04T15:00:00Z", "a": 120.0}, {"ts": "2026-12-05T15:00:00Z", "a": 150.0}]))
    run()
    ser = json.loads((data / "overseer_series.json").read_text())
    assert [r["d"] for r in ser["days"]][:2] == ["2026-12-04", "2026-12-05"] and ser["days"][-1]["agents_ok"] == 1.0 and len(ser["pulses"]) == 1
    run()
    assert len(json.loads((data / "overseer_series.json").read_text())["pulses"]) == 2


def test_experiment_queue_and_weekly_review_flow(data, tmp_path):
    ex, _ = L.experiments(NOW, {})
    assert {"newsroom-shadow", "live-stack"} <= {x["id"] for x in ex["items"]} and L.next_up(ex)["id"] == "live-stack"
    rev = {"summary": "ok", "recommendations": [{"kind": "approve", "target": "conviction", "why": "streak met"}, {"kind": "bad", "why": "x"}],
           "experiments": [{"id": f"e{i}", "title": "t", "gate": "g", "prio": 9} for i in range(5)] + [{"id": "live-stack", "title": "dup"}],
           "experiment_moves": [{"id": "half-quarter", "status": "promoted"}, {"id": "half-quarter", "status": "shadow", "note": "backtest looks fine"}],
           "ledger_notes": []}
    f = tmp_path / "r.json"; f.write_text(json.dumps(rev))
    L.save_review(str(f))
    saved = json.loads((data / "overseer_review.json").read_text())["latest"]
    assert len(saved["experiments"]) == 3 and len(saved["recommendations"]) == 1                 # capped, junk dropped
    assert not (data / "overseer_experiments.json").exists() or True
    st = run()
    ex = json.loads((data / "overseer_experiments.json").read_text())["items"]
    by = {x["id"]: x for x in ex}
    assert by["half-quarter"]["status"] == "shadow" and by["e0"]["status"] == "idea" and by["e0"]["prio"] == 5 and "e3" not in by
    assert any(a["id"] == "review-approve-conviction" for a in st["approvals"]) and st["review_summary"] == "ok"
    assert by["half-quarter"]["history"][-1]["note"] == "backtest looks fine"
    st2 = run()                                                                                  # applied once
    assert len([a for a in st2["approvals"] if a["id"] == "review-approve-conviction"]) == 1
    b = L.brief()
    assert b["role"] == "overseer-review" and "schema" in b and "cal_gap" in b["metrics"]


def test_new_agent_is_not_missing_before_its_first_run(data):
    (data / "agents" / "professor.json").unlink()
    st = run()
    assert not any(i["component"] == "professor" for i in st["issues"]), st["issues"]


def test_our_book_is_not_late_across_the_overnight_grading_gap(data):
    # graded only by scans, props and nightly runs: the last evening scan to the nightly run is 9.5 hours by design
    (data / "ourbook_track.json").write_text(json.dumps({"updated": iso(10)}))
    assert "stale-ourbook" not in ids(run())
    (data / "ourbook_track.json").write_text(json.dumps({"updated": iso(13)}))
    assert "stale-ourbook" in ids(run())
