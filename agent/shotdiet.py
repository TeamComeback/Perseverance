"""Shot diet vs shot defense (pbpstats, free). Owner request Dec 9 2026: "KAT has a good matchup against a team weak
in the paint, and he's also a good 3pt shooter; factor in player and team shot type/quality."

For every player on the slate:
  his diet      share of his shots from each zone (rim, short mid, long mid, corner three, above-the-break three) and
                how well he makes them (this season + half of last, shrunk to league average)
  their defense how often tonight's opponent lets opponents get to each zone, and what they shoot there
                (pbpstats "Opponent" totals, shrunk to league average)
  the read      re-weight his diet toward the zones this defense gives up (gently: diets are sticky), apply the
                defense's make rate per zone, and compare points per shot and threes per shot with his normal.

Stage: TRACKED, not applied (same rule as every new signal). It shows on the player card and as a reason in the
case ("shot diet"), each priced prop logs its value in case_log.json row[9], and sim_all.js grades it into
best.json -> patterns.shots. It never moves a projection, probability or pick. tests/backtest_shotdiet.py is the
walk-forward check against DraftKings' closing lines.
Backtest Dec 10 2026 (7,980 graded DK props Nov 5 - Dec 8, pbpstats snapshots every 3 days, prior days only):
correlation with actual vs the close -0.006 (pts -0.006, threes -0.006, PRA -0.007), vs the model's projection +0.005.
Following it 3%+ at the closing price: 47.4% won, ROI -10.8% (overs lose league-wide; no lift over the base rate).
The market already prices shot diet. Kept as context and graded live; promote only if patterns.shots says otherwise.

Everything is cached for the day and optional: if pbpstats is down the model runs without it."""
import json
import math

from . import pbp

ZONES = ("AtRim", "ShortMidRange", "LongMidRange", "Corner3", "Arc3")
ZNAME = {"AtRim": "at the rim", "ShortMidRange": "in the short midrange", "LongMidRange": "in the long midrange",
         "Corner3": "corner threes", "Arc3": "above-the-break threes"}
ZSHORT = {"AtRim": "Rim", "ShortMidRange": "Short mid", "LongMidRange": "Long mid", "Corner3": "Corner 3", "Arc3": "Above-break 3"}
VAL = {"AtRim": 2, "ShortMidRange": 2, "LongMidRange": 2, "Corner3": 3, "Arc3": 3}
THREES = ("Corner3", "Arc3")
KEEP = ("Name", "EntityId", "TeamAbbreviation", "GamesPlayed", "Minutes", "OffPoss", "Points", "FG3A", "FG3M", "FG2A", "FG2M",
        "FTA", "ShotQualityAvg", "EfgPct") + tuple(z + s for z in ZONES for s in ("FGA", "FGM"))
# shrinkage (attempts of league-average prior). Three-point defense is mostly noise (shooters, not defenders, decide
# makes), so its accuracy prior is heavy; where a defense sends shots is far more stable than what falls there.
K_FREQ = 400.0                         # defense: zone share of opponent attempts
K_ACC_D = {"AtRim": 250, "ShortMidRange": 250, "LongMidRange": 300, "Corner3": 600, "Arc3": 900}
K_ACC_P = 40.0                         # player: make rate per zone
LAST_W = 0.5                           # last season's weight in a player's diet
BETA = 0.5                             # how far a player's diet bends toward what the defense gives up (0 = not at all)
CAP = 0.10                             # factors stay within +-10%
SHOW = 0.02                            # below this the card says "neutral"


def _raw(season, typ, today, log=print):
    """pbpstats season totals (Type Player / Opponent / Team), trimmed to what this module reads. Daily cache."""
    name = f"sd-{typ.lower()}-{season}.json"
    c = pbp._cache(name)
    cur = season >= pbp.config_season(today)
    if c and (c.get("day") == today or not cur):
        return c["rows"]
    try:
        rows = pbp._get("get-totals/nba", {"Season": pbp.season_str(season), "SeasonType": "Regular Season", "Type": typ})["multi_row_table_data"]
    except Exception as e:
        log(f"[shotdiet] {typ} {season} failed: {e}")
        return c["rows"] if c else None
    rows = [{k: r.get(k) for k in KEEP} for r in rows]
    pbp._put(name, {"day": today, "rows": rows})
    return rows


def league(opp_rows):
    """League zone shares and make rates from every defense's allowed totals (they add up to the league)."""
    fga = {z: sum((r.get(z + "FGA") or 0) for r in opp_rows) for z in ZONES}
    fgm = {z: sum((r.get(z + "FGM") or 0) for r in opp_rows) for z in ZONES}
    tot = sum(fga.values()) or 1
    sq = [(r.get("ShotQualityAvg"), sum((r.get(z + "FGA") or 0) for z in ZONES)) for r in opp_rows if r.get("ShotQualityAvg")]
    w = sum(n for _, n in sq) or 1
    return {"freq": {z: fga[z] / tot for z in ZONES}, "acc": {z: fgm[z] / fga[z] if fga[z] else 0.0 for z in ZONES},
            "sq": sum(q * n for q, n in sq) / w}


def defense(r, L):
    """One defense: zone share allowed and make rate allowed, both shrunk to league, plus ratios to league."""
    fga = {z: r.get(z + "FGA") or 0 for z in ZONES}
    tot = sum(fga.values())
    out = {"n": tot, "sq": r.get("ShotQualityAvg"), "z": {}}
    for z in ZONES:
        f = (fga[z] + K_FREQ * L["freq"][z]) / (tot + K_FREQ)
        a = ((r.get(z + "FGM") or 0) + K_ACC_D[z] * L["acc"][z]) / (fga[z] + K_ACC_D[z])
        out["z"][z] = {"f": f, "a": a, "fr": f / L["freq"][z] if L["freq"][z] else 1.0, "ar": a / L["acc"][z] if L["acc"][z] else 1.0,
                       "raw_f": fga[z] / tot if tot else None, "raw_a": (r.get(z + "FGM") or 0) / fga[z] if fga[z] else None}
    return out


def diet(rows_w, L):
    """A player's diet from [(weight, pbpstats row)]: zone share, shrunk make rate, attempts behind it."""
    fga = {z: 0.0 for z in ZONES}; fgm = {z: 0.0 for z in ZONES}
    pts = fta = mins = 0.0
    sq = []
    for w, r in rows_w:
        if not r:
            continue
        for z in ZONES:
            fga[z] += w * (r.get(z + "FGA") or 0); fgm[z] += w * (r.get(z + "FGM") or 0)
        pts += w * (r.get("Points") or 0); fta += w * (r.get("FTA") or 0); mins += w * (r.get("Minutes") or 0)
        if r.get("ShotQualityAvg") and r.get("EfgPct") is not None:
            sq.append((w * sum((r.get(z + "FGA") or 0) for z in ZONES), r["ShotQualityAvg"], r["EfgPct"]))
    tot = sum(fga.values())
    if tot < 25:
        return None
    acc = {z: (fgm[z] + K_ACC_P * L["acc"][z]) / (fga[z] + K_ACC_P) for z in ZONES}
    fg_pts = sum(fgm[z] * VAL[z] for z in ZONES)
    n_sq = sum(n for n, _, _ in sq) or 1
    return {"n": tot, "s": {z: fga[z] / tot for z in ZONES}, "a": acc, "att": fga,
            "fg_share": max(0.5, min(1.0, fg_pts / pts)) if pts else 0.85,
            "sq": sum(n * q for n, q, _ in sq) / n_sq if sq else None, "efg": sum(n * e for n, _, e in sq) / n_sq if sq else None}


def matchup(D, d):
    """Factors for points and threes: his diet bent toward what this defense allows, at its make rates."""
    s2 = {z: D["s"][z] * d["z"][z]["fr"] ** BETA for z in ZONES}
    t = sum(s2.values()) or 1
    s2 = {z: v / t for z, v in s2.items()}
    norm_p = sum(D["s"][z] * D["a"][z] * VAL[z] for z in ZONES)
    tonight_p = sum(s2[z] * D["a"][z] * d["z"][z]["ar"] * VAL[z] for z in ZONES)
    norm_3 = sum(D["s"][z] * D["a"][z] for z in THREES)
    tonight_3 = sum(s2[z] * D["a"][z] * d["z"][z]["ar"] for z in THREES)
    clip = lambda v: max(1 - CAP, min(1 + CAP, v))
    f_fg = tonight_p / norm_p if norm_p else 1.0
    pts = clip(1 + D["fg_share"] * (f_fg - 1))
    tpm = clip(tonight_3 / norm_3) if norm_3 and sum(D["att"][z] for z in THREES) >= 15 else None
    # which zones carry the read: his share x how much the defense moves that zone's points
    drive = sorted(((D["s"][z] * abs(d["z"][z]["fr"] ** BETA * d["z"][z]["ar"] - 1), z) for z in ZONES), reverse=True)
    return {"pts": round(pts, 3), "tpm": round(tpm, 3) if tpm else None, "s2": s2, "drive": [z for v, z in drive if v > 0.004][:2]}


def _pct(v):
    return f"{'+' if v >= 0 else ''}{round(v * 100)}%"


def text(D, d, m, opp, stat, L):
    """One line for the case and the card, naming the zones that carry it."""
    f = m["tpm"] if stat == "tpm" else m["pts"]
    if f is None:
        return None
    zs = m["drive"]
    if stat == "tpm":                     # threes: always talk about his three zones, biggest first
        zs = sorted(THREES, key=lambda z: -D["s"][z])[:1 if D["s"]["Corner3"] < 0.08 else 2]
    bits = []
    for z in zs:
        dz = d["z"][z]
        bits.append(f"{round(D['s'][z] * 100)}% of his shots are {ZNAME[z]}; {opp} allows {_pct(dz['fr'] - 1)} attempts there"
                    + (f", {round(dz['raw_a'] * 100)}% made (league {round(L['acc'][z] * 100)}%)" if dz.get("raw_a") is not None else ""))
    head = f"Shot diet vs {opp}: {'neutral' if abs(f - 1) < SHOW else _pct(f - 1) + (' threes' if stat == 'tpm' else ' points')}"
    return head + (" (" + "; ".join(bits) + ")" if bits else "")


def build(model, entries, day, log=print):
    """Attach e["shots"] (card block) and a tracked 'shots' signal to pts / tpm / pra on every slate entry."""
    today = day.isoformat()
    cur = model.cur
    opp_rows = _raw(cur, "Opponent", today, log)
    pl_cur = _raw(cur, "Player", today, log)
    if not opp_rows or not pl_cur:
        return
    pl_last = _raw(cur - 1, "Player", today, log) or []
    L = league(opp_rows)
    defs = {pbp.NBA2ESPN.get(r["TeamAbbreviation"], r["TeamAbbreviation"]): defense(r, L) for r in opp_rows}
    # league rank of each defense per zone (1 = gives up the most attempts there)
    rank = {}
    for z in ZONES:
        for i, (t, _) in enumerate(sorted(defs.items(), key=lambda kv: -kv[1]["z"][z]["fr"] * kv[1]["z"][z]["ar"])):
            rank.setdefault(t, {})[z] = i + 1
    by_cur = {str(r["EntityId"]): r for r in pl_cur}
    by_last = {str(r["EntityId"]): r for r in pl_last}
    shim = {"p": {k: {"name": r["Name"], "team": pbp.NBA2ESPN.get(r["TeamAbbreviation"], r["TeamAbbreviation"])} for k, r in by_cur.items()}}
    shim_l = {"p": {k: {"name": r["Name"], "team": pbp.NBA2ESPN.get(r["TeamAbbreviation"], r["TeamAbbreviation"])} for k, r in by_last.items()}}
    ids = pbp.id_map(shim, model.players)
    for pid, nid in pbp.id_map(shim_l, model.players).items():
        ids.setdefault(pid, nid)
    n = 0
    for e in entries:
        nid = ids.get(e["pid"]); d = defs.get(e.get("opp"))
        if not nid or not d:
            continue
        D = diet([(1.0, by_cur.get(nid)), (LAST_W, by_last.get(nid))], L)
        if not D:
            continue
        m = matchup(D, d)
        e["shots"] = {
            "opp": e["opp"], "n": round(D["n"]), "pts": m["pts"], "tpm": m["tpm"],
            "sq": round(D["sq"], 3) if D["sq"] else None, "efg": round(D["efg"], 3) if D["efg"] else None,
            "opp_sq": round(d["sq"], 3) if d.get("sq") else None, "lg_sq": round(L["sq"], 3),
            "zones": [{"z": ZSHORT[z], "his": round(D["s"][z], 3), "his_acc": round(D["a"][z], 3), "opp_freq": round(d["z"][z]["fr"], 3),
                       "opp_acc": round(d["z"][z]["a"], 3), "lg_acc": round(L["acc"][z], 3), "rank": rank[e["opp"]][z],
                       "tonight": round(m["s2"][z], 3)} for z in ZONES],
            "drive": [ZSHORT[z] for z in m["drive"]],
        }
        for st in ("pts", "tpm", "pra"):
            pr = (e.get("proj") or {}).get(st)
            if not pr:
                continue
            src = "tpm" if st == "tpm" else "pts"
            f = m[src]
            if f is None:
                continue
            if st == "pra":                    # points carry their share of PRA; boards and assists don't move here
                b = {k: (e["proj"].get(k) or {}).get("base") or 0 for k in ("pts", "reb", "ast")}
                f = 1 + (f - 1) * (b["pts"] / (sum(b.values()) or 1))
            t = text(D, d, m, e["opp"], src, L)
            if t:
                # "shots" signals are tracked only: nba_model / conviction never read them (see module docstring)
                pr.setdefault("signals", []).append({"k": "shots", "v": round(f, 3), "txt": t, "tracked": True})
        n += 1
    log(f"[shotdiet] {n} players with a shot-diet read vs tonight's defense")
