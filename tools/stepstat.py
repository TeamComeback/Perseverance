"""Record the exit status of a workflow step that runs with continue-on-error (Dec 15 2026), so the Overseer can see silent failures.

  python3 tools/stepstat.py NAME EXITCODE [ERRFILE]   -> docs/data/step_status.json
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

F = Path(__file__).resolve().parent.parent / "docs" / "data" / "step_status.json"


def main(name, rc, errfile=None):
    try:
        d = json.load(open(F))
    except Exception:
        d = {}
    steps = d.setdefault("steps", {})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    prev = steps.get(name) or {}
    rec = {"rc": rc, "at": now}
    if rc == 0:
        rec["ok_at"] = now
    else:
        rec["first_fail"] = prev.get("first_fail") if prev.get("rc") not in (0, None) and prev.get("first_fail") else now
        err = ""
        try:
            lines = [l.strip() for l in open(errfile).read().splitlines() if l.strip()] if errfile else []
            err = next((l for l in lines if "Error" in l), lines[-1] if lines else "")
        except Exception:
            pass
        rec["err"] = err[:220]
    steps[name] = rec
    d["updated"] = now
    json.dump(d, open(F, "w"), separators=(",", ":"))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)
