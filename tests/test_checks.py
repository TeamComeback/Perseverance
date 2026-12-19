import json

from agent import checks, research, store


def _minutes(tmp_path, monkeypatch, games, players):
    today = research.et_today().isoformat()
    monkeypatch.setattr(checks, "DATA", tmp_path)
    (tmp_path / "players.json").write_text(json.dumps(
        {"date": today, "updated": store.iso(store.now()), "games": games, "players": players}))
    res = checks.run(log=lambda *a: None)
    return next(c for c in res["checks"] if c["name"].startswith("Team minutes"))


def test_minutes_ok_once_every_game_has_tipped(tmp_path, monkeypatch):
    c = _minutes(tmp_path, monkeypatch, [{"espn_id": "1", "home": "BOS", "away": "NYK", "state": "post"}],
                 {"a": {"team": "BOS", "minutes": 30, "state": "post"}})
    assert c["status"] == "ok"


def test_minutes_warn_when_a_game_to_tip_has_none(tmp_path, monkeypatch):
    c = _minutes(tmp_path, monkeypatch, [{"espn_id": "1", "home": "BOS", "away": "NYK", "state": "pre"}], {})
    assert c["status"] == "warn" and "no projected minutes" in c["detail"]


def test_minutes_count_a_questionable_player_like_the_model_does(tmp_path, monkeypatch):
    players = {str(i): {"team": "PHI", "minutes": 26, "pplay": 1.0, "state": "pre"} for i in range(8)}
    players["q"] = {"team": "PHI", "minutes": 26, "pplay": 0.0, "state": "pre"}
    c = _minutes(tmp_path, monkeypatch, [{"espn_id": "1", "home": "PHI", "away": "DAL", "state": "pre"}], players)
    assert c["status"] == "ok"      # 208 + 0.3 x 26 = 216, not 208


def test_minutes_include_the_end_of_the_bench(tmp_path, monkeypatch):
    players = {str(i): {"team": "POR", "minutes": 26.5, "pplay": 1.0, "state": "pre"} for i in range(8)}
    today = research.et_today().isoformat()
    monkeypatch.setattr(checks, "DATA", tmp_path)
    (tmp_path / "players.json").write_text(json.dumps(
        {"date": today, "updated": store.iso(store.now()), "bench_min": {"POR": 24.0},
         "games": [{"espn_id": "1", "home": "POR", "away": "IND", "state": "pre"}], "players": players}))
    res = checks.run(log=lambda *a: None)
    assert next(c for c in res["checks"] if c["name"].startswith("Team minutes"))["status"] == "ok"   # 212 + 24
