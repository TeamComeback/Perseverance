"""Slip inbox (Dec 14 2026). python -m pytest tests/test_slips.py -q"""
from datetime import date

from agent import slips, store


def _games(d):
    return [{"id": "401910106", "start": "2026-12-15T00:00Z", "home": "ORL", "away": "PHI", "home_name": "Orlando Magic",
             "away_name": "Philadelphia 76ers", "teams": {"ORL", "PHI"}},
            {"id": "401910111", "start": "2026-12-15T01:30Z", "home": "HOU", "away": "NY", "home_name": "Houston Rockets",
             "away_name": "New York Knicks", "teams": {"HOU", "NY"}}] if d == date(2026, 12, 14) else []


def setup(monkeypatch, tmp_path):
    from agent import config
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "manual_import.json").write_text('{"items": []}')
    monkeypatch.setattr(slips, "_games", _games)
    monkeypatch.setattr(slips, "_roster", lambda gid: {"tristan da silva": ("4702382", "Tristan da Silva", "ORL"),
                                                       "marcus smart": ("2990992", "Marcus Smart", "HOU"),
                                                       "jalen brunson": ("3934672", "Jalen Brunson", "NY")})
    monkeypatch.setattr(slips, "_today_players", lambda: {})


def test_words_and_odds():
    assert slips.stat_key("Made Threes") == "tpm" and slips.stat_key("PRA (Points + Rebounds + Assists)") == "pra"
    assert slips.stat_key("RA (Rebounds + Assists)") == "ra" and slips.stat_key("Points + Assists") == "pa"
    assert slips.stat_key("Three Pointers Made O/U") == "tpm" and slips.stat_key("Points") == "pts"
    assert slips.dec("-117") == 1.8547 and slips.dec("+124") == 2.24 and slips.dec("EVEN") == 2.0 and slips.dec("2.24") == 2.24
    assert slips.book_key("DraftKings") == "draftkings" and slips.book_key("Caesars Sportsbook") == "williamhill_us"


def test_singles_parlays_and_dedupe(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    slip = {"issue": 41, "source": "DraftKings", "book": "DraftKings", "bets": [
        {"type": "single", "stake": 6.25, "odds": "-117", "status": "open", "placed": "2026-12-14 16:40",
         "legs": [{"player": "Tristan da Silva", "stat": "Made Threes", "side": "Over", "line": 2.5, "teams": ["PHI", "ORL"], "date": "2026-12-14"}]},
        {"type": "sgp", "stake": 5, "odds": "+260", "status": "won", "bet_id": "DK1",
         "legs": [{"player": "Marcus Smart", "stat": "RA", "side": "Under", "line": 6.5, "teams": ["NYK", "HOU"]},
                  {"player": "J. Brunson", "stat": "Points", "side": "Over", "line": 24.5, "teams": ["NYK", "HOU"]}]},
        {"type": "single", "stake": 10, "odds": "-110", "legs": [{"market": "spread", "team": "NYK", "line": -3.5, "teams": ["NYK", "HOU"]}]}]}
    r = slips.add(slip, today=date(2026, 12, 14))
    assert len(r["logged"]) == 3 and not r["issues"], r
    items = store.load("manual_import.json", None)["items"]
    a, b, c = items
    assert a["leg"]["espn_id"] == "401910106" and a["leg"]["player_id"] == "4702382" and a["leg"]["stat"] == "tpm"
    assert a["leg"]["price"] == 1.8547 and a["leg"]["book"] == "draftkings" and a["placed"] == "2026-12-14T21:40:00Z"
    assert b["id"] == "slip-DK1" and b["sgp"] and b["dec"] == 3.6 and [l["result"] for l in b["legs"]] == ["win", "win"]
    assert b["legs"][1]["player"] == "Jalen Brunson" and abs(b["legs"][0]["price"] ** 2 - 3.6) < 1e-3
    assert c["leg"]["market"] == "spreads" and c["leg"]["outcome"] == "New York Knicks" and c["leg"]["point"] == -3.5
    assert len(slips.add(slip, today=date(2026, 12, 14))["skipped"]) == 3        # same slip again: nothing doubles


def test_unreadable_is_not_guessed(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    r = slips.add({"bets": [{"stake": None, "odds": "-110", "legs": [{"player": "Tristan da Silva", "stat": "Made Threes",
                                                                       "side": "Over", "line": 2.5, "teams": ["PHI", "ORL"]}]},
                            {"stake": 5, "odds": "-110", "legs": [{"player": "Nobody", "stat": "Points", "side": "Over",
                                                                  "line": 9.5, "teams": ["BOS", "LAL"]}]}]}, today=date(2026, 12, 14))
    assert not r["logged"] and len(r["issues"]) == 2
