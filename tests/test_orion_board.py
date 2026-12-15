"""Orion's live board (Dec 14 2026): calibration, worth-taking checks, two looks, alerts, roundups, grading."""
import math
from datetime import timedelta

from agent import orion, orion_board as OB, store


def _mem(monkeypatch, files):
    monkeypatch.setattr(store, "load", lambda n, d=None: files.get(n, d))
    monkeypatch.setattr(store, "save", lambda n, v, compact=False: files.__setitem__(n, v))


def test_calibration_learns_that_kalshi_was_right():
    # the model says 70%, Kalshi 45%, and they hit 45%: the learned weight goes to Kalshi
    rows = []
    for i in range(400):
        won = (i % 20) < 9
        rows.append(["2026-12-12", "pts", "over", 0.70, 0.45, 8, 1, won, None, "k", None, None, None])
    c = OB.fit(rows)
    assert c["w_all"] <= 0.1 and c["ll"]["calibrated"] <= c["ll"]["model"]
    p, ref = OB.calibrated(c, 0.70, 0.45, mins=8)
    assert ref == "kalshi" and abs(p - 0.45) < 0.05
    assert OB.fit(rows[:100])["w_all"] == OB.W_PRIOR          # too few: the prior


def test_no_kalshi_uses_the_books_fair_price_cautiously():
    p, ref = OB.calibrated({}, 0.80, None, nv=0.50)
    assert ref == "book" and 0.5 < p < 0.62
    assert OB.calibrated({}, 0.8)[0] is None


def _live():
    box = {"state": "in", "period": 2, "clock": 400, "detail": "6:40 - 2nd", "home": "DET", "away": "BKN", "hs": 50, "as": 48,
           "players": {"1": {"min": 16, "pts": 12, "reb": 3, "ast": 2, "tpm": 1, "pf": 1, "stl": 0, "blk": 0, "team": "home", "name": "C. Star"}}}
    sp = {"name": "Cade Star", "team": "DET", "min": 34, "s": {"pts": [26, 18, 20, 22, 24, 26, 28, 30, 32, 35],
                                                                "reb": [5, 3, 3, 4, 4, 5, 5, 6, 7, 8]}}
    G = {"players": {"1": sp}, "vegas": {"spread_home": -4, "total": 224}}
    return {"401": {"box": box, "G": G, "lbl": "BKN @ DET 6:40 - 2nd"}}


def test_a_pick_needs_two_looks_then_alerts_moves_and_roundups(monkeypatch):
    files = {"best.json": {"days": {"2026-12-14": {"props": [{"pid": "1", "stat": "pts", "side": "Over", "point": 26.5, "tier": "Confident"}]}}}}
    _mem(monkeypatch, files)
    sent = []
    monkeypatch.setattr(OB, "resim", lambda live, log=print, n=2000: {})
    monkeypatch.setattr(orion, "held_bets", lambda: [])
    import agent.alerts as AL
    monkeypatch.setattr(AL, "send", lambda items, title="": sent.extend(items) or len(items))
    P = dict(orion.DEFAULTS)
    now = store.parse("2026-12-15T01:00:00Z")
    st = {"calib": {"w_all": 0.05, "w": {}}}
    # Kalshi says 52% over 26.5 (ladder line 26.5), DraftKings deals Over 26.5 at +130 (43%): a real gap vs a slow book
    K = {"1|pts": {"ladder": [[24.5, 0.66], [26.5, 0.52], [28.5, 0.38]]}}
    st["books"] = {"401|pts": {"at": store.iso(now), "rows": {"1": [[26.5, {"draftkings": {"Over": 2.30, "Under": 1.62}}]]}}}
    D = {"ticks": 0, "calls": 0, "credits": 0, "dk_checks": 0, "alerts": 0}
    live = _live()
    board, n = OB.run(live, K, st, P, None, None, now, "2026-12-14", D)
    dk = [r for r in board if r["book"] == "draftkings" and r["side"] == "over"]
    assert dk and dk[0]["p"] >= 0.5 and dk[0]["edge"] > 0.05 and not dk[0]["fail"], dk[0]
    assert not st.get("picks") and st["pend"]                    # first look: waits
    now2 = now + timedelta(seconds=150)
    st["books"]["401|pts"]["at"] = store.iso(now2)
    OB.run(_live(), K, st, P, None, None, now2, "2026-12-14", D)
    assert len(st["picks"]) == 1
    pk = next(iter(st["picks"].values()))
    assert pk["side"] == "over" and pk["book"] == "draftkings" and pk["label"] in ("Confident", "Consider")
    assert any(k.startswith("orion-pick-") and "to hit" in t and "Best Bets" in t for k, t in sent), sent
    # he goes cold and the Kalshi line falls: the chance drops 10+ points -> one update
    L3 = _live(); L3["401"]["box"].update(period=3, clock=100, detail="1:40 - 3rd"); L3["401"]["box"]["players"]["1"].update(min=30, pts=13)
    K3 = {"1|pts": {"ladder": [[24.5, 0.20], [26.5, 0.08], [28.5, 0.03]]}}
    OB.run(L3, K3, st, P, None, None, now2 + timedelta(minutes=30), "2026-12-14", D)
    assert any(k.startswith("orion-move-") for k, _ in sent)
    assert any(k.startswith("orion-roundup-") and "Halftime" in t for k, t in sent)    # it was missed: sent at Q3
    # grading at the final
    fin = {"401": {"state": "post", "players": {"1": {"pts": 30, "reb": 6, "ast": 4, "tpm": 2}}}}
    rows = OB.grade_picks(st, fin)
    assert rows and pk["graded"] == "won" and pk["units"] > 1.0
    R = OB.records({"rows": [r for _, r in rows], "ids": [i for i, _ in rows]})
    assert R["picks"]["n"] == 1 and R["picks"]["w"] == 1


def test_checks_reject_what_the_owner_asked_to_skip(monkeypatch):
    live = _live()
    st = {"sp": live["401"]["G"]["players"]["1"]}
    states = {("401", "1", "pts"): {"sp": st["sp"]}}
    live["401"]["gl"] = orion.game_live(4, 224, 50, 48, 2, 400); live["401"]["pre_tot"] = 224
    base = {"eid": "401", "pid": "1", "stat": "pts", "side": "over", "line": 26.5, "book": "draftkings", "dec": 2.3, "p": 0.6, "edge": 0.17,
            "min": 16, "period": 2, "ref": "kalshi", "p_kalshi": 0.52, "ratio": 1.0}
    P = dict(orion.DEFAULTS)
    assert OB.judge(dict(base, stat="tov"), {}, live, states, P)[1] == "not a stat you bet"
    assert "edge" in OB.judge(dict(base, edge=0.01), {}, live, states, P)[1]
    assert OB.judge(dict(base), {"1|pts": {"side": "under", "src": ["Best Bets"]}}, live, states, P)[1].startswith("pregame says under")
    assert OB.judge(dict(base, min=4, period=1), {}, live, states, P)[1].startswith("too early")
    assert OB.judge(dict(base), {}, live, states, P)[1] is None
    # a longshot only when the script backs it: blowout coming -> no over
    live["401"]["gl"] = orion.game_live(-20, 224, 70, 40, 3, 600)
    assert "script" in OB.judge(dict(base, p=0.35, edge=0.12), {}, live, states, P)[1]


def test_live_box_keeps_steals_and_blocks_and_records_use_every_night():
    rows = []
    for d in ("2026-12-11", "2026-12-12", "2026-12-13"):
        for i in range(300):
            rows.append([d, "pts", "over", 0.6, 0.48, 3, 1, i % 2 == 0, None, "k", 0.49, (0.5 / 0.5) if i % 2 == 0 else -1.0, None])
    ids = [f"{r[0]}|p{i % 50}|pts|{20 + i % 3}.5|over" for i, r in enumerate(rows)]
    R = OB.records({"rows": rows, "ids": ids})
    assert R["all"]["n"] == 900 and R["nights"] == 3 and R["first"]["n"] == 150


def test_orion_never_goes_over_budget_and_the_model_keeps_credits(tmp_path, monkeypatch):
    """Owner, Dec 14: the model should always have credits and never go over budget, even with Orion's bigger share."""
    from agent import config, odds
    monkeypatch.setattr(config, "DATA", tmp_path)
    cap = 247
    monkeypatch.setattr(orion, "params", lambda: dict(orion.DEFAULTS, credits_day=cap))
    b = odds.Budget()
    b.b["remaining"] = 2282
    day = b._day()
    # Orion: never more than its share, today's budget or the run cap, and never into the 300-credit floor
    b.start_run(job="orion")
    assert b.allowance <= min(cap, day["day_budget"] - day["spent_today"], config.RUN_CAP, 2282 - config.RESERVE_CREDITS)
    # the evening scan can't eat Orion's share: it is held back from the paced scan
    b2 = odds.Budget(); b2.b["remaining"] = 2282; b2._day()
    b2.b["spent_today"] = b2.b["day_budget"] - 100
    b2.start_run(job="scan")
    assert b2.allowance == 0
    # near the floor nothing spends at all, Orion included
    b3 = odds.Budget(); b3.b["remaining"] = config.RESERVE_CREDITS + 2; b3._day(); b3.start_run(job="orion")
    assert not b3.can(3) and b3.allowance <= 2
    # and the Overseer gives Orion nothing when the cycle is short
    from agent import overseer as OV
    monkeypatch.setattr(OV, "_load", lambda n, d=None: {"remaining": 1100, "day_budget": 300} if n == "budget.json" else d)
    monkeypatch.setattr(OV, "credit_held", lambda j: False)
    assert OV.orion_params(store.now())["credits_day"] == 0


def test_book_scan_stops_when_the_budget_says_no(monkeypatch):
    class B:
        spent_this_run = 0
        def can(self, c, essential=False): return False
    class Cl:
        calls = 0
        def events(self, s): return [{"id": "e", "home_team": "Detroit Pistons", "away_team": "Brooklyn Nets"}]
        def event_odds(self, *a): Cl.calls += 1; return {}
    monkeypatch.setattr(orion, "live_slate", lambda log=print: [{"espn_id": "401", "home_nick": "Pistons", "away_nick": "Nets"}])
    st, D = {}, {"credits": 0, "dk_checks": 0}
    used = OB.book_scan(Cl(), B(), _live(), {("401", "pts"): 5}, st, dict(orion.DEFAULTS, credits_day=200), D, store.now())
    assert used == 0 and Cl.calls == 0
