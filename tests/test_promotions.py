"""One-tap promotions (Dec 12 2026): the gate counts real holds, a live agent pulls bets before tip, pulled bets refund
and keep their would-be result, and Approve / Decline issues apply or suppress an approval."""
import json
from datetime import timedelta

from agent import agents, book as bk, config, promotions, store


def _bet(i, profit, hold, days_ago=1, stake=10.0, role="skeptic"):
    st = "won" if profit > 0 else "lost"
    t = store.iso(store.now() - timedelta(days=days_ago))
    return {"id": f"b{i}", "status": st, "profit": profit, "stake": stake, "settled": t, "legs": [],
            "shadow": {role: {"hold": hold, "final": True}}}


def _state(held, rest):
    return {"book": {"bets": held + rest}}


def test_gate_counts_holds_not_every_bet(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    rest = [_bet(i, 9.0 if i % 2 else -10.0, False) for i in range(150)]
    held = [_bet(1000 + i, -10.0, True) for i in range(15)]          # 15 holds, all losers: strong but too few
    g = agents.gate("skeptic", _state(held, rest))
    assert g["n"] == 15 and g["need"] == 40 and not g["ready"]
    held = [_bet(1000 + i, -10.0 if i % 8 else 9.0, True) for i in range(45)]
    g = agents.gate("skeptic", _state(held, rest))
    assert g["n"] == 45 and g["z"] >= 2 and g["recent_ok"] and g["ready"]


def test_gate_needs_recent_holds_too(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    rest = [_bet(i, 9.0 if i % 2 else -10.0, False) for i in range(150)]
    held = [_bet(1000 + i, -10.0, True, days_ago=60) for i in range(45)]    # all old: nothing in the last 30 days
    assert not agents.gate("skeptic", _state(held, rest))["ready"]


def test_live_skeptic_pulls_before_tip_and_pulled_bet_refunds_with_would_result(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    store.save(promotions.FILE, {"live": {"skeptic": {"since": "x"}}, "waiting": [], "log": []})
    now = store.now()
    tip = store.iso(now + timedelta(hours=3))
    (tmp_path / "agents").mkdir(exist_ok=True)
    store.save("agents/holds.json", {"updated": store.iso(now - timedelta(minutes=5)), "holds": [{"player": "Jane Doe", "reason": "stale line"}]})
    book = bk.new_book("P")
    leg = {"player": "Jane Doe", "player_id": "1", "stat": "pts", "commence": tip, "price": 2.0, "result": None, "sport": "basketball_nba"}
    b = bk.place(book, [leg], 10, "props")
    other = bk.place(book, [dict(leg, player="John Roe", player_id="2")], 10, "props")
    cash = book["cash"]
    agents.tag({"book": book})
    assert b.get("pulled", {}).get("by") == "skeptic" and not other.get("pulled")
    leg["result"] = "win"
    assert bk.settle(book, b)
    assert b["status"] == "pulled" and b["profit"] == 0.0 and b["would"] == {"status": "won", "profit": 10.0}
    assert book["cash"] == round(cash + 10, 2)                       # stake back, no winnings
    s = agents.scores({"book": book})["skeptic"]
    assert s["held"]["n"] == 1 and s["held"]["won"] == 1 and s["pulled"] == 1


def test_shadow_skeptic_never_pulls(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    now = store.now()
    (tmp_path / "agents").mkdir(exist_ok=True)
    store.save("agents/holds.json", {"updated": store.iso(now - timedelta(minutes=5)), "holds": [{"player": "Jane Doe", "reason": "x"}]})
    book = bk.new_book("P")
    b = bk.place(book, [{"player": "Jane Doe", "player_id": "1", "stat": "pts", "commence": store.iso(now + timedelta(hours=2)), "price": 2.0, "result": None}], 10, "props")
    agents.tag({"book": book})
    assert b["shadow"]["skeptic"]["hold"] and not b.get("pulled")


def test_approve_and_decline_issues(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(store, "gh_comment", lambda n, t: None)
    monkeypatch.setattr(store, "gh_close", lambda n: None)
    assert promotions.parse_title("Approve: promote-skeptic") == ("approve", "promote-skeptic")
    assert promotions.parse_title("decline professor-abc") == ("decline", "professor-abc")
    assert promotions.parse_title("Bet: x") is None
    store.save("overseer.json", {"approvals": [
        {"id": "promote-skeptic", "title": "Skeptic clears the bar", "detail": ""},
        {"id": "orion-promote", "title": "Orion has earned a look", "detail": ""},
        {"id": "review-x", "title": "Review", "detail": ""}]})
    store.save("state.json", {"book": {"bets": []}})
    ok, msg = promotions.decide("approve", "promote-skeptic")          # gate no longer passes: nothing changes
    assert not ok and "skeptic" not in promotions.live_roles()
    ok, msg = promotions.decide("approve", "orion-promote")            # needs code: waits for a build
    assert ok and promotions.load()["waiting"][0]["id"] == "orion-promote"
    ok, _ = promotions.decide("decline", "review-x")
    ov = store.load("overseer.json", {})
    assert ok and [a["id"] for a in ov["approvals"]] == ["promote-skeptic"]
    assert promotions.declined_recently(ov, "review-x") and not promotions.declined_recently(ov, "orion-promote")
    assert "orion-promote" in ov["approved"] and ov["promotions"]["waiting"]
    ok, _ = promotions.decide("approve", "nope")
    assert not ok
