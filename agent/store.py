import json
import os
import urllib.request
from datetime import datetime, timezone

from . import config


def now() -> datetime:
    """Current UTC time. PERSEVERANCE_NOW lets tests time-travel."""
    fake = os.environ.get("PERSEVERANCE_NOW")
    if fake:
        return datetime.fromisoformat(fake.replace("Z", "+00:00"))
    return datetime.now(timezone.utc)


def et_now() -> datetime:
    """Current New York time (handles daylight saving: UTC-4 from the second Sunday of March to the
    first Sunday of November, otherwise UTC-5)."""
    import calendar
    from datetime import timedelta
    n = now()
    y = n.year
    mar = 8 + (6 - calendar.weekday(y, 3, 8)) % 7
    nov = 1 + (6 - calendar.weekday(y, 11, 1)) % 7
    dst = datetime(y, 3, mar, 7, tzinfo=timezone.utc) <= n < datetime(y, 11, nov, 6, tzinfo=timezone.utc)
    return n.astimezone(timezone(timedelta(hours=-4 if dst else -5)))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def load(name: str, default):
    p = config.DATA / name
    if p.exists():
        with open(p) as f:
            return json.load(f)
    return default


def save(name: str, obj, compact=False) -> None:
    tmp = config.DATA / (name + ".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)       # names like shadowmk/<day>.json need their folder (Dec 15 2026)
    with open(tmp, "w") as f:
        if compact:
            json.dump(obj, f, separators=(",", ":"))
        else:
            json.dump(obj, f, indent=1, sort_keys=False)
    os.replace(tmp, config.DATA / name)
    fn = _PAGE_COPIES.get(name)
    if fn:
        try:
            fn(obj)
        except Exception as e:                       # a page copy must never break the agent's own save
            print(f"[store] page copy of {name} failed: {e}")


# ---- page copies (Dec 10 2026: load speed) ----------------------------------
# The dashboard reads lighter copies of the two heaviest files. The full files stay exactly as they were for every agent.
#   state_lite.json  state.json without each settled bet's per-leg game recaps (62% of its size), compact
#   bet_recaps.json  those recaps by bet id; the page loads it after Tonight is drawn
#   budget_page.json budget.json without the paid-call log the page never shows
def _compact(name, obj):
    tmp = config.DATA / (name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, config.DATA / name)


def _state_page(state):
    book = dict(state.get("book") or {})
    bets, recaps = [], {}
    for b in book.get("bets") or []:
        rv = b.get("review")
        if isinstance(rv, dict) and rv.get("recaps"):
            recaps[str(b.get("id"))] = rv["recaps"]
            b = {**b, "review": {**{k: v for k, v in rv.items() if k != "recaps"}, "recaps_ref": 1}}
        bets.append(b)
    book["bets"] = bets
    _compact("state_lite.json", {**state, "book": book})
    _compact("bet_recaps.json", recaps)


def _budget_page(b):
    _compact("budget_page.json", {k: v for k, v in b.items() if k != "paid"})


_PAGE_COPIES = {"state.json": _state_page, "budget.json": _budget_page}


# ---- GitHub issue helpers (no-ops outside Actions) --------------------------
def _gh(method: str, path: str, body=None):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"null")
    except Exception as e:  # never let GitHub hiccups break the books
        print(f"[github] {method} {path} failed: {e}")
        return None


def gh_comment(issue: int, text: str):
    return _gh("POST", f"/issues/{issue}/comments", {"body": text})


def gh_close(issue: int):
    return _gh("PATCH", f"/issues/{issue}", {"state": "closed"})
