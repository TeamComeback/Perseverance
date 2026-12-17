from datetime import datetime, timedelta, timezone

import pytest

from agent import backtest, config, run, sharp, store, tape


def _boost(on=True):
    config._boost_cache.update(at=1e18, v=on)


def test_boost_follows_the_plan_size_and_switches_itself_off(monkeypatch):
    config._boost_cache.update(at=0.0, v=False)
    monkeypatch.setattr(store, "load", lambda n, d=None: {"plan": 100000} if n == "budget.json" else d)
    assert config.boost_on() and config.run_cap() == config.BOOST_RUN_CAP and config.backtest_monthly() == config.BOOST_BACKTEST
    config._boost_cache.update(at=0.0, v=True)
    monkeypatch.setattr(store, "load", lambda n, d=None: {"plan": 20000} if n == "budget.json" else d)
    assert not config.boost_on() and config.run_cap() == config.RUN_CAP and config.sharp_daily() == config.SHARP_DAILY
    config._boost_cache.update(at=0.0, v=True)
    monkeypatch.setattr(store, "load", lambda n, d=None: (_ for _ in ()).throw(RuntimeError("no file")))
    assert not config.boost_on()                                  # a problem reads as off


def test_thin_other_lifted_only_while_boosted():
    odd = datetime(2026, 12, 18, 12, 15, tzinfo=timezone.utc)      # an odd quarter-hour slot
    assert config.thin_other("icehockey_nhl", now=odd)
    _boost()
    assert not config.thin_other("icehockey_nhl", now=odd)


def _games(now, tips_min):
    return [{"espn_id": f"g{i}", "state": "pre", "start": (now + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%MZ")} for i, m in enumerate(tips_min)]


def test_early_prop_look_only_in_the_window(monkeypatch):
    from agent import research
    now = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(research, "et_today", lambda: datetime(2026, 12, 18).date())
    ran = {"date": "2026-12-18", "slots": [10.0, 13.0], "games": {}}
    monkeypatch.setattr(run.store, "load", lambda n, d=None: ran if n == "props_ran.json" else d)
    assert run.prop_waves_due(_games(now, [85]), now) is None
    _boost()
    w = run.prop_waves_due(_games(now, [85, 200]), now)
    assert w["only"] == {"g0"} and w["look"] == "early"
    ran["games"]["g0"] = {"early": "x"}
    assert run.prop_waves_due(_games(now, [85]), now) is None


def test_sharp_looks_more_often_inside_four_hours_when_boosted():
    now = datetime(2026, 12, 18, 22, 0, tzinfo=timezone.utc)
    last = store.iso(now - timedelta(minutes=8))
    games = [{"start": now + timedelta(minutes=150), "state": "pre"}]
    assert sharp.due(now, last, games) is None
    _boost()
    assert sharp.due(now, last, games) == "close"


def _pts(soft=None, sharp_=None):
    return {"home": "A", "away": "B", "soft": soft or [], "sharp": sharp_ or []}


def test_tape_measures_follow_rate_and_gain():
    # an hour out the sharp books say -4.0 and DraftKings -2.5; DraftKings closes -3.5 (moved toward them by 1.0 pt)
    g = _pts(soft=[[62, -2.6, 220.0, 0.6, -2.5, 220.5, 9], [3, -3.4, 221.0, 0.65, -3.5, 221.5, 9]],
             sharp_=[[61, -4.0, 221.0, 0.7, 5], [4, -4.1, 222.0, 0.71, 5]])
    m = tape.game_metrics(g)
    assert m["sharp_sp"] == (-4.0, -4.1) and m["dk_sp"] == (-2.5, -3.5)
    rep = tape.analyze({"2026-12-18": {"games": {"e1": g}}})
    assert rep["sp"]["follow_n"] == 1 and rep["sp"]["follow_rate"] == 1.0 and rep["sp"]["gain_pts"] == 1.0
    assert rep["sp"]["steam_games"] == 0            # the soft spread moved 0.8: under the 1.0 steam bar
    assert any("closer to them" in v for v in tape.verdict(rep, None))


def test_tape_records_a_scan_and_skips_games_that_started(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    now = datetime(2026, 12, 18, 22, 0, tzinfo=timezone.utc)
    book = lambda k, sp: {"key": k, "markets": [
        {"key": "spreads", "outcomes": [{"name": "Home", "price": 1.91, "point": sp}, {"name": "Away", "price": 1.91, "point": -sp}]},
        {"key": "totals", "outcomes": [{"name": "Over", "price": 1.91, "point": 220.5}, {"name": "Under", "price": 1.91, "point": 220.5}]}]}
    ev = {"id": "e1", "sport_key": "basketball_nba", "home_team": "Home", "away_team": "Away",
          "commence_time": store.iso(now + timedelta(minutes=45)), "bookmakers": [book("draftkings", -3.5), book("fanduel", -4.0)]}
    past = {**ev, "id": "e2", "commence_time": store.iso(now - timedelta(minutes=5))}
    assert tape.soft_scan([ev, past], now) == 1
    f = store.load(f"tape/{tape._et_day(ev['commence_time'])}.json", {})
    pt = f["games"]["e1"]["soft"][0]
    assert pt[0] == 45 and pt[1] == pytest.approx(-3.75) and pt[4] == -3.5 and pt[6] == 2


def test_late_report_grades_the_side_the_market_moved_toward():
    doc = {"games": {
        "a": {"home": "H", "away": "A", "soft": [[60, -2.0, 220, None, -2.0, 220, 9], [3, -3.5, 220, None, -3.5, 220, 9]], "final": [110, 100]},   # home covers -2 by 8
        "b": {"home": "H", "away": "A", "soft": [[60, -2.0, 220, None, -2.0, 220, 9], [3, -3.5, 220, None, -3.5, 220, 9]], "final": [101, 100]}}}  # margin 1 < 2: no cover
    rep = backtest.late_report(doc)
    assert rep["steam_result"]["sp"]["n"] == 2 and rep["steam_result"]["sp"]["follow_cover"] == 0.5
    assert rep["sp"]["steam_games"] == 2
