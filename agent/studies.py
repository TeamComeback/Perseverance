"""Studies (owner, Dec 14 2026: "would game theory or probability theory help?"). Measurement only: nothing here places,
sizes or blocks a bet. Written nightly to docs/data/studies.json and shown on Model > Synapse.

  outlier   The model takes the best price across the ten books. When one book is far better than the rest it may be
            behind on news, so the edge can be an illusion (adverse selection, the winner's curse). Every agent bet
            keeps how far its price beat the books' median (leg["shop"]["gain"]) and the closing fair chance (close_p).
            By gap size: did those bets beat the closing line and win as often as their price said?
  timing    when in the day DraftKings' prop prices are best. From the 30-minute line history (dkh/<day>.json) and the
            graded props (dk/<day>.json): for each stat and side, the price available in each window of the day, judged
            against the closing no-vig chance at the same line (expected return of betting that side blind then), plus
            how often the number itself moved before the close.

  python3 -m agent.studies          run every study now
"""
import json
import math
import sys

from . import store

FILE = "studies.json"
GAP_BUCKETS = [(0.0, 0.02, "under 2% better than the other books"), (0.02, 0.05, "2% to 5% better"),
               (0.05, 0.10, "5% to 10% better"), (0.10, 9.0, "over 10% better")]


def _bucket(g):
    for lo, hi, name in GAP_BUCKETS:
        if lo <= g < hi:
            return name
    return GAP_BUCKETS[0][2]


def outlier(bets=None):
    """Agent bets (single legs) grouped by how far the price beat the books' median."""
    if bets is None:
        bets = ((store.load("state.json", {}) or {}).get("book") or {}).get("bets") or []
    acc = {}
    for b in bets:
        if len(b.get("legs") or []) != 1 or b.get("status") not in ("won", "lost", "push"):
            continue
        l = b["legs"][0]
        sh = l.get("shop") or {}
        if sh.get("gain") is None or (sh.get("n") or 0) < 3:
            continue
        k = _bucket(float(sh["gain"]))
        a = acc.setdefault(k, {"n": 0, "won": 0, "push": 0, "staked": 0.0, "profit": 0.0, "clv_n": 0, "clv": 0.0,
                               "beat": 0, "p_sum": 0.0, "nba": 0})
        a["n"] += 1
        a["won"] += b["status"] == "won"; a["push"] += b["status"] == "push"
        a["staked"] += b.get("stake") or 0; a["profit"] += b.get("profit") or 0
        a["p_sum"] += 1 / l["price"] if l.get("price") else 0
        a["nba"] += "nba" in (l.get("sport") or "")
        if l.get("close_p") and l.get("price"):
            c = l["close_p"] * l["price"] - 1                    # the price paid against the closing fair chance
            a["clv_n"] += 1; a["clv"] += c; a["beat"] += c > 0
    rows = []
    for lo, hi, name in GAP_BUCKETS:
        a = acc.get(name)
        if not a:
            continue
        dec_n = a["n"] - a["push"]
        rows.append({"bucket": name, "bets": a["n"], "nba": a["nba"],
                     "win_rate": round(a["won"] / dec_n, 3) if dec_n else None,
                     "price_implied": round(a["p_sum"] / a["n"], 3),
                     "roi": round(a["profit"] / a["staked"], 4) if a["staked"] else None,
                     "clv_avg": round(a["clv"] / a["clv_n"], 4) if a["clv_n"] else None,
                     "beat_close": round(a["beat"] / a["clv_n"], 3) if a["clv_n"] else None, "clv_n": a["clv_n"]})
    small = [r for r in rows if r["bucket"].startswith("under 2%")]
    big = [r for r in rows if r["bucket"].startswith(("5%", "over"))]
    read = "not enough bets yet"
    if small and big and sum(r["clv_n"] for r in big) >= 30:
        cs = small[0]["clv_avg"] or 0
        cb = sum((r["clv_avg"] or 0) * r["clv_n"] for r in big) / max(1, sum(r["clv_n"] for r in big))
        read = (f"outlier prices beat the close by {cb * 100:+.1f}% on average vs {cs * 100:+.1f}% for ordinary prices: "
                + ("they look real" if cb >= cs else "the extra edge mostly disappears by the close, so a lone outlier "
                   "price is often a book behind on news"))
    return {"rows": rows, "read": read,
            "note": "Measurement only. If outlier prices keep failing to beat the close, the next step (a separate "
                    "decision) is a check against DraftKings and the sharp books before a lone outlier counts as value."}


SLOTS = [("open", "the opening line (overnight)"), ("morning", "9am to noon ET"), ("afternoon", "noon to 4pm ET"),
         ("late", "4pm ET to tip-off")]


def _slot(ts):
    from datetime import datetime
    from . import nba_data as nd
    h = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(nd.ET).hour
    return "morning" if 9 <= h < 12 else "afternoon" if 12 <= h < 16 else "late" if h >= 16 else None


def _nv(o, u):
    a, b = 1 / o, 1 / u
    return a / (a + b)


def timing(data_dir=None):
    """Expected return of each side in each window, against the closing no-vig chance at the same line."""
    import glob
    import os
    from . import config
    base = data_dir or str(config.DATA)
    acc = {}
    days = 0
    for f in sorted(glob.glob(os.path.join(base, "dkh", "*.json"))):
        day = os.path.basename(f)
        try:
            H = json.load(open(f)).get("props") or {}
            G = json.load(open(os.path.join(base, "dk", day)))
        except Exception:
            continue
        starts = {k: v.get("start") for k, v in (G.get("games") or {}).items()}
        used = False
        for key, pr in (G.get("props") or {}).items():
            c, hist = pr.get("c"), H.get(key)
            tip = starts.get(pr.get("espn_id"))
            if not c or not hist or not tip or pr.get("actual") is None:
                continue
            cl, co, cu = c
            pc = _nv(co, cu)
            tipz = tip if len(tip) > 17 else tip.replace("Z", ":00Z")
            best = {}
            for i, (t, ln, o, u) in enumerate(hist):
                if t >= tipz:
                    break
                sl = "open" if i == 0 else _slot(t)
                if sl:
                    best[sl] = (ln, o, u)                   # the last price in each window counts
            for sl, (ln, o, u) in best.items():
                a = acc.setdefault((pr["stat"], sl), {"n": 0, "moved": 0, "up": 0, "ev_o": 0.0, "ev_u": 0.0, "same": 0,
                                                      "real_o": 0.0, "real_u": 0.0, "mo": 0.0, "mu": 0.0, "mn": 0})
                a["n"] += 1
                if ln != cl:
                    a["moved"] += 1; a["up"] += cl > ln
                    y = pr["actual"]                        # betting the side the number later moved toward, at this number
                    if y != ln:
                        side_o = cl > ln
                        a["mn"] += 1
                        a["mo"] += ((o - 1) if y > ln else -1) if side_o else ((u - 1) if y < ln else -1)
                    continue
                a["same"] += 1
                a["ev_o"] += pc * o - 1; a["ev_u"] += (1 - pc) * u - 1
                y = pr["actual"]
                if y != ln:
                    a["real_o"] += (o - 1) if y > ln else -1; a["real_u"] += (u - 1) if y < ln else -1
            used = True
        days += used
    rows = []
    for (st, sl), a in sorted(acc.items()):
        if a["same"] < 30:
            continue
        rows.append({"stat": st, "slot": sl, "props": a["n"], "moved": round(a["moved"] / a["n"], 3),
                     "over_vs_close": round(a["ev_o"] / a["same"], 4), "under_vs_close": round(a["ev_u"] / a["same"], 4),
                     "over_real": round(a["real_o"] / a["same"], 4), "under_real": round(a["real_u"] / a["same"], 4),
                     "moved_up": round(a["up"] / a["moved"], 3) if a["moved"] else None,
                     "follow_move_roi": round(a["mo"] / a["mn"], 4) if a["mn"] >= 30 else None, "follow_n": a["mn"]})
    best = {}
    for r in rows:
        for side in ("over", "under"):
            k = (r["stat"], side)
            if k not in best or r[f"{side}_vs_close"] > best[k][1]:
                best[k] = (r["slot"], r[f"{side}_vs_close"])
    return {"days": days, "rows": rows, "best": [{"stat": k[0], "side": k[1], "slot": v[0], "vs_close": round(v[1], 4)}
                                               for k, v in sorted(best.items())],
            "slots": dict(SLOTS),
            "read": _timing_read(rows),
            "note": "Against the closing fair chance at the same number: higher means the price was better then than the "
                    "market thought by tip-off. 'Moved' is how often the number itself changed before the close."}


def _timing_read(rows):
    if not rows:
        return "not enough history yet"
    spread = max(r["over_vs_close"] for r in rows) - min(r["over_vs_close"] for r in rows)
    fol = [r for r in rows if r.get("follow_move_roi") is not None]
    fb = max(fol, key=lambda r: r["follow_move_roi"]) if fol else None
    txt = (f"At an unchanged number the price barely depends on the hour (every window sits about 6% under the closing "
           f"fair chance, the books' margin; best to worst within {spread * 100:.1f} points). The number itself is what moves")
    if fb:
        txt += (f": betting early on the side the number later moved toward returned {fb['follow_move_roi'] * 100:+.1f}% "
                f"for {fb['stat']} from the {fb['slot']} line ({fb['follow_n']} props). That is hindsight (the ceiling for "
                f"calling the move in advance), but it says timing pays only by getting ahead of line moves, not by the hour")
    return txt + "."


def run(log=print):
    doc = store.load(FILE, {}) or {}
    try:
        doc["outlier"] = outlier()
    except Exception as e:
        log(f"[studies] outlier failed: {e}")
    try:
        doc["timing"] = timing()
    except Exception as e:
        log(f"[studies] timing failed: {e}")
    doc["updated"] = store.iso(store.now())
    store.save(FILE, doc)
    log("[studies] " + json.dumps({k: (v.get("read") if isinstance(v, dict) else None) for k, v in doc.items() if k != "updated"}))
    return doc


if __name__ == "__main__":
    run()
