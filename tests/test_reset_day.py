from datetime import datetime, timezone

from agent import config, odds, store


def test_credits_refill_on_the_first():
    start, end = odds.cycle_bounds(datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    assert (start.month, start.day, end.year, end.month, end.day) == (12, 1, 2027, 1, 1)


def test_a_balance_read_this_cycle_is_kept_when_the_label_changes(monkeypatch):
    now = store.iso(store.now())
    saved = {"budget.json": {"month": "old-label", "remaining": 619, "used": 19381, "updated": now, "plan": 20000}}
    monkeypatch.setattr(store, "load", lambda name, default=None: dict(saved.get(name) or default or {}))
    b = odds.Budget()
    assert b.b["remaining"] == 619
    b._day()
    assert b.b["day_budget"] <= (619 - config.RESERVE_CREDITS)
