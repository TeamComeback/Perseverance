"""Live calibration gate (Dec 10 2026): spread and total use the calibrated chance on the live screen only while it
beats DraftKings over the last 50 graded games; it switches off and back on by itself.  python -m pytest tests/test_calib_gate.py -q"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import calib as C


def out(spread, total, games=50, w=None, ml=None):
    r = {"spread": {"games": games, "cal": spread[0], "market": spread[1], "sim": 0.71},
         "total": {"games": games, "cal": total[0], "market": total[1], "sim": 0.66}}
    if ml:
        r["ml"] = {"games": games, "cal": ml[0], "market": ml[1], "sim": 0.5758}
    return {"w": w or {"spread": 0.31, "total": 0.36, "ml": 0.68}, "recent": r}


def test_spread_total_and_moneyline_are_gated():
    assert C.LIVE == ("spread", "total", "ml") and C.ROLLBACK_GAMES == 50
    L = C.live_state(None, out((.69, .70), (.69, .70), ml=(.5648, .5649)), "2026-12-14")
    assert L["ml"]["on"] is True and L["ml"]["w"] == 0.68
    L = C.live_state(L, out((.69, .70), (.69, .70), ml=(.5660, .5649)), "2026-12-15")
    assert L["ml"]["on"] is False and L["ml"]["w"] is None and L["ml"]["switches"][-1]["day"] == "2026-12-15"
    assert C.live_state(None, out((.69, .70), (.69, .70)), "d")["ml"]["on"] is False     # no moneyline record yet: raw sim


def test_on_when_calibrated_beats_or_ties_dk_off_when_behind():
    L = C.live_state(None, out((.6934, .6931), (.6794, .6943)), "2026-12-10")
    assert L["spread"]["on"] is False and L["spread"]["w"] is None
    assert L["total"]["on"] is True and L["total"]["w"] == 0.36
    assert C.live_state(None, out((.69, .69), (.70, .69)), "d")["spread"]["on"] is True      # a tie counts as no worse


def test_needs_fifty_games():
    L = C.live_state(None, out((.60, .70), (.60, .70), games=49), "d")
    assert not L["spread"]["on"] and "only 49" in L["spread"]["why"]


def test_switches_off_and_back_on_by_itself_and_logs_it():
    d1 = C.live_state(None, out((.69, .70), (.69, .70)), "2026-12-10")
    d2 = C.live_state(d1, out((.71, .70), (.69, .70)), "2026-12-11")
    assert d2["spread"]["on"] is False and d2["spread"]["switches"][-1] == {"day": "2026-12-11", "on": False, "why": d2["spread"]["why"]}
    assert d2["total"]["since"] == "2026-12-10" and d2["total"]["switches"] == []
    d3 = C.live_state(d2, out((.68, .70), (.69, .70)), "2026-12-12")
    assert d3["spread"]["on"] is True and d3["spread"]["since"] == "2026-12-12" and len(d3["spread"]["switches"]) == 2


def test_blend():
    assert abs(C.apply({"total": 0.4}, "total", 0.7, 0.5) - 0.58) < 1e-12
