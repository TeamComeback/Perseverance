"""The Sentinel: finds a planted edge, ignores noise, freezes its veto calls, and the Overseer makes the final call."""
import json
import random

import pytest

from agent import config, store
from agent import sentinel as S
from agent import overseer as O

NOW = store.parse("2026-12-09T12:00:00Z")


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    return tmp_path


def _case_log(path, days=30, per_day=160, seed=7, edge_tag="golden", edge=0.12, pending_day=None):
    """Synthetic priced props at -110: 'golden' as a reason FOR adds `edge` to the hit chance; every other tag is noise."""
    rnd = random.Random(seed)
    tags = ["projection", "simulation", "recent form", "matchup", "blowout", "average"]
    out = {}
    for d in range(days):
        day = f"2026-11-{d + 1:02d}" if d < 30 else f"2026-12-{d - 29:02d}"
        rows = {}
        for i in range(per_day):
            f = rnd.sample(tags, 3)
            if rnd.random() < 0.3:
                f.append(edge_tag)
            p = 0.5 + (edge if edge_tag in f else 0)
            res = "w" if rnd.random() < p else "l"
            rows[f"{1000 + i}|pts"] = ["g1", "Over", 20.5, 1.91, 35, f, ["minutes"], res]
        out[day] = rows
    if pending_day:
        out[pending_day] = {"1|pts": ["g9", "Over", 10.5, 1.91, 40, ["golden", "projection"], [], None],
                            "2|pts": ["g9", "Under", 4.5, 1.91, 40, ["projection"], ["golden"], None]}
    (path / "case_log.json").write_text(json.dumps({"days": out}))


def test_record_counts_the_vig():
    r = S.record([("w", 1.91), ("l", 1.91)])
    assert r["n"] == 2 and r["hit"] == 0.5 and abs(r["need"] - 1 / 1.91) < 1e-3 and r["lift"] < 0


def test_finds_a_planted_edge_and_leaves_noise_alone(data):
    _case_log(data)
    st = S.run_pass(now=NOW, force=True, mode="test")
    led = {x["id"]: x for x in st["attribution"]["ledger"]}
    assert led["f:golden"]["verdict"] in ("adds edge", "beats the books")
    assert led["f:golden"]["z_coef"] > 3
    noise = [x for k, x in led.items() if k != "f:golden" and k.startswith("f:")]
    assert all(x["verdict"] not in ("adds edge", "beats the books", "costing") for x in noise)
    assert st["attribution"]["oos"]["gain_vs_base"] > 0           # it also helps on days the fit never saw
    assert any(p["kind"] == "press" and p["target"] == "golden" for p in st["proposals"])


def test_veto_calls_freeze_on_first_sight_and_use_proven_inputs(data):
    _case_log(data, pending_day="2026-12-09")
    S.run_pass(now=NOW, force=True, mode="test")
    v = json.loads((data / "sentinel_veto.json").read_text())["calls"]
    assert v["2026-12-09|1|pts"]["call"] == "back"                # golden backs it
    first = v["2026-12-09|1|pts"]["at"]
    S.run_pass(now=store.parse("2026-12-09T15:00:00Z"), mode="test")
    v2 = json.loads((data / "sentinel_veto.json").read_text())["calls"]
    assert v2["2026-12-09|1|pts"]["at"] == first                  # never rewritten


def test_overseer_approves_guidance_and_escalates_bets(data):
    st = {"proposals": [
        {"id": "press-f:golden", "kind": "press", "target": "golden", "title": "Lean harder", "evidence": "x", "n": 900, "z": 4.1, "needs_owner": False, "status": "pending"},
        {"id": "study-f:thin", "kind": "study", "target": "thin", "title": "Study", "evidence": "x", "n": 40, "z": -3.5, "needs_owner": False, "status": "pending"},
        {"id": "veto-live", "kind": "veto-live", "target": "veto", "title": "Let the veto skip bets", "evidence": "x", "n": 500, "z": -3, "needs_owner": True, "status": "pending"}]}
    (data / "sentinel.json").write_text(json.dumps(st))
    esc, alerts = O.decide_sentinel(NOW)
    after = {p["id"]: p for p in json.loads((data / "sentinel.json").read_text())["proposals"]}
    assert after["press-f:golden"]["status"] == "approved" and after["press-f:golden"]["decided_by"] == "overseer"
    assert after["study-f:thin"]["status"] == "rejected"          # 40 graded is under the gate
    assert after["veto-live"]["status"] == "escalated" and esc and esc[0][0] == "sentinel-veto-live"


def test_self_tuning_stays_inside_bounds(data):
    st = {"tune": {"z_verdict": 3.9}, "proposals": [{"id": "self-zup", "kind": "self", "target": "z_verdict", "title": "Raise my own verdict bar",
                                                     "evidence": "", "status": "approved"}], "guidance": {}}
    S.apply_decided(st, NOW)
    assert st["tune"]["z_verdict"] == 4.0                         # clipped at the bound
    st["proposals"].append({"id": "runbook-prop_model", "kind": "runbook", "target": "prop_model", "title": "Prop model losing", "evidence": "e", "status": "approved"})
    S.apply_decided(st, NOW)
    assert st["guidance"]["professor"]                            # a program with no runbook goes to the Professor


def test_mind_cannot_propose_bets_or_unknown_settings(data):
    (data / "sentinel.json").write_text(json.dumps({"proposals": []}))
    f = data / "mind.json"
    f.write_text(json.dumps({"summary": "s", "proposals": [{"kind": "veto-live", "title": "skip bets"}, {"kind": "self", "target": "min_stake", "title": "x"},
                                                           {"kind": "study", "target": "blowout", "title": "Study blowout", "n": 400, "z": -2.5}]}))
    doc = S.save_mind(str(f))
    assert [p["kind"] for p in doc["proposals"]] == ["study"]
    (data / "agents").mkdir()
    (data / "agents" / "sentinel.json").write_text(json.dumps(doc))
    st = {"proposals": []}
    assert S.ingest_mind(st, NOW) == 1 and st["proposals"][0]["by"] == "sentinel (mind)"
    assert S.ingest_mind(st, NOW) == 0                            # filed once
