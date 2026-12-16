"""Slip inbox (owner, Dec 14 2026): log real bets from a screenshot, without the chat.

The owner shares a bet-slip screenshot (any sportsbook, or Pikkit) into a GitHub issue titled "Slip" (the dashboard's
"Add from screenshot" button opens one). A scheduled Claude run (agent/team/SLIPS.md) reads each image, writes what it
sees as a slip JSON, and runs `python3 -m agent.slips add`. That resolves every leg to the real game (ESPN), player and
stat, turns the odds into prices, and appends the bets to docs/data/manual_import.json. The phone book imports them on
its next open and they are tracked exactly like hand-logged bets: open legs grade themselves from the box score,
settled ones arrive with their result.

  python3 -m agent.slips pending                 open slip issues and their image links (JSON)
  python3 -m agent.slips images <issue> <dir> [--new]  download that issue's screenshots (--new: only those added since the agent's last reply)
  python3 -m agent.slips ledger                  app ledger vs slips: bets in the app with no screenshot (JSON)
  python3 -m agent.slips add <slip.json>         resolve and log; prints a summary for the issue comment (JSON)

Slip JSON (what the reader writes; every field it can see, null when it can't):
  {"issue": 41, "source": "DraftKings" | "Pikkit", "book": "DraftKings", "screenshot_time": "4:51 PM",
   "bets": [{"type": "single" | "parlay" | "sgp", "stake": 6.25, "odds": "-117", "to_pay": 11.59, "paid": null,
             "status": "open" | "won" | "lost" | "push" | "void" | "cashed_out", "bet_id": "DK6393...",
             "placed": "2026-12-14 16:40" (ET, as shown) | null, "book": null (if this bet's book differs),
             "legs": [{"player": "Tristan da Silva", "stat": "Made Threes", "side": "Over", "line": 2.5, "odds": "-117",
                       "teams": ["PHI", "ORL"], "date": "2026-12-14", "time": "7:00 PM", "result": null, "actual": null},
                      {"market": "spread" | "total" | "moneyline" | "team_total", "team": "SAC", "side": "Over",
                       "line": 14.5, "odds": "-115", "teams": ["SAC", "LAL"], ...}]}],
   "unclear": ["what could not be read"]}
Nothing here bets or changes a setting: it only records what the owner already did at a real sportsbook.
"""
import hashlib
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta

from . import nba_data as nd
from . import store

IMPORT = "manual_import.json"

# Words a sportsbook or Pikkit uses for a stat -> the model's stat key. Longest match wins.
STAT_WORDS = [
    ("points + rebounds + assists", "pra"), ("pts + reb + ast", "pra"), ("pts+reb+ast", "pra"), ("pra", "pra"),
    ("rebounds + assists", "ra"), ("reb + ast", "ra"), ("reb+ast", "ra"), ("r+a", "ra"), (" ra", "ra"),
    ("points + rebounds", "pr"), ("pts + reb", "pr"), ("p+r", "pr"), ("points + assists", "pa"), ("pts + ast", "pa"),
    ("p+a", "pa"), ("three pointers made", "tpm"), ("3-pointers made", "tpm"), ("made threes", "tpm"), ("threes", "tpm"),
    ("3pm", "tpm"), ("3-pt", "tpm"), ("steals + blocks", "sb"), ("blocks + steals", "sb"), ("steals", "stl"),
    ("blocks", "blk"), ("turnovers", "tov"), ("rebounds", "reb"), ("assists", "ast"), ("points", "pts"),
]
ODDS_KEY = {"pts": "player_points", "reb": "player_rebounds", "ast": "player_assists", "tpm": "player_threes",
            "pra": "player_points_rebounds_assists", "ra": "player_rebounds_assists", "pr": "player_points_rebounds",
            "pa": "player_points_assists", "stl": "player_steals", "blk": "player_blocks", "tov": "player_turnovers",
            "sb": "player_blocks_steals"}
DEFAULT_BOOK = "draftkings"     # owner, Dec 16 2026: every bet logged is on DraftKings until he says otherwise
BOOKS = {"draftkings": "draftkings", "dk": "draftkings", "fanduel": "fanduel", "fd": "fanduel", "caesars": "williamhill_us",
         "betmgm": "betmgm", "mgm": "betmgm", "betrivers": "betrivers", "fanatics": "fanatics", "espn bet": "espnbet",
         "espnbet": "espnbet", "thescore": "espnbet", "hard rock": "hardrockbet", "hardrock": "hardrockbet", "kalshi": "kalshi",
         "polymarket": "polymarket_us", "bet365": "bet365", "bally": "ballybet", "betparx": "betparx", "pikkit": None}
# Abbreviations books use that differ from ESPN's
TEAM_ALIAS = {"NYK": "NY", "GSW": "GS", "SAS": "SA", "NOP": "NO", "UTA": "UTAH", "WAS": "WSH", "PHO": "PHX", "BRK": "BKN",
              "CHO": "CHA", "NOR": "NO", "SA SPURS": "SA"}


def _abbr(t):
    t = str(t or "").upper().strip()
    return TEAM_ALIAS.get(t, t)


def stat_key(text):
    t = " " + str(text or "").lower().replace("o/u", "").strip()
    best = None
    for w, k in STAT_WORDS:
        if w in t and (best is None or len(w) > len(best[0])):
            best = (w, k)
    return best[1] if best else None


def book_key(name):
    n = str(name or "").lower().strip()
    for k, v in BOOKS.items():
        if k in n:
            return v
    k = re.sub(r"[^a-z0-9]", "", n)
    return None if k in ("", "sportsbook", "book", "unknown", "other", "none") else k


def dec(odds):
    """American ("-117", "+124", "EVEN") or decimal ("2.24") -> decimal price."""
    if odds is None:
        return None
    s = str(odds).strip().upper().replace("−", "-")
    if s in ("EVEN", "EV", "+100", "100"):
        return 2.0
    try:
        v = float(s)
    except ValueError:
        return None
    if s.startswith(("+", "-")) or abs(v) >= 100:
        return round(1 + 100 / abs(v), 4) if v < 0 else round(1 + v / 100, 4)
    return round(v, 4) if v > 1 else None


def _norm(s):
    s = str(s or "").lower().replace("’", "'")
    s = re.sub(r"[.'\-]", "", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _games(d):
    """ESPN games on an ET day: [{id, start, home, away, home_name, away_name}]."""
    out = []
    for e in nd.scoreboard(d) or []:
        c = e["competitions"][0]
        t = {x["homeAway"]: x["team"] for x in c["competitors"]}
        out.append({"id": e["id"], "start": e["date"], "home": t["home"]["abbreviation"], "away": t["away"]["abbreviation"],
                    "home_name": t["home"]["displayName"], "away_name": t["away"]["displayName"],
                    "teams": {t["home"]["abbreviation"], t["away"]["abbreviation"]}})
    return out


def _roster(gid):
    """Players ESPN lists for a game (box score once it starts, rosters before): {norm name: (pid, name, team)}."""
    try:
        sm = nd.get(f"{nd.ESPN}/summary?event={gid}")
    except Exception:
        return {}
    out = {}
    for t in (sm.get("boxscore") or {}).get("players") or []:
        ab = t["team"]["abbreviation"]
        for st in t.get("statistics") or []:
            for a in st.get("athletes") or []:
                out[_norm(a["athlete"]["displayName"])] = (a["athlete"]["id"], a["athlete"]["displayName"], ab)
    for r in sm.get("rosters") or []:
        ab = (r.get("team") or {}).get("abbreviation")
        for a in r.get("roster") or []:
            ath = a.get("athlete") or {}
            if ath.get("id"):
                out.setdefault(_norm(ath.get("displayName")), (ath["id"], ath.get("displayName"), ab))
    return out


def _today_players():
    P = (store.load("players.json", {}) or {}).get("players") or {}
    return {_norm(v["name"]): (pid, v["name"], v.get("team"), v.get("game")) for pid, v in P.items()}


def _et_day(s):
    if not s:
        return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(s))
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


class Resolver:
    def __init__(self, today=None):
        self.today = today or datetime.now(nd.ET).date()
        self._g, self._r, self._tp = {}, {}, None

    def games(self, d):
        if d not in self._g:
            try:
                self._g[d] = _games(d)
            except Exception:
                self._g[d] = []
        return self._g[d]

    def roster(self, gid):
        if gid not in self._r:
            self._r[gid] = _roster(gid)
        return self._r[gid]

    def find_game(self, teams, day, player=None):
        """The game for these teams (or this player) on day, the day before or after (a slip shot after midnight)."""
        want = {_abbr(t) for t in teams or [] if t}
        days = [day, day - timedelta(1), day + timedelta(1)] if day else [self.today]
        for d in days:
            for g in self.games(d):
                if want and want <= g["teams"]:
                    return g
                if want and len(want) == 1 and want & g["teams"]:
                    return g
        if player:
            if self._tp is None:
                self._tp = _today_players()
            hit = self._tp.get(_norm(player))
            if hit:
                for d in days:
                    for g in self.games(d):
                        if g["id"] == hit[3]:
                            return g
            for d in days:
                for g in self.games(d):
                    if _norm(player) in self.roster(g["id"]):
                        return g
        return None

    def player(self, g, name):
        if self._tp is None:
            self._tp = _today_players()
        hit = self._tp.get(_norm(name))
        if hit and hit[3] == g["id"]:
            return hit[0], hit[1]
        r = self.roster(g["id"]).get(_norm(name))
        if r:
            return r[0], r[1]
        # last name only on the slip ("J. Brunson")
        last = _norm(name).split(" ")[-1] if name else ""
        cands = [v for k, v in self.roster(g["id"]).items() if k.split(" ")[-1] == last]
        return (cands[0][0], cands[0][1]) if len(cands) == 1 else (None, name)


RESULT = {"won": "win", "win": "win", "lost": "loss", "loss": "loss", "push": "push", "void": "void", "cashed_out": None}


def _leg(R, x, day, issues):
    """One slip leg -> a manual-book leg (same shape the phone's Log a bet writes)."""
    g = R.find_game(x.get("teams"), _et_day(x.get("date")) or day, x.get("player"))
    tag = x.get("player") or x.get("team") or "a leg"
    if not g:
        issues.append(f"{tag}: could not find the game ({', '.join(x.get('teams') or []) or 'no teams shown'})")
        return None
    side = str(x.get("side") or "").strip().title() or None
    base = {"sport": "basketball_nba", "espn_id": g["id"], "commence": g["start"], "home": g["home_name"], "away": g["away_name"],
            "price": dec(x.get("odds")), "book": None, "result": RESULT.get(str(x.get("result") or "").lower())}
    if x.get("actual") is not None:
        base["actual"] = x["actual"]
    if x.get("player"):
        st = stat_key(x.get("stat"))
        if not st or x.get("line") is None or side not in ("Over", "Under"):
            issues.append(f"{tag}: stat, line or over/under unreadable ({x.get('stat')!r}, {x.get('line')!r}, {x.get('side')!r})")
            return None
        pid, name = R.player(g, x["player"])
        return {**base, "market": ODDS_KEY[st], "outcome": f"{name} {side}", "side": side, "player": name, "player_id": pid,
                "stat": st, "point": float(x["line"])}
    mk = str(x.get("market") or "").lower()
    team = _abbr(x.get("team"))
    tname = g["home_name"] if team == g["home"] else g["away_name"] if team == g["away"] else None
    if mk in ("total", "totals"):
        return {**base, "market": "totals", "outcome": side, "side": side, "point": float(x["line"])}
    if mk in ("team_total", "team total") and tname:
        return {**base, "market": "team_totals", "team": tname, "outcome": side, "side": side, "point": float(x["line"])}
    if mk in ("spread", "spreads") and tname and x.get("line") is not None:
        return {**base, "market": "spreads", "outcome": tname, "side": f"{float(x['line']):+g}", "point": float(x["line"])}
    if mk in ("moneyline", "ml", "h2h") and tname:
        return {**base, "market": "h2h", "outcome": tname, "side": "ML", "point": None}
    issues.append(f"{tag}: market {x.get('market')!r} not understood")
    return None


def _id(b, legs, stake, day):
    if b.get("bet_id"):
        return "slip-" + re.sub(r"[^A-Za-z0-9]", "", str(b["bet_id"]))[-24:]
    key = json.dumps([str(day), stake, sorted((l.get("player") or l.get("outcome") or "", l.get("stat") or l["market"],
                                               l.get("side"), l.get("point")) for l in legs)], default=str)
    return "slip-" + hashlib.sha1(key.encode()).hexdigest()[:12]


def _sig(legs, stake):
    """Same game, same legs, same wager = the same bet, whoever logged it."""
    return json.dumps([round(float(stake or 0), 2), sorted((str(l.get("espn_id")), _norm(l.get("player") or l.get("outcome")),
                       str(l.get("stat") or l.get("market")), str(l.get("side")), l.get("point")) for l in legs)])


def add(slip, today=None, save=True):
    """Resolve a slip and append its bets to manual_import.json. Returns {"logged": [...], "skipped": [...], "issues": [...]}."""
    R = Resolver(today)
    imp = store.load(IMPORT, None) or {"items": []}
    have = {i["id"] for i in imp["items"]}
    seen = {_sig(i.get("legs") or [i.get("leg") or {}], i.get("stake")) for i in imp["items"]}   # logged by hand too
    out = {"logged": [], "skipped": [], "issues": list(slip.get("unclear") or [])}
    src = slip.get("source") or slip.get("book")
    for b in slip.get("bets") or []:
        issues = []
        day = _et_day(b.get("placed")) or _et_day((b.get("legs") or [{}])[0].get("date")) or R.today
        legs = [l for l in (_leg(R, x, day, issues) for x in b.get("legs") or []) if l]
        stake = b.get("stake")
        if not legs or len(legs) < len(b.get("legs") or []) or not stake:
            out["issues"] += issues + ([] if stake else [f"bet {len(out['logged']) + len(out['skipped']) + 1}: wager unreadable"])
            continue
        bk = book_key(b.get("book") or slip.get("book")) or book_key(src) or DEFAULT_BOOK
        for l in legs:
            l["book"] = bk
        status = str(b.get("status") or "open").lower()
        tdec = dec(b.get("odds"))
        if len(legs) > 1:
            if not tdec and all(l["price"] for l in legs):
                tdec = round(eval_product([l["price"] for l in legs]), 4)
            if not tdec and b.get("to_pay") and stake:
                tdec = round(float(b["to_pay"]) / float(stake), 4)
            if not tdec:
                out["issues"].append("a parlay without readable odds or payout: not logged")
                continue
            share = round(tdec ** (1 / len(legs)), 6)
            for l in legs:
                l["price"] = share                       # the book prices the ticket, not each leg: even share
            if status in RESULT and RESULT[status] == "win":
                for l in legs:
                    l["result"] = l["result"] or "win"
        else:
            legs[0]["price"] = legs[0]["price"] or tdec or (round(float(b["to_pay"]) / float(stake), 4) if b.get("to_pay") else None)
            if not legs[0]["price"]:
                out["issues"].append(f"{legs[0].get('player') or legs[0]['outcome']}: odds unreadable, not logged")
                continue
        iid = _id(b, legs, stake, day)
        if iid in have or _sig(legs, stake) in seen:
            out["skipped"].append(f"{iid} (already logged)")
            continue
        placed = None
        if b.get("placed"):
            try:
                placed = datetime.fromisoformat(str(b["placed"]).replace(" ", "T")).replace(tzinfo=nd.ET).astimezone(
                    __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                placed = None
        late = bool(placed) and any(store.parse(placed) > store.parse(l["commence"]) for l in legs)
        what = "; ".join(f"{l['player']} {l['side']} {l['point']:g} {l['stat']}" if l.get("player") else
                         f"{l['outcome']} {l['market']} {l.get('point') if l.get('point') is not None else ''}".strip() for l in legs)
        note = (f"Logged from a {src or 'sportsbook'} screenshot" + (f" (bet {b['bet_id']})" if b.get("bet_id") else "")
                + (f", issue #{slip['issue']}" if slip.get("issue") else "") + ". "
                + ("Placed after tip-off. " if late else "")
                + ("The book prices the ticket as a whole, so each leg carries an even share of it. " if len(legs) > 1 else ""))
        item = {"id": iid, "stake": float(stake), "placed": placed, "note": note.strip(), "source": "slip"}
        if len(legs) > 1:
            item.update(legs=legs, sgp=(b.get("type") == "sgp" or len({l["espn_id"] for l in legs}) == 1), dec=tdec,
                        ticket_am=str(b.get("odds")) if b.get("odds") else None)
        else:
            item["leg"] = legs[0]
        if status in ("won", "lost", "push", "void"):
            item["result"] = status if status != "void" else "push"
            item["settled"] = store.iso(store.now())
            if len(legs) == 1 and legs[0].get("actual") is not None:
                item["actual"] = legs[0]["actual"]
        elif status == "cashed_out":
            out["issues"].append(f"{what}: cashed out, logged as open; set the payout with Edit")
        imp["items"].append(item)
        have.add(iid); seen.add(_sig(legs, stake))
        out["logged"].append({"id": iid, "what": what, "stake": float(stake), "odds": b.get("odds"), "status": status,
                              "book": bk, "legs": len(legs)})
    if save and out["logged"]:
        store.save(IMPORT, imp)
    return out


def eval_product(xs):
    p = 1.0
    for x in xs:
        p *= x
    return p


# ---------------------------------------------------------------------------------------------- GitHub issue plumbing
REPO = "TeamComeback/Perseverance"
IMG = re.compile(r"https://(?:github\.com/user-attachments/assets/[\w\-]+|user-images\.githubusercontent\.com/[^\s)\"']+|private-user-images\.githubusercontent\.com/[^\s)\"']+)")


def _gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


AGENT_MARK = "Generated by [Claude Code]"


def _follow_up(issue, comments=None):
    """(cutoff, owner comments after the agent's last reply). No agent reply yet: cutoff None, every comment counts."""
    if comments is None:
        comments = json.loads(_gh("api", f"repos/{REPO}/issues/{issue}/comments?per_page=100"))
    mine = [c["created_at"] for c in comments if AGENT_MARK in (c.get("body") or "")]
    cutoff = max(mine) if mine else None
    return cutoff, [c for c in comments if AGENT_MARK not in (c.get("body") or "") and (cutoff is None or c["created_at"] > cutoff)]


def pending():
    """Slip issues with something new to read (REST only: GraphQL is not available to scheduled runs).

    Open issues nobody has answered yet (as before), plus any slip issue, open, closed or waiting on a question
    (slip-needs-info), where the owner commented after the agent's last reply: a book answer, a correction or more
    screenshots. `images` lists only the links not yet answered; `new_comments` holds the owner's later text."""
    rows = json.loads(_gh("api", f"repos/{REPO}/issues?state=all&sort=updated&per_page=30"))
    out = []
    for r in rows:
        if r.get("pull_request"):
            continue
        names = {l["name"] for l in r.get("labels") or []}
        if not (r["title"].strip().lower().startswith("slip") or "slip" in names):
            continue
        replied = bool(r.get("comments")) and _follow_up(r["number"])
        cutoff, later = replied if replied else (None, [])
        if cutoff is None and r["state"] == "open" and "slip-needs-info" not in names:
            out.append({"issue": r["number"], "state": "open", "created": r["created_at"], "text": r["body"],
                        "images": IMG.findall(r["body"] or ""), "new_comments": [c["body"] for c in later]})
        elif cutoff is not None and later:
            out.append({"issue": r["number"], "state": r["state"], "created": r["created_at"], "text": None,
                        "images": [u for c in later for u in IMG.findall(c.get("body") or "")],
                        "new_comments": [c["body"] for c in later]})
    return out


class ImageDownloadError(Exception):
    """A screenshot could not be downloaded (or what came back is not an image)."""


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
HTML_SRC = re.compile(r'<img[^>]+src="([^"]+)"')
HTML_HREF = re.compile(r'<a[^>]+href="(https://(?:private-user-images|user-images)\.githubusercontent\.com/[^"]+)"')
FULL = ["-H", "Accept: application/vnd.github.full+json"]


def image_kind(data):
    """File extension when the bytes are a real image, else None (an error page or an empty reply is not one)."""
    if data[:4] == b"\x89PNG":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"GIF8":
        return ".gif"
    if data[4:8] == b"ftyp":
        return ".heic"
    return None


def image_sources(issue, new_only=False):
    """Where to fetch each screenshot, in order: [[signed link, asset link], ...] (best first).

    The scheduled run's sandbox only reaches repo-scoped GitHub API paths, so a github.com/user-attachments/assets link
    answers 403 there. GitHub's rendered issue body (Accept: ...full+json -> body_html) carries a signed
    private-user-images link that downloads without a token; it expires in about 5 minutes, so fetch right away.
    The plain asset link stays as the fallback for GitHub Actions and local runs."""
    comments = json.loads(_gh("api", f"repos/{REPO}/issues/{issue}/comments", *FULL))
    cutoff = None
    if new_only:                                      # only screenshots the agent has not answered yet
        cutoff, _ = _follow_up(issue, comments)
    bodies = [] if cutoff else [json.loads(_gh("api", f"repos/{REPO}/issues/{issue}", *FULL))]
    for c in comments:
        if c.get("user", {}).get("type") != "Bot" and AGENT_MARK not in (c.get("body") or "") \
                and (cutoff is None or c["created_at"] > cutoff):
            bodies.append(c)                          # screenshots added later in a comment count too
    out, seen = [], set()
    for x in bodies:
        signed = {}
        for u in HTML_SRC.findall(x.get("body_html") or "") + HTML_HREF.findall(x.get("body_html") or ""):
            u = html_unescape(u)
            if "githubusercontent.com" in u:
                m = UUID.search(u.split("?")[0])
                signed.setdefault(m.group(0) if m else u, u)
        assets = IMG.findall(x.get("body") or "")
        for u in assets:
            m = UUID.search(u)
            key = m.group(0) if m else u
            if key not in seen:
                seen.add(key)
                out.append([c for c in (signed.get(key), u) if c])
        for key, u in signed.items():                  # in the HTML but not in the raw text
            if key not in seen and not any(key in str(o) for o in out):
                seen.add(key)
                out.append([u])
    return out


def html_unescape(u):
    import html
    return html.unescape(u)


def _fetch(url, token):
    import urllib.request
    headers = {"User-Agent": "Perseverance-slips"}
    if token and "github.com/" in url:                 # the token goes to github.com only, never to the signed host
        headers["Authorization"] = f"token {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return r.read()


def images(issue, folder, fetch=_fetch, new_only=False):
    """Download every screenshot. Raises ImageDownloadError (with what was saved) if any cannot be fetched as an image."""
    import os
    os.makedirs(folder, exist_ok=True)
    tok = None
    try:
        tok = _gh("auth", "token").strip()
    except Exception:
        pass
    paths, failed = [], []
    for i, cands in enumerate(image_sources(issue, new_only)):
        why = []
        for u in cands:
            try:
                data = fetch(u, tok)
            except Exception as e:
                why.append(f"{u.split('?')[0].split('/')[2]}: {e}")
                continue
            ext = image_kind(data)
            if not ext:
                why.append(f"{u.split('?')[0].split('/')[2]}: not an image ({len(data)} bytes)")
                continue
            p = os.path.join(folder, f"slip-{issue}-{i + 1}{ext}")
            open(p, "wb").write(data)
            paths.append(p)
            break
        else:
            failed.append({"image": i + 1, "why": why})
    if failed:
        raise ImageDownloadError(json.dumps({"downloaded": paths, "failed": failed}))
    return paths


# ---------------------------------------------------------------------------------------------- ledger cross-check
LEDGER = "app_ledger.json"


def _lk(stake, legs):
    return json.dumps([round(float(stake or 0), 2), sorted((str(l.get("espn_id")), _norm(l.get("player") or l.get("outcome")),
                       str(l.get("stat") or l.get("market")), str(l.get("side")), l.get("point")) for l in legs)])


def ledger_check():
    """Compare the app's ledger (docs/data/app_ledger.json, written by the phone) with the slip imports.

    Owner rule (Dec 16 2026): every bet in the ledger must come from a screenshot the reader has seen.
      unmatched: bets the app holds that no slip logged (he typed them in himself): ask for the screenshot.
      waiting:   slip bets not in the app yet (the phone imports them on its next open).
    {"synced": False} when the phone has not shared its ledger yet (no token connected, or never opened since)."""
    led = store.load(LEDGER, None)
    imp = store.load(IMPORT, None) or {"items": []}
    if not led:
        return {"synced": False, "unmatched": [], "waiting": []}
    slip_keys = {_lk(i.get("stake"), i.get("legs") or [i.get("leg") or {}]) for i in imp["items"]}
    app = [b for b in led.get("bets") or [] if (b.get("run") is None or b.get("run") == led.get("run"))]
    app_keys = {_lk(b.get("stake"), b.get("legs") or []) for b in app}
    unmatched = [{"id": b["id"], "placed": b.get("placed"), "stake": b.get("stake"), "status": b.get("status"),
                  "what": "; ".join(f"{l.get('player') or l.get('outcome')} {l.get('side') or ''} {l.get('point') if l.get('point') is not None else ''} {l.get('stat') or l.get('market')}".replace("  ", " ").strip()
                                    for l in b.get("legs") or [])}
                 for b in app if b.get("source") == "you" and not b.get("imported") and _lk(b.get("stake"), b.get("legs") or []) not in slip_keys]
    waiting = [i["id"] for i in imp["items"] if _lk(i.get("stake"), i.get("legs") or [i.get("leg") or {}]) not in app_keys]
    return {"synced": True, "updated": led.get("updated"), "app_bets": len(app), "unmatched": unmatched, "waiting": waiting}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "pending"
    if cmd == "pending":
        print(json.dumps(pending(), indent=1))
    elif cmd == "images":
        try:
            args = [a for a in sys.argv[2:] if a != "--new"]
            print(json.dumps(images(args[0], args[1] if len(args) > 1 else f"/tmp/slips/{args[0]}", new_only="--new" in sys.argv)))
        except ImageDownloadError as e:                 # SLIPS.md step 2: ask the owner to re-attach, do not stall
            print(json.dumps({"error": "screenshot download failed", **json.loads(str(e))}))
            sys.exit(2)
    elif cmd == "ledger":
        print(json.dumps(ledger_check(), indent=1))
    elif cmd == "add":
        print(json.dumps(add(json.load(open(sys.argv[2]))), indent=1))
