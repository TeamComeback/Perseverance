"""One-tap promotions (owner, Dec 12 2026): every approval the Overseer raises gets Approve / Decline buttons on the
dashboard. A tap opens an "Approve: <id>" or "Decline: <id>" issue; the Manual bets workflow runs `apply_issue` and
writes the decision here, so nothing has to go through the chat. Owner chose one tap for EVERYTHING: the model never
promotes or benches itself, it only asks.

What a tap does, by approval id:
  promote-newsroom / promote-skeptic   the agent goes live: its holds before tip pull that paper bet (stake back at
                                       settle, the would-be result is still graded so its record keeps growing).
                                       The gate is re-checked at the tap; if it no longer passes nothing changes.
  bench-newsroom / bench-skeptic       back to shadow.
  conv-switch                          the existing conviction-model switch (convswitch.apply_issue).
  sentinel-<id>                        the proposal is approved for the Sentinel to apply (guidance, study, settings).
  professor-<id>, orion-promote, calib-shadow, review-*
                                       need code: recorded here as "approved, waiting for a build" and shown on the
                                       dashboard; say "please build" in the chat to have it built.
Decline: the approval leaves the list and is not raised again for DECLINE_DAYS (Professor cards and Sentinel
proposals are marked rejected at their source).

State: docs/data/promotions.json {"live": {role: {...}}, "waiting": [...], "log": [...]}.
Hard limits are untouched by anything here: paper money, the $5 minimum, ALLOWED_BOOKS, sharp books never bettable.
"""
import re

from . import store

FILE = "promotions.json"
AGENT_ROLES = ("newsroom", "skeptic")
DECLINE_DAYS = 14


def load():
    s = store.load(FILE, None) or {}
    s.setdefault("live", {})
    s.setdefault("waiting", [])
    s.setdefault("log", [])
    return s


def live_roles():
    try:
        return set(load()["live"])
    except Exception:
        return set()


def parse_title(title):
    """'Approve: promote-skeptic' -> ('approve', 'promote-skeptic'). None if it isn't one."""
    m = re.match(r"\s*(approve|decline)\s*[:\-]?\s*(\S+)", title or "", re.I)
    return (m.group(1).lower(), m.group(2).strip()) if m else None


def _ov():
    return store.load("overseer.json", {}) or {}


def decide(action, aid, by="owner", issue=None, now=None):
    """Carry out one decision. Returns (ok, message). Never raises on a bad id; never touches the hard limits."""
    now = now or store.now()
    ov = _ov()
    apps = ov.get("approvals") or []
    app = next((a for a in apps if a["id"] == aid), None)
    if not app:
        return False, f"No pending approval called {aid}: it may have been decided already, or the evidence dropped below the bar."
    P = load()
    msg, done = "", True
    role = aid.split("-", 1)[1] if "-" in aid else ""

    if action == "approve":
        if aid.startswith("promote-") and role in AGENT_ROLES:
            from . import agents
            g = agents.gate(role, store.load("state.json", {}) or {})
            if not g["ready"]:
                return False, f"Not promoted: {role.title()} no longer clears the bar ({g['text']}). It will ask again when it does."
            P["live"][role] = {"since": store.iso(now), "by": by, "issue": issue, "evidence": g["text"]}
            msg = (f"{role.title()} is live. From the next run, a hold it makes before tip pulls that paper bet (the stake comes "
                   f"back when the game settles, and the bet is still graded so its record keeps growing). Evidence: {g['text']}.")
        elif aid.startswith("bench-") and role in AGENT_ROLES:
            P["live"].pop(role, None)
            msg = f"{role.title()} is back in shadow: its holds are recorded and graded, not acted on."
        elif aid == "conv-switch":
            from . import convswitch
            s = convswitch.load()
            res = s.get("latest") or {}
            if not s.get("ready") or not res.get("pass"):
                return False, "Not switched: the line-side model's latest nightly test no longer passes."
            s["mode"] = "line"
            s["switched"] = {"to": "line", "at": store.iso(now), "issue": issue, "ll": res.get("ll"), "n": res.get("n")}
            store.save(convswitch.FILE, s)
            msg = "Switched to the line-side conviction model from the next sims run. Open a \"Switch: back\" issue to undo."
        elif aid.startswith("sentinel-"):
            pid = aid[len("sentinel-"):]
            st = store.load("sentinel.json", None) or {}
            p = next((x for x in st.get("proposals", []) if x.get("id") == pid), None)
            if p:
                p.update(status="approved", decided=store.iso(now), decided_by="owner", reason="approved by the owner (one tap)")
                store.save("sentinel.json", st, compact=True)
            msg = "Approved. The Sentinel applies it at its next pass."
        else:
            done = False
            P["waiting"] = [w for w in P["waiting"] if w["id"] != aid] + [
                {"id": aid, "title": app["title"], "detail": app.get("detail", ""), "approved": store.iso(now), "issue": issue}]
            msg = "Approved. This one needs code, so it is listed under \"Approved, waiting for a build\" on Health. Say \"please build\" in the chat to have it built."
        ov.setdefault("approved", [])
        if aid not in ov["approved"]:
            ov["approved"] = (ov["approved"] + [aid])[-200:]
    else:
        if aid.startswith("professor-"):
            from . import professor as PR
            lab = PR._lab()
            cid = aid[len("professor-"):]
            if cid in lab.get("cards", {}):
                PR._move(lab, now, cid, "rejected", "declined by the owner (one tap)")
                store.save(PR.LAB, lab, compact=True)
        elif aid.startswith("sentinel-"):
            st = store.load("sentinel.json", None) or {}
            p = next((x for x in st.get("proposals", []) if x.get("id") == aid[len("sentinel-"):]), None)
            if p:
                p.update(status="rejected", decided=store.iso(now), decided_by="owner", reason="declined by the owner (one tap)")
                store.save("sentinel.json", st, compact=True)
        ov.setdefault("declined", {})[aid] = store.iso(now)
        msg = f"Declined. It won't be raised again for {DECLINE_DAYS} days."
        done = False
    ov["approvals"] = [a for a in apps if a["id"] != aid]
    P["log"] = (P["log"] + [{"at": store.iso(now), "id": aid, "action": action, "title": app["title"], "by": by,
                             "issue": issue, "applied": done}])[-100:]
    P["updated"] = store.iso(now)
    store.save(FILE, P)
    ov["promotions"] = summary(P)
    store.save("overseer.json", ov)
    try:
        from . import overlearn
        overlearn.note(now, "promotion", f"Owner {action}d {aid}: {app['title'][:120]}", overlearn.metrics(), fast=False)
    except Exception as e:
        print(f"[promotions] ledger note failed: {e}")
    return True, msg


def summary(P=None):
    """What the dashboard shows under the approvals: who is live, what waits for a build, the last few decisions."""
    P = P or load()
    return {"live": P["live"], "waiting": P["waiting"][-10:], "recent": P["log"][-5:]}


def declined_recently(ov, aid, now=None):
    at = (ov.get("declined") or {}).get(aid)
    if not at:
        return False
    return ((now or store.now()) - store.parse(at)).days < DECLINE_DAYS


def apply_issue(num, title):
    pt = parse_title(title)
    if not pt:
        store.gh_comment(num, "I couldn't read that. Use the Approve or Decline button on the dashboard (Model > Health).")
        store.gh_close(num)
        return
    ok, msg = decide(pt[0], pt[1], by="owner", issue=num)
    store.gh_comment(num, msg)
    store.gh_close(num)
