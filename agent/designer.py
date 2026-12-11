"""The Designer (Dec 8 2026): keeps the dashboard easy to read as the model learns more.

It never removes data. Its only levers are display rules in docs/data/designer.json that the page reads on load:
  rules.cap          how many rows a long list shows before a "Show all N" button (nothing is deleted, one tap shows everything)
  rules.caps         per-section overrides
It works in two halves:
  The audit (program, free, runs nightly): measures what the page has to show (rows per data file, data files no screen reads yet)
      and sets the cap from how much there is. Overwhelm -> fold more, quiet day -> fold less.
  The Claude Designer (agents.py role "designer", runbook agent/team/DESIGNER.md, weekly): reads `python3 -m agent.designer brief`
      (audit plus the page-level phone audit if present), proposes layout rules and new "better ways to look at it", and saves
      docs/data/agents/designer.json. Proposals are clamped to the bounds below; anything bigger goes to the owner as an approval.

  python3 -m agent.designer audit     run the audit now
  python3 -m agent.designer brief     what the Claude Designer needs, as JSON
"""
import json
import re
import sys
import time

from . import config, store

OUT = "designer.json"
FILE = "agents/designer.json"
BOUNDS = {"cap": (5, 15)}
DEFAULT_CAP = 8
SKIP = {"designer.json", "city_live.json"}


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _rows(doc):
    """Rows a data file would hand a list: the largest list in it (or its own length)."""
    if isinstance(doc, list):
        return len(doc)
    if isinstance(doc, dict):
        return max([len(v) for v in doc.values() if isinstance(v, (list, dict))] or [0])
    return 0


def audit(now=None):
    """What the page has to show, and which data no screen reads yet. Reads only files already in docs/."""
    html = ""
    try:
        html = (config.ROOT / "docs" / "index.html").read_text()
    except Exception:
        pass
    seen = set(re.findall(r'["\']([A-Za-z0-9_\-./]+\.json)["\']', html))
    files, orphans = {}, []
    for p in sorted(config.DATA.glob("*.json")):
        if p.name in SKIP:
            continue
        doc = store.load(p.name, None)
        files[p.name] = _rows(doc)
        if p.name not in seen and not any(s.endswith(p.name) for s in seen):
            orphans.append(p.name)
    big = {k: v for k, v in files.items() if v > 40}
    return {"at": now or _now(), "files": len(files), "long_lists": big, "no_screen": orphans[:60]}


def _cap_for(a, current):
    """More long lists on the page -> fold sooner. Always inside BOUNDS."""
    n = len(a.get("long_lists", {}))
    cap = DEFAULT_CAP if n < 12 else 7 if n < 25 else 6
    lo, hi = BOUNDS["cap"]
    return max(lo, min(hi, cap))


def run_engine():
    doc = store.load(OUT, {}) or {}
    a = audit()
    rules = doc.get("rules") or {}
    claude = store.load(FILE, {}) or {}
    rules["cap"] = (claude.get("rules") or {}).get("cap") or _cap_for(a, rules.get("cap"))
    caps = {k: v for k, v in ((claude.get("rules") or {}).get("caps") or {}).items() if isinstance(v, int) and BOUNDS["cap"][0] <= v <= BOUNDS["cap"][1]}
    rules["caps"] = caps
    hist = (doc.get("history") or [])[-30:]
    hist.append({"at": a["at"], "cap": rules["cap"], "long": len(a["long_lists"]), "no_screen": len(a["no_screen"])})
    perf = store.load("ui_perf.json", None) or {}
    store.save(OUT, {"updated": a["at"], "rules": rules, "audit": a, "proposals": claude.get("proposals", []),
                     "load": {"latest": perf.get("latest"), "flag": perf.get("flag"), "budget_ms": perf.get("budget_ms")},
                     "notes": claude.get("notes"), "history": hist})
    print(f"[designer] cap {rules['cap']}, {len(a['long_lists'])} long list(s), {len(a['no_screen'])} data file(s) with no screen")


def brief():
    d = store.load(OUT, {}) or {}
    return {"audit": d.get("audit") or audit(), "rules": d.get("rules"), "history": d.get("history", [])[-14:],
            "phone_audit": store.load("ui_audit.json", None),
            "load_test": store.load("ui_perf.json", None),   # Dec 10: nightly phone load time; keep Tonight under 3.5s
            "last": store.load(FILE, None), "bounds": BOUNDS,
            "schema": {"rules": {"cap": "int inside bounds", "caps": {"<section id>": "int inside bounds"}},
                       "proposals": [{"title": "a better way to look at X", "why": "numbers", "where": "tab/section"}],
                       "notes": "two or three sentences"}}


def save(path):
    doc = json.load(open(path))
    r = doc.get("rules") or {}
    lo, hi = BOUNDS["cap"]
    out = {}
    if isinstance(r.get("cap"), int) and lo <= r["cap"] <= hi:
        out["cap"] = r["cap"]
    out["caps"] = {str(k): v for k, v in (r.get("caps") or {}).items() if isinstance(v, int) and lo <= v <= hi}
    doc["rules"] = out
    doc["proposals"] = [p for p in doc.get("proposals", []) if isinstance(p, dict) and p.get("title")][:10]
    doc["updated"] = _now()
    return doc


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "audit"
    if cmd == "brief":
        print(json.dumps(brief(), indent=1, default=str))
    else:
        run_engine()
