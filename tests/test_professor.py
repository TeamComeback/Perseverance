"""The Professor lab (Dec 5 2026).   python -m pytest tests/test_professor.py -q"""
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from agent import config, professor as P, store

NOW = datetime.datetime(2026, 12, 6, 12, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "agents").mkdir()
    P._ROWS.clear()
    return tmp_path


def card(**kw):
    c = {"id": "t-one", "title": "T", "dataset": "live", "filter": {"mk": ["total"]}, "features": ["sim-mkt"], "metric": "ll", "why": "w"}
    c.update(kw)
    return c


def test_formula_is_parsed_never_evaluated():
    f = P.compile_formula("sim - mkt")
    assert callable(f) or f is not None
    for bad in ("__import__('os').system('x')", "open('f')", "a.b", "x" * 200):
        with pytest.raises(Exception):
            P.compile_formula(bad)


def test_validate_rejects_unrunnable_cards():
    assert P.validate(card())["metric"] == "ll"
    for bad in (card(id="Bad Id!"), card(dataset="props"), card(features=[]), card(features=["a"] * 7),
                card(filter={"nope": ["x"]}), card(filter={"left": [1]}), card(features=["__import__('os')"])):
        with pytest.raises(ValueError):
            P.validate(bad)


def test_bar_rises_with_tries():
    assert P.bar(0) == 1.64
    assert P.bar(5) > P.bar(1) > P.bar(0)


def test_seed_then_professor_file_cards_and_weekly_cap(data):
    lab = P._lab()
    P.ingest(lab, NOW)
    assert lab["seeded"] and lab["cards"]
    n0 = len(lab["cards"])
    cards = [card(id=f"new-{i}", title=f"N{i}") for i in range(6)] + [card(id="bad id")]
    (data / "agents" / "professor.json").write_text(json.dumps({"updated": "2026-12-06T11:00:00Z", "cards": cards}))
    P.ingest(lab, NOW)
    added = len(lab["cards"]) - n0
    assert added == P.MAX_NEW_WEEK
    P.ingest(lab, NOW)                                    # same save is not processed twice
    assert len(lab["cards"]) - n0 == added


def test_dry_runs_count_as_tries(data):
    lab = P._lab()
    P._add_card(lab, NOW, P.validate(card(dry_runs=4)), "professor")
    assert lab["tries"][P.group_of(card())] == 4


def test_retire_only_moves_open_cards(data):
    lab = P._lab()
    P.ingest(lab, NOW)
    cid = next(iter(lab["cards"]))
    lab["cards"]["done"] = {"card": P.validate(card(id="done")), "status": "promoted", "by": "seed", "added": store.iso(NOW), "history": []}
    (data / "agents" / "professor.json").write_text(json.dumps({"updated": "x1", "retire": [cid, "done"]}))
    P.ingest(lab, NOW)
    assert lab["cards"][cid]["status"] == "shelved" and lab["cards"]["done"]["status"] == "promoted"


def test_sync_queue_flags_what_sticks(data):
    from agent import overlearn
    lab = P._lab()
    P._add_card(lab, NOW, P.validate(card()), "seed")
    lab["cards"]["t-one"]["status"] = "proposed"
    lab["cards"]["t-one"]["history"].append({"at": store.iso(NOW), "status": "proposed", "note": "stuck in shadow"})
    ex = {"items": []}
    prop = P.sync_queue(ex, lab, NOW)
    assert prop and prop[0][0] == "t-one"
    assert ex["items"][0]["id"] == "lab-t-one" and "IT STICKS" in ex["items"][0]["progress"]["text"]


def test_engine_runs_with_no_data(data):
    P.run_engine(now=NOW, log=lambda *a: None)
    lab = json.loads((data / P.LAB).read_text())
    assert lab["cards"] and all(c["status"] in ("idea", "shadow", "proposed", "rejected", "shelved", "promoted") for c in lab["cards"].values())
