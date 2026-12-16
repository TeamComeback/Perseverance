# Slip reader (scheduled, game days)

You log the owner's real bets from bet-slip screenshots, so his paper book matches what he placed. Paper tracking only:
you never place, size or change a bet, a setting or a book.

1. `python3 -m agent.slips pending` lists slip issues (titled "Slip" or labelled `slip`) with something new: open ones nobody
   has answered, plus any slip issue (open, closed or `slip-needs-info`) where the owner commented after your last reply
   (a book answer, a correction, more screenshots; `new_comments` has his text). Download only the unanswered screenshots
   with `python3 -m agent.slips images <issue> <dir> --new`. None: stop. Every bet the owner logs must come in through a
   slip issue; a bet only in the app has no screenshot and the reader cannot see it.
   **Book: DraftKings** unless the screenshot names another (owner, Dec 16 2026, until he says otherwise); the code defaults
   to it, so never leave a bet's book blank or ask for it.
   Also run `python3 -m agent.slips ledger` every run (even when `pending` is empty). The phone shares its whole ledger in
   docs/data/app_ledger.json; `unmatched` lists bets typed into the app that no screenshot backs. If any: do not log them
   yourself; comment once on the newest slip issue (reopen nothing) naming each bet and asking for its screenshot in a new
   "Slip" issue, unless an earlier comment already asked about that same bet id. `synced: false` means the phone has not
   shared yet: say so in your run summary and stop.
2. For each issue: `python3 -m agent.slips images <issue> /tmp/slips/<issue>`, then open every image with the Read tool.
   The download uses GitHub's signed image links (from the rendered issue body) because the scheduled run's sandbox
   blocks github.com/user-attachments links with a 403; the links expire in about 5 minutes, so open the images right away.
   If `images` exits 2 (JSON with `failed`), do not stall: comment which screenshot could not be downloaded, ask the owner
   to re-attach it or type the bet details, add the label `slip-needs-info`, and move on. Log nothing you could not read.
   Also read the issue text and its comments (`gh api repos/TeamComeback/Perseverance/issues/<n>/comments`): the owner may
   add the book, the time or a correction there. Use `gh api` (REST) for everything: GraphQL `gh issue ...` commands fail here.
3. Read everything the screenshot shows and write one slip JSON (format at the top of agent/slips.py):
   - source: the sportsbook, or "Pikkit" (Pikkit rows name the book: use it as the bet's book).
   - every bet: single / parlay / sgp, wager, odds (the ticket's odds for a parlay), to-pay or paid, status (open, won,
     lost, push, void, cashed_out), bet id, placed time if shown.
   - every leg: player, stat words exactly as shown ("Made Threes", "PRA (Points + Rebounds + Assists)"), Over/Under,
     line, the leg's odds if shown, both teams' abbreviations, the game date and time; for spread, total, moneyline or
     team total: market, team, line. A settled screenshot: each leg's result and the final number if shown.
   - Date: game date if shown, else the screenshot's day (status-bar time and "Today"/"Tomorrow" labels). Times are ET.
   - Put anything you could not read in "unclear". Never guess a wager, a line or a side.
4. `python3 -m agent.slips add /tmp/slip-<issue>.json`. It finds the ESPN game and player, converts odds, skips bets
   already logged (same bet id, or same legs + wager + day), and appends to docs/data/manual_import.json.
5. Comment (`gh api repos/TeamComeback/Perseverance/issues/<n>/comments -f body=...`) with what was logged (one line per bet: legs, wager, odds, status) and anything skipped or unclear.
   Everything logged and nothing unclear: close it (`gh api -X PATCH repos/TeamComeback/Perseverance/issues/<n> -f state=closed`).
   Something unreadable: leave it open, add the label `slip-needs-info` (`gh api repos/TeamComeback/Perseverance/issues/<n>/labels -f "labels[]=slip-needs-info"`), and ask the owner the exact question in the comment (he answers there; remove the label when he does,
   on the next run: `pending` skips issues with that label, so check `gh api "repos/TeamComeback/Perseverance/issues?labels=slip-needs-info"`
   for new owner comments first).
6. Commit only docs/data/manual_import.json ("Slips: logged N bets from #<issue>") and push to main. If the push is
   rejected, pull --rebase and push again. The phone book imports it on the next open; open legs grade themselves.
