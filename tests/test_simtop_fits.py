"""Sim top 5, ATS home/away and Edge Lab fits (Dec 1 2026).   python -m pytest tests/test_simtop_fits.py -q"""
import datetime, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import edgelab as E, simtop as S

NOW = datetime.datetime(2026, 12, 1, 22, 0, tzinfo=datetime.timezone.utc)
W = {"all": 0.25, **{k: 0.25 for k in S.STATS}}


def sims(start="2026-12-02T01:00Z"):
    # a player whose sim lands on 6 or 7 assists half and half; DK line 4.5
    return {"date": "2026-12-01", "games": {"g1": {"start": start, "players": {
        "1": {"name": "A One", "team": "AAA", "min": 30, "s": {"ast": [6.5]}, "h": {"ast": {"6": 500, "7": 500}}},
        "2": {"name": "B Two", "team": "AAA", "min": 10, "s": {"ast": [6.5]}, "h": {"ast": {"6": 500, "7": 500}}},      # too few minutes
        "3": {"name": "C Three", "team": "AAA", "min": 30, "s": {"tpm": [0.1]}, "h": {"tpm": {"0": 900, "1": 100}}}}}}}


def dk(price_over=1.9, price_under=1.9):
    p = lambda pid, st, line, a, b: {"pid": pid, "name": f"P{pid}", "team": "AAA", "opp": "BBB", "espn_id": "g1", "stat": st, "o": [line, a, b], "c": [line, a, b]}
    return {"props": {"1|ast": p("1", "ast", 4.5, price_over, price_under), "2|ast": p("2", "ast", 4.5, 1.9, 1.9),
                      "3|tpm": p("3", "tpm", 0.5, 14.0, 1.02)}}


def test_split_and_pushes():
    assert S.split({"4": 10, "5": 10, "6": 30}, 5) == (0.6, 0.2, 0.2)


def test_top5_filters_price_minutes_and_longshots():
    c, rows = S.candidates(sims(), dk(), W, NOW)
    assert {x["pid"] for x in c} == {"1"}                                        # C Three is a +1300 longshot, B Two plays 10 minutes
    top = S.top(c)[0]
    assert top["side"] == "Over" and top["sim"] == 1.0 and top["cal"] < top["sim"]       # the calibrated chance is pulled toward the market
    c2, _ = S.candidates(sims(), dk(price_over=1.6, price_under=2.3), W, NOW)           # over at -167 fails the -130 floor
    assert all(x["side"] == "Under" for x in c2)


def test_started_games_are_skipped_and_log_rows_written():
    c, rows = S.candidates(sims(start="2026-12-01T20:00Z"), dk(), W, NOW)
    assert c == [] and rows == {}
    c, rows = S.candidates(sims(), dk(), W, NOW)
    assert rows["1|ast"][:4] == ["1|ast", 1.0, 0.5, 4.5]


def test_weight_is_a_prior_until_there_is_data_then_learned():
    assert S.fit([])["source"] == "prior"
    # the sim says 80% over but only half go over: the learned weight on the sim should be near zero
    import random
    rnd = random.Random(1)
    rows = [[f"{i}|pts", 0.8, 0.5, 10.5, int(rnd.random() < 0.5)] for i in range(S.FIT_MIN + 200)]
    w = S.fit(rows)
    assert w["source"] == "fit" and w["all"] <= 0.15


def test_record_counts_wins_and_units():
    h = {"d1": {"picks": [{"dec": 2.0, "sim": .6, "cal": .55, "result": "win"}, {"dec": 2.0, "sim": .6, "cal": .55, "result": "loss"},
                          {"dec": 2.0, "sim": .6, "cal": .55, "result": "push"}, {"dec": 2.0, "sim": .6, "cal": .55, "result": None}]}}
    r = S.record(h)
    assert (r["w"], r["l"], r["push"], r["units"]) == (1, 1, 1, 0.0)


def test_grade_pick():
    c = {"line": 4.5, "side": "Over"}
    assert S.grade_pick(c, 5) == "win" and S.grade_pick(c, 4) == "loss" and S.grade_pick({"line": 5, "side": "Over"}, 5) == "push" and S.grade_pick(c, None) is None


def test_edgelab_fits_respect_price_floor_and_rule_quality(monkeypatch):
    H = {"r_over": {"side": "over", "mode": "open", "label": "Over rule", "atoms": ["a"], "fam": "x", "why": ""},
         "r_lose": {"side": "under", "mode": "open", "label": "Losing rule", "atoms": ["a"], "fam": "x", "why": ""}}
    res = {"r_over": {"stage": 0, "n": 50, "z": 2.0, "hit": .56, "roi": .05, "dead": False},
           "r_lose": {"stage": 0, "n": 50, "z": -2.0, "hit": .4, "roi": -.2, "dead": False}}
    row = lambda odds: {"day": "2026-12-01", "key": "1|pts", "name": "A", "team": "AAA", "opp": "BBB", "actual": None, "o": [20.5, odds, 1.9], "c": [20.5, odds, 1.9]}
    monkeypatch.setattr(E, "fires", lambda h, r: True)             # every rule fires: this test is about the filters
    f = E.fits_today([row(1.9)], H, res, "2026-12-01")
    assert [g["side"] for g in f["edge"]] == ["over"] and f["edge"][0]["top_z"] == 2.0 and f["edge_ahead"] == 1       # the losing rule is dropped
    assert E.fits_today([row(1.6)], H, res, "2026-12-01")["edge"] == []                                         # -167 over fails the -130 floor
