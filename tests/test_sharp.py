"""Sharp-book reference (Dec 2 2026).   python -m pytest tests/test_sharp.py -q"""
import datetime, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import config, sharp as S, odds
from agent.sharp import store

NOW = datetime.datetime(2026, 12, 2, 23, 0, tzinfo=datetime.timezone.utc)
EV = {"id": "x", "home_team": "Detroit Pistons", "away_team": "Memphis Grizzlies", "commence_time": "2026-12-03T00:00:00Z"}


def book(key, ml, sp, tot):
    return {"key": key, "markets": [
        {"key": "h2h", "outcomes": [{"name": EV["home_team"], "price": ml[0]}, {"name": EV["away_team"], "price": ml[1]}]},
        {"key": "spreads", "outcomes": [{"name": EV["home_team"], "price": sp[1], "point": sp[0]}, {"name": EV["away_team"], "price": sp[2], "point": -sp[0]}]},
        {"key": "totals", "outcomes": [{"name": "Over", "price": tot[1], "point": tot[0]}, {"name": "Under", "price": tot[2], "point": tot[0]}]}]}


def test_books_never_bettable_and_never_mixed():
    assert not set(config.SHARP_BOOKS) & set(config.ALLOWED_BOOKS)
    d = odds.only_sharp([{"bookmakers": [{"key": "pinnacle"}, {"key": "draftkings"}, {"key": "circasports"}]}])
    assert [b["key"] for b in d[0]["bookmakers"]] == ["pinnacle", "circasports"]
    assert len(config.SHARP_BOOKS) <= 10


def test_no_vig_and_fair_lines():
    assert abs(S.no_vig(1.91, 1.91) - 0.5) < 1e-9
    b = S.parse_book(EV, book("pinnacle", (1.4, 3.1), (-7.5, 1.80, 2.05), (216.5, 1.95, 1.90)))
    assert b["sp"] == -7.5 and b["sp_p"] > 0.5                   # priced to the home side: the real line is bigger than -7.5
    assert S.fair_sp(b) < -7.5
    assert S.fair_tot(b) < 216.5                                 # under is the shorter price: sharps lean under


def test_consensus_weights_and_flags():
    cir = S.parse_book(EV, book("circasports", (1.38, 3.2), (-8.5, 1.91, 1.91), (214.5, 1.91, 1.91)))
    low = S.parse_book(EV, book("lowvig", (1.38, 3.2), (-7.5, 1.91, 1.91), (216.5, 1.91, 1.91)))
    c = S.consensus({"circasports": cir, "lowvig": low})
    assert c["sp"] == -8.25 and c["tot"] == 215.0 and c["n"] == 2          # circa weighs 3, lowvig 1
    dk = S.parse_book(EV, book("draftkings", (1.38, 3.2), (-7.5, 1.91, 1.91), (217.5, 1.91, 1.91)))
    d = S.compare(c, dk)
    assert d["sp"] == -0.75 and d["tot"] == -2.5
    f = S.flags(d, "DET", "MEM")
    assert [x["mkt"] for x in f] == ["total"] and f[0]["side"] == "Under"   # 0.75 pts on the spread is under the flag line


def test_sharp_ev_at_dk():
    ev = S.sharp_ev_at_dk({"win": 0.75}, [{"name": "A", "price": 1.40}, {"name": "B", "price": 3.2}], "A", "B")
    assert ev == {"home": 0.05, "away": -0.2}


def test_schedule_due():
    t = lambda m: NOW + datetime.timedelta(minutes=m)
    ts = lambda m: store.iso(t(m))
    pre_soon = [{"start": t(40), "state": "pre"}]
    assert S.due(NOW, ts(-5), pre_soon) is None and S.due(NOW, ts(-13), pre_soon) == "close"
    assert S.due(NOW, ts(-30), [{"start": t(-60), "state": "in"}]) == "live" and S.due(NOW, ts(-10), [{"start": t(-60), "state": "in"}]) is None
    assert S.due(NOW, ts(-60), [{"start": t(300), "state": "pre"}]) is None and S.due(NOW, ts(-200), [{"start": t(300), "state": "pre"}]) == "pre"
    assert S.due(NOW, None, [{"start": t(-600), "state": "post"}]) is None


def test_ledger_stops_at_its_own_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    b = odds.Budget()
    b.b["remaining"] = 15000
    b.start_run(job="sharp")
    assert b.allowance <= config.SHARP_DAILY and b.can(3)
    b.sh_day_before = config.SHARP_DAILY - 2
    assert not b.can(3) and b.can(1)


def test_snapshot_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "dk").mkdir()
    store.save("dk/2026-12-02.json", {"games": {"g1": {"home": "DET", "away": "MEM", "home_name": "Detroit Pistons", "away_name": "Memphis Grizzlies"}}})
    store.save("board.json", {"events": [{"id": "x", "sport": "basketball_nba", "dk": {
        "h2h": [{"name": EV["home_team"], "price": 1.38}, {"name": EV["away_team"], "price": 3.2}],
        "spreads": [{"name": EV["home_team"], "price": 1.91, "point": -7.5}, {"name": EV["away_team"], "price": 1.91, "point": 7.5}],
        "totals": [{"name": "Over", "price": 1.91, "point": 217.5}, {"name": "Under", "price": 1.91, "point": 217.5}]}}]})
    ev = dict(EV, bookmakers=[book("circasports", (1.36, 3.3), (-8.5, 1.91, 1.91), (214.5, 1.91, 1.91)),
                              book("pinnacle", (1.36, 3.3), (-8.5, 1.91, 1.91), (214.5, 1.91, 1.91))])
    rows = S.snapshot_games([ev], "2026-12-02", NOW)
    f = S.record("2026-12-02", rows, NOW)
    g = f["games"]["g1"]
    assert g["close"]["cons"]["n"] == 2 and g["pre"] and {x["mkt"] for x in g["flags"]} == {"spread", "total"}
    v = S.view("2026-12-02", f)
    assert v["games"]["g1"]["vs_dk"]["tot"] == -3.0 and v["games"]["g1"]["ev"]["home"] == -0.023
    later = NOW + datetime.timedelta(hours=2)
    S.record("2026-12-02", S.snapshot_games([ev], "2026-12-02", later), later)
    assert len(S.view("2026-12-02", store.load("sharp/2026-12-02.json", {}))["games"]["g1"]["books"]) == 2
