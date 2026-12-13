"""The game behind the game: spot detection on hand-built schedules."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from agent import spots


def g(d, home, opp="X", mar=5, ot=False, season=2027):
    return {"d": d, "home": home, "opp": opp, "mar": mar, "ot": ot, "season": season}


def keys(*a, **k):
    return [x for x, _ in spots.team_spots(*a, **k)]


def test_last_leg_and_homecoming():
    prev = [g("2026-12-01", True), g("2026-12-03", False), g("2026-12-05", False), g("2026-12-07", False)]
    k = keys("BOS", prev, [("2026-12-11", True, "NY")], "2026-12-09", False, "MIA", {})
    assert "last_leg" in k and "long_trip" not in k
    k2 = keys("BOS", prev + [g("2026-12-09", False)], [], "2026-12-11", True, "NY", {})
    assert "homecoming" in k2


def test_lookahead_b2b_and_letdown():
    st = {t: (20, 25) for t in ("OKC", "DEN", "BOS", "CLE", "NY")}
    st.update({t: (5, 25) for t in ("MIA", "CHA", "WSH")})
    prev = [g("2026-12-0%d" % i, True, "CHA", -3) for i in range(1, 9)] + [g("2026-12-09", True, "OKC", 6)]
    k = keys("MIA", prev, [("2026-12-12", False, "DEN")], "2026-12-10", True, "WSH", st)
    assert "lookahead" in k and "letdown" in k and "b2b" in k and "b2b_tomorrow" not in k
    k2 = keys("MIA", prev, [("2026-12-11", False, "CHA")], "2026-12-10", True, "WSH", st)
    assert "b2b_tomorrow" in k2 and "lookahead" not in k2


def test_streaks_revenge_rest_edge():
    prev = [g("2026-11-%02d" % (i + 1), True, "X", -4) for i in range(5)]
    k = keys("UTAH", prev, [], "2026-11-10", True, "LAL", {}, opp_rest=0, last_meet=-22)
    assert "lose_streak" in k and "revenge" in k and "rest_edge" in k and "rested" in k


def test_every_key_has_two_readings_and_a_direction():
    for k, t in spots.TEXT.items():
        assert len(t) == 3 and t[1] and t[2]
        assert k in spots.READ1
