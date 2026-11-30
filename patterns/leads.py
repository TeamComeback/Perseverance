"""Outside trends (the weekly/daily research task, or the owner) enter here as 'leads'.

A lead is only a hypothesis written in Patterns' own feature language: {id, mkt, bet, when:[[feature, op, value]],
label, mech, why, source}. It is validated, capped (so intake cannot flood the multiple-testing count), registered the
day it is added, and then tested like any other trend. A published record ("Team X is 11-2 ATS...") is never counted:
only games after registration are."""
import json

from agent import config, store

from . import registry as R

DIR = config.DATA / "patterns"
MAX_PER_DAY = 5
MAX_PER_WEEK = 15


def path(name):
    DIR.mkdir(parents=True, exist_ok=True)
    return DIR / name


def load():
    p = path("leads.json")
    return json.load(open(p)) if p.exists() else {"leads": []}


def save(doc):
    p = path("leads.json")
    tmp = p.with_suffix(".tmp")
    json.dump(doc, open(tmp, "w"), indent=1)
    tmp.replace(p)


def add(ideas, today=None):
    """Register new leads. Returns (accepted ids, [(id, reason)])."""
    from datetime import date
    today = today or store.et_now().date().isoformat()
    wk = date.fromisoformat(today).isocalendar()[:2]
    doc = load()
    have = {l["id"] for l in doc["leads"]} | {t["id"] for t in R.seed()}
    n_day = sum(1 for l in doc["leads"] if l["added"] == today)
    n_week = sum(1 for l in doc["leads"] if date.fromisoformat(l["added"]).isocalendar()[:2] == wk)
    ok, no = [], []
    for idea in ideas:
        idea = dict(idea)
        idea["id"] = f"{idea.get('mkt')}:lead:{str(idea.get('id', '')).strip()}"
        good, why = R.validate(idea)
        if not good:
            no.append((idea["id"], why))
        elif idea["id"] in have:
            no.append((idea["id"], "already registered"))
        elif n_day >= MAX_PER_DAY:
            no.append((idea["id"], f"daily intake cap ({MAX_PER_DAY}) reached; try again tomorrow"))
        elif n_week >= MAX_PER_WEEK:
            no.append((idea["id"], f"weekly intake cap ({MAX_PER_WEEK}) reached"))
        else:
            doc["leads"].append({"id": idea["id"], "mkt": idea["mkt"], "bet": idea["bet"], "when": idea["when"],
                                 "label": idea.get("label") or idea["id"], "mech": idea.get("mech") or "",
                                 "fam": "lead", "source": idea.get("source", ""), "why": idea.get("why", ""), "added": today})
            have.add(idea["id"])
            n_day += 1
            n_week += 1
            ok.append(idea["id"])
    save(doc)
    return ok, no


def all_trends():
    return R.seed() + [dict(l) for l in load()["leads"] if R.validate(l)[0]]


def brief():
    """What the research task needs to know: the feature language, what is already tried, the caps."""
    L = load()["leads"]
    lines = ["PATTERNS lead intake", f"caps: {MAX_PER_DAY} new per day, {MAX_PER_WEEK} per week", "",
             "Write each lead as JSON: {id, mkt, bet, when:[[feature, ge|le|eq, value]], label, mech, why, source}",
             "mkt side (bet 'team'), total (bet over|under), tpm, ra (bet over|under). mech is one of: " + ", ".join(R.MECH), "",
             "Features by market:"]
    for m in R.MARKETS:
        lines.append(f"  {m}: " + ", ".join(sorted(R.features_for(m))))
    lines += ["", "Already registered:"]
    for t in R.seed():
        lines.append(f"  {t['id']}: {t['label']}")
    for l in L:
        lines.append(f"  {l['id']} (lead from {l.get('source') or 'owner'}, {l['added']}): {l['label']}")
    lines += ["", "A lead is only a hypothesis. Published records never count; only games after the day it is added do."]
    return "\n".join(lines)
