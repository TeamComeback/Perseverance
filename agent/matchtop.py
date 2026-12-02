"""Matchup top 5 (Dec 2 2026): the players with the softest and toughest matchups tonight, at a fair price.

Two lists, side by side with the Sim top 5 on the Today page:
  SOFTEST: players facing a defense that gives up a lot to his position in a stat (bet the OVER).
  TOUGHEST: players facing a defense that shuts his position down in a stat (bet the UNDER).
The matchup number is the same one the Trends tab lists: how much the opponent's defense moves that position's stat
against the league norm (docs/data/players.json -> dvp), for the same four stats as those lists (R+A, assists, threes,
PRA). Local files only: zero Odds API credits. Research only: it never places a bet.

The price rule (owner rule, Dec 2): the side we would bet must be -120 or better. Walk down the ranked list: a spot
with no posted prop, or whose price on that side is worse than -120, is skipped and the next spot is tried, until
five qualify. If fewer than five clear every rule, the card shows fewer. A -150 bet is not a smart bet long term,
whatever the conviction. (-120 itself counts: it is the line, not past it. DraftKings prices are saved to two
decimals, so 1.83 is the -120 mark.)

Other rules, all stated on the card: matchup of 8% or more against the norm, 8+ games behind the team/position number,
20+ projected minutes, a player who is not ruled out, a game that has not tipped, one pick per player, and the model's
own projection on the same side of the line as the pick (so the line has not already priced the matchup away).

Grading: a pick locks when its game tips and is graded the next day from the saved DraftKings day files (the final
stat), exactly like Sim top 5, with a flat 1 unit record per card so we learn whether matchup alone beats the market."""
import json

from . import config, simtop, store

FILE, STATE = "matchtop.json", "matchtop_state.json"
STATS = ("ra", "ast", "tpm", "pra")      # the four stats the Trends softest/toughest lists use
PRICE_FLOOR = 1.83                      # -120 (1.8333) at the two decimals DraftKings prices are saved to
MIN_SHIFT = 0.08                        # a spot has to move the stat 8%+ against the norm to count as soft or tough
MIN_N = 8                               # games behind the team-vs-position number (same as the Trends lists)
MIN_MIN = 20                            # projected minutes: bench players' lines are too thin to judge by matchup
TOP_N = 5
KEEP_DAYS = 45
CARDS = (("soft", "Over"), ("tough", "Under"))


def _price(cur, side):
    return cur[1] if side == "Over" else cur[2]


def ok_price(dec):
    return dec is not None and round(dec, 2) >= PRICE_FLOOR


def candidates(players, dkday, w, sims, now):
    """Walk every player-stat on tonight's slate. Returns (qualifying picks per card, funnel counts per card)."""
    out = {"soft": [], "tough": []}
    fun = {k: {"spots": 0, "no_prop": 0, "price": 0, "model": 0, "ok": 0} for k in out}
    for pid, p in (players.get("players") or {}).items():
        if p.get("out") or p.get("state") != "pre" or (p.get("minutes") or 0) < MIN_MIN:
            continue
        if p.get("start") and store.parse(p["start"]) <= now:
            continue
        for st in STATS:
            if st not in (p.get("dvpf") or {}):          # players.json from before Dec 2 has ranks only: no % shift to judge by
                continue
            (f, n), rank = p["dvpf"][st], (p.get("dvp") or {}).get(st, 0)
            if n < MIN_N:
                continue
            for card, side in CARDS:
                shift = f - 1
                if (card == "soft" and shift < MIN_SHIFT) or (card == "tough" and shift > -MIN_SHIFT):
                    continue
                fn = fun[card]
                fn["spots"] += 1
                rec = (dkday.get("props") or {}).get(f"{pid}|{st}")
                cur = rec and (rec.get("c") or rec.get("o"))
                if not cur or cur[0] is None or not cur[1] or not cur[2]:
                    fn["no_prop"] += 1
                    continue
                line, dec = cur[0], _price(cur, side)
                if not ok_price(dec):
                    fn["price"] += 1
                    continue
                proj = ((p.get("proj") or {}).get(st) or [None])[0]
                if proj is None or (side == "Over" and proj <= line) or (side == "Under" and proj >= line):
                    fn["model"] += 1
                    continue
                fn["ok"] += 1
                mo = simtop.nv(cur[1], cur[2])
                mkt = mo if side == "Over" else 1 - mo
                sim = cal = None
                h = (((sims.get("games") or {}).get(p.get("game")) or {}).get("players") or {}).get(pid, {}).get("h", {}).get(st)
                if h:
                    so, su, sp = simtop.split(h, line)
                    if so is not None and sp < 1:
                        sim = (so if side == "Over" else su) / (1 - sp)
                        cal = simtop.calibrated(w, st, sim, mkt)
                out[card].append({"pid": pid, "name": p["name"], "team": p["team"], "opp": p["opp"], "role": p.get("role"), "game": p.get("game"),
                                  "stat": st, "side": side, "line": line, "dec": dec, "shift": round(shift, 3), "rank": rank, "n": round(n),
                                  "proj": round(proj, 2), "min": p.get("minutes"), "mkt": round(mkt, 4),
                                  "sim": None if sim is None else round(sim, 4), "cal": None if cal is None else round(cal, 4),
                                  "status": p.get("status") or "", "start": p.get("start")})
    return out, fun


def ranked(pool, card):
    """Strongest matchup first; one pick per player (his strongest spot that cleared every rule)."""
    pool = sorted(pool, key=lambda c: -c["shift"] if card == "soft" else c["shift"])
    seen, out = set(), []
    for c in pool:
        if c["pid"] not in seen:
            seen.add(c["pid"])
            out.append(c)
    return out


def grade_pick(c, actual):
    if actual is None:
        return None
    if actual == c["line"]:
        return "push"
    return "win" if (actual > c["line"]) == (c["side"] == "Over") else "loss"


def record(history, card):
    r = {"n": 0, "w": 0, "l": 0, "push": 0, "units": 0.0, "need": 0.0}
    for day in history.values():
        for c in day.get(card, []):
            if c.get("result") in ("win", "loss"):
                r["n"] += 1
                r["w" if c["result"] == "win" else "l"] += 1
                r["units"] = round(r["units"] + ((c["dec"] - 1) if c["result"] == "win" else -1), 3)
                r["need"] += 1 / c["dec"]
            elif c.get("result") == "push":
                r["push"] += 1
    r["need"] = round(r["need"] / r["n"], 4) if r["n"] else None
    return r


def grade(hist, today):
    for day in sorted(hist):
        if day >= today:
            continue
        p = config.DATA / "dk" / f"{day}.json"
        if not p.exists():
            continue
        props = (json.loads(p.read_text()).get("props")) or {}
        for card, _ in CARDS:
            for c in hist[day].get(card, []):
                if c.get("result") is None:
                    c["result"] = grade_pick(c, (props.get(f"{c['pid']}|{c['stat']}") or {}).get("actual"))


def run(log=print):
    now = store.now()
    players = store.load("players.json", {})
    day = players.get("date")
    if not day:
        return None
    dkday = store.load(f"dk/{day}.json", {"props": {}})
    sims = store.load("sims.json", {})
    sims = sims if sims.get("date") == day else {}
    w = (store.load(simtop.FILE, {}) or {}).get("w") or {"all": simtop.PRIOR_W, **{s: simtop.PRIOR_W for s in simtop.STATS}}
    hist = store.load(STATE, {}).get("history", {})
    grade(hist, day)
    cands, fun = candidates(players, dkday, w, sims, now)
    entry = hist.setdefault(day, {})
    out = {}
    for card, _ in CARDS:
        prev = entry.get("pool_" + card, [])
        kept = [c for c in prev if c.get("start") and store.parse(c["start"]) <= now]      # games that tipped keep their pre-tip picks
        pool = kept + [c for c in cands[card] if c["pid"] not in {k["pid"] for k in kept}]
        picks = ranked(pool, card)[:TOP_N]
        old = {(c["pid"], c["stat"], c["side"]): c.get("result") for c in entry.get(card, [])}
        for c in picks:
            c["result"] = old.get((c["pid"], c["stat"], c["side"]))
        entry[card] = picks
        entry["pool_" + card] = ranked(pool, card)[:40]
        out[card] = picks
    for d in sorted(hist)[:-KEEP_DAYS]:
        del hist[d]
    store.save(STATE, {"history": hist})
    res = {"updated": store.iso(now), "day": day, "soft": out["soft"], "tough": out["tough"], "funnel": fun,
           "record": {c: record(hist, c) for c, _ in CARDS},
           "rules": {"price_floor": PRICE_FLOOR, "min_shift": MIN_SHIFT, "min_n": MIN_N, "min_min": MIN_MIN, "top_n": TOP_N, "stats": list(STATS)},
           "history": {d: {c: hist[d].get(c, []) for c, _ in CARDS} for d in sorted(hist)[-14:]}}
    store.save(FILE, res)
    log(f"[matchtop] {day}: soft {len(out['soft'])}/{TOP_N}, tough {len(out['tough'])}/{TOP_N} "
        f"(spots {fun['soft']['spots']}/{fun['tough']['spots']}, past the -120 rule {fun['soft']['price']}/{fun['tough']['price']})")
    return res


if __name__ == "__main__":
    run()
