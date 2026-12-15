from datetime import datetime, timedelta, timezone

from agent import credits as C

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _store(monkeypatch, files):
    saved = {}
    monkeypatch.setattr(C.store, "load", lambda n, d=None: files.get(n, d))
    monkeypatch.setattr(C.store, "save", lambda n, o, compact=False: saved.update({n: o}))
    return saved


def _budget(**kw):
    b = {"month": "2026-11-17", "remaining": 2000, "days_left": 2, "day_budget": 600, "cycle_start": "2026-11-17T00:00:00Z",
         "jobs_cycle": {"scan": 6000, "props": 3000, "closer": 8, "orion": 500}, "jobs_day": {}, "set_aside": 0,
         "backtest_cap": 3000, "backtest_used": 3000, "sharp_cap": 1200, "sharp_used": 1200, "paid": []}
    b.update(kw)
    return b


def test_waste_is_the_same_game_bought_more_than_its_slots(monkeypatch):
    paid = [{"ts": _iso(NOW - timedelta(minutes=60 * i)), "ep": "/sports/basketball_nba/events/abc/odds", "cost": 4, "job": "props"} for i in range(7)]
    saved = _store(monkeypatch, {"budget.json": _budget(paid=paid)})
    p = C.plan(NOW)
    assert p["waste"]["props"]["calls"] == 3
    paid += [{"ts": _iso(NOW - timedelta(minutes=5 * i)), "ep": f"/sports/basketball_nba/events/g{k}/odds", "cost": 5, "job": "props"} for k in range(6) for i in range(6)]
    _store(monkeypatch, {"budget.json": _budget(paid=paid)})
    p = C.plan(NOW)
    assert any(i[0] == "credit-waste-props" for i in p["issues"])


def test_expiring_credits_open_orion_and_are_named(monkeypatch):
    _store(monkeypatch, {"budget.json": _budget(remaining=3000)})
    p = C.plan(NOW)
    assert p["caps"]["orion"]["boost"] is True
    assert any(i[0] == "credits-unused" for i in p["issues"])
    _store(monkeypatch, {"budget.json": _budget(remaining=3000), "credit_plan.json": p})
    assert C.cap("orion", 100) == 250 and C.cap("orion", 100, held=True) == 0


def test_no_surplus_no_boost_and_caps_only_trim(monkeypatch):
    _store(monkeypatch, {"budget.json": _budget(remaining=900)})
    p = C.plan(NOW)
    assert p["caps"]["orion"]["boost"] is False
    _store(monkeypatch, {"credit_plan.json": {"caps": {"sharp": {"day": 999}, "shadowmk": {"day": 5}}}})
    assert C.cap("sharp", 150) == 150            # never above the existing cap
    assert C.cap("shadowmk", 120) == 30          # never below the floor
    assert C.cap("sharp", 40) == 40              # nor above a smaller existing cap
    assert C.cap("scan", 77) == 77               # bet jobs are not steerable


def test_missing_or_broken_plan_changes_nothing(monkeypatch):
    _store(monkeypatch, {})
    assert C.cap("orion", 120) == 120 and C.cap("sharp", 150) == 150 and C.cap("shadowmk", 120) == 120
    _store(monkeypatch, {"credit_plan.json": {"caps": {"orion": {"factor": "x"}}}})
    assert C.cap("orion", 120) == 120


def test_sharp_floor_while_its_flags_are_held(monkeypatch):
    _store(monkeypatch, {"budget.json": _budget()})
    p = C.plan(NOW, holds={"sharp": {"kind": "flags"}})
    assert p["caps"]["sharp"]["day"] == 60
    p = C.plan(NOW, holds={})
    assert p["caps"]["sharp"]["day"] == 150


def test_engineer_treats_cap_constants_as_protected():
    from agent import engineer as E
    s, why = E.scope(["agent/synapse.py"], "-SHADOW_MK_DAILY = 120\n+SHADOW_MK_DAILY = 400")
    assert s == "approval"
    assert E.scope(["agent/credits.py"])[0] == "approval"
    assert E.eligible({"id": "credit-waste-props", "family": "D", "fix": None})
    assert not E.eligible({"id": "credits-low", "family": "D", "fix": None})
