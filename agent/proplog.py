"""Prop day log (owner, Dec 10 2026): every prop's inputs through the day, so a player card's wavefunction can show how
the possibilities moved even when the card is opened late ("Today" timeline: opening line -> each move -> now).

Every run (auto / cycle / injwatch / props / live / research) compares each prop's inputs with its last snapshot and
appends a row only when something changed:
    [time, DK line, DK over price, DK under price, projection, sd, minutes, status, model P(over), conviction,
     sims P(over at the DK line), Kalshi P(over at the DK line)]
Files: docs/data/proplog/<date>/<espn game id>.json  {"date", "game", "fields", "props": {"pid|stat": [rows]}}.
One file per game keeps a card's download small. Three days kept. Local files only: 0 Odds API credits."""
import json
import shutil
from bisect import bisect_left

from . import config, store

FIELDS = ["t", "line", "over", "under", "proj", "sd", "min", "status", "pm", "cv", "sim", "kal"]
STATS = ("pts", "reb", "ast", "tpm", "pra", "ra")
KEEP_DAYS = 3
MAX_ROWS = 96


def _r(x, d=3):
    return None if x is None else round(float(x), d)


def sim_over(sp, stat, line):
    """P(stat > line) from tonight's sims: the histogram when kept, else the deciles."""
    if not sp or line is None:
        return None
    h = (sp.get("h") or {}).get(stat)
    if h:
        tot = sum(h.values())
        return round(sum(v for k, v in h.items() if float(k) > line) / tot, 4) if tot else None
    s = (sp.get("s") or {}).get(stat)
    if not s or len(s) < 10:
        return None
    q = s[1:10]                                     # p10..p90
    if line < q[0]:
        return 0.95
    if line >= q[-1]:
        return 0.05
    i = bisect_left(q, line)
    i = max(1, min(i, 8))
    lo, hi = q[i - 1], q[i]
    f = 0.0 if hi == lo else (line - lo) / (hi - lo)
    return round(1 - (0.1 * i + 0.1 * f), 4)


def kal_over(k, line):
    lad = (k or {}).get("ladder") or []
    if not lad or line is None:
        return None
    lad = sorted(lad)
    for L, p in lad:
        if abs(L - line) < 1e-6:
            return _r(p, 4)
    for (a, pa), (b, pb) in zip(lad, lad[1:]):
        if a < line < b and pa is not None and pb is not None:
            return _r(pa + (pb - pa) * (line - a) / (b - a), 4)
    return None


def snap(now=None, log=print):
    now = now or store.now()
    pj = store.load("players.json", None) or {}
    day = pj.get("date")
    if not day:
        return 0
    players = pj.get("players") or {}
    dk = (store.load(f"dk/{day}.json", None) or {}).get("props") or {}
    sims = store.load("sims.json", None) or {}
    sg = sims.get("games") or {} if sims.get("date") == day else {}
    kal = (store.load(f"kalshi/{day}.json", None) or {}).get("props") or {}
    base = config.DATA / "proplog" / day
    games, n_new = {}, 0
    t = store.iso(now)[:16] + "Z"
    for pid, p in players.items():
        gid = str(p.get("game") or "")
        if not gid or p.get("state") == "post":
            continue
        sp = (sg.get(gid) or {}).get("players", {}).get(pid)
        for s in STATS:
            pr = (p.get("proj") or {}).get(s)
            d = dk.get(f"{pid}|{s}")
            if not pr and not d:
                continue
            c = (d or {}).get("c") or [None, None, None]
            line = c[0]
            row = [t, line, _r(c[1]), _r(c[2]), _r(pr[1] if pr else None, 2), _r(pr[3] if pr and len(pr) > 3 else None, 2),
                   _r(p.get("minutes"), 1), ("out" if p.get("out") else (p.get("status") or "")), _r((d or {}).get("pm"), 4),
                   (d or {}).get("cv"), sim_over(sp, s, line), kal_over(kal.get(f"{pid}|{s}"), line)]
            if gid not in games:
                f = base / f"{gid}.json"
                try:
                    games[gid] = json.loads(f.read_text()) if f.exists() else {"date": day, "game": gid, "fields": FIELDS, "props": {}}
                except (OSError, ValueError):
                    games[gid] = {"date": day, "game": gid, "fields": FIELDS, "props": {}}
                games[gid]["_dirty"] = False
            G = games[gid]
            rows = G["props"].setdefault(f"{pid}|{s}", [])
            if rows and rows[-1][1:] == row[1:]:
                continue
            if not rows and d and d.get("o") and d["o"] != c:     # first look today: start from DraftKings' opening line
                o = d["o"]
                rows.append([(d.get("o_at") or t)[:16] + "Z", o[0], _r(o[1]), _r(o[2])] + row[4:])
            rows.append(row)
            G["props"][f"{pid}|{s}"] = rows[-MAX_ROWS:]
            G["_dirty"] = True
            n_new += 1
    base.mkdir(parents=True, exist_ok=True)
    for gid, G in games.items():
        if G.pop("_dirty"):
            G["updated"] = store.iso(now)
            (base / f"{gid}.json").write_text(json.dumps(G, separators=(",", ":")))
    # keep three days
    root = config.DATA / "proplog"
    days = sorted(d.name for d in root.iterdir() if d.is_dir())
    for old in days[:-KEEP_DAYS]:
        shutil.rmtree(root / old, ignore_errors=True)
    if n_new:
        log(f"[proplog] {n_new} prop snapshots across {sum(1 for g in games.values() if g.get('updated'))} games")
    return n_new
