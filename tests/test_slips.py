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


SIGNED = "https://private-user-images.githubusercontent.com/1/2-a1a79073-5f12-46b0-be0b-c3a267f892cb.jpeg?jwt=abc&amp;x=1"
ASSET = "https://github.com/user-attachments/assets/a1a79073-5f12-46b0-be0b-c3a267f892cb"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 20


def _issue(monkeypatch, body_html=f'<img src="{SIGNED}">', body=f"<img src=\"{ASSET}\">", comments=()):
    import json

    def gh(*a):
        return json.dumps([{"body": c, "body_html": c, "user": {"type": "User"}} for c in comments] if a[1].endswith("comments")
                          else {"body": body, "body_html": body_html})
    monkeypatch.setattr(slips, "_gh", gh)


def test_image_kind():
    assert slips.image_kind(JPEG) == ".jpg" and slips.image_kind(b"\x89PNG\r\n") == ".png"
    assert slips.image_kind(b"<html>403</html>") is None and slips.image_kind(b"") is None


def test_signed_link_preferred_and_unescaped(monkeypatch, tmp_path):
    _issue(monkeypatch)
    assert slips.image_sources(63) == [[SIGNED.replace("&amp;", "&"), ASSET]]
    got = []
    slips.images(63, str(tmp_path), fetch=lambda u, t: got.append(u) or JPEG)
    assert got == [SIGNED.replace("&amp;", "&")]                      # signed worked: no fallback call
    assert (tmp_path / "slip-63-1.jpg").exists()


def test_falls_back_when_signed_fails_and_rejects_non_images(monkeypatch, tmp_path):
    import pytest
    _issue(monkeypatch)
    calls = []

    def fetch(u, t):
        calls.append(u)
        if "private-user-images" in u:
            raise OSError("403")
        return JPEG
    assert slips.images(63, str(tmp_path), fetch=fetch) and len(calls) == 2
    with pytest.raises(slips.ImageDownloadError) as e:                # an error page is never saved as a screenshot
        slips.images(63, str(tmp_path / "b"), fetch=lambda u, t: b"<html>Forbidden</html>")
    assert "not an image" in str(e.value)


def test_comment_screenshots_included_and_failure_reported(monkeypatch, tmp_path):
    import pytest
    other = "https://github.com/user-attachments/assets/11111111-2222-3333-4444-555555555555"
    _issue(monkeypatch, comments=[f'<img src="{other}">'])
    assert len(slips.image_sources(63)) == 2
    with pytest.raises(slips.ImageDownloadError) as e:
        slips.images(63, str(tmp_path), fetch=lambda u, t: (_ for _ in ()).throw(OSError("403")) if "1111" in u else JPEG)
    assert '"image": 2' in str(e.value) and "slip-63-1.jpg" in str(e.value)


def test_book_defaults_to_draftkings(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    slip = {"source": "sportsbook", "bets": [{"type": "single", "stake": 5, "odds": "-110", "status": "open",
            "legs": [{"player": "Tristan da Silva", "stat": "Made Threes", "side": "Over", "line": 2.5, "teams": ["PHI", "ORL"],
                      "date": "2026-12-14"}]}]}
    out = slips.add(slip, today=date(2026, 12, 14))
    assert out["logged"] and out["logged"][0]["book"] == "draftkings"


def test_pending_picks_up_owner_follow_ups(monkeypatch):
    import json
    img = "https://github.com/user-attachments/assets/11111111-2222-3333-4444-555555555555"
    issues = [{"number": 63, "title": "Slip", "state": "open", "labels": [{"name": "slip-needs-info"}], "comments": 2,
               "created_at": "2026-12-16T16:00:00Z", "body": "x"},
              {"number": 70, "title": "Slip", "state": "closed", "labels": [], "comments": 1, "created_at": "2026-12-16T10:00:00Z", "body": "y"},
              {"number": 71, "title": "Slip", "state": "open", "labels": [], "comments": 0, "created_at": "2026-12-16T19:00:00Z",
               "body": f"<img src=\"{img}\">"}]
    comments = {63: [{"created_at": "2026-12-16T17:00:00Z", "body": "Logged.\n_Generated by [Claude Code](x)_"},
                     {"created_at": "2026-12-16T18:00:00Z", "body": f"DraftKings {img}"}],
                70: [{"created_at": "2026-12-16T11:00:00Z", "body": "Logged.\n_Generated by [Claude Code](x)_"}]}

    def fake(*a):
        url = a[1]
        if "/comments" in url:
            return json.dumps(comments[int(url.split("/issues/")[1].split("/")[0])])
        return json.dumps(issues)
    monkeypatch.setattr(slips, "_gh", fake)
    got = {p["issue"]: p for p in slips.pending()}
    assert set(got) == {63, 71}                      # 70 is answered with nothing new
    assert got[63]["images"] == [img] and "DraftKings" in got[63]["new_comments"][0]


def test_ledger_check_flags_bets_without_a_slip(monkeypatch, tmp_path):
    import json
    from agent import config
    monkeypatch.setattr(config, "DATA", tmp_path)
    leg = {"espn_id": "1", "player": "A B", "stat": "reb", "side": "Over", "point": 7.5}
    other = {"espn_id": "2", "player": "C D", "stat": "pts", "side": "Over", "point": 20.5}
    (tmp_path / "manual_import.json").write_text(json.dumps({"items": [{"id": "slip-1", "stake": 5, "leg": leg},
                                                                       {"id": "slip-2", "stake": 5, "leg": {**leg, "espn_id": "9"}}]}))
    assert slips.ledger_check()["synced"] is False
    (tmp_path / "app_ledger.json").write_text(json.dumps({"run": 1, "bets": [
        {"id": "a", "stake": 5, "source": "you", "imported": "slip-1", "run": 1, "legs": [leg]},
        {"id": "b", "stake": 5, "source": "you", "run": 1, "legs": [other]}]}))
    out = slips.ledger_check()
    assert [u["id"] for u in out["unmatched"]] == ["b"] and out["waiting"] == ["slip-2"]
