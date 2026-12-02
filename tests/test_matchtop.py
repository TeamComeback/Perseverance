"""Matchup top 5 (Dec 2 2026): softest = overs, toughest = unders, every pick -120 or better.
    python -m pytest tests/test_matchtop.py -q"""
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import config, matchtop as M, store

NOW = datetime.datetime(2026, 12, 2, 22, 0, tzinfo=datetime.timezone.utc)
FUT, PAST = "2026-12-03T01:00Z", "2026-12-02T20:00Z"
W = {"all": 0.25, "ast": 0.25, "ra": 0.25, "tpm": 0.25, "pra": 0.25}


def player(pid, shift, stat="ast", n=40, minutes=30, out=False, start=FUT, proj=None, opp="NO", state="pre"):
    return {"pid": pid, "name": f"P{pid}", "team": "AAA", "opp": opp, "role": "PG", "game": "g1", "start": start, "state": state,
            "minutes": minutes, "out": out, "status": "", "dvp": {stat: 3}, "dvpf": {stat: [1 + shift, n]},
            "proj": {stat: [proj if proj is not None else (8.0 if shift > 0 else 4.0), 6, 1.0, 2]}}


def day(*specs):
    """specs: (pid, stat, line, over_dec, under_dec)"""
    return {"props": {f"{p}|{s}": {"pid": p, "name": f"P{p}", "team": "AAA", "opp": "NO", "stat": s, "c": [l, o, u], "o": [l, o, u]}
                      for p, s, l, o, u in specs}}


def run_c(players, dk):
    return M.candidates({"players": {p["pid"]: p for p in players}}, dk, W, {}, NOW)


def test_price_floor_is_minus_120_inclusive():
    assert M.ok_price(1.83) and M.ok_price(1.9) and M.ok_price(2.5)       # -120 (stored as 1.83) and better pass
    assert not M.ok_price(1.80) and not M.ok_price(1.67) and not M.ok_price(None)   # -125 and -150 do not


def test_soft_bets_over_tough_bets_under_at_their_own_price():
    c, _ = run_c([player("1", 0.18), player("2", -0.15)], day(("1", "ast", 6.5, 1.85, 1.95), ("2", "ast", 6.5, 1.95, 1.85)))
    assert [(x["pid"], x["side"], x["dec"]) for x in c["soft"]] == [("1", "Over", 1.85)]
    assert [(x["pid"], x["side"], x["dec"]) for x in c["tough"]] == [("2", "Under", 1.85)]


def test_walks_down_past_bad_prices_and_missing_props():
    ps = [player(str(i), 0.30 - i * 0.02) for i in range(8)]                # strongest first: 0,1,2...
    dk = day(("0", "ast", 6.5, 1.60, 2.3),                                  # -167: skip
             ("1", "ast", 6.5, 1.75, 2.0),                                  # -133: skip
             # 2 has no prop at all: skip
             ("3", "ast", 6.5, 1.83, 2.0),                                  # -120: kept
             ("4", "ast", 6.5, 1.95, 1.9), ("5", "ast", 6.5, 2.1, 1.75),
             ("6", "ast", 6.5, 1.90, 1.95), ("7", "ast", 6.5, 1.91, 1.9))
    c, fun = run_c(ps, dk)
    picks = M.ranked(c["soft"], "soft")[:M.TOP_N]
    assert [x["pid"] for x in picks] == ["3", "4", "5", "6", "7"]
    assert fun["soft"]["price"] == 2 and fun["soft"]["no_prop"] == 1 and fun["soft"]["ok"] == 5


def test_fewer_than_five_is_fine_and_a_minus_150_never_appears():
    ps = [player(str(i), 0.2) for i in range(5)]
    dk = day(*[(str(i), "ast", 6.5, 1.67 if i < 4 else 1.9, 2.2) for i in range(5)])      # four at -150, one fair
    c, _ = run_c(ps, dk)
    picks = M.ranked(c["soft"], "soft")[:M.TOP_N]
    assert [x["pid"] for x in picks] == ["4"] and all(x["dec"] >= 1.83 for x in picks)


def test_rules_matchup_size_sample_minutes_out_tipped_model_side():
    dk = day(*[(str(i), "ast", 6.5, 1.9, 1.9) for i in range(8)])
    ps = [player("0", 0.05),                                    # matchup under 8%
          player("1", 0.2, n=5),                                # too few games behind it
          player("2", 0.2, minutes=15),                         # too few minutes
          player("3", 0.2, out=True),                           # ruled out
          player("4", 0.2, start=PAST),                         # already tipped
          player("5", 0.2, proj=5.0),                           # model says under the line: soft matchup but model disagrees
          player("6", 0.2, state="in"),
          player("7", 0.2)]                                     # the only one that qualifies
    c, fun = run_c(ps, dk)
    assert [x["pid"] for x in c["soft"]] == ["7"] and fun["soft"]["model"] == 1


def test_one_pick_per_player_his_strongest_spot_that_qualifies():
    p = player("1", 0.12, stat="ast")
    p["dvp"]["ra"] = 2; p["dvpf"]["ra"] = [1.25, 40]; p["proj"]["ra"] = [13.0, 10, 1.0, 3]
    dk = day(("1", "ast", 6.5, 1.9, 1.9), ("1", "ra", 12.5, 1.9, 1.9))
    c, _ = run_c([p], dk)
    picks = M.ranked(c["soft"], "soft")
    assert len(picks) == 1 and picks[0]["stat"] == "ra"


def test_old_players_file_without_percent_is_skipped_not_crashed():
    p = player("1", 0.2); del p["dvpf"]
    c, fun = run_c([p], day(("1", "ast", 6.5, 1.9, 1.9)))
    assert c["soft"] == [] and fun["soft"]["spots"] == 0


def test_grading_and_record():
    soft = {"pid": "1", "stat": "ast", "side": "Over", "line": 6.5, "dec": 1.9}
    assert M.grade_pick(soft, 7) == "win" and M.grade_pick(soft, 6) == "loss" and M.grade_pick({**soft, "line": 7}, 7) == "push"
    assert M.grade_pick(soft, None) is None
    hist = {"2026-12-01": {"soft": [{**soft, "result": "win"}, {**soft, "result": "loss"}, {**soft, "result": "push"}]}}
    r = M.record(hist, "soft")
    assert (r["w"], r["l"], r["push"], r["units"]) == (1, 1, 1, -0.1)


def test_nightly_run_locks_at_tip_grades_next_day_and_writes_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "dk").mkdir()
    monkeypatch.setattr(store, "now", lambda: NOW)
    d1 = "2026-12-02"
    ps = {"1": player("1", 0.2, start=FUT), "2": player("2", 0.2, start=PAST)}
    (tmp_path / "players.json").write_text(json.dumps({"date": d1, "players": ps}))
    (tmp_path / "dk" / f"{d1}.json").write_text(json.dumps(day(("1", "ast", 6.5, 1.9, 1.9), ("2", "ast", 6.5, 1.9, 1.9))))
    out = M.run(log=lambda m: None)
    assert [c["pid"] for c in out["soft"]] == ["1"]                        # game 2 had already tipped and was never picked
    assert out["rules"]["price_floor"] == 1.83 and set(out) >= {"soft", "tough", "funnel", "record", "history"}
    # tip-off passes and the line then moves to a bad price: the pick locked before tip must not change or vanish
    monkeypatch.setattr(store, "now", lambda: datetime.datetime(2026, 12, 3, 1, 30, tzinfo=datetime.timezone.utc))
    (tmp_path / "dk" / f"{d1}.json").write_text(json.dumps(day(("1", "ast", 6.5, 1.5, 2.6))))
    out2 = M.run(log=lambda m: None)
    assert [(c["pid"], c["dec"]) for c in out2["soft"]] == [("1", 1.9)]
    # a not-yet-tipped pick that is re-priced worse than -120 before tip is dropped
    monkeypatch.setattr(store, "now", lambda: NOW)
    (tmp_path / "players.json").write_text(json.dumps({"date": d1, "players": {"1": player("1", 0.2, start=FUT)}}))
    st = store.load(M.STATE, {}); st["history"][d1] = {}; store.save(M.STATE, st)
    assert M.run(log=lambda m: None)["soft"] == []
    # next day: the pick is graded from the day file's final stat
    monkeypatch.setattr(store, "now", lambda: NOW + datetime.timedelta(days=1))
    d2 = "2026-12-03"
    (tmp_path / "players.json").write_text(json.dumps({"date": d2, "players": {}}))
    (tmp_path / "dk" / f"{d2}.json").write_text(json.dumps({"props": {}}))
    hist = store.load(M.STATE, {})["history"]
    hist[d1]["soft"] = [{"pid": "1", "stat": "ast", "side": "Over", "line": 6.5, "dec": 1.9, "result": None, "start": FUT}]
    store.save(M.STATE, {"history": hist})
    (tmp_path / "dk" / f"{d1}.json").write_text(json.dumps({"props": {"1|ast": {"actual": 9}}}))
    out3 = M.run(log=lambda m: None)
    assert out3["record"]["soft"]["w"] == 1 and out3["record"]["soft"]["units"] == 0.9
