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
