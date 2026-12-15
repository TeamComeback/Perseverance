"""Studies (owner, Dec 14 2026: "would game theory or probability theory help?"). Measurement only: nothing here places,
sizes or blocks a bet. Written nightly to docs/data/studies.json and shown on Model > Synapse.

  outlier   The model takes the best price across the ten books. When one book is far better than the rest it may be
            behind on news, so the edge can be an illusion (adverse selection, the winner's curse). Every agent bet
            keeps how far its price beat the books' median (leg["shop"]["gain"]) and the closing fair chance (close_p).
            By gap size: did those bets beat the closing line and win as often as their price said?
  timing    (added separately) when in the day DraftKings' prop prices are best.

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


def run(log=print):
    doc = store.load(FILE, {}) or {}
    try:
        doc["outlier"] = outlier()
    except Exception as e:
        log(f"[studies] outlier failed: {e}")
    doc["updated"] = store.iso(store.now())
    store.save(FILE, doc)
    log("[studies] " + json.dumps({k: (v.get("read") if isinstance(v, dict) else None) for k, v in doc.items() if k != "updated"}))
    return doc


if __name__ == "__main__":
    run()
