"""The trends Patterns follows. Every trend is written down BEFORE it is tested (thresholds are fixed here, never tuned
to results), with the mechanism that would make it real. Outside ideas arrive as 'leads' (see leads.py) and start
their own forward clock the day they are registered.

A trend = {id, mkt, bet, when: [[feature, op, value], ...], label, mech, why}
  mkt  'side'  one row per team per game; bet is always 'team' (back that team against the spread)
       'total' one row per game; bet is 'over' or 'under'
       'tpm' / 'ra' (and later 'pts', 'ast', 'reb') one row per player prop; bet is 'over' or 'under'
"""
OPS = {"ge": lambda v, t: v >= t, "le": lambda v, t: v <= t, "eq": lambda v, t: v == t}
SYM = {"ge": "≥", "le": "≤", "eq": "="}

FEATURES = {
    "side": {"rest", "opp_rest", "rest_adv", "g4", "opp_g4", "last_margin", "opp_last_margin", "ats10", "opp_ats10",
             "sp", "home", "fav", "total", "tot_gap", "road_run", "sp_move", "streak", "opp_streak", "lost_last_mtg", "h2h_cov5"},
    "total": {"total", "sp_abs", "min_rest", "any_b2b", "both_rested", "pace_env", "tot_gap", "ou_avg", "tot_move", "h2h_ou5"},
}
PROP_FEATURES = {"line", "l10", "gap_pct", "gap_season_pct", "hit10", "min_trend", "rest", "start_rate", "opp_rel", "total",
                 "team_sp_abs", "line_move"}
CLOSE_ONLY = {"line_move"}           # needs the closing line: the trend is bet at the closing price, the rest at the morning price
PROP_MARKETS = ["tpm", "ra"]         # first trial markets; add "pts", "ast", "reb" here to widen the search later
MARKETS = ["side", "total"] + PROP_MARKETS


def features_for(mkt):
    return PROP_FEATURES if mkt in PROP_MARKETS or mkt in ("pts", "ast", "reb") else FEATURES[mkt]


# mechanism tag -> (why it can work, why it may not). The Dissector writes these onto every card.
MECH = {
    "fatigue": ("Tired legs and managed minutes cost efficiency; the book shades the line, but not always enough.",
                "Books already shade back-to-backs, and the effect is small next to talent gaps."),
    "motivation": ("Teams often respond to a blowout loss (or coast after a blowout win); lines can lag the swing.",
                   "'Bounce-back' stories are heavily publicized, so the market may already price them."),
    "market": ("Public money leans toward favorites and recent winners, which can inflate a number.",
               "Sharp money corrects these quickly; a trend that old is usually priced in."),
    "regression": ("A hot or cold run against the number tends to pull back toward the team's true level.",
                   "Streaks are partly real (health, role changes), so regression can be wrong for months."),
    "pace": ("A total set above or below recent scoring can lag a real change in pace or style.",
             "Totals are the most efficient NBA market; recent form is the first thing books look at."),
    "blowout": ("In lopsided games starters sit the fourth quarter, which trims counting stats and total points.",
                "Only matters if the game is actually lopsided; many 10-point spreads stay close."),
    "minutes": ("Minutes are the biggest driver of any counting stat; a rise or fall can lead the line.",
                "Rotations shift again fast (injuries return), and the book sees minutes too."),
    "matchup": ("An opponent that gives up more (or less) of a stat than the league average changes the volume.",
                "One 10-game window of opponent data is noisy, and defenses change with injuries."),
    "form": ("A line far from a player's recent average, or one he keeps clearing, signals a role or shot-mix change.",
             "Books see form; a streak against one number can end the moment the line catches up."),
    "environment": ("High-total or low-total games change possessions, shots and rebounds for everyone.",
                    "The line for the player already includes the game's total in most books."),
}


def _t(tid, mkt, bet, when, label, mech, fam):
    return {"id": tid, "mkt": mkt, "bet": bet, "when": [list(w) for w in when], "label": label, "mech": mech, "fam": fam}


def seed():
    T = []
    # ---- game sides (back the team against the spread)
    S = [
        ("rest_edge", [("rest_adv", "ge", 2), ("opp_rest", "eq", 1)], "Rested team (2+ days more than the opponent) against a team on the second night of a back-to-back", "fatigue", "schedule"),
        ("rest_edge_home", [("rest_adv", "ge", 2), ("opp_rest", "eq", 1), ("home", "eq", 1)], "Rested HOME team against a back-to-back road team", "fatigue", "schedule"),
        ("opp_3in4", [("opp_g4", "ge", 2), ("rest", "ge", 2)], "Rested team (2+ days) against an opponent on its third game in four nights", "fatigue", "schedule"),
        ("home_vs_3in4", [("opp_g4", "ge", 2), ("home", "eq", 1)], "Home team against a road team on its third game in four nights", "fatigue", "schedule"),
        ("bounce_back", [("last_margin", "le", -15)], "Team coming off a 15+ point loss", "motivation", "situation"),
        ("opp_letdown", [("opp_last_margin", "ge", 15)], "Team facing an opponent coming off a 15+ point win", "motivation", "situation"),
        ("home_dog", [("home", "eq", 1), ("sp", "ge", 3)], "Home underdog of 3+ points", "market", "market"),
        ("home_dog_big", [("home", "eq", 1), ("sp", "ge", 7)], "Home underdog of 7+ points (fading a big road favorite)", "market", "market"),
        ("ats_hot", [("ats10", "ge", 0.7)], "Team that covered 70%+ of its last 10", "regression", "streak"),
        ("ats_cold", [("ats10", "le", 0.3)], "Team that covered 30% or less of its last 10", "regression", "streak"),
        ("opp_ats_hot", [("opp_ats10", "ge", 0.7)], "Team facing an opponent that covered 70%+ of its last 10", "regression", "streak"),
        ("pickem_rested_road", [("home", "eq", 0), ("sp", "ge", -2), ("sp", "le", 2), ("rest_adv", "ge", 1)], "Rested road team in a pick'em (spread within 2)", "fatigue", "schedule"),
        ("steam_with", [("sp_move", "le", -1)], "Team the line moved toward by 1+ point since the open (steam)", "market", "market"),
        ("steam_against", [("sp_move", "ge", 1)], "Team the line moved against by 1+ point since the open (contrarian)", "market", "market"),
    ]
    # Dec 8 (Trend of the game): streaks, revenge and head-to-head runs, registered so they are tested from today
    S += [
        ("fav_off_l2", [("streak", "le", -2), ("fav", "eq", 1)], "Favorite coming off 2+ straight losses", "motivation", "situation"),
        ("vs_fav_off_l2", [("opp_streak", "le", -2), ("fav", "eq", 0)], "Underdog facing a favorite that lost its last 2+", "motivation", "situation"),
        ("dog_off_w3", [("streak", "ge", 3), ("fav", "eq", 0)], "Underdog on a 3+ game winning streak", "market", "situation"),
        ("win_streak4", [("streak", "ge", 4)], "Team on a 4+ game winning streak", "regression", "streak"),
        ("loss_streak4", [("streak", "le", -4)], "Team on a 4+ game losing streak", "regression", "streak"),
        ("revenge", [("lost_last_mtg", "eq", 1)], "Team that lost the last meeting (revenge spot)", "motivation", "h2h"),
        ("h2h_cover_run", [("h2h_cov5", "ge", 0.75)], "Team that covered 3 of 4 or better in the last meetings (continuation)", "regression", "h2h"),
        ("h2h_fade_run", [("h2h_cov5", "le", 0.25)], "Team that failed to cover 3 of 4 or worse in the last meetings (bounce back)", "regression", "h2h"),
    ]
    for tid, when, label, mech, fam in S:
        T.append(_t("side:" + tid, "side", "team", when, label, mech, fam))
    # ---- game totals
    O = [
        ("over_low_gap", "over", [("tot_gap", "le", -6)], "Total 6+ below the two teams' recent scoring", "pace", "pace"),
        ("under_high_gap", "under", [("tot_gap", "ge", 6)], "Total 6+ above the two teams' recent scoring", "pace", "pace"),
        ("over_hot", "over", [("ou_avg", "ge", 0.65)], "Both teams' last 10 hit the over 65%+ (continuation)", "regression", "streak"),
        ("under_cold", "under", [("ou_avg", "le", 0.35)], "Both teams' last 10 hit the over 35% or less (continuation)", "regression", "streak"),
        ("under_hot", "under", [("ou_avg", "ge", 0.65)], "Both teams' last 10 hit the over 65%+ (fade it)", "regression", "streak"),
        ("over_cold", "over", [("ou_avg", "le", 0.35)], "Both teams' last 10 hit the over 35% or less (fade it)", "regression", "streak"),
        ("under_b2b", "under", [("any_b2b", "eq", 1)], "At least one team on the second night of a back-to-back", "fatigue", "schedule"),
        ("over_rested", "over", [("both_rested", "eq", 1)], "Both teams rested 3+ days", "fatigue", "schedule"),
        ("under_blowout", "under", [("sp_abs", "ge", 10)], "Spread of 10+ (blowout garbage time)", "blowout", "script"),
        ("over_high_total", "over", [("total", "ge", 232)], "Total of 232+", "environment", "market"),
        ("under_low_total", "under", [("total", "le", 216)], "Total of 216 or less", "environment", "market"),
        ("tot_steam_over", "over", [("tot_move", "ge", 1.5)], "Total moved up 1.5+ since the open", "market", "market"),
        ("tot_steam_under", "under", [("tot_move", "le", -1.5)], "Total moved down 1.5+ since the open", "market", "market"),
    ]
    O += [
        ("h2h_under_run", "under", [("h2h_ou5", "le", 0.25)], "Under hit 3 of 4 or more in the last meetings (continuation)", "pace", "h2h"),
        ("h2h_over_run", "over", [("h2h_ou5", "ge", 0.75)], "Over hit 3 of 4 or more in the last meetings (continuation)", "pace", "h2h"),
    ]
    for tid, bet, when, label, mech, fam in O:
        T.append(_t("total:" + tid, "total", bet, when, label, mech, fam))
    # ---- player props (the same shapes for each market; thresholds are relative so they carry across 3PM and R+A)
    P = [
        ("over_hit8", "over", [("hit10", "ge", 0.8)], "Cleared this line in 8+ of his last 10 (continuation)", "form", "streak"),
        ("under_hit2", "under", [("hit10", "le", 0.2)], "Cleared this line in 2 or fewer of his last 10 (continuation)", "form", "streak"),
        ("under_after_hit8", "under", [("hit10", "ge", 0.8)], "Cleared this line in 8+ of his last 10 (fade it)", "regression", "streak"),
        ("over_after_hit2", "over", [("hit10", "le", 0.2)], "Cleared this line in 2 or fewer of his last 10 (fade it)", "regression", "streak"),
        ("over_line_low", "over", [("gap_pct", "le", -0.15)], "Line 15%+ below his last-10 average", "form", "form"),
        ("under_line_high", "under", [("gap_pct", "ge", 0.15)], "Line 15%+ above his last-10 average", "form", "form"),
        ("over_minutes_up", "over", [("min_trend", "ge", 3)], "Minutes up 3+ over his last 5 versus his last 20", "minutes", "role"),
        ("under_minutes_down", "under", [("min_trend", "le", -3)], "Minutes down 3+ over his last 5 versus his last 20", "minutes", "role"),
        ("under_b2b", "under", [("rest", "eq", 1)], "Second night of a back-to-back", "fatigue", "schedule"),
        ("over_rested", "over", [("rest", "ge", 3)], "3+ days of rest", "fatigue", "schedule"),
        ("over_soft_opp", "over", [("opp_rel", "ge", 1.06)], "Opponent allows 6%+ more of this stat than the league average", "matchup", "matchup"),
        ("under_tough_opp", "under", [("opp_rel", "le", 0.94)], "Opponent allows 6%+ less of this stat than the league average", "matchup", "matchup"),
        ("over_high_total", "over", [("total", "ge", 232)], "Game total of 232+", "environment", "environment"),
        ("under_low_total", "under", [("total", "le", 216)], "Game total of 216 or less", "environment", "environment"),
        ("under_blowout", "under", [("team_sp_abs", "ge", 10), ("start_rate", "ge", 0.8)], "Usual starter in a game with a spread of 10+", "blowout", "script"),
        ("over_steam", "over", [("line_move", "ge", 0.5)], "Line rose half a point or more since the morning", "market", "market"),
        ("under_steam", "under", [("line_move", "le", -0.5)], "Line fell half a point or more since the morning", "market", "market"),
    ]
    for m in PROP_MARKETS:
        for tid, bet, when, label, mech, fam in P:
            T.append(_t(f"{m}:{tid}", m, bet, when, label, mech, fam))
    return T


def validate(t):
    """A lead/trend is valid if its market, bet and every feature are known. Returns (ok, why-not)."""
    try:
        mkt, bet = t["mkt"], t["bet"]
        if mkt not in MARKETS and mkt not in ("pts", "ast", "reb"):
            return False, f"unknown market {mkt}"
        if (mkt == "side" and bet != "team") or (mkt != "side" and bet not in ("over", "under")):
            return False, f"bad bet {bet} for {mkt}"
        if not str(t["id"]).strip() or not t["when"]:
            return False, "needs an id and at least one condition"
        ok = features_for(mkt)
        for f, op, v in t["when"]:
            if f not in ok or op not in OPS:
                return False, f"unknown feature or operator: {f} {op}"
            float(v)
        return True, ""
    except Exception as e:
        return False, f"malformed: {e}"


def needs_close(t):
    return any(w[0] in CLOSE_ONLY for w in t["when"])
