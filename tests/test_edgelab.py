"""Edge Lab (Nov 30 2026): the maths, the safeguards, and what the nightly job writes.
    python -m pytest tests/test_edgelab.py -q"""
import json, math, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import config, edgelab as E, store


def days(n, start="2026-11-01"):
    from datetime import date, timedelta
    d = date.fromisoformat(start)
    return [(d + timedelta(days=i)).isoformat() for i in range(n)]


def synth(seed, n_days=40, per_day=60, plant=None):
    """Rows with random features and results drawn at the fair price. `plant` raises the under rate on back-to-backs."""
    rnd = random.Random(seed)
    rows = []
    for day in days(n_days):
        for i in range(per_day):
            line = rnd.choice([8.5, 12.5, 16.5, 20.5, 25.5, 28.5])
            o = [line, 1.91, 1.91]
            c = [line + rnd.choice([-1, 0, 0, 1]), 1.91, 1.91]
            rest = rnd.choice([1, 1, 2, 2, 3, 4])
            p_under = 0.5 + (plant if plant and rest == 1 else 0)
            under = rnd.random() < p_under
            r = {"day": day, "pid": str(i), "key": f"{i}|pts", "name": f"P{i}", "team": "AAA", "opp": "BBB", "home": "AAA",
                 "o": o, "c": c, "dnp": False, "go": {"sp": rnd.choice([-12, -4, 3, 10]), "tot": rnd.choice([210, 220, 232])},
                 "gc": {"sp": 0, "tot": 220}, "l10": line + rnd.uniform(-4, 4), "season": line + rnd.uniform(-3, 3),
                 "min_trend": rnd.uniform(-5, 5), "rest": rest, "start_rate": rnd.random(), "opp_pa10": rnd.uniform(105, 120),
                 "pm": rnd.uniform(.35, .65), "kp": rnd.uniform(.4, .6)}
            r["actual"] = line - 3 if under else line + 3
            rows.append(r)
    return rows


def evaluate_rows(rows, reg="2000-01-01"):
    H = E.registry()
    return H, E.evaluate(rows, H, {h: reg for h in H})


# ------------------------------------------------------------------ the maths
def test_no_vig_and_settle_rules():
    assert abs(E.nv(1.91, 1.91) - 0.5) < 1e-9
    assert E.nv(1.5, 3.0) > 0.6
    row = {"o": [20.5, 1.9, 1.9], "c": [20.5, 1.9, 1.9], "actual": 25, "dnp": False}
    assert E.settle(row, "over", "open")[0] == 1 and E.settle(row, "under", "open")[0] == 0
    assert E.settle({**row, "actual": 20.5}, "over", "open") is None      # a push is not a bet
    assert E.settle({**row, "dnp": True}, "over", "open") is None         # did not play: no action
    assert E.settle({**row, "actual": None}, "over", "open") is None      # not played yet


def test_summary_numbers():
    bets = [("2026-11-0%d" % (1 + i % 9), 1 if i % 2 else 0, 1.91, 0.5, 20.5, None) for i in range(40)]
    st = E.summarize(bets, "2026-11-04")
    assert st["n"] == 40 and abs(st["hit"] - 0.5) < 1e-9
    assert abs(st["roi"] - (20 * 0.91 - 20) / 40) < 1e-9
    assert st["fwd_n"] == sum(1 for b in bets if b[0] > "2026-11-04")
    assert 0 <= st["p"] <= 1 and st["roi_h1"] is not None


def test_benjamini_hochberg():
    ps = [("a", 0.001), ("b", 0.009), ("c", 0.04), ("d", 0.30), ("e", 0.8)]
    assert E.bh(ps, 0.10) == {"a", "b", "c"}                              # 0.04 <= 0.10 * 3/5
    assert E.bh([("a", 0.5), ("b", 0.9)], 0.10) == set()


# ------------------------------------------------------------------ safeguards
def test_null_world_rarely_flags_anything():
    """Results at the fair price, features random: the correction should let through almost nothing."""
    flagged = []
    for seed in range(12):
        _, res = evaluate_rows(synth(seed))
        flagged.append(sum(1 for st in res.values() if st["stage"] >= 1))
    assert sum(1 for f in flagged if f) <= 3, flagged                     # false alarms in at most a quarter of null worlds
    assert max(flagged) <= 6, flagged


def test_planted_edge_is_found_and_replicated():
    """Unders win 58% on back-to-backs: the single rule should reach stage 2 (candidate that replicates)."""
    H, res = evaluate_rows(synth(1, n_days=60, plant=0.08))
    st = res["s:rest_eq_1:under"]
    assert st["bh"] and st["stage"] >= 2, st
    assert st["roi"] > 0 and st["roi_h1"] > 0 and st["roi_h2"] > 0
    top = max(res.items(), key=lambda kv: kv[1]["z"])[0]
    assert "rest_eq_1" in top and top.endswith(":under")


def test_confirmation_needs_fresh_games():
    rows = synth(1, n_days=60, plant=0.08)
    H = E.registry()
    old = {h: "2026-12-30" for h in H}                                    # registered after every game: no fresh games yet
    assert E.evaluate(rows, H, old)["s:rest_eq_1:under"]["stage"] == 2
    mid = {h: "2026-11-30" for h in H}                                    # registered mid-sample: later games are fresh
    st = E.evaluate(rows, H, mid)["s:rest_eq_1:under"]
    assert st["fwd_n"] >= E.FWD_N and st["stage"] >= 3
    # an edge that stops working on fresh games is retired
    flat = synth(1, n_days=60, plant=0.08)
    for r in flat:
        if r["day"] > "2026-11-30" and r["rest"] == 1:
            r["actual"] = r["o"][0] + 3                                   # every fresh back-to-back now goes over
    st2 = E.evaluate(flat, H, mid)["s:rest_eq_1:under"]
    assert st2["stage"] < 3 and st2["fwd_excess"] < 0


def test_rules_that_need_closing_info_use_closing_prices():
    H = E.registry()
    assert H["s:kal_ge_4:over"]["mode"] == "close" and H["s:move_ge_.5:over"]["mode"] == "close"
    assert H["s:rest_eq_1:under"]["mode"] == "open"
    assert H["p:rest_eq_1+kal_ge_4:under"]["mode"] == "close"
    row = {"o": None, "c": [20.5, 1.9, 1.9], "go": {}, "gc": {}, "kp": 0.7, "day": "d", "actual": None}
    assert not E.fires(H["s:rest_eq_1:under"], {**row, "rest": 1})        # open-price rule: no open price, no bet
    assert E.fires(H["s:kal_ge_4:over"], row)                             # kp 0.70 vs fair 0.50


def test_features_only_use_games_before_the_prop(tmp_path):
    def game(gid, d, pts):
        return {"d": d, "teams": {"AAA": {"score": 100}, "BBB": {"score": 98}},
                "players": [["7", "X", "AAA", "G", 30.0, float(pts), 0, 0, 0, 0, 0, 0, 0, 1]]}
    base = {"games": {str(i): game(i, d, 10) for i, d in enumerate(days(15))}}
    (tmp_path / "games-2027.json").write_text(json.dumps(base))
    P, T = E.load_logs(tmp_path)
    f1 = E.form("2026-11-12", "7", "AAA", "BBB", P, T)
    base["games"]["99"] = game(99, "2026-11-12", 60)                     # a huge game ON the prop day, and later ones
    base["games"]["98"] = game(98, "2026-11-20", 60)
    (tmp_path / "games-2027.json").write_text(json.dumps(base))
    P2, T2 = E.load_logs(tmp_path)
    f2 = E.form("2026-11-12", "7", "AAA", "BBB", P2, T2)
    assert f1 == f2 and f1["l10"] == 10 and f1["rest"] == 1


# ------------------------------------------------------------------ ideas, picks, and the nightly file
def test_ideas_are_validated_and_added(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    ok = {"id": "b2b_star_under", "side": "under", "when": [["rest", "eq", 1], ["line", "ge", 24.5]], "why": "tired stars"}
    bad = [{"id": "x", "side": "sideways", "when": [["rest", "eq", 1]]}, {"id": "y", "side": "over", "when": [["nope", "ge", 1]]}]
    f = tmp_path / "in.json"
    f.write_text(json.dumps([ok] + bad))
    assert E.add_ideas(str(f)) == {"added": 1, "skipped": 2}
    assert E.add_ideas(str(f))["added"] == 0                              # same id twice: kept once
    H = E.registry(E.load_ideas())
    assert "i:b2b_star_under" in H and H["i:b2b_star_under"]["fam"] == "idea"
    assert len(H) == len(E.registry()) + 1


def _write_world(tmp_path, today):
    """A small data folder: dk + kalshi files, plus box scores giving every player history."""
    (tmp_path / "dk").mkdir(parents=True)
    (tmp_path / "kalshi").mkdir()
    logs = tmp_path / "logs"
    logs.mkdir()
    ds = days(30)
    games = {}
    for i, d in enumerate(ds):
        games[str(i)] = {"d": d, "teams": {"AAA": {"score": 100.0}, "BBB": {"score": 99.0}},
                         "players": [[str(p), f"P{p}", "AAA", "G", 30.0, 15.0, 0, 0, 0, 0, 0, 0, 0, 1] for p in range(6)]}
    (logs / "games-2027.json").write_text(json.dumps({"games": games}))
    rnd = random.Random(3)
    for d in ds[12:] + [today]:
        props, kal = {}, {}
        for p in range(6):
            k = f"{p}|pts"
            graded = d != today
            props[k] = {"pid": str(p), "name": f"P{p}", "team": "AAA", "opp": "BBB", "espn_id": "g1", "stat": "pts",
                        "actual": (10 if rnd.random() < .6 else 22) if graded else None, "res": "x",
                        "o": [15.5, 1.91, 1.91], "c": [15.5, 1.91, 1.91], "pm": 0.5, "proj": 15}
            kal[k] = {"p": 0.5, "line": 15.5, "vol": 5000}
        (tmp_path / "dk" / f"{d}.json").write_text(json.dumps({"date": d, "games": {"g1": {"home": "AAA", "away": "BBB", "open": {"sp": -3, "tot": 220}, "close": {"sp": -3, "tot": 220}}}, "props": props}))
        (tmp_path / "kalshi" / f"{d}.json").write_text(json.dumps({"props": kal}))
    return logs


def test_nightly_run_writes_the_file_zero_credits_and_locks_picks(tmp_path, monkeypatch):
    today = days(31)[-1]
    monkeypatch.setattr(config, "DATA", tmp_path)
    logs = _write_world(tmp_path, today)
    monkeypatch.setattr(E, "LOGS_DIR", logs)
    monkeypatch.setattr(store, "et_now", lambda: __import__("datetime").datetime.fromisoformat(today + "T09:00:00-05:00"))
    out = E.run(log=lambda m: None)
    assert out["credits"]["edge_lab_used"] == 0
    assert out["data"]["days"] == 18 and out["data"]["lines"] == 6 * 18
    assert out["family"]["registered"] > 700 and len(out["stage_names"]) == 5
    assert out["baselines"]["under_open"]["hit"] > 0.5                    # the world was built with 60% unders
    assert all(t["stage"] in range(5) for t in out["top"])
    assert json.load(open(tmp_path / E.FILE))["day"] >= 1
    # a second run the same day must not duplicate or rewrite locked picks
    first = json.load(open(tmp_path / E.PICKS))
    E.run(log=lambda m: None)
    assert json.load(open(tmp_path / E.PICKS)) == first
    st = json.load(open(tmp_path / E.STATE))
    assert all(v == today for v in st["reg"].values())                    # every rule registered the day it was first seen


def test_picks_are_locked_then_graded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    H = E.registry()
    h = H["s:rest_eq_1:under"]
    row = {"day": "2026-12-01", "key": "7|pts", "name": "X", "team": "AAA", "opp": "BBB", "home": "AAA", "o": [20.5, 1.9, 1.9],
           "c": [20.5, 1.9, 1.9], "go": {}, "gc": {}, "rest": 1, "actual": None, "dnp": False}
    res = {"s:rest_eq_1:under": {"stage": 1}}
    state = {}
    p = E.picks_tick([row], H, res, state, "2026-12-01")
    assert len(p["today"]) == 1 and p["today"][0]["side"] == "under" and p["graded"] == 0
    row2 = {**row, "o": [19.5, 1.9, 1.9], "actual": 14}                    # next night: line shown differently, game over
    p2 = E.picks_tick([row2], H, {}, state, "2026-12-02")
    book = json.load(open(tmp_path / E.PICKS))
    pick = book["2026-12-01"][0]
    assert pick["line"] == 20.5 and pick["res"] == "win"                   # the locked line, not the later one
    assert p2["graded"] == 1 and p2["units"] == 0.9
