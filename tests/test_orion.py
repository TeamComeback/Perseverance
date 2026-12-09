import math

from agent import orion, store


def test_nb_tail_matches_poisson_and_edges():
    # Poisson(2): P(X>=1) = 1 - e^-2
    assert abs(orion.nb_tail(2.0, 1.0, 1) - (1 - math.exp(-2))) < 1e-9
    assert orion.nb_tail(3.0, 1.5, 0) == 1.0
    assert orion.nb_tail(0.0, 1.5, 1) == 0.0
    # over-dispersion fattens the tail
    assert orion.nb_tail(3.0, 2.0, 8) > orion.nb_tail(3.0, 1.0, 8)


def test_tipoff_state_keeps_the_pregame_mean():
    pre = {"mean": 6.0, "sd": 2.8, "min": 30}
    st = orion.player_live(pre, 0, 0, 1, 720)
    assert abs(st["lam"] - 6.0) < 1e-6 and st["tl"] == 1.0


def test_live_chance_moves_with_the_game():
    pre = {"mean": 6.0, "sd": 2.8, "min": 30}
    early = orion.p_over(orion.player_live(pre, 0, 0, 1, 720), 5.5)
    hot = orion.p_over(orion.player_live(pre, 5, 14, 2, 300), 5.5)          # 5 at half: one more clears it
    cold = orion.p_over(orion.player_live(pre, 0, 14, 2, 300), 5.5)
    assert hot > early > cold
    assert orion.p_over(orion.player_live(pre, 6, 20, 3, 100), 5.5) == 1.0   # already over
    # garbage time and foul trouble cut the minutes left
    a = orion.player_live(pre, 2, 24, 4, 500, pf=2, margin=4)
    b = orion.player_live(pre, 2, 24, 4, 500, pf=2, margin=25)
    assert b["ml"] < a["ml"]


def test_game_script_is_centered_on_the_score_plus_the_rest():
    g = orion.game_live(-4.0, 220.0, 60, 50, 3, 720)                      # half done
    assert abs(g["mar_mu"] - (10 - 2)) < 1e-6 and abs(g["tot_mu"] - (110 + 110)) < 1e-6


def test_record_scores_against_the_price():
    G = [{"graded": "won", "u_k": 1.0, "price_p": 0.48, "stat": "pts", "period": 2, "edge": 0.1},
         {"graded": "lost", "u_k": -1.0, "price_p": 0.48, "stat": "pts", "period": 3, "edge": 0.25}]
    r = orion.record(G)
    assert r["all"]["n"] == 2 and r["all"]["w"] == 1 and r["by_edge"]["20%+"]["n"] == 1


def test_held_bet_better_number_alert(monkeypatch):
    monkeypatch.setattr(orion, "params", lambda: dict(orion.DEFAULTS))
    G = {"players": {"9": {"s": {"reb": [6.0, 3, 4, 4, 5, 6, 6, 7, 8, 10]}, "min": 30}}}
    box = {"players": {"9": {"min": 16, "pts": 4, "reb": 1, "ast": 1, "tpm": 0, "pf": 1, "team": "home", "name": "J. Doe"}},
           "period": 2, "clock": 0, "hs": 50, "as": 48, "home": "BOS", "away": "ATL", "detail": "Halftime"}
    h = {"bet": "b1", "leg": 0, "market": "player_rebounds", "stat": "reb", "side": "under", "point": 3.5, "player_id": "9"}
    # Kalshi prices 4.5 under at only 40c while the live model has him well under
    K = {"9|reb": {"ladder": [[2.5, 0.8], [4.5, 0.6], [6.5, 0.3]]}}
    out = orion._held_live(h, G, box, 2, K)
    assert out and 0 < out["p"] < 1
    assert any("Under 4.5" in a["text"] for a in out["better"])


def test_params_are_bounded(monkeypatch):
    monkeypatch.setattr(store, "load", lambda n, d=None: {"orion": {"gap_s": 5, "loop_min": 99, "edge_min": 0.9}} if n == "overseer.json" else d)
    p = orion.params()
    assert p["gap_s"] == 60 and p["loop_min"] == 11 and p["edge_min"] == 0.2
