"""Live game-script price (Dec 2 2026): what a live bet is worth if the game simply follows the pregame close.
Pregame close says how good each side is (the sharpest number we have); the score and clock say how much of that is left to play.
Remaining margin ~ Normal(close expected margin x time left, SD x sqrt(time left)). Research only: nothing here places or changes a bet.
Mirrored in docs/sim.js (scriptFair): keep the constants in step."""
from math import erf, sqrt

SD_MARGIN = 12.0      # NBA final-margin standard deviation over a full game
SD_TOTAL = 17.0       # and for the total
MIN_LEFT = 0.02       # under ~1 minute left the normal curve is not trustworthy


def phi(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


def left(period, clock):
    """Fraction of regulation still to play (None in overtime / bad input)."""
    if period is None or clock is None or period > 4:
        return None
    el = (period - 1) * 720 + (720 - clock)
    f = (2880 - el) / 2880
    return f if f >= MIN_LEFT else None


def fair(close, away, home, period, clock, sp=None, tot=None):
    """close = {"sp": home point, "tot": ...}. Returns the chance of each live bet, or None if no close / too late.
    win = home wins; cover = home covers live spread sp (home point); over = final total beats tot."""
    f = left(period, clock)
    if f is None or not close or close.get("sp") is None:
        return None
    mu = (home - away) + (-close["sp"]) * f
    sd = SD_MARGIN * sqrt(f)
    out = {"win": phi(mu / sd), "f": round(f, 4), "mu": round(mu, 2)}
    if sp is not None:
        out["cover"] = phi((mu + sp) / sd)
    if tot is not None and close.get("tot") is not None:
        out["over"] = 1 - phi((tot - ((home + away) + close["tot"] * f)) / (SD_TOTAL * sqrt(f)))
    return out
