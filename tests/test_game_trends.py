"""Trend of the game (Dec 8): streak and head-to-head features, and grading of the headline trend."""
from patterns import data as D, game_trends as GT


def _g(d, home, away, hs, as_, sp=-3.0, tot=220.0):
    return {"d": d, "eid": d + home, "st": 2, "line": {"spread": sp, "total": tot},
            "teams": {home: {"home": True, "score": hs}, away: {"home": False, "score": as_}}, "players": []}


def _hist():
    G = []
    # AAA beats CCC 4 straight early, then loses 2 straight to BBB (unders: totals 200 vs line 220)
    for i, d in enumerate(["2026-11-01", "2026-11-03", "2026-11-05", "2026-11-07", "2026-11-09"]):
        G.append(_g(d, "AAA", "CCC", 110, 100))
    G.append(_g("2026-11-11", "AAA", "BBB", 95, 105))
    G.append(_g("2026-11-13", "BBB", "AAA", 104, 96))
    G.append(_g("2026-11-15", "AAA", "BBB", 99, 101))
    for d in ["2026-11-02", "2026-11-04", "2026-11-06", "2026-11-08", "2026-11-10"]:
        G.append(_g(d, "BBB", "CCC", 100, 90))
    return D.History(G)


def test_streak_and_meetings():
    H = _hist()
    ctx = H.team_context("AAA", "2026-11-20")
    assert ctx["streak"] == -3                                   # lost the last 3, all to BBB
    m = H.meetings("AAA", "BBB", "2026-11-20")
    assert len(m) == 3 and all(e["ov"] == 0 for e in m)         # every meeting stayed under 220


def test_rows_carry_new_features():
    H = _hist()
    r = D.team_row(H, "2026-11-20", "AAA", "BBB", True, -2.0, 220.0)
    assert r["streak"] == -3 and r["lost_last_mtg"] == 1 and r["fav"] == 1
    t = D.total_row(H, "2026-11-20", "AAA", "BBB", -2.0, 220.0)
    assert t["h2h_ou5"] == 0.0


def test_grade_headline():
    H = _hist()
    log = {"2026-11-15": {"x": {"id": "total:h2h_under_run", "mkt": "total", "bet": "under", "team": None, "game": "BBB@AAA"},
                          "y": {"id": "side:revenge", "mkt": "side", "bet": "team", "team": "AAA", "game": "BBB@AAA"}}}
    GT.grade(log, H)
    assert log["2026-11-15"]["x"]["res"] == 1                    # 200 < 220: the under won
    assert log["2026-11-15"]["y"]["res"] == 0                    # AAA -3 lost by 2: did not cover
