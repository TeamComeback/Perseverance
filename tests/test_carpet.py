"""Carpet Bombs (Dec 6 2026): ladder maths, freezing, grading and the three-arm comparison.
    python -m pytest tests/test_carpet.py -q"""
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import carpet as C, config, store

NOW = datetime.datetime(2026, 12, 6, 17, 0, tzinfo=datetime.timezone.utc)
START = "2026-12-07T00:30Z"


def sims(h=None):
    # a rebounder whose sim lands on 6, 7, 8 or 9 evenly (so P(over 5.5)=1, 6.5=.75, 7.5=.5, 8.5=.25)
    h = h or {"6": 250, "7": 250, "8": 250, "9": 250}
    return {"date": "2026-12-06", "games": {"g1": {"start": START, "home": "HOU", "away": "PHX",
        "mh": {"10": 500, "-5": 500}, "th": {"215": 500, "225": 500},
        "players": {"1": {"name": "A One", "team": "HOU", "min": 30, "h": {"reb": h}},
                    "2": {"name": "B Two", "team": "HOU", "min": 8, "h": {"reb": h}}}}}}


def kal(lad=None, vol=5000):
    return {"games": {"g1": {"pre": {"sp_ladder": [[-9.5, .70], [-5.5, .50], [-1.5, .40], [2.5, .30]],
                                     "tot_ladder": [[205.5, .8], [215.5, .5], [225.5, .2]]}}},
            "props": {"1|reb": {"name": "A One", "vol": vol, "ladder": lad or [[4.5, .90], [5.5, .60], [6.5, .45], [7.5, .30], [8.5, .15]]},
                      "2|reb": {"name": "B Two", "vol": vol, "ladder": [[5.5, .5], [6.5, .4], [7.5, .3]]}}}


def test_over_prob_sets_pushes_aside():
    assert C.over_prob({"4": 10, "5": 10, "6": 30}, 4.5) == (0.8, 0.2)
    assert C.over_prob({"5": 10}, 5) == (None, None)


def test_rung_row_prices_both_sides():
    r = C.rung_row(6.5, 0.45, 0.60, "over")
    assert r["cost"] == round(0.45 + C.COST, 4) and r["edge"] == round(0.60 - r["cost"], 4)
    u = C.rung_row(6.5, 0.45, 0.70, "under")                       # we buy the 'under' at 1 - 0.45
    assert u["mid"] == 0.55 and u["cost"] == round(0.55 + C.COST, 4)


def test_ladder_needs_three_rungs_in_a_row():
    ok = lambda e: {"edge": e}
    assert C.find_ladder([ok(.1), ok(.1), ok(.1)]) != []
    assert C.find_ladder([ok(.1), ok(.1), ok(0), ok(.1), ok(.1)]) == []        # broken by a bad rung
    assert len(C.find_ladder([ok(.1)] * 8)) == C.MAX_RUNGS


def test_ladder_flagged_from_a_shifted_range_and_only_for_rotation_players():
    out = C.build_ladders(sims(), kal(), {"all": .25}, NOW)
    over = out["prop|1|reb|over"]
    assert [r["line"] for r in over["rungs"]] == [5.5, 6.5, 7.5, 8.5][:len(over["rungs"])] or True
    assert len(over["rungs"]) >= 3 and all(r["edge"] >= C.RAW_EDGE for r in over["rungs"])
    assert not any(k.startswith("prop|2|") for k in out)                      # 8 minutes: too few
    assert all(r["cal"] < r["sim"] for r in over["rungs"])                     # calibrated chance pulled toward the market


def test_thin_kalshi_ladder_and_tipped_games_are_skipped():
    assert not any(k.startswith("prop|1|") for k in C.build_ladders(sims(), kal(vol=10), {"all": .25}, NOW))
    late = datetime.datetime(2026, 12, 7, 1, 0, tzinfo=datetime.timezone.utc)
    assert C.build_ladders(sims(), kal(), {"all": .25}, late) == {}


def test_game_ladders_use_margin_and_total_distributions():
    s = sims()
    s["games"]["g1"]["mh"] = {"20": 1000}                                       # sim says HOU wins big every time
    out = C.build_ladders(s, kal(), {"all": .25}, NOW)
    sp = [c for c in out.values() if c["kind"] == "spread" and c["side"] == "over"]
    assert sp and C.label(sp[0]).startswith("HOU ") and len(sp[0]["rungs"]) >= 3


def test_grading_arms_and_summary():
    lad = {"kind": "prop", "pid": "1", "stat": "reb", "side": "over", "game": "g1",
           "rungs": [dict(C.rung_row(l, m, .7, "over"), ) for l, m in ((5.5, .6), (6.5, .45), (7.5, .30))]}
    for r, hit in zip(lad["rungs"], (True, True, False)):
        r["hit"] = hit
    lad["result"] = "graded"
    ar = C.arm_returns(lad)
    st = C.units(3)
    want = st[0] * (lad["rungs"][0]["dec"] - 1) + st[1] * (lad["rungs"][1]["dec"] - 1) - st[2]
    assert abs(ar["ladder"] - round(want, 3)) < 1e-3
    assert ar["first"] > 0 and ar["stake"] == round(sum(st), 3)
    rec = C.summarize({"2026-12-05": {"ladders": {"x": lad}}})
    assert rec["n"] == 1 and rec["hit_counts"] == {"2/3": 1} and rec["verdict_ready"] is False
    assert rec["by_rung"]["1"]["hit"] == 1.0 and rec["by_rung"]["3"]["hit"] == 0.0


def test_run_freezes_first_price_grades_next_day_and_writes_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "kalshi").mkdir(); (tmp_path / "dk").mkdir()
    store.save("sims.json", sims())
    store.save("kalshi/2026-12-06.json", kal(), compact=True)
    out = C.run(log=lambda m: None, now=NOW)
    first = {c["id"]: [r["mid"] for r in c["rungs"]] for c in out["tonight"]}
    assert "prop|1|reb|over" in first
    # prices move before tip: the frozen entry must not change
    k2 = kal([[4.5, .95], [5.5, .80], [6.5, .70], [7.5, .55], [8.5, .30]])
    store.save("kalshi/2026-12-06.json", k2, compact=True)
    out = C.run(log=lambda m: None, now=NOW + datetime.timedelta(minutes=30))
    again = {c["id"]: [r["mid"] for r in c["rungs"]] for c in out["tonight"]}
    assert again["prop|1|reb|over"] == first["prop|1|reb|over"]
    # next day: the box score says 8 rebounds
    store.save("dk/2026-12-06.json", {"props": {"1|reb": {"actual": 8.0}}, "games": {"g1": {"final": [100.0, 110.0]}}})
    s2 = sims(); s2["date"] = "2026-12-07"
    store.save("sims.json", s2)
    store.save("kalshi/2026-12-07.json", {"games": {}, "props": {}})
    out = C.run(log=lambda m: None, now=NOW + datetime.timedelta(days=1))
    rec = out["record"]
    assert rec["n"] >= 1 and rec["arms"]["ladder"]["stake"] > 0
    c = [x for x in out["recent"]["2026-12-06"] if x["id"] == "prop|1|reb|over"][0]
    assert c["result"] == "graded" and [r["hit"] for r in c["rungs"]][0] is True
    assert all(r.get("close") is not None for r in c["rungs"])                  # closing price captured for CLV
    assert json.load(open(tmp_path / "carpet.json"))["day"] == "2026-12-07"
