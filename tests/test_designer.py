import json
from agent import designer, store


def test_audit_counts_long_lists_and_orphans(tmp_path, monkeypatch):
    from agent import config
    d = tmp_path / "data"; d.mkdir()
    (d / "big.json").write_text(json.dumps(list(range(100))))
    (d / "seen.json").write_text("[]")
    root = tmp_path; (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "index.html").write_text('get("seen.json")')
    monkeypatch.setattr(config, "DATA", d); monkeypatch.setattr(config, "ROOT", root)
    a = designer.audit()
    assert a["long_lists"] == {"big.json": 100}
    assert a["no_screen"] == ["big.json"]


def test_cap_is_bounded():
    assert 5 <= designer._cap_for({"long_lists": {str(i): 50 for i in range(99)}}, None) <= 15


def test_save_clamps_rules(tmp_path):
    p = tmp_path / "d.json"
    p.write_text(json.dumps({"rules": {"cap": 99, "caps": {"t-open": 6, "x": 400}}, "proposals": [{"title": "t"}, {"nope": 1}]}))
    doc = designer.save(str(p))
    assert "cap" not in doc["rules"] and doc["rules"]["caps"] == {"t-open": 6} and len(doc["proposals"]) == 1
