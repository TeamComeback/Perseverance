"""Content stamp for the dashboard (Dec 10 2026, load speed).

Writes docs/data/stamp.json: a short hash of every data file. The page fetches this one small file each time, then asks for
each data file by its hash. A file that has not changed keeps the same address, so the phone reuses its saved copy instead
of downloading it again. Run right before every commit of docs/data (agent, manual-bets and patterns workflows).
"""
import hashlib
import json
import os
from datetime import datetime, timezone

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "data")


def main():
    h = {}
    for root, _, files in os.walk(DATA):
        for f in files:
            if not f.endswith(".json") or f == "stamp.json":
                continue
            p = os.path.join(root, f)
            rel = os.path.relpath(p, DATA).replace(os.sep, "/")
            with open(p, "rb") as fh:
                h[rel] = hashlib.sha1(fh.read()).hexdigest()[:10]
    out = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "h": h}
    with open(os.path.join(DATA, "stamp.json"), "w") as f:
        json.dump(out, f, separators=(",", ":"), sort_keys=True)
    print(f"[stamp] {len(h)} files")


if __name__ == "__main__":
    main()
