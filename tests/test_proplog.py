import json

from agent import config, proplog


def test_sim_over_from_histogram_and_deciles():
    sp = {"h": {"reb": {"2": 2, "3": 3, "4": 3, "5": 2}}, "s": {"pts": [10, 4, 6, 7, 8, 10, 11, 12, 14, 16]}}
    assert proplog.sim_over(sp, "reb", 3.5) == 0.5
    p = proplog.sim_over(sp, "pts", 9.5)
    assert 0.4 < p < 0.7
    assert proplog.sim_over(sp, "pts", 1) == 0.95 and proplog.sim_over(sp, "pts", 30) == 0.05


def test_kalshi_interpolation():
    k = {"ladder": [[2.5, 0.8], [4.5, 0.4]]}
    assert proplog.kal_over(k, 4.5) == 0.4 and proplog.kal_over(k, 3.5) == 0.6 and proplog.kal_over(k, 9.5) is None


def test_snap_appends_only_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    day = "2026-12-10"
    (tmp_path / "dk").mkdir()
    pl = {"date": day, "players": {"9": {"game": "g1", "state": "pre", "minutes": 30, "status": "", "proj": {"reb": [5, 5.2, 1.04, 2.1]}}}}
    dk = {"props": {"9|reb": {"o": [4.5, 1.9, 1.9], "o_at": "2026-12-10T01:00:00Z", "c": [4.5, 1.8, 2.0], "pm": 0.55, "cv": 3}}}
    (tmp_path / "players.json").write_text(json.dumps(pl))
    (tmp_path / "dk" / f"{day}.json").write_text(json.dumps(dk))
    assert proplog.snap(log=lambda *_: None) == 1
    rows = json.loads((tmp_path / "proplog" / day / "g1.json").read_text())["props"]["9|reb"]
    assert len(rows) == 2 and rows[0][2] == 1.9 and rows[1][2] == 1.8          # opening line, then now
    assert proplog.snap(log=lambda *_: None) == 0                                 # nothing changed
    dk["props"]["9|reb"]["c"] = [5.5, 1.9, 1.9]
    (tmp_path / "dk" / f"{day}.json").write_text(json.dumps(dk))
    assert proplog.snap(log=lambda *_: None) == 1
    rows = json.loads((tmp_path / "proplog" / day / "g1.json").read_text())["props"]["9|reb"]
    assert len(rows) == 3 and rows[-1][1] == 5.5
