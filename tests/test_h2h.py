"""Head to head history (Dec 6 2026).   python -m pytest tests/test_h2h.py -q"""
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from agent import config, h2h, store

NOW = datetime.datetime(2026, 12, 6, 12, 0, tzinfo=datetime.timezone.utc)


def game(eid, d, home, away, hs, as_, st=2, line=None, players=None):
    g = {"d": d, "st": st, "teams": {home: {"home": True, "score": hs}, away: {"home": False, "score": as_}}, "players": players or []}
    if line is not None:
        g["line"] = {"spread": line[0], "total": line[1]}
    return eid, g


@pytest.fixture
def env(tmp_path, monkeypatch):
    data, logs = tmp_path / "data", tmp_path / "nba"
    (data / "dk").mkdir(parents=True); logs.mkdir()
    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(h2h, "LOGS", logs)
    monkeypatch.setattr(h2h, "_ask", lambda eid: None)          # no network in tests
    return data, logs


def write(logs, games, name="games-2027.json"):
    (logs / name).write_text(json.dumps({"games": dict(games)}))


def test_season_label():
    assert h2h.season_of("2026-12-05") == "26-27" and h2h.season_of("2026-03-01") == "25-26" and h2h.season_of("2026-10-15") == "26-27"


def test_preseason_is_not_a_meeting_and_pairs_are_sorted(env):
    data, logs = env
    write(logs, [game("1", "2026-10-20", "BOS", "NY", 100, 99, st=1), game("2", "2026-11-01", "NY", "BOS", 110, 100, line=(-3.5, 215)),
                 game("3", "2026-11-20", "BOS", "NY", 90, 95, line=(-2.0, 200))])
    d = h2h.build(log=lambda *a: None, now=NOW)
    assert list(d["pairs"]) == ["BOS|NY"] and len(d["pairs"]["BOS|NY"]) == 2
    r = d["pairs"]["BOS|NY"][0]
    assert r[1:5] == ["NY", "BOS", 110, 100] and r[6] == -3.5 and r[8] == 215


def test_cover_sign_and_push():
    assert h2h._cover(110, 100, -3.5) == 6.5 and h2h._cover(100, 110, -3.5) == -13.5 and h2h._cover(105, 100, -5) == 0 and h2h._cover(1, 2, None) is None


def test_espn_open_close_beats_the_single_line(env, monkeypatch):
    data, logs = env
    write(logs, [game("2", "2026-11-01", "NY", "BOS", 110, 100, line=(-3.5, 215))])
    monkeypatch.setattr(h2h, "_ask", lambda eid: [-2.5, -3.5, 214, 215.5])
    d = h2h.build(log=lambda *a: None, now=NOW)
    r = d["pairs"]["BOS|NY"][0]
    assert r[5:9] == [-2.5, -3.5, 214, 215.5] and json.loads((data / "h2h_lines.json").read_text())["2"] == [-2.5, -3.5, 214, 215.5]


def test_games_espn_has_nothing_for_are_asked_once(env, monkeypatch):
    data, logs = env
    calls = []
    monkeypatch.setattr(h2h, "_ask", lambda eid: calls.append(eid))
    write(logs, [game("2", "2026-01-01", "NY", "BOS", 110, 100)])
    h2h.build(log=lambda *a: None, now=NOW)
    h2h.build(log=lambda *a: None, now=NOW)
    assert calls == ["2"]


def test_key_player_missing_flag(env):
    data, logs = env
    star = lambda played: [["p1", "Star", "NY", "F", 34.0] + [0] * 9] if played else []
    others = [["p2", "Role", "NY", "G", 30.0] + [0] * 9]
    gs = [game(str(i), f"2026-11-{i + 1:02d}", "NY", "BOS", 100, 90, players=star(True) + others) for i in range(9)]
    gs.append(game("99", "2026-11-05", "NY", "BOS", 101, 90, players=others))
    write(logs, gs)
    d = h2h.build(log=lambda *a: None, now=NOW)
    rows = {(r[0], r[3]): r for r in d["pairs"]["BOS|NY"]}
    assert rows[("2026-11-05", 101)][10] == {"NY": ["Star"]} and rows[("2026-11-05", 100)][10] == {}


def test_signal_needs_enough_games_and_is_honest_when_empty(env):
    data, logs = env
    write(logs, [game("1", "2026-11-01", "NY", "BOS", 110, 100, line=(-3.5, 215))])
    d = h2h.build(log=lambda *a: None, now=NOW)
    assert d["signal"]["spread"]["corr"] is None and "too few" in d["signal"]["spread"]["verdict"]


def test_signal_uses_only_earlier_meetings():
    rows = [["2026-11-0%d" % i, "NY", "BOS", 110, 100, None, -3.0, None, 210.0, 0, {}] for i in range(1, 6)]
    pairs = {"BOS|NY": rows}
    # 5 meetings: games 4 and 5 have 3+ prior lined meetings, so only two are scored (never the game itself)
    s = h2h.signal(pairs)
    assert s["spread"]["n"] == 2 and s["spread"]["corr"] is None


def test_lopsided_lists_a_one_sided_pair_and_counts_what_it_tested():
    rows = [["2026-11-%02d" % i, "NY", "BOS", 110, 100, -3.0, -3.0, 215.0, 215.0, 0, {}] for i in range(1, 8)]      # NY covers all 7
    lo = h2h.lopsided({"BOS|NY": rows}, NOW)
    assert lo["pairs_tested"] == 1 and lo["flagged"] == 1 and lo["list"][0]["a_cover"] == 0 and lo["list"][0]["b_cover"] == 7
    assert lo["list"][0]["z"] < -1.5
