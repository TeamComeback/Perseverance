"""Game-script price and favorite-trailing record (Dec 2 2026).   python -m pytest tests/test_script.py -q"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import config, dk, script, store


def test_tip_off_matches_the_close_and_time_shrinks_the_edge():
    close = {"sp": -8.5, "tot": 220}
    f0 = script.fair(close, 0, 0, 1, 720, sp=-8.5, tot=220)
    assert 0.74 < f0["win"] < 0.78 and abs(f0["cover"] - 0.5) < 0.02 and abs(f0["over"] - 0.5) < 0.02
    # the same 3-point deficit hurts a 4.5-point favorite more late than early
    c2 = {"sp": -4.5, "tot": 220}
    early = script.fair(c2, 30, 27, 1, 300)["win"]
    late = script.fair(c2, 80, 77, 3, 100)["win"]
    assert early > late
    assert script.fair(c2, 60, 60, 5, 100) is None and script.fair(None, 1, 1, 2, 100) is None and script.fair(c2, 1, 1, 4, 5) is None


def test_halftime_down_three_with_a_small_favorite_is_about_even():
    r = script.fair({"sp": 4.5, "tot": 220}, 53, 56, 2, 0)      # MIL home +4.5 at close, NY (away) up 3 at half
    assert abs(r["win"] - 0.535) < 0.02                         # home MIL up 3 with a +4.5 close: about even, NY 46%


def test_fav_record_counts_once_per_spot(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / dk.DIR).mkdir()
    snap = lambda ts, sc: {"ts": ts, "period": 3, "clock": 400, "detail": "6:40 - 3rd", "score": sc,
                           "line": {"sp": 2.5, "sp_h": 1.9, "sp_a": 1.9, "ml_h": 2.0, "ml_a": 1.8},
                           "res": {"spread_away": "won", "spread_home": "lost", "ml_away": "won", "ml_home": "lost"}}
    G = {"home": "MIL", "away": "NY", "final": [110, 100], "close": {"sp": 5.5, "tot": 220},
         "live": [snap("a", [60, 63]), snap("b", [61, 64]), snap("c", [70, 60])]}   # NY (away fav) down 3, down 3, up 10
    store.save(f"{dk.DIR}/2026-12-02.json", {"games": {"1": G}})
    r = dk.fav_record()
    assert r["q3|ml"]["n"] == 1 and r["q3|ml"]["w"] == 1 and r["q3|spread"]["n"] == 1
    G["close"]["sp"] = 2.0                                                              # not a real favorite: ignored
    store.save(f"{dk.DIR}/2026-12-02.json", {"games": {"1": G}})
    assert dk.fav_record() == {}
