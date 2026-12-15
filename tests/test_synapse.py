from datetime import datetime, timezone

from agent import config, synapse
from agent import research


def test_scoreboard_grades_shadow_vs_live():
    rows = [{"kind": "opp_def", "base": 10, "shadow": 11, "actual": 12}, {"kind": "opp_def", "base": 10, "shadow": 9, "actual": 12},
            {"kind": "stl", "base": 1, "shadow": 1, "actual": 2, "line": 1.5, "p_model": 0.6, "p_mkt": 0.5, "best_over": 2.1,
             "best_under": 1.8}]
    sb = synapse.scoreboard({"days": {"2026-12-10": {"rows": rows}}})
    assert sb["opp_def"]["moved"] == 2 and sb["opp_def"]["right_way"] == 0.5
    assert sb["stl"]["lines"] == 1 and sb["stl"]["paper_bets"] == 1 and sb["stl"]["paper_won"] == 1
    assert sb["stl"]["verdict"].startswith("collecting")


def test_thin_other_only_after_split_and_never_nba_or_closing():
    odd = datetime(2026, 12, 18, 15, 20, tzinfo=timezone.utc)           # slot 61: odd
    assert config.thin_other("icehockey_nhl", now=odd)
    assert not config.thin_other("basketball_nba", now=odd)
    assert not config.thin_other("icehockey_nhl", essential=True, now=odd)
    assert not config.thin_other("icehockey_nhl", now=datetime(2026, 12, 12, 15, 20, tzinfo=timezone.utc))
    assert not config.thin_other("icehockey_nhl", now=datetime(2026, 12, 18, 15, 5, tzinfo=timezone.utc))


def test_neutral_site_drops_home_court():
    class M:
        teams = {"A": {"ortg": 110, "drtg": 110, "pace": 100}, "B": {"ortg": 110, "drtg": 110, "pace": 100}}
    assert research.team_projection(M, "A", "B")["spread_home"] < 0
    assert research.team_projection(M, "A", "B", neutral=True)["spread_home"] == 0


def test_links_must_survive_the_multiple_testing_correction():
    import random
    random.seed(1)
    rows = []
    for i in range(400):                                   # a real link: shadow closer most of the time
        y = 10 + random.gauss(0, 3)
        rows.append({"kind": "opp_def", "base": 10, "shadow": 10 + (y - 10) * 0.3, "actual": y})
    for i in range(400):                                   # noise: shadow moves at random
        y = 10 + random.gauss(0, 3)
        rows.append({"kind": "refs_ft", "base": 10, "shadow": 10 + random.choice((-0.5, 0.5)), "actual": y})
    sb = synapse.scoreboard({"days": {"d": {"rows": rows}}})
    assert sb["opp_def"]["fdr_pass"] and sb["opp_def"]["verdict"] == "helps"
    assert not sb["refs_ft"]["fdr_pass"] and sb["refs_ft"]["verdict"] != "helps"


def test_outlier_study_buckets():
    from agent import studies
    mk = lambda gain, st, price, cp: {"status": st, "stake": 5, "profit": 5 * (price - 1) if st == "won" else -5,
        "legs": [{"sport": "basketball_nba", "price": price, "close_p": cp, "shop": {"gain": gain, "n": 6}}]}
    bets = [mk(0.01, "lost", 1.9, 0.5)] * 5 + [mk(0.12, "won", 2.2, 0.5)] * 40
    o = studies.outlier(bets)
    big = [r for r in o["rows"] if r["bucket"].startswith("over")][0]
    assert big["bets"] == 40 and big["clv_avg"] == 0.1 and big["beat_close"] == 1.0 and "look real" in o["read"]


def test_timing_study(tmp_path):
    import json as J
    from agent import studies
    (tmp_path / "dkh").mkdir(); (tmp_path / "dk").mkdir()
    hist, props = {}, {}
    for i in range(40):
        k = f"{i}|pts"
        hist[k] = [["2026-12-12T05:00:00Z", 20.5, 1.9, 1.9], ["2026-12-12T15:00:00Z", 20.5, 1.95, 1.85]]
        props[k] = {"espn_id": "g", "stat": "pts", "actual": 22, "c": [20.5, 1.8, 2.0]}
    (tmp_path / "dkh" / "2026-12-12.json").write_text(J.dumps({"props": hist}))
    (tmp_path / "dk" / "2026-12-12.json").write_text(J.dumps({"games": {"g": {"start": "2026-12-13T00:00Z"}}, "props": props}))
    t = studies.timing(str(tmp_path))
    m = [r for r in t["rows"] if r["slot"] == "morning"][0]
    assert t["days"] == 1 and m["props"] == 40 and m["moved"] == 0 and m["over_vs_close"] > 0 and m["over_real"] == 0.95


def test_national_flag_ignores_nba_tv_alone():
    assert synapse._national(["ESPN"]) and synapse._national(["NBA TV", "Prime Video"])
    assert not synapse._national(["NBA TV"]) and not synapse._national([])


def test_game_quality_flag_needs_both_teams_in_top_half():
    class M:
        teams = {t: {"ortg": 100 + i, "drtg": 100, "pace": 100} for i, t in enumerate("ABCDEFGHIJKL")}
    rank = synapse._net_rank(M)
    assert rank["L"] == 1 and rank["A"] == 12
    assert synapse._both_top_half(rank, "L", "K")
    assert not synapse._both_top_half(rank, "L", "A")
    assert not synapse._both_top_half({}, "L", "K")
