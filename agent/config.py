"""Perseverance — paper sports-betting agent. All money here is fake."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("PERSEVERANCE_DATA", ROOT / "docs" / "data"))

# ---- The race ---------------------------------------------------------------
START_BANKROLL = 100.0
MIN_STAKE = 5.0            # the one fixed rule: every bet is at least $5 (agent and you)
GOAL = 1000.0
BUST_LINE = 5.0           # cash below this with nothing open = run over
# Runs the owner has asked to end, by run number. The agent stops placing bets in that run, its open bets settle,
# and the run is archived and the next one starts from START_BANKROLL (HQ item t20261123run3, owner answer to q10).
END_RUNS = {2: "Ended by the owner on Nov 23 (HQ q10: end run #2, start run #3 at $100). Open bets settled first; bets and record kept."}
AUTO_RESTART = True        # after a bust or a win, start a new run (lessons carry over)

# ---- The Odds API budget (paid 20K plan from Nov 17 2026) ----------------------
API_BASE = "https://api.the-odds-api.com/v4"
API_KEY = os.environ.get("ODDS_API_KEY", "")
MOCK = os.environ.get("ODDS_MOCK") == "1"
MONTHLY_CREDITS = int(os.environ.get("ODDS_MONTHLY_CREDITS", "20000"))
RESET_DAY = int(os.environ.get("ODDS_RESET_DAY", "1"))    # credits refill on the 1st of the month, whatever day is billed (seen Dec 1; the-odds-api.com FAQ)
PAID_MIN_PLAN = 1000       # a key whose plan (used + remaining) is smaller is the old free key: that balance now
                           # belongs to the 2H-Comeback bot (owner, Nov 17), so the agent spends nothing on it
RESERVE_CREDITS = 300      # never spend below this — the hard floor
OTHER_APPS_FLOOR = 60      # other apps on the same key stop buying odds below this balance (none share the paid key)
RUN_CAP = 150              # most credits one run may spend: a runaway guard
# Credit split (owner, Dec 9 2026). This cycle (ends Dec 17): the Backtester's cap is raised once to 7,600 so ~3,000 spare
# credits buy the steals/blocks history (synapse.py), and the sharp reference is held to 1,200 (it uses ~65 a day) so the
# daily budget for everything else stays whole. From Dec 17: Backtester 3,000, sharp 2,000, steals/blocks live pulls
# inside the day budget (synapse.SHADOW_MK_DAILY), and non-NBA boards scanned every other run (thin_other()).
_NEW_SPLIT = __import__("datetime").datetime.now(__import__("datetime").timezone.utc) >= __import__("datetime").datetime(2026, 12, 17, tzinfo=__import__("datetime").timezone.utc)
BACKTEST_MONTHLY = 3000 if _NEW_SPLIT else 7600   # credits per billing cycle the Backtester may spend (its own ledger)
SYNAPSE_BT_CREDITS = 3000  # most the one-time steals/blocks history may spend
PACE_HEADROOM = 0.15       # a run may be this far ahead of the day's even pace
DAY_START_ET, DAY_END_ET = 9, 25   # the betting day the pace is spread over (9am to 1am ET)
# Cadence (multi-agent framework, Nov 17): the in-program agents ride the 15-minute outside timer
SCOUT_PRE_H = 4            # Scout: NBA every run when the first tip is this close, otherwise hourly
SCOUT_EVERY_MIN = 55       # Scout: any other board at most this often
CLOSER_MIN = 20            # Closer: buy a closing price for open bets tipping within this many minutes
PROP_REFRESH_ET = (10.0, 13.0)         # Prop Pricer day slots (ET hours), every game still to play. The 5pm slot was retired Dec 15 2026:
                                       # each game now gets its own two looks near ITS tip instead of every evening wave re-buying every game.
PROP_INJ_WINDOW = (30, 50)             # minutes before a game's tip: a look after the final injury report (out 45-60 min before tip)
PROP_LATE_WINDOW = (15, 30)            # minutes before its tip: the last look, when the sharp money has come in (props.run skips games under 15 min)
PROP_PRE_TIP_H = 1.0                   # legacy, no longer used
PROP_STATS_PER_GAME = 5      # Prop Pricer: stat markets bought per game (was 3 on the free key)

# ---- Boost window (owner, Dec 17 2026): the Odds API plan is 100,000 credits until Jan 1, then back to the smaller plan ----
# While the key's plan (used + remaining, recorded by odds.Budget on every call) is at least BOOST_MIN_PLAN, the research and
# live jobs run at BOOST_* sizes and the throttles built for 20,000 credits are lifted. The moment the plan reads smaller
# again every function below returns the ordinary constant, with no deploy and no one remembering to switch it off.
# Bet rules are untouched: edge bars, stakes, the $5 minimum, the ten books. More credits buy more looks, not more bets.
BOOST_MIN_PLAN = 50000
BOOST_RUN_CAP = 400            # most one run may spend
BOOST_BACKTEST = 20000         # Backtester allotment for the cycle (late-move study, closing lines, prop closes)
BOOST_SHARP_MONTHLY = 3000     # sharp reference, per cycle
BOOST_SHARP_DAILY = 300        # and per ET day
BOOST_ORION_DAILY = 1500       # Orion live confirmations a day (ordinary: 250)
BOOST_SHADOWMK_DAILY = 500     # steals/blocks lines a day (ordinary: 120)
BOOST_BACKTEST_EVERY_H = 20    # Backtester nightly instead of weekly while boosted
_boost_cache = {"at": 0.0, "v": False}


def boost_on():
    """True while the odds key's plan is the big one. Reads budget.json at most once a minute; any problem reads as False."""
    import time as _t
    if _t.time() - _boost_cache["at"] < 60:
        return _boost_cache["v"]
    v = False
    try:
        from . import store
        b = store.load("budget.json", {}) or {}
        plan = b.get("plan") or ((b.get("remaining") or 0) + (b.get("used") or 0))
        v = plan >= BOOST_MIN_PLAN
    except Exception:
        v = False
    _boost_cache.update(at=_t.time(), v=v)
    return v


def run_cap():
    return BOOST_RUN_CAP if boost_on() else RUN_CAP


def backtest_monthly():
    return BOOST_BACKTEST if boost_on() else BACKTEST_MONTHLY


def sharp_monthly():
    return BOOST_SHARP_MONTHLY if boost_on() else SHARP_MONTHLY


def sharp_daily():
    return BOOST_SHARP_DAILY if boost_on() else SHARP_DAILY


def prop_stats_per_game():
    return 6 if boost_on() else PROP_STATS_PER_GAME


# Prop Pricer's early look (boost only): 70-100 min before tip, before the injury report, so the move into the report is on record
PROP_EARLY_WINDOW = (70, 100)
ANCHOR_MIN_EDGE = 0.03       # prop bar once probabilities are market-anchored (agent/anchor.py): honest edges are small.
                             # prop_min_edge (strategy param) still applies if the anchor has no fit.
RUNS_PER_DAY = 3           # (legacy unit pacing, kept for old budget files)
PROPS_UNITS = 3
UNITS_PER_DAY = RUNS_PER_DAY + PROPS_UNITS
REGIONS = "us"             # fallback only; requests name the books below instead

# ---- OWNER RULE: books (the owner set this; the agent and strategist must NOT change it) ----
# Updated by the owner on Oct 30 2026: the sportsbooks licensed in New York that The Odds API
# covers, plus the Kalshi and Polymarket (US) exchanges. The agent reads odds from, compares prices
# across, and places bets at only these books. Closing lines for CLV come from the same list.
# This is a plain constant, not a tunable parameter, so the adaptation loop and the overnight
# strategist cannot reach it.
# Every group of 10 books bills as one region, so this list is capped at 10 to keep the cost of a
# scan the same as before.
#  - "williamhill_us" is Caesars; it and Fanatics only return odds on a PAID Odds API plan.
#  - "espnbet" is theScore Bet (formerly ESPN Bet). bet365 and Bally Bet are licensed in NY but
#    bet365 is not in The Odds API's US list, and Bally Bet was left out to stay at 10.
#  - Kalshi and Polymarket are exchanges, not sportsbooks: prices carry a trading fee instead of
#    vig (see EXCHANGE_FEE). Polymarket's US platform blocks New York residents and New York is
#    suing Kalshi over sports contracts, so treat both as price references for paper betting.
ALLOWED_BOOKS = ("draftkings", "fanduel", "williamhill_us", "betmgm", "betrivers", "fanatics",
                 "espnbet", "hardrockbet", "kalshi", "polymarket_us")
# Sharp-book REFERENCE (Dec 2 2026, owner: "Circa is a very sharp sportsbook... what the sharpest bookmakers think against our
# line and other books"). These are NEVER bettable and NEVER touch ALLOWED_BOOKS or any bet decision: agent/sharp.py reads
# them into its own files (docs/data/sharp/) and only compares. One call can name up to 10 books for the price of one
# region, so all six cost the same as one. Circa and Pinnacle are on paid plans only.
SHARP_BOOKS = ("circasports", "pinnacle", "novig", "prophetx", "lowvig", "betonlineag")
SHARP_NAMES = {"circasports": "Circa", "pinnacle": "Pinnacle", "novig": "Novig", "prophetx": "ProphetX",
               "lowvig": "LowVig", "betonlineag": "BetOnline"}
SHARP_WEIGHTS = {"circasports": 3.0, "pinnacle": 3.0, "novig": 2.0, "prophetx": 2.0, "lowvig": 1.0, "betonlineag": 1.0}
SHARP_MONTHLY = 2000 if _NEW_SPLIT else 1200   # per billing cycle for the sharp-book reference (its own ledger, like the Backtester's)
SHARP_DAILY = 150          # and per ET day
SPREAD_K = 0.033           # win-probability change per point of spread near a pick'em (~0.4 / a 12-point game sd)
TOTAL_K = 0.03             # and per point of total
BOOK_NAMES = {"draftkings": "DraftKings", "fanduel": "FanDuel", "williamhill_us": "Caesars",
              "betmgm": "BetMGM", "betrivers": "BetRivers", "fanatics": "Fanatics",
              "espnbet": "theScore Bet", "hardrockbet": "Hard Rock Bet", "kalshi": "Kalshi",
              "polymarket_us": "Polymarket"}
EXCHANGES = {"kalshi", "polymarket_us"}
PAID_ONLY = {"williamhill_us", "fanatics"}


def book_ok(key):
    return key in ALLOWED_BOOKS


def exchange_price(dec):
    """Decimal odds after the exchange's trading fee. Kalshi charges 0.07 x p x (1-p) per $1
    contract; the same fee is assumed for Polymarket to stay conservative."""
    p = 1 / dec
    return 1 / (p + 0.07 * p * (1 - p))


def net_price(book, dec):
    return exchange_price(dec) if book in EXCHANGES else dec


# ---- Market reading ---------------------------------------------------------
MIN_BOOKS = 2              # books needed for a consensus
MAX_EV = 0.20              # an "edge" bigger than this is a stale/bad line, skip it
MAX_ARB = 0.05             # real arbs are small; a bigger one is almost always a bad line
WINDOW_MIN_H = 0.25        # only bet games starting 15 min ...
WINDOW_MAX_H = 36          # ... to 36 h from now
GRADE_AFTER_H = 3.5        # look for a final score this long after start
VOID_AFTER_D = 4           # no final after this many days = void (stake back)

SPORT_PRIORITY = {
    "americanfootball_nfl": 1.0, "basketball_nba": 1.0, "icehockey_nhl": 0.9,
    "baseball_mlb": 0.9, "americanfootball_ncaaf": 0.8, "basketball_ncaab": 0.7,
    "soccer_epl": 0.7, "soccer_uefa_champs_league": 0.7, "soccer_spain_la_liga": 0.6,
    "soccer_italy_serie_a": 0.6, "soccer_germany_bundesliga": 0.6, "soccer_usa_mls": 0.5,
    "mma_mixed_martial_arts": 0.5, "basketball_wnba": 0.6, "americanfootball_cfl": 0.4,
}
DEFAULT_PRIORITY = 0.3

# NBA markets the owner wants considered (Oct 30 2026): R+A, assists, threes, PRA as player props,
# plus moneylines, spreads, totals and team totals.
PROP_STATS = ("ra", "ast", "tpm", "pra")
TEAM_TOTALS = "team_totals"     # event-level market: bought per game in the evening NBA run


def markets_for(sport_key: str) -> str:
    if sport_key.startswith("mma") or sport_key.startswith("boxing"):
        return "h2h"
    if sport_key.startswith("soccer"):
        return "h2h,totals"
    return "h2h,spreads,totals"

# ---- Starting strategy (the agent rewrites these as it learns) -------------
DEFAULT_PARAMS = {
    "min_edge": 0.03,          # minimum expected value to take a bet
    "kelly_mult": 0.25,        # fraction of full Kelly
    "max_bet_pct": 0.08,       # largest single stake as % of equity
    "max_exposure_pct": 0.45,  # most of the bankroll that can be riding at once
    "max_bets_per_run": 6,
    "max_dec": 8.0,            # longest odds it will take on a single (+700)
    "arb_min": 0.005,          # minimum locked-in profit for an arbitrage
    "arb_pct": 0.20,           # bankroll share put into one arb
    "parlay_enabled": True,
    # NBA matchup props
    "props_enabled": True,
    "prop_min_edge": 0.04,     # minimum expected value on a player prop
    "prop_model_weight": 0.40, # how much the matchup model counts vs the market's own price
    "prop_max_bets": 4,
    "w_dvp": 0.45,             # defense vs position
    "w_sim": 0.40,             # how similar players did vs this team
    "w_h2h": 0.25,             # the player's own history vs this team
    "matchup_strength": 1.0,   # overall dial on matchup adjustments
}
# Hard guardrails: the agent (or the overnight strategist) can't go outside these.
# Wide on purpose: the strategy is the agent's to reshape. These only stop nonsense values.
BOUNDS = {
    "min_edge": (0.0, 0.15), "kelly_mult": (0.05, 1.0), "max_bet_pct": (0.05, 0.60),
    "max_exposure_pct": (0.10, 1.0), "max_bets_per_run": (1, 25), "max_dec": (1.5, 51.0),
    "arb_min": (0.0, 0.05), "arb_pct": (0.05, 0.60),
    "prop_min_edge": (0.0, 0.20), "prop_model_weight": (0.0, 1.0), "prop_max_bets": (0, 12),
    "w_dvp": (0.0, 1.5), "w_sim": (0.0, 1.5), "w_h2h": (0.0, 1.0), "matchup_strength": (0.0, 2.5),
}

# Playbooks benched until they beat the closing line on average (owner-approved in the HQ, Nov 13 2026).
# A benched playbook still places the odd exploratory bet, so its closing-line value keeps updating and it
# returns on its own once the average turns positive over at least CLV_GATE_MIN legs.
CLV_GATED = {"value_dog"}
CLV_GATE_MIN = 5

PLAYBOOKS = {
    "value_fav": "Favorite priced above the market's fair odds",
    "value_dog": "Underdog priced above the market's fair odds",
    "longshot": "Big underdog with a pricing gap",
    "arb": "Opposite sides at different books that lock a profit",
    "parlay_ev": "Two +EV legs from different games, edges compounded",
    "matchup_over": "NBA player over in a soft matchup (defense vs position, similar players, history)",
    "matchup_under": "NBA player under in a tough matchup",
}

# ---- Optional overnight strategist (Claude) ---------------------------------
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
STRATEGIST_MODEL = os.environ.get("STRATEGIST_MODEL", "claude-sonnet-5-5")


THIN_OTHER_FROM = "2026-12-17"   # non-NBA boards every other run from here (owner, Dec 9 2026); NBA and closing lines untouched


def thin_other(sport, essential=False, now=None):
    """True when this run should skip a non-NBA board: from THIN_OTHER_FROM, on odd quarter-hour slots, never a closing line."""
    import datetime as _d
    now = now or _d.datetime.now(_d.timezone.utc)
    if essential or sport == "basketball_nba" or now.strftime("%Y-%m-%d") < THIN_OTHER_FROM or boost_on():
        return False                                     # boost window: every board every run
    return ((now.hour * 60 + now.minute) // 15) % 2 == 1
