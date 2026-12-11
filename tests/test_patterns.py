"""Patterns (Nov 30 2026): the data layer, the safeguards, and the conviction gates.
    python -m pytest tests/test_patterns.py -q"""
import json, os, random, sys
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from patterns import closer, data as D, engine as E, leads as LD, registry as R, run as RUN, stats as S


def days(n, start="2026-01-01"):
    d = date.fromisoformat(start)
    return [(d + timedelta(days=i)).isoformat() for i in range(n)]


def make_games(n_days=40, seed=1, line=True):
    """A tiny league: four teams, two games a day, results at random, with a saved line."""
    rnd = random.Random(seed)
    games, eid = [], 0
    teams = ["AAA", "BBB", "CCC", "DDD"]
    for day in days(n_days):
        order = teams[:]
        rnd.shuffle(order)
        for a, b in ((order[0], order[1]), (order[2], order[3])):
            eid += 1
            hs, as_ = rnd.randint(95, 125), rnd.randint(95, 125)
            g = {"d": day, "st": 2, "eid": str(eid), "teams": {a: {"home": True, "score": float(hs)}, b: {"home": False, "score": float(as_)}},
                 "players": [[f"{a}p{i}", f"{a} P{i}", a, "G", 30.0, 10.0, 4.0, 3.0, 2.0, 5.0, 8.0, 2.0, 1.0, 1] for i in range(3)] +
                            [[f"{b}p{i}", f"{b} P{i}", b, "G", 30.0, 10.0, 4.0, 3.0, 2.0, 5.0, 8.0, 2.0, 1.0, 1] for i in range(3)]}
            if line:
                g["line"] = {"spread": rnd.choice([-6.5, -3.5, 2.5, 5.5]), "total": 220.5}
            games.append(g)
    return games


# ---------------------------------------------------------------- data layer
def test_no_lookahead_features_ignore_the_game_itself_and_the_future():
    G = make_games()
    H1 = D.History(G)
    day = G[-1]["d"]
    a = list(G[-1]["teams"])[0]
    f1 = H1.team_context(a, day)
    for g in G:                                   # change the target day's scores and everything after
        if g["d"] >= day:
            for t in g["teams"].values():
                t["score"] = 999.0
    H2 = D.History(G)
    assert H2.team_context(a, day) == f1


def test_settlement_cover_push_and_total_direction():
    G = make_games(n_days=12, line=False)
    for g in G:                                   # fixed lines and scores on the last game
        pass
    last = G[-1]
    teams = list(last["teams"])
    home = next(t for t in teams if last["teams"][t]["home"])
    away = next(t for t in teams if t != home)
    last["teams"][home]["score"], last["teams"][away]["score"] = 110.0, 100.0
    for g in G:
        g["line"] = {"spread": -10.0, "total": 220.5}          # home -10: a 10-point win is a push for the home side
    H = D.History(G)
    sides, totals = D.build_game_rows(H, dk_dir=D.config.DATA / "nope")
    hs = [r for r in sides if r["key"] == f"{last['d']} {home}"][0]
    as_ = [r for r in sides if r["key"] == f"{last['d']} {away}"][0]
    assert hs["result"] is None and as_["result"] is None       # exact push: no bet either way
    tot = [r for r in totals if r["key"].startswith(last["d"]) and r["key"].endswith(f"{away}@{home}")][0]
    assert tot["result"] == 0                                   # 210 < 220.5: under


# ---------------------------------------------------------------- the maths
def test_shrinkage_pulls_small_samples_to_the_market():
    assert S.shrink(8, 10, 0.5) < 0.60          # 8-2 reads as 56%, not 80%
    assert abs(S.shrink(800, 1000, 0.5) - 0.7885) < 0.01


def test_fair_coin_has_no_excess_and_bh_rejects_noise():
    rnd = random.Random(3)
    bets = [{"day": f"d{i % 30:02d}", "win": int(rnd.random() < 0.5), "odds": 2.0, "pf": 0.5, "home": None, "fav": None} for i in range(2000)]
    st = S.judge(bets, "d00")
    assert abs(st["excess"]) < 0.08 and st["p"] > 0.01
    ps = [("a", 0.04), ("b", 0.5), ("c", 0.9)]
    assert S.bh(ps, 0.10) == set()          # 0.04 with three tests does not survive at q=10%: 0.04 > 0.10 * 1/3


# ---------------------------------------------------------------- the engine
def synth_rows(seed, n_days=60, per_day=12, p_win=0.5, feat_p=0.4):
    """Side rows whose 'rest_adv' feature fires on feat_p of rows; fires-rows cover with probability p_win."""
    rnd = random.Random(seed)
    rows = []
    for day in days(n_days, "2026-01-01"):
        for i in range(per_day):
            fire = rnd.random() < feat_p
            rows.append({"day": day, "home": 1, "fav": 0, "rest_adv": 2 if fire else 0, "opp_rest": 1 if fire else 3,
                         "result": int(rnd.random() < (p_win if fire else 0.5)), "key": f"{day} {i}"})
    return rows


TREND = {"id": "side:test", "mkt": "side", "bet": "team", "when": [["rest_adv", "ge", 2], ["opp_rest", "eq", 1]],
         "label": "test", "mech": "fatigue", "fam": "t"}


def test_null_world_produces_no_confident_trend():
    for seed in range(5):
        res = E.evaluate([TREND], {"side": synth_rows(seed, p_win=0.5)}, {"side:test": "2026-01-01"})
        assert res["side:test"]["tier"] != "Confident"


def test_planted_edge_is_found_and_needs_live_games_to_be_confident():
    rows = synth_rows(11, n_days=120, per_day=12, p_win=0.66)
    early = E.evaluate([TREND], {"side": rows}, {"side:test": "2026-01-10"})["side:test"]     # registered early: 100+ live days
    assert early["bh"] and early["tier"] == "Confident" and early["live"]["n"] >= E.LIVE_N
    late = E.evaluate([TREND], {"side": rows}, {"side:test": "2026-12-31"})["side:test"]      # registered after the data: no live games
    assert late["bh"] and late["live"]["n"] == 0 and late["tier"] == "Pass"                   # history alone is never enough


def test_won_old_lost_fresh_is_retired():
    rnd = random.Random(5)
    rows = []
    for k, day in enumerate(days(120)):
        for i in range(12):
            fire = rnd.random() < 0.4
            p = (0.68 if k < 60 else 0.30) if fire else 0.5
            rows.append({"day": day, "home": 1, "fav": 0, "rest_adv": 2 if fire else 0, "opp_rest": 1 if fire else 3, "result": int(rnd.random() < p)})
    st = E.evaluate([TREND], {"side": rows}, {"side:test": days(120)[59]})["side:test"]
    assert st["live"]["excess"] < 0 and st["status"] in ("Retired", "Building") and st["tier"] != "Confident"
    assert E.retired(st) or st["edge"] < 0.05


def test_consider_needs_fresh_positive_games():
    rows = synth_rows(11, n_days=120, per_day=12, p_win=0.66)
    st = E.evaluate([TREND], {"side": rows}, {"side:test": "2026-12-31"})["side:test"]
    assert st["tier"] == "Pass"


def test_push_and_missing_results_are_not_counted():
    rows = synth_rows(2, n_days=20)
    for r in rows[:50]:
        r["result"] = None
    n_ok = len(E.collect(TREND, rows))
    assert n_ok == len(E.collect(TREND, [r for r in rows if r["result"] is not None]))


def test_prop_pricing_uses_the_no_vig_probability():
    row = {"day": "2026-01-02", "actual": 3.0, "dnp": False, "home": 1,
           "F": {"open": {"hit10": 0.9, "_L": [2.5, 1.7, 2.1]}}}
    t = {"id": "tpm:t", "mkt": "tpm", "bet": "over", "when": [["hit10", "ge", 0.8]], "label": "", "mech": "form", "fam": "t"}
    b = E.collect(t, [row])[0]
    assert b["win"] == 1 and abs(b["pf"] - S.nv(1.7, 2.1)) < 1e-9 and b["odds"] == 1.7
    row["actual"] = 2.5
    assert E.collect(t, [row]) == []        # on the line: a push, no bet


# ---------------------------------------------------------------- leads
def test_leads_are_validated_capped_and_registered_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(LD, "DIR", tmp_path)
    good = {"id": "g1", "mkt": "total", "bet": "under", "when": [["ou_avg", "ge", 0.7]], "mech": "regression", "label": "x", "source": "test"}
    bad = {"id": "b1", "mkt": "total", "bet": "under", "when": [["not_a_feature", "ge", 1]]}
    ok, no = LD.add([good, bad], today="2026-12-01")
    assert ok == ["total:lead:g1"] and no[0][0] == "total:lead:b1"
    assert LD.add([good], today="2026-12-01")[0] == []                       # duplicate
    many = [dict(good, id=f"m{i}") for i in range(10)]
    ok, no = LD.add(many, today="2026-12-02")
    assert len(ok) == LD.MAX_PER_DAY and "daily intake cap" in no[0][1]
    assert any(t["id"] == "total:lead:g1" for t in LD.all_trends())


def test_registry_is_valid_and_thresholds_are_fixed():
    seen = set()
    for t in R.seed():
        ok, why = R.validate(t)
        assert ok, (t["id"], why)
        assert t["id"] not in seen and t["mech"] in R.MECH
        seen.add(t["id"])
    assert len(seen) >= 50


# ---------------------------------------------------------------- picks, stacks
def test_pick_grading_totals_and_sides():
    G = make_games(n_days=3, line=False)
    g = G[-1]
    ab = list(g["teams"])
    home = next(t for t in ab if g["teams"][t]["home"])
    away = next(t for t in ab if t != home)
    g["teams"][home]["score"], g["teams"][away]["score"] = 112.0, 100.0
    H = D.History(G)
    picks = [{"day": g["d"], "mkt": "total", "bet": "over", "game": f"{away}@{home}", "line": 210.5, "price": 1.909, "result": None},
             {"day": g["d"], "mkt": "side", "bet": "team", "team": away, "game": f"{away}@{home}", "line": 7.5, "price": 1.909, "result": None},
             {"day": g["d"], "mkt": "side", "bet": "team", "team": home, "game": f"{away}@{home}", "line": -12.0, "price": 1.909, "result": None}]
    RUN.grade_picks(picks, H)
    assert [p["result"] for p in picks] == ["win", "loss", "push"]      # 212 > 210.5; away +7.5 still loses by 4.5; home -12 on a 12-point win pushes


# ---------------------------------------------------------------- briefing hook
def test_briefing_gets_patterns_facts_only_for_today_and_allows_their_numbers(monkeypatch):
    from agent import briefing as B
    top = {"day": "2026-12-02", "updated": "2026-12-02T17:00:00Z", "counts": {"Confident": 1, "Consider": 0, "Building": 50, "Watching": 3, "Retired": 0},
           "cards": [{"text": "Under 225.5 OKC@BKN", "tier": "Confident", "mkt": "total", "label": "x", "score": 72.4, "n": 120, "hit": 0.5917, "live_n": 31, "mech": "pace", "extra": 1}],
           "stacks": [{"game": "OKC@BKN", "kind": "stack", "cards": ["a"]}]}
    monkeypatch.setattr(B.store, "load", lambda name, default=None: top if name == "patterns/top.json" else default)
    assert B.patterns_agent("2026-12-01") is None                  # yesterday's file is never presented as today's
    pa = B.patterns_agent("2026-12-02")
    assert pa["cards"][0]["score"] == 72.4 and "extra" not in pa["cards"][0]
    allowed = set()
    B._numbers_in({"patterns_agent": pa}, allowed)
    assert B.unverified("One Confident trend, score 72, hit 59% over 120 old bets and 31 live.", allowed) == []
    assert B.unverified("It hits 80% of the time.", allowed) == ["80"]      # a number that is not in the facts is rejected


# ---------------------------------------------------------------- research fits
def _card(trend, mkt, bet, eid, player=None, status="Building", lean=False, out=False, score=30.0):
    return {"trend": trend, "mkt": mkt, "bet": bet, "eid": eid, "text": f"{player or 'x'} {bet}", "status": status, "lean": lean,
            "out": out, "score": score, "game": "AAA@BBB", "line": 1.5, **({"player": player} if player else {})}


def test_fits_group_by_game_skip_retired_and_out_and_flag_conflicts():
    cards = [_card("tpm:a", "tpm", "over", "1", "P One", lean=True), _card("tpm:b", "tpm", "under", "1", "P One"),
             _card("tpm:c", "tpm", "over", "1", "P Two", out=True), _card("ra:d", "ra", "over", "1", "P Three", status="Retired"),
             _card("side:e", "side", "team", "1"), _card("total:f", "total", "over", "2", score=None, status="Watching")]
    F = closer.fits(cards, {"1": {"start": "x"}, "2": {}})
    g = {x["eid"]: x for x in F["games"]}
    assert F["total"] == 4 and g["1"]["n"] == 3 and g["1"]["lean"] == 1          # out player and retired trend are left out
    assert g["1"]["conflicts"] == 1                                              # P One has an over and an under trend
    assert g["1"]["fits"][0]["s"] == "Leaning"                                   # leaning sorts first
    assert F["games"][0]["eid"] == "1" and F["players"] == {"P One": 2}


def test_research_mode_includes_untested_trends_but_never_scores_them():
    G = make_games(n_days=30)
    H = D.History(G)
    t = {"id": "side:t", "mkt": "side", "bet": "team", "when": [["home", "eq", 1]], "label": "home", "mech": "market", "fam": "t"}
    st = {"side:t": {"n": 3, "tested": False, "bh": False, "status": "Watching", "tier": "Pass", "score": None, "parts": None}}
    day = G[-1]["d"]
    import patterns.data as DD
    DD.latest_game_lines = lambda d: {"1": {"home": "AAA", "away": "BBB", "start": None, "sp": -3.5, "tot": 220.5, "mv": None}}
    assert closer.todays_matches(H, [t], st, day, research=False) == []
    cards = closer.todays_matches(H, [t], st, day, research=True)
    assert cards and all(c["score"] is None and c["tier"] == "Pass" and c["status"] == "Watching" for c in cards)


# ---------------------------------------------------------------- the outside timer keeps Patterns current
def test_new_day_hook_refreshes_only_when_research_is_today_and_patterns_is_not(monkeypatch):
    from agent import run as AR, research
    calls = []
    monkeypatch.setattr(research, "et_today", lambda: date.fromisoformat("2026-12-07"))
    monkeypatch.setattr(AR, "patterns_run", lambda state, why="", only_if_stale=False: calls.append((state, why)))
    files = {"players.json": {"date": "2026-12-07"}, "patterns/patterns.json": {"day": "2026-12-06"}}
    monkeypatch.setattr(AR.store, "load", lambda name, default=None: files.get(name, default))
    AR.patterns_new_day()
    assert calls == [(None, "new day")]                                  # stale day + today's research: refresh
    calls.clear()
    files["patterns/patterns.json"] = {"day": "2026-12-07"}
    AR.patterns_new_day()
    assert calls == []                                                   # already today's: nothing to do
    files["patterns/patterns.json"] = {"day": "2026-12-06"}
    files["players.json"] = {"date": "2026-12-06"}
    AR.patterns_new_day()
    assert calls == []                                                   # research has not produced today's slate yet: wait


def test_patterns_run_skips_when_fresh_and_never_raises(monkeypatch):
    from agent import run as AR, research
    monkeypatch.setattr(research, "et_today", lambda: date.fromisoformat("2026-12-07"))
    now = AR.store.now()
    monkeypatch.setattr(AR.store, "load", lambda name, default=None: {"day": "2026-12-07", "updated": AR.store.iso(now)})
    ran = []
    import patterns.run as PR
    monkeypatch.setattr(PR, "run", lambda *a, **k: ran.append(1))
    AR.patterns_run(None, only_if_stale=True)
    assert ran == []                                                     # fresh and today's: skipped
    monkeypatch.setattr(PR, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    AR.patterns_run(None)                                                # a failure is caught: it must never fail the agent run


# ---------------------------------------------------------------- game stacks / SGP
def _leg(pid, stat, bet, p_over, price=1.9):
    return {"pid": pid, "stat": stat, "bet": bet, "p_over": p_over, "p_leg": p_over if bet == "over" else 1 - p_over, "price": price}


def test_sgp_independent_legs_match_product():
    from patterns import stack as SK
    legs = [_leg("a", "tpm", "over", 0.5), _leg("b", "tpm", "over", 0.4)]
    M = [[1.0, 0.0], [0.0, 1.0]]
    m = SK.hit_masks(legs, M, 1)
    joint = (m[0] & m[1]).bit_count() / SK.N_DRAWS
    assert abs(joint - 0.5 * 0.4) < 0.025


def test_sgp_correlation_raises_joint_and_under_side_flips():
    from patterns import stack as SK
    legs = [_leg("a", "pts", "over", 0.5), _leg("b", "pts", "over", 0.5)]
    hi = SK.hit_masks(legs, [[1, .6], [.6, 1]], 1)
    lo = SK.hit_masks(legs, [[1, 0], [0, 1]], 1)
    assert (hi[0] & hi[1]).bit_count() > (lo[0] & lo[1]).bit_count() * 1.3
    u = [_leg("a", "pts", "under", 0.5), _leg("b", "pts", "over", 0.5)]
    mx = SK.hit_masks(u, [[1, .6], [.6, 1]], 1)
    assert (mx[0] & mx[1]).bit_count() < (lo[0] & lo[1]).bit_count()   # an under with a correlated over fights itself


def test_cholesky_repairs_bad_matrix_and_odds_format():
    from patterns import stack as SK
    L = SK.cholesky([[1, .9, -.9], [.9, 1, .9], [-.9, .9, 1]])
    assert len(L) == 3
    assert SK.fmt_am(2.5) == "+150" and SK.fmt_am(1.91) == "-110"


def test_sgp_grading_void_push_and_win(tmp_path, monkeypatch):
    from patterns import stack as SK
    monkeypatch.setattr(SK.config, "DATA", tmp_path)
    (tmp_path / "dk").mkdir()
    json.dump({"props": {"k1": {"actual": 3, "res": "ok"}, "k2": {"actual": 9, "res": "ok"}, "k3": {"actual": 5, "res": "ok"}}},
              open(tmp_path / "dk" / "2026-12-01.json", "w"))
    mk = lambda keys, bets: {"day": "2026-12-01", "k": len(keys), "joint": .3, "product": .28, "fair": 3.3, "straight": 3.6, "result": None,
                             "legs": [{"key": k, "line": ln, "bet": b, "price": 1.9} for (k, ln), b in zip(keys, bets)]}
    win = mk([("k1", 1.5), ("k2", 7.5)], ["over", "over"])
    loss = mk([("k1", 1.5), ("k2", 7.5)], ["over", "under"])
    push = mk([("k1", 3), ("k2", 7.5)], ["over", "over"])
    pend = mk([("k1", 1.5), ("zz", 7.5)], ["over", "over"])
    SK.grade_sgps([win, loss, push, pend])
    assert win["result"] == "win" and loss["result"] == "loss" and push["result"] == "void" and pend["result"] is None
    L = SK.sgp_ledger([win, loss, push])["2"]
    assert L["graded"] == 2 and L["wins"] == 1 and L["units_straight"] == round(2.6 - 1, 2)


def test_script_mechanisms_do_not_stack_a_bet():
    from patterns import stack as SK
    mk = lambda t, m, st: {"eid": "1", "mkt": "tpm", "pid": "p", "stat": "tpm", "status": st, "lean": False, "bet": "over", "mech": m, "trend": t,
                           "player": "X", "line": 1.5, "price": 1.9, "key": "k", "label": t, "out": False}
    cards = [mk("a", "form", "Building"), mk("b", "form", "Building"), mk("c", "environment", "Consider"), mk("d", "minutes", "Building")]
    b = SK.bets_of_game("1", cards, "neutral", "moderate", {}, None)[0]
    assert b["mechs"] == ["form", "minutes"] and b["score"] == 1.2      # two form trends count once; environment sets the script, not the score


def test_under_bet_shows_moved_only_when_its_own_line_or_price_moved():
    # Dec 11: unders showed "moved from 1.5" with the line unchanged (the over price was compared to the under price).
    from patterns import stack as SK
    base = {"eid": "1", "mkt": "tpm", "pid": "p", "stat": "tpm", "status": "Building", "lean": False, "bet": "under", "mech": "form", "trend": "t",
            "player": "X", "line": 1.5, "price": 1.85, "key": "k", "label": "t", "out": False}
    same = SK.bets_of_game("1", [dict(base, now=[1.5, 2.0, 1.85])], "neutral", "moderate", {}, None)[0]
    assert same["line0"] is None and same["price0"] is None and same["price"] == 1.85
    priced = SK.bets_of_game("1", [dict(base, now=[1.5, 2.1, 1.75])], "neutral", "moderate", {}, None)[0]
    assert priced["line0"] is None and priced["price0"] == 1.85 and priced["price"] == 1.75 and priced["line"] == 1.5
    moved = SK.bets_of_game("1", [dict(base, now=[2.5, 1.9, 1.9])], "neutral", "moderate", {}, None)[0]
    assert moved["line0"] == 1.5 and moved["line"] == 2.5 and moved["price"] == 1.9


def test_recent_games_newest_first_and_live_flag():
    """Each trend keeps its 10 most recent fired games (newest first); LIVE only for games after registration."""
    from patterns import stats as S
    bets = [{"day": f"2026-12-{d:02d}", "win": d % 2, "odds": 1.91, "pf": 0.5, "home": None, "fav": None,
             "info": {"m": "total", "t": "AAA", "o": "BBB", "tot": 220.5, "sc": [110.0, 112.0], "b": "over", "st": None}} for d in range(1, 15)]
    out = S.judge(bets, "2026-12-10")
    r = out["recent"]
    assert len(r) == 10 and r[0]["d"] == "2026-12-14" and r[-1]["d"] == "2026-12-05"
    assert [x["d"] for x in r if x["live"]] == ["2026-12-14", "2026-12-13", "2026-12-12", "2026-12-11"]
    assert r[0]["w"] == 0 and r[1]["w"] == 1 and r[0]["m"] == "total"
    bare = S.judge([{k: v for k, v in b.items() if k != "info"} for b in bets], "2026-12-10")
    assert "recent" not in bare          # baselines carry no game detail


def test_game_overview_only_confident_consider_and_flags_moved_line():
    from patterns import stack as SK
    lines = {"1": {"home": "MEM", "away": "SA", "sp": 8.5, "tot": 219.5}}
    mk = lambda tier, bet, tid, **k: {"eid": "1", "mkt": "ra", "bet": bet, "tier": tier, "status": "Building", "trend": tid, "text": "X " + bet + tid,
                                      "label": "L", "mech": "form", "pid": "p", "out": False, **k}
    cards = [mk("Pass", "under", "low", tier0="Consider", moved="game total is now 219.5; the rule (216 or less) only held at the opening line", gate="on"),
             mk("Pass", "over", "other"), mk("Confident", "over", "plain"),
             mk("Consider", "under", "lift", moved="game total is now 219.5; x", gate="lifted")]
    gate = {"lift": {"moved": {"n": 42, "hit": 0.64, "mkt": 0.5}}}
    ov = SK.game_overview(cards, lines, None, "2026-12-08", gate)["1"]
    assert len(ov["items"]) == 3                                   # plain Pass cards never show on the Overview
    gated = next(i for i in ov["items"] if i["x"] == "X underlow")
    assert gated["moved"] and gated["tier"] == "Consider" and ov["items"][-1] is gated and ov["moved"] == 1
    lift = next(i for i in ov["items"] if i["x"] == "X underlift")
    assert lift["moved"] is None and "42 past bets" in lift["lifted"]


def test_line_gate_study():
    from patterns import gate as GT
    t = {"id": "ra:u", "mkt": "ra", "bet": "under", "when": [["total", "le", 216]], "label": "low"}
    assert GT.broken(t, {"total": 219.5}) and GT.broken(t, {"total": 215}) is None and GT.broken(t, {"total": None}) is None
    assert GT.line_conds({"mkt": "total", "when": [["total", "le", 216]]}) == []        # game totals already use the live line
    row = lambda tot, actual: {"actual": actual, "dnp": False, "F": {"open": {"total": 215, "_L": [8.5, 1.9, 1.9]}}, "gclose": {"total": tot}}
    S = GT.study([t], {"ra": [row(219, 5)] * 30 + [row(219, 12)] * 5 + [row(214, 12)] * 10})["ra:u"]
    assert S["moved"]["n"] == 35 and S["held"]["n"] == 10 and S["gate"] == "lifted"
    assert GT.study([t], {"ra": [row(219, 12)] * 40})["ra:u"]["gate"] == "on"
