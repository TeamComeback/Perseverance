"""python -m patterns daily | weekly | brief | lead FILE.json | status"""
import json
import sys

from . import leads, run


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "daily"
    if cmd in ("daily", "weekly"):
        run.run(cmd)
    elif cmd == "brief":
        print(leads.brief())
    elif cmd == "lead":
        ideas = json.load(open(argv[2]))
        ok, no = leads.add(ideas if isinstance(ideas, list) else [ideas])
        print(f"registered {len(ok)}: {ok}")
        for i, why in no:
            print(f"  rejected {i}: {why}")
        run.run("daily")
    elif cmd == "status":
        d = json.load(open(leads.path("patterns.json")))
        print(json.dumps({k: d[k] for k in ("day", "counts", "data", "baselines", "ledger")}, indent=1))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
