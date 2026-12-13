# Perseverance

A paper sports-betting agent that races to turn **$100 into $1,000**, plus your own $100 paper book for the bets you like. All money is fake.

Named to sit next to Curiosity and Ingenuity.

> **Owner rule (do not change):** the agent only uses the owner's book list: the New York-licensed sportsbooks The Odds API covers (**DraftKings, FanDuel, Caesars, BetMGM, BetRivers, Fanatics, theScore Bet, Hard Rock Bet**) plus the **Kalshi** and **Polymarket (US)** exchanges. Odds are requested from those books, prices are compared across them, bets are placed at them, and closing lines for CLV come from them. The list is `ALLOWED_BOOKS` in `agent/config.py`. It is a fixed constant, not a tunable setting, so neither the agent nor the overnight strategist may change it. The $5 minimum bet still applies.
>
> Notes on the list: ten books bill as one region, so a scan costs the same as before. Caesars and Fanatics only return odds on a **paid** Odds API plan. bet365 is licensed in NY but isn't in The Odds API's US list. Exchange prices are taken **net of trading fees** (Kalshi's 0.07 × p × (1 − p) per contract, assumed for Polymarket too). Polymarket's US platform blocks New York residents and New York is suing Kalshi over sports contracts, so treat both as price references for paper betting.

## How the agent bets

1. **Picks where to look (free calls).** It lists every in-season sport and its upcoming games, then ranks them by priority, by how well it has done in that sport, and by how long since it last checked.
2. **Reads the board (paid calls).** It pulls moneylines, spreads and totals from the three allowed books for the top sports its credit budget allows.
3. **Finds edges:**
   - **Value**: it removes the vig from each book to get a fair price, averages the other books into a consensus, and bets the best price when it beats that consensus by the minimum edge.
   - **Arbitrage**: opposite sides at different books that lock in a profit no matter who wins.
   - **+EV parlays**: two value legs from different games, so the edges multiply.
4. **Sizes bets** with fractional Kelly, within caps on any single bet and on total money at risk. **Every bet is at least $5**, for the agent and for you. That's the one fixed rule; the agent and the strategist can reshape everything else.
5. **Grades** every bet from final scores and tracks **closing-line value**, which shows whether it beat the market before the game started.
6. **Adapts** after every grading pass:
   - It raises or lowers its minimum edge based on closing-line value.
   - It cuts bet size when it's in a drawdown and presses a little at new highs.
   - It leans into playbooks that are working and benches the ones that aren't, but still gives benched ones the odd exploratory bet.
   - Every change is written to the journal with the reason.
7. **Overnight strategist (optional).** With an `ANTHROPIC_API_KEY` secret set, Claude reviews the numbers each night and can retune the settings, including turning parlays on or off and shifting which sports it focuses on.

## Markets

NBA: **rebounds + assists, assists, threes, pts + reb + ast** player props, plus **moneylines, spreads, totals and team totals**. Moneylines, spreads and totals come from the regular scans. Props and team totals are bought per game in the afternoon props run (team totals ride along when there's a credit for them) and bet against the multi-book consensus like the main board.

## Daily research (free, ~9:40am and ~4:45pm ET)

Every morning, and again before the afternoon props run, the agent refreshes everything the dashboard reads, using only free sources:

- **Box scores** from ESPN (three seasons kept in `data/nba/`, including linescores, ESPN's pregame line, and this season's shot locations).
- **Projected and confirmed lineups from RotoWire** (starters, "may not play" list with injury status, profile links). RotoWire's projected minutes and stat projections are subscriber-only, so projections come from this model and each player card links to his RotoWire page.
- **Projections** for every rotation player on the slate in every stat, with matchup signals.
- **Defense vs position**, recomputed from every box score: how each team's opponents at each position do against their own per-minute norms.
- **League trends**: hot and cold players, minutes risers, pace changes, over/under and ATS records, second-half teams, softest and toughest matchups, back-to-backs, and how teams trailing by 10+ at halftime do in the second half.

The props run refreshes lineups again before pricing. If GitHub delays the ~2pm run, a backup at ~3:15pm runs it instead (and does nothing if the first one happened). Times are winter (EST); add an hour in summer.

## Prop Lab and player cards

The **Prop Lab** tab lists every projected player and stat, filterable by game, stat, over/under lean and priced lines, sortable by matchup, edge, projection or softest defense. Tap a player for the full card:

- Set any line (or start from the market line) and see hit rates for **L5, L10, L15, this season, H2H and home/away**.
- Filter the game log by window (L5 / L10 / L15 / this season / last season / all three seasons), **only vs tonight's opponent**, home/away, and **with or without** each of his top five teammates.
- **Defense vs position** for tonight's opponent, **head-to-head** games over three seasons, **similar players** (closest per-36 profiles) and how they did against this opponent, a **shot chart** with zone breakdown, RotoWire **lineup status** and profile link.
- **Save this prop**: opens a prefilled `Save:` issue with a snapshot of the card. Saved props grade themselves from the box score after the game, and the **Saved props** panel tallies the hit rate by stat. Comment `/remove` on the issue to delete one.

## Game stories

Every settled bet gets a game story from ESPN's free play-by-play, alongside the post-mortem: score by quarter, largest leads, lead changes, **scoring runs**, **momentum swings** (the biggest margin change inside any 8-minute stretch), the **closing stretch** (scoring plays in the last five minutes while within six), key players, and for props the player's line **quarter by quarter** (when he crossed the number, foul trouble, when his threes fell). Other sports get the line score, scoring plays, the go-ahead score that held, and leaders.

## NBA matchup props (afternoon run, ~2pm ET)

The agent hunts player props where the matchup moves a player away from his own norm: a sharpshooter against a team that leaks threes to his position (over), or a big against an elite interior defense (under).

- **Data (free, ESPN):** every box score from 2025-26 and this season, kept in `data/nba/`, refreshed nightly. Injury report checked each run; anyone listed Out or Doubtful is skipped.
- **Signals**, all measured as how much players beat or miss their *own* per-minute norm, shrunk toward neutral when the sample is small:
  - **Defense vs position**: how the opponent treats point guards, wings, bigs, etc. (positions derived from each player's stats).
  - **Similar players**: how players with his statistical profile have done against this opponent.
  - **His own history** against this opponent.
  - **Home/away split**, plus team defense, offense and pace ranks shown for context.
- **Projection** = per-minute rate × projected minutes × matchup multiplier, turned into an over/under probability.
- **Credits:** the model ranks the whole slate for free, then buys prop odds (1 credit per stat per game) only for the games holding the strongest spots. The props run gets 3 scans' worth of the day's credits.
- **Betting:** model probability is blended with the market's no-vig price (`prop_model_weight`, starts at 40%); the bet must point the same way as the matchup and clear `prop_min_edge` (starts at 4%). Playbooks `matchup_over` and `matchup_under` are tracked separately so the agent learns which side works.
- **Grading** comes from the ESPN box score; a player who doesn't play is voided, as books do.
- The agent and the overnight strategist can retune every weight (`w_dvp`, `w_sim`, `w_h2h`, `matchup_strength`).

**Tested walk-forward on 2025-26** (`tests/backtest_matchups.py`, `tests/calibration.py`): in the softest fifth of matchups players beat their norms by roughly 4-11%, in the toughest fifth they fell short in rebounds, assists and threes. With lines set at a player's norm, unders the model flagged hit 62% vs a 57% base rate, overs 50% vs 43%. Probabilities were calibrated so a predicted 45% came in at 45%. That's a modest edge, and books already price some of it, which is why the model is blended with the market rather than trusted alone.

The **NBA matchups** panel on the dashboard lists tonight's strongest spots with the reasons, and a Bet this button for any line the agent priced.

**Live tracking:** every open bet shows when it was placed, a game-progress bar, the current score, time remaining and whether it is winning, covering or on pace. Props also show the player's live stat against the line. It comes from ESPN's free feed, fetched by your browser every 30 seconds, so it costs no Odds API credits. The **Time log** panel lists every bet placed and settled, newest first.

**Post-mortems:** every settled bet records the final score, the margin against the line, and why it won or lost. Props add the player's box-score line, minutes played vs projected, the model's projection and error in standard deviations, and whether the matchup read was right. Each review carries tags such as near miss, blowout, minutes short, ordinary variance, model miss and beat/lost closing line. The tags are tallied per playbook so patterns show up over time.

**Line history:** every time the agent prices NBA props it saves the line closest to a coin flip for each player and stat (first seen, and the last one before tip-off), then fills in what he scored after the game (`docs/data/lines.json`, kept 90 days). It shows on each player card under Line history, and in the Similar players table when a comp has a saved line for that game. History builds from the first priced slate on.

A run ends at $1,000 (won) or below $5 (busted). A new $100 run then starts automatically, and everything the agent has learned carries over.

## Analytics on the dashboard

- **Conviction (1-5 dots)** on every play adds up: matchup size, whether the separate signals agree, secure minutes, rest (back-to-backs and 3-in-4 nights hurt overs), blowout risk (spreads of 11+ cut starters' minutes), the Vegas implied team total vs the model, usage bumps when a teammate is out, and for priced lines the edge and whether the line has moved toward or against the lean. The reasons are listed under each play.
- **Conviction track record** (Trends): every night's leans are saved with their conviction and graded after the games, against each player's usual output and against the closing line for priced players. If 5s don't hit more than 3s, the rating gets retuned.
- **Your CLV** (Bets): each bet you log is compared with the closing line (game lines from the agent's scans, props from line history).
- **Injury opportunities** (Today): when a rotation player is out, the teammates who produced the most extra in the games he missed over two seasons.
- **Vegas and rest** on each game card: implied team totals vs the model, blowout risk, back-to-backs.
- **Alt-line ladder** on each player card: the model's probability and fair odds at nearby lines, so you can tell when an alt line at your book is worth it.
- **Phone alerts**: the agent comments on a "Perseverance alerts" issue (GitHub's app turns that into a notification) when a 4-5 conviction play has a real edge, or when an injury opens up a big opportunity. For alerts without GitHub, install the free ntfy app, subscribe to a hard-to-guess topic name, and save that name as the repo secret `NTFY_TOPIC`.

## Games tab

Tonight's NBA scoreboard, ESPN / The Real App style: each game shows the score and clock (refreshing every 30 seconds), DraftKings' spread and total, and the sim's projected score and win chance. Below it is the **Board · bet it yourself** (moved here from Bets): best prices across your books for every sport the agent scans, tap a price to log the bet.

Tap a game for its own page: score, quarter-by-quarter linescore, records and DraftKings' live or closing line up top, then four tabs:

- **Game**: before tip-off, the sim's projection (score, win %, total with its 80% range) next to DraftKings' open and current lines, rest notes, and the top plays in the game. While live, the **Live value** box and last plays. After the final, how the total and spread closed out and how far off the sim was.
- **Box score**: the projected box (average of 10,000 sims) before the game, ESPN's live box score during it, and the final box after.
- **Lines**: DraftKings open, close and live, the saved live snapshots, the best price at your books for this game, and Sim vs DraftKings.
- **Props**: every projected player in the game, by team, with his strongest stat and conviction. Tap a player for his card.

**Watch the sim of this game** opens the Sim tab on it. Game cards on Today open the game page too.

## Sim tab

The court is laid out like a TV broadcast: team-color scoreboard with the clock, shot clock and each team's FG and 3P lines, a win-probability line that draws itself across the game, players as jersey-number chips in team colors (numbers from ESPN's rosters) that keep moving between plays, a callout over the player on every shot (number, name, shot type), a ticker with who has the ball next and the play, and box scores split into starters and bench with the five on the floor lit up. Tap **⤢** for full screen and turn the phone sideways for the broadcast layout: box score, court, box score.


Pick a game and **Watch the average game**: the sim runs 2,000 seeded simulations, finds the one closest to the averages (final score first, then every player's line) and replays exactly that game, so it ends near the average result. **Random game** plays a fresh one. The box score can switch between **This game**, **Average** (every player's average across all simulations, using the overnight 10,000 when they match today's inputs) and **Most common** (each player's most frequent line, with how often it happened, plus the most common margin and total). Otherwise it's a possession-by-possession simulation on a tilted court with the score, clock, win probability, play-by-play and both box scores updating live (1×, 4×, 16×, or skip to the final). **Run 5,000 sims** plays the game thousands of times and shows each player's average, 10th to 90th percentile range, and how often he clears the line (the book's when priced, otherwise an estimate), plus win %, average total vs the Vegas total, and spread cover %.

How it works: each possession picks the shooter by usage, the shot type, make or miss, assists, rebounds and turnovers from each player's own rates. Rotations follow projected minutes (starters sit in blowouts). Before running, the sim calibrates itself so the average simulated box score matches the matchup model's projections, with team scoring anchored most of the way to the Vegas implied totals. When the Vegas total differs from the model's, about 60% of the gap is treated as pace (more or fewer possessions, so rebounds, assists and threes move with it) and the rest as shooting efficiency. It runs on your phone and costs no credits.

## DraftKings lines and live tracking (free, from ESPN's odds feed)

- **Opening and closing lines for everything**: every research run saves DraftKings' opening and closing spread, total and moneyline for each game, and DraftKings' opening and closing line for every player prop the model projects (points, rebounds, assists, threes, PRA, reb+ast), with the model's own probability at the closing line. Stored per day in `docs/data/dk/`. After the games, each prop is graded from the box score; these feed the model-vs-market scoreboard (model vs DraftKings' closing no-vig price), your CLV on props, and a DraftKings line history on every player card.
- **Live lines**: every 15 minutes from about 7pm to 1am ET, the agent saves DraftKings' live spread, total and moneyline with the score and clock, then simulates the rest of the game from that exact spot (`tools/live_sim.js`) for the sim's chance of each live bet. While you have the Sim tab open on a live game, the live section moves to the top and refreshes every 30 seconds (or tap Refresh): the score and clock, ESPN's **live box score** (minutes, points, rebounds, assists, threes, field goals, fouls, +/-) and the **last plays**, and a **Live value** box. Live value shows the close → live move on the total and spread, the pace the game is on, and for each live bet (over, under, both spreads, both moneylines) the points better or worse than the close (live CLV), the sim's chance from that exact score and clock, what the price needs to break even, the EV, and a verdict (Value at 5%+ EV, Lean at 2-5%). The sim re-runs on its own (1,500 games) whenever the score, clock or line changes. It doesn't know about foul trouble or in-game injuries.
- **Would a live bet have paid?** The next morning every live snapshot is graded: did each live bet win, and did the sim see an edge? Results build up by situation in Trends (sim saw a 5%+ edge, team trailing by 10+, by checkpoint: after Q1, halftime, after Q3). The opening-to-closing move on each game is saved too.

## Best bets (Today tab)
The front page leads with **Best bets today**: five player props and five game lines (spreads or totals), built by `tools/sim_all.js` after every sim run and saved to `docs/data/best.json`.
- **Pricing:** every DraftKings spread, total and prop on the slate (free ESPN odds feed, `dk/YYYY-MM-DD.json`) is priced from the 10,000-game sims.
- **What the agent has learned:** the sim's average misses on totals and on each player stat (graded sims, `sims_log.json`) are taken off, shrunk until the sample is large. Each probability is then blended with DraftKings' no-vig price: props by the per-stat model-vs-market weight the scoreboard learns (`scoreboard.json`, starting from `prop_model_weight`), game lines by how the sim's margin errors compare with Vegas' (35% until 20+ games are graded on both).
- **Checks on props:** 18+ projected minutes, no injury tag, and the sim can't be far off both the DraftKings line and the matchup model (big gaps usually mean news the inputs don't have).
- **Selection:** ranked by expected value (conviction breaks ties), one game line per game, at most two props per game and one per player. Picks lock at tip-off. Each is graded the next day from the DraftKings day file, and the card shows the running record and units by type. Picks without a positive EV are shown as "no edge at this price".
- **Market anchor fallback:** when the paid board has no line for a game, research and the sims anchor to DraftKings' free line instead of the model alone.

## Sim vs DraftKings

Every sim run also prices DraftKings' own lines: spreads, totals and moneylines from the agent's game-line scans, and player props from the afternoon props run (DraftKings' main line for each player and stat, kept in line history). The Sim tab shows, for each bet, the sim's chance of hitting, DraftKings' no-vig chance, the DraftKings price and the expected value if the sim is right. Game lines usually land close because the sim leans on the Vegas total and spread on purpose; props are where real gaps show up.

## Measuring the model against the books

- **Model vs market** (Trends): every priced line saves the model's own over probability next to the market's no-vig closing probability. After the game all three (model, market, blend) are scored with log loss and Brier. Once 150 lines are graded, the nightly run moves `prop_model_weight` 30% of the way toward the blend that would have scored best, and writes why in the journal.
- **Official injury report**: the NBA's own PDF (posted through the day) overrides ESPN's injury list. Needs `pypdf`, which the workflow installs.
- **Minutes model**: tonight's minutes start from recent minutes, then adjust for teammates who are newly out (from each player's with/without history, capped at what the missing players actually played), a change in starting role (RotoWire lineups), back-to-backs and blowout risk. The reasons show on each player card. Projections and the sim both use these minutes.
- **Nightly sims**: after every research and props run (about 8:40am, 2:05pm, 3:45pm, 6:15pm and 8:45pm ET in winter), `tools/sim_all.js` simulates every upcoming game 10,000 times with the dashboard's own engine and saves the averages and ranges (`sims.json`, shown instantly in the Sim tab). Each run is seeded, so identical inputs give identical results, and every run of the day is kept in `sims_day.json`: the Sim tab's **Today's simulations** report shows each run side by side, the average of the runs and how much each number moved, so you can see which projections hold steady as news comes in. Each game also saves the single most typical simulated game (the one closest to all the averages) as a full box score. The next morning each game is graded against the real box score (`sims_log.json`): total, margin and winner against Vegas, and every player's minutes and stats against both the sim and the projection alone.

## Your lineup in the Sim (Nov 10)

Sim tab → **👥 Lineup**: for the game you're looking at, mark any player **Out** or **Playing** and pick the **Starters**. The sim re-calibrates right away: a ruled-out player's minutes are re-shared to the rest (to 240), the team's scoring stays anchored to its implied total so his shots go to who's left, a player moved into the starting five gets starter minutes (26-30) and a starter moved to the bench loses about 20%. It's saved on your device for that game and also drives the live sim and the Games page. The overnight 10,000-sim averages are hidden while your lineup is set (they used the official one); Run 5,000 sims gives fresh numbers. **Reset** goes back to the official lineup. Best bets and Prop Lab projections still come from the agent's refreshes.

## Matchup filters and sorter (Nov 23, Props tab)

Players tab → **Matchup filters and sorter** (above the All players list). Cut and sort the list by the matchup itself, for any stat:

- **Position matchup**: the opponent's defense vs his role in that stat (rank of 30; soft = top 10, tough = bottom 10).
- **Opponent pace** (fast / middle / slow), **opponent defense** (top-10 / bottom-10 team defense) and **line vs his usual** (line 8%+ above or below his usual output at tonight's minutes).
- **Sort by** the combined matchup, or any one read, or price edge; **best for overs first** or **best for unders first**; **best stat per player** or **every stat line**. Presets: *Fast + soft · overs* and *Tough + inflated · unders*.
- Each row gets chips (position rank, opponent pace, opponent defense, line vs usual), green when they help the side shown and red when they hurt it.
- **How this cut has done**: the same cut on every graded prop at DraftKings' closing line and price (win rate vs what the price needs, return per $1, with a plus/minus and a small-sample warning), next to all props for comparison, plus a **forward-only** line that counts only props graded after the feature shipped (Nov 23). Past results on a few weeks of data are often luck; the forward line is the honest test.

`agent/matchup_hist.py` (nightly, after the anchor) writes `docs/data/matchup_hist.json`: each graded prop's position rank, opponent pace and defense ranks and line vs usual as of its own day (a model that had only seen earlier games), with the closing line and prices. Only new days are computed. The matchup model and the projections are untouched; this is for reading the slate, not a new bet signal. First study (17 days, 8,441 props, closing price): tough position matchups reliably hurt overs (assist overs 44.7% vs 51.1% in soft ones), opponent pace alone showed nothing, and no cut beat the closing price (tough position defense + top-10 team defense + middle pace unders were break-even, 793 props). `tools/check.js --ui` step 5b tests the filters.

**Nov 23 update — win-rate view.** The list now answers "which side is likelier to win", not "which price is best":
- Matchup chips are colored by what the factor does to the **stat** (green ▲ pushes it up, red ▼ pushes it down), no longer relative to the bet side, so an UNDER beside green chips reads as "good matchup, line too high".
- Each row has a hit-chance line: Over % / Under % and which side is likelier. If the tagged side is under 50% the tag is grayed (`.lean.weak`) and the row says it is only the cheaper price.
- New sort **Hit chance (model)** and preset **Tough position · unders by hit chance**.
- A study note shows on rows with a tough position matchup (overs hit ~3 pts under the price; unders held up). 17-day study, nothing combined beat the closing price; see the project doc `perseverance-matchup-filter-study-nov23`.
- `tools/check.js` step 6 ignores dimmed "dropped" best-bet cards (they show the morning's published side).

## Edit a bet (Nov 24)

Every bet you logged has an Edit button on My bets (line, side, odds, stake, book, time, note; multi-leg bets: stake, book, note). Cash is rebuilt from the bets; a settled bet can re-grade from the box score saved on it (or be set to Won, Lost, Push or re-opened); the original number goes into the note and the bet is tagged "edited". Untouched odds keep the exact price logged. Code: `editBet` in `docs/index.html`; check `tools/check.js` 5d.

## Line movement and CLV (Nov 24)

- `agent/dk.py` writes `docs/data/dkh/<day>.json` on every refresh (about every 30 minutes): a point `[time, line, over, under]` per prop and `[time, sp, sp_h, sp_a, tot, ov, un, ml_h, ml_a]` per game, only when something changed. `tools/dk_history.py` rebuilt Nov 5-24 from the git history of `docs/data/dk/*.json` (safe to re-run).
- My bets: every single-leg bet shows "You O 7.5 -110 -> Now O 8.5 -115 (+1 pt) CLV" with a tap-through step chart and the list of changes; "Line movement and CLV" summarises beats by stat and side. Bets with an unknown time get the marker where DraftKings first showed the number (labelled inferred). Alternate lines are shown but not scored (only the main line's price is tracked). When the number moved, CLV is an estimate (about 0.4/sd of win probability per point, marked *).

## Ledger, runs and screens (Nov 23)

- **One ledger.** `dedupeBook` removes a bet logged twice (once in the app, once from a sportsbook slip): same game night, market, side, line and player or team. A slip import wins over a self-logged copy; two copies logged within ten minutes are a double tap. Imports no longer need cash, and cash is always rebuilt from the bets (`cashFromBets`).
- **Runs.** A run is lost the moment cash drops under $5, even with bets open; those bets finish under the old run and never touch the new run's cash (`agent/book.py` `check_race` / `settle`, same rules in `docs/index.html` `checkRace` / `settleBet`). "End my run" and "End the AI's run" end a run as a loss now. The AI button opens a `Reset: agent` issue, handled by `reset_issue` in `agent/run.py`. Every lost run has a mark on the equity chart and in the Runs list.
- **Screens.** Cherry wine `#8E1B3C` and sky blue `#7EC8E3` on a dark base. Tonight is the bankroll, best bets, open bets and games; everything else sits under "More from the model". Props is one list with one sticky filter bar (Winning bets, Priced, Matchup, Game lines, All; game, stat, side, sort, minimum edge). Rows are two lines; tap a row for the full player card.
- "Winning bets" = priced at 3%+ edge, matchup not against it, 20+ minutes, no injury tag, not rated Pass.

## Model audit fixes (Nov 22): price from the market first

A full audit of 8,447 graded DraftKings props (Nov 5-21) found the matchup model's projections about as accurate as
the closing line but carrying no information beyond it, with probabilities about five times too confident. The fixes:

- **Market anchor** (`agent/anchor.py` -> `anchor.json`, refit nightly): every prop price starts from the market's
  no-vig probability; the model moves it only in stats where a walk-forward test (fit on earlier days, scored on the
  next, never the same day) shows it lowers log loss. At launch that is no stat, so props are priced off the market
  and the edges that remain come from a better price at one of the ten books. The model switches on by itself per stat
  if it starts passing. Bar for a prop bet: 3% at the anchored price (`config.ANCHOR_MIN_EDGE`).
- **Big gaps are news, not value:** a model-vs-market gap past `anchor.GAP_CAP` is never bet; it goes to
  `agents/gaps.json` for the Newsroom and Skeptic to check (the ten biggest gaps a day won 47.6%).
- **Side vs the line:** bets, alerts and conviction use the projection versus the line, not the matchup direction
  (the conviction model is switched to its line-side version).
- **Learning loop:** corrections are estimated from raw projections (the shipped number with that day's correction
  taken back out), so they no longer compound; a new health check flags projections drifting from DraftKings' lines.
- **Minutes:** short teams are filled toward 240; a missing player's minutes go mostly to teammates at his position.
- **Game lines:** the sim's weight against DraftKings is the measured log-loss blend weight (0.10 until enough games,
  capped at 0.15), not the old error ratio (0.48).
- **Our Book gates:** a cut is a "signal" only if betting it at DraftKings' price has made money; lines moving its way
  without that is "moves only".
- **Earlier prop prices:** Prop Pricer slots are 10am, 1pm and 5pm ET plus ~1 hour before the first tip.

## Model upgrades (Nov 9): lineups, schedule, minutes, focus

- **Lineup on/off data (pbpstats, free).** When a rotation player is out, the agent pulls what each teammate does in the possessions he is off the floor (this season and last) and moves tonight's projections. Checked out of sample on 73 absences (`tests/onoff.py`): the raw on/off numbers point the right way but are about three times too big, so the adjustment is scaled to what actually happened (points and assists rise most). The reason shows on the player card ("Grimes out: points +2% tonight…").
- **Rebound chances.** A new team-level signal: how many rebounds (missed shots, extra possessions) an opponent's games produce vs the league. In the walk-forward test it improved every stat's correlation with results (`tests/environment.py`).
- **Minutes rebuilt around who actually plays.** Each player gets a chance of playing from his team's last five games (a healthy player the coach stopped using no longer keeps a full projection), a team's minutes are fitted to 240 (a returning starter takes minutes back from his fill-ins), and players cleared on the official report count as back. In the walk-forward test the number of players projected for 8+ minutes who then didn't play fell by more than half, and team totals went from about 330 projected minutes to about 276 (`tests/minutes.py`).
- **Schedule spots.** Miles flown, time zones, back-to-backs, three-in-four and altitude for both teams, measured on 2,500 games: a back-to-back costs about 2.8 points of margin, flying east on short rest about 0.9 per time zone, altitude almost nothing. The model uses conservative versions; each game page shows both teams' spots.
- **Referees.** Tonight's crew (NBA's official assignments, posted about 9am ET) with how their games have run. Shown for context only: a referee's free-throw and scoring tendencies one season had no relationship to the next (correlation about 0), so they don't move projections.
- **NBA.com tracking is blocked.** NBA.com's stats site times out from GitHub's servers (and from here), so potential assists and rebound chances can't be pulled. The stand-in is the **Opportunity profile** on each player card from pbpstats: usage, rebound chances, where his assists go, shot quality.
- **Focus on what beats the market.** Every night the scoreboard grades the model against the market's closing probabilities stat by stat. A stat is **Bet** when the best mix leans on the model 25%+ and beats the market alone, **Skip** when the market alone wins on 150+ lines, **Watching** otherwise. The agent no longer bets Skip stats, spends prop credits on Bet stats first and uses each stat's own model weight; best bets and the play rankings follow the same map (Trends → Where the model has an edge). First read (Nov 9, about 2,000 graded lines): assists and threes are Bet; points and PRA are Skip; rebounds and R+A are Watching.
- **Game dates fixed.** Box scores were stamped with the UTC date, so late tips landed on the next day; back-to-backs and rest were sometimes wrong. They now use the Eastern game day (history repaired).
- **Catch-up refresh.** GitHub sometimes starts scheduled runs very late or skips them. Any light run (scan, live, injury watch) now checks whether the last full refresh is 4+ hours old with games still to tip and does it itself.
- **Next-gen look.** Same family as Team Comeback HQ: display type, a command hero on Today (next-run countdown, both bankrolls, tonight's slate, where the model has an edge), glowing data, glass tab bar.

## Live lines: stale-line guard, price your own line, one-tap game-line bets (Nov 6)

- **ESPN's copy of DraftKings' live line can lag the real one** (on Nov 6, Wizards @ Hawks at 3:35 of the 4th showed Hawks -10.5 and -5000 with the Hawks up 4, when DraftKings' own app had the Wizards +5.5). Live books keep spreads and totals near 50/50, so when the sim makes one side of the live spread or total 78%+ (or the line hasn't moved while the margin swung 8+ points), the Live value box now says the line looks out of date, hides EV and verdicts, and the saved snapshot is marked stale and left out of the morning grading.
- **Price the line you see:** under the live table, pick a side, type the line and price from your DraftKings app, and the sim prices it from the same live simulations (chance, break-even, EV, verdict), with **+ Log it**.
- **+ on every live bet row**, and **Bet DraftKings' line** buttons (both spreads, over/under, both moneylines) on each game's page before tip-off and in its Lines tab, open Log a bet prefilled. Game-line bets grade themselves from the final score.

## Sharper inputs (Nov 6)

- **Real free throws, turnovers and offensive rebounds in the sim.** Each player's free-throw attempts and turnovers come from his own box scores (they were estimated before), and each team's offensive rebound rate, turnovers per possession and free-throw rate come from this season and last, matched against tonight's opponent's defense and shrunk toward the league when the sample is small. They're in each game's `rates` in `players.json`.
- **Recent games count more in the sim.** Each player's rates weight recent games more (0.96 per game back, like the projections) and last season less, with shooting percentages shrunk toward the league on small samples.
- **Coach rotation habits.** The minutes model learns how many minutes each team's starters lose in blowouts and gain in close games compared with the league, and uses that team's own habit for blowout risk and tight spreads (the reason shows on the player card).
- **Injury watch.** Every 30 minutes from about 1pm to 7pm ET, and with every 15-minute live run after that, the agent re-reads ESPN's injury list and the league's official report. If a rotation player (12+ projected minutes or a listed starter) in a game that hasn't tipped is ruled out or cleared, it sends an alert and re-prices the whole slate (projections, minutes, sims) right away.
- **Minutes accuracy** (Trends, top): projected vs actual minutes over the last 7 and 30 days, how often within 4 minutes, starter and bench bias, players projected for 10+ minutes who didn't play, and last night's biggest misses.

## The learning loop (nightly, after grading)

The agent stores every graded result and reads it back each night to refine itself (`agent/learn.py`, saved in `docs/data/tuning.json`, shown in Agent → What the agent has learned):

- **Projection level by stat**: if points (or any stat) projections run high or low against real box scores over the last 30 days, the level is nudged the other way.
- **Minutes**: separate corrections for starters and bench players.
- **Sim anchoring**: if Vegas totals beat the sim's totals, the sim leans harder on the Vegas team total (and less if the sim is doing better).
- **Conviction factors**: each factor (signals agree, secure minutes, rest, blowout, Vegas, usage bump, injury tag) is re-weighted by how much it actually changed the hit rate in the conviction track record.
- **Model vs market blend**: tuned from the scoreboard.

Every change needs a minimum sample, moves in small steps, stays inside hard limits, and is written to the journal with the numbers behind it. A permanent monthly archive of every graded sim and line goes to `data/archive/`.

## Credit budget (free tier: 500/month)

- Listing sports and games is free. Odds cost 1 credit per market (2 or 3 per sport). Scores cost 2 per sport. Props cost 1 per stat per game, team totals 1 per game.
- **Even spread:** what's left above the floor is divided by the days left in the month to set today's budget (New York days), and each run takes its share of what's left of today's budget. A skipped or cheap run leaves its credits for later, so nothing piles up and nothing runs dry before the reset.
- **The agent never spends below 25 credits.**
- On the free tier that's roughly 15 credits a day: a couple of sports per scan and one or two NBA games' props a night. A paid Odds API plan unlocks Caesars and Fanatics prices and props for the whole slate.

### Shared key (Nov 17)
The same Odds API key was also used by the 2H-Comeback halftime bot, which spent about half of November's credits
(4 per halftime lookup) where this budget could not see them. Now:
- every balance the API reports is compared with the last one minus this agent's own spend; the difference is
  another app's use, kept by day (`external_month`, `ext_days`, `ext` in `budget.json`) and shown on the credits card;
- the daily budget sets aside the other apps' recent pace (7-day average, only while they used credits in the last
  48 hours, and only down to their floor of 60) before dividing what's left;
- the month follows the API's reset (midnight UTC on the 1st), so the last evening of a month can't spend the new
  month's credits as leftovers (Oct 31 night cost ~41 credits);
- HTTP 429 (too many requests) retries once and keeps the last real balance instead of writing 0 (Nov 15 and 17);
  only a 401 saying the quota is used up sets 0;
- paid calls are kept for the whole month (`paid`), not just the last 60 calls.
2H-Comeback now buys only 2nd-half lines (2 credits), reads its own `ODDS_API_KEY_2H` first, and stops at 60 credits on the shared key.

## Setup (about 5 minutes, works from an iPhone browser)

1. Create the repo `TeamComeback/Perseverance` and upload these files.
2. Get a free key at the-odds-api.com. Add it under **Settings → Secrets and variables → Actions** as `ODDS_API_KEY`.
   - Optional: add `ANTHROPIC_API_KEY` to turn on the overnight strategist.
3. **Settings → Pages**: deploy from branch `main`, folder `/docs`.
4. **Actions** tab: enable workflows, open **Agent**, then **Run workflow** to start the first scan.
5. Open `https://teamcomeback.github.io/Perseverance/`. On your phone, use Share → Add to Home Screen to save it like an app.

## Your bets (stored in the app)

Your $100 paper book and your saved props live **in the dashboard itself**, in your browser's storage on that device (the same approach as Ingenuity). No GitHub needed.

- **Log a bet:** the orange **+ Log a bet** button (any NBA player prop on the slate, or any custom bet), **+ Log this bet** on a player card, or tap any price on the board or in Team totals.
- **Grading:** props and game lines grade themselves in the app from ESPN box scores and final scores, every time you open it (and every two minutes while it's open). A player who doesn't play is voided. Custom bets get **Won / Lost / Push** buttons; any open bet can be cancelled for a refund. The $5 minimum and the $100 → $1,000 race rules apply.
- **Saved props:** **★ Save this prop** on a player card keeps it with a snapshot of the card; it grades itself after the game and the Saved props panel shows your hit rate by stat.
- **Backup:** Bets → **Your data · backup** → **Export backup**, and keep the file in iCloud Drive. iOS can clear website storage, so export now and then. **Restore from file** merges a backup back in (also how you move to a new phone). Each device keeps its own copy, so log from the same phone; Share → Add to Home Screen keeps it like an app.

The old GitHub-issue logging still works in the background but the dashboard no longer uses it.

## Schedule (ET)

| Time (EST, winter) | What runs |
|---|---|
| ~4:10am | Grading, box scores, and the overnight strategist |
| ~8:40am | Research refresh (free) |
| ~10:05am | Scan |
| ~2:05pm | NBA props + team totals (refreshes lineups first) |
| ~3:05pm | Scan |
| ~3:15pm | Props backup (only if the 2pm run didn't happen) |
| ~3:45pm | Research refresh with updated lineups (free) |
| ~6:15pm | Pre-game refresh: late injuries and lineups, all sims re-run (free) |
| ~8:45pm | Late-game refresh for 10pm+ tips: only games not yet started (free) |
| Every 30 min, ~1pm-7pm | Injury watch: re-price right away when a rotation player is ruled out or cleared (free) |
| Every 15 min, ~7pm-1am | DraftKings live lines, score and clock, sim from the live score, plus the injury watch for games not yet started (free) |
| ~6:35pm | Scan |

Add an hour from March to November (daylight saving time). GitHub can start runs 5-30 minutes late.

## Test offline

```
python tests/simulate.py 30     # 30 simulated days on a fake market, no API key needed
```

## Files

- `agent/`: the agent (Python standard library only). `research.py` daily research, `rotowire.py` lineups, `recap.py` game stories, `saved.py` saved props
- `docs/`: the dashboard (tabs: Today, Games, Prop Lab, Sim, Bets, Trends, Agent); `games.js` is the Games tab, `sim.js` the simulator and live panel; `city.html` + `city.js` Perseverance City, `city/` its cast and generated map
- `docs/data/`: the books and research files (JSON); `docs/data/games/` holds one detail file per game on the slate
- `data/nba/`: box scores (three seasons) and this season's shot locations, one file per day

## Team model and Matchup Builder (Nov 10)
- `agent/team_model.py`: opponent-adjusted team ratings (ridge regression over every team at once, recent games weighted more, half-life 60 days), points luck-adjusted for three-point shooting, back-to-backs and home court fitted. Pace is rated the same way.
- Walk-forward backtest against ESPN's pregame DraftKings line (2025-26 plus this season, 1,213 games): the model misses the margin by 11.75 points on average vs the line's 11.17, and the total by 15.2 vs 14.5. The best blend weight is 0, so the line already knows everything this model does. It is **tracked only**: the agent never bets game lines from it.
- Runs: ratings with every research refresh; the backtest nightly. Output `docs/data/team_model.json`.
- Games tab → any game → **Matchup**: projected score with an 80% range, model vs DraftKings with the backtest record at that size of disagreement, net/offense/defense/pace with ranks, four factors offense vs defense (filters: Model, Last 5, Last 10, Tonight's venue), three-point luck notes, shot zones (current season's shot charts), and what it means for props (pace, blowout risk, team totals).
- Next (phase 2): who's playing (player impact × projected minutes), Sim model mode, team scoreboard. That is where a team model can add information the box score alone can't.

## Conviction best bets, the case for and against, and team model phase 2 (Nov 11)
- **Best bets are ranked by conviction (0-100)**: how far the chance of winning sits above what the price needs. The chance averages two reads: the sim blended with DraftKings' price, and the conviction model (`agent/convmodel.py`, refit nightly into `scoreboard.json` → `conviction`). The conviction model starts from DraftKings' no-vig price for the model's lean and moves it for conviction tier, unders, whether the last-10 hit rate at the line agrees, and model edge. Leave-one-day-out on 2,368 graded props (Nov 2-9): log loss 0.6850 vs the market's 0.6878; its top calls won 65% (176), next tier 61% (398). Seven days only.
- **Findings behind it:** hit rates at the line add nothing to the price by themselves; matchup conviction does (lean wins 54% at 2-3, 57% at 4, 63% at 5); unders won 54% of all graded props; conviction 3+ with an agreeing L10 hit rate won 62%.
- **The case** (`docs/case.js`, shared by `tools/sim_all.js` and the player card): why it works, why it won't hit, and the hit-rate ladder at this line and the next ones out. Sources: form, cushion, thin margins, tonight's splits (venue, opponent, rest, teammates out, blowouts), how the misses happen (minutes, shot volume), matchup signals, sim, price, line move, record against posted lines, league under rate, blowout risk.
- **Learning loop:** every priced prop's case is logged in `case_log.json` and graded; `best.json` → `patterns` counts how each reason and each conviction tier has done. Record by tier is in `best.json` → `record.tiers`.
- **Roster layer** (`agent/roster.py`): tonight's lineup vs the team the ratings saw (missing and returning players, box-score value per minute × usual minutes), 0.4 points per unit, capped at 8. Backtest margin miss 11.60 (ratings alone 11.77, DraftKings 11.18); in 268 games with 3+ points of lineup news 11.2 vs DraftKings 11.0, 90-81 against the spread at 2+ points of disagreement.
- **Team scoreboard** (`team_track.json`, summary in `team_model.json` → `live`): model vs closing line, against the spread, and whether the line moved the model's way. Game lines stay tracked-only until 150 graded games and 55%+.
- **Sim → "Team scoring from: Vegas line / Team model"**: model mode uses the team model and no market input (saved per device).

## Live-line accuracy, clearer labels, run reasons, script explorer (Nov 11)
- **Live lines:** every live fetch bypasses caches; once a game tips, the pregame provider is never used as a fallback. Each line shows its source and how long it has been unchanged in game time. The agent's 15-minute GitHub snapshot (`dk/<date>.json`) is used when it is from later in the game than the phone's copy and differs. Stale guard: the pregame close still showing 4+ minutes into a game, an unchanged line for 5+ minutes of game time with 12+ points scored, the sim at 70%+ on one side of a line unchanged for 2+ minutes, or our own live total 6+ away. "Use the line in your app as the live line" re-prices everything from your numbers for 3 minutes of game time.
- **Our live total:** from the box score alone: possessions so far blended with the pregame pace, points per 100 with three-point and free-throw luck removed, blended with pregame by how much of the game is played.
- **Four factors:** each row names the team it favors in its color, with approximate points; on the Model view the points are scaled to add up to the team model's margin before home court.
- **Win probability chart:** home team on top, away below, 50-50 midline, shaded halves, and a live tag ("OKC 63%").
- **Sim modes:** "What's the difference?" explains Vegas line vs Team model. Games → Matchup → "Vegas vs our model" shows spread, total and each team's points side by side, which players the gap moves, and how past gaps did.
- **Run log:** each run records why it ran (`SIM_REASON`: scheduled, refresh age, injury news, line moved) and what changed per game (line, players in/out or ±4 minutes, sim total). `SIM_TEST=1` keeps test runs out of the log. The 15-minute timer re-sims when DraftKings moves a spread 1+ point or a total 1.5+ (`run.line_moves`).
- **Game-script explorer** (Sim → Run 5,000 sims): slice the sims by script (team by 10+, within 5, blowout, over/under) to see each prop's hit rate inside that script and which props move together.

## Streamlined dashboard, confidence levels, Best Bets refresh, self-checks (Nov 11)
- **Confidence levels:** Confident (conviction 60+: the chance of winning sits 3+ points above what the price needs), Consider (45-59), Pass. Game lines top out at Consider until the team scoreboard shows an edge. Records by level in `best.json` → `record.tiers`. The live value box uses the same words (Confident 5%+ EV, Consider 2-5%).
- **Five tabs:** Tonight, Games (the Sim opens from each game: "Sim ▶"), Players, My bets, Model (Health, Trends, Agent). Old links (#trends, #agent, #sim) still work.
- **Tonight:** status strip (self-checks, lineup age, next run), "What changed since you last looked" (line moves, players ruled in or out, picks new, dropped or changing level; per device), Best Bets, Live now, your watchlist, then bankroll and the older sections collapsed.
- **Filter bar** on the Players tab only (Nov 11, owner's call): game, stat, side, watchlist. Remembered per device. Tonight and Games always show everything.
- **Watchlist:** ☆ on any player card or game page.
- **Best Bets:** depth 1 is the play, level, price and verdict; "The case" holds the numbers, reasons and ladder. Dropped picks stay listed with the reason and are graded (`record.dropped`).
- **Re-price now** (`docs/refresh.js`): on the phone, pulls DraftKings' current lines and props from ESPN and re-prices against the saved sim distributions (`sims.json` now stores full margin, total and per-player stat distributions), with the agent's learned weights, checks, case and conviction model. Shows what moved. Not recorded.
- **Full refresh button removed from the dashboard** (Nov 11): the 15-minute timer already re-runs everything on injury news, line moves and every 1.5 hours before tip-off. The handler stays in place: a "Refresh:" GitHub issue still works; `manual-bets.yml` runs `agent.run manual-issue` → `refresh_issue`: a full research run (one per 10 minutes), then comments with the new top props and closes the issue.
- **Self-checks** (`agent/checks.py` → `checks.json`, Model → Health): research freshness, team minutes, sims for every game, sim totals near the line, DraftKings lines, best-bet players still available, run-log bursts, credits, nightly pieces. A failure is noted in the journal.
- **Pre-push check:** `node tools/check.js --ui` (scripts parse, data shapes, a 300-sim engine test, every tab and game sub-page rendered headless at phone width).

## Kalshi: a second market for lines (free)

`agent/kalshi.py` saves Kalshi's NBA prices on every auto run (every 15 minutes) and every research run, in
`docs/data/kalshi/<date>.json`. That's public market data, so no key and no Odds API credits are needed. From Kalshi's
yes/no price ladders it works out Kalshi's own spread, total and win chance for each game, plus the chance of over at
DraftKings' line for points, rebounds, assists and threes props. Games in progress get a live look each run.

- **Game page → Lines:** a Kalshi card next to DraftKings, flagged when the two differ (spread 1.5+, total 2.5+, win 4+
  points). Live games: a warning when the live line on the page is far from Kalshi's latest look. The Overview shows a one-line summary.
- **Players / player card / Best Bets:** "Kalshi 59%" beside DraftKings' price, and a "second market" reason in the case when
  the two split by 4+ points. Conviction and picks are unchanged: it's tracked, not a rule.
- **Model → Trends → DraftKings vs Kalshi:** graded nightly (`kalshi_track.json`), with log loss per market and, when they split
  by 4+ points, how often the result went Kalshi's way. `tools/kalshi_backfill.py` rebuilt Nov 5–11 from Kalshi's hourly
  price history (2,079 props: Kalshi log loss 0.6851 vs DraftKings 0.6877; at a split of 4+ points the result went Kalshi's way 179 of 309 times).
- **Model → Health:** a "Kalshi lines" self-check (fresh, every game covered, close to DraftKings).
- The phone can't call Kalshi directly (no cross-site access), so the dashboard uses the agent's latest save.

## Our line (the sim's own book)

Every game and rotation-player prop now shows **our line**: the half-point number closest to 50/50 across tonight's 10,000
sims (after the agent's learned bias corrections), priced fair on both sides with no juice. It's worked out on the phone from `sims.json` (`mh`/`th`/`h`
counts) by `ourGame`/`ourProp` in `docs/index.html`.
- Games list: "Ours PHI −7.5 · O/U 219.5 · PHI 68%" under DraftKings' line.
- Game Overview and Lines: "Our line vs the books" table (Ours / DraftKings / Kalshi for spread, total, moneyline), with the
  gaps in gold, e.g. "Total: ours is 4 lower → lean under (over 223.5 in 40% of sims)".
- Players rows, player card and Best Bets: "Our line 6.5 o−118 / u+118 · ours is 2 higher → lean over".

## Our Book (our own lines, frozen and graded)

Framework: `perseverance-our-book-framework.md` in the project. Built Nov 12.

- **Freezes** (`tools/ourbook.js`, scheduled by `agent/ourbook.due` in every auto run): 9am, noon, 3pm, 6pm ET, and a
  "tip" freeze for each game in the last run before it starts (within 25 minutes). Saved to `docs/data/ourbook/<date>.json`
  and never edited. Two books per freeze:
  - **Independent:** the sim in team-model mode (ratings + roster + player model), with no Vegas spread, total, implied team
    totals or Kalshi. It learns only from its own graded results (`ind_bias`).
  - **Informed:** tonight's `sims.json` (DraftKings-anchored, learned corrections), i.e. "Our line" on the dashboard.
  - Each freeze also saves DraftKings' and Kalshi's numbers at that moment, plus the inputs behind ours (who's out or
    questionable, projected minutes, the team model's number). 9am and tip keep full alt-line ladders; midday freezes keep line + chance.
- **Nightly grading** (`agent/ourbook.grade` → `ourbook_track.json`): closing-line test (did DraftKings move toward our frozen
  number; closing line value in points), with lines that had injury news after the freeze kept apart; pre-open test for props frozen
  before DraftKings posted; accuracy at tip vs DraftKings and Kalshi (log loss, calibration); a blend test with
  leave-one-day-out scoring; and the independent book's own bias corrections.
- **Gates and stages**, per book × market × early/late freeze: building (under 300 moved lines) → signal (55%+ moved our way
  over the last 300) / watch (52-55%) / no edge; a signal that drops under 50% switches itself off. Stage 1 = tracked on every
  pick (`ob_ind`, `ob_gap` in best.json); stage 2 (signal + the blend test helps) = a "our book" reason and a ±3 conviction nudge;
  stage 3 (4 weeks at signal + positive paper results) = eligible for paper bets, waiting on the owner's OK. A blend weight that
  passes its gate (1,000 props / 150 game lines, better on days it wasn't fit on) replaces the hand-set weight in Best Bets.
- **DraftKings vs itself** (`agent/ourbook.flags` → `book_flags.json`, each research run): combo lines out of step with the
  separate lines (P+R+A normally 0 to +1 above its parts, R+A within 0.5), and team player-points lines far from the team total. Graded nightly.
- **Foundations:** `sims.json` games carry a correlation table (`corr`) for later combo/same-game pricing; `dk/<date>.json` now
  stamps when we first saw each line (`open_at`, `o_at`); DraftKings line moves only trigger a re-sim after holding for two checks.
- **Dashboard:** Model → Our book (tonight's independent book, gates, accuracy, what it's learned, DraftKings vs itself);
  game page → Lines shows that game's flags; the player card shows our alt lines.
- **Not yet:** first-half and quarter lines wait until game lines pass their gates.

## Ranked board, player search, schedule-adjusted numbers (Nov 13)

- **Ranked board** (Tonight tab, under Best Bets): every priced DraftKings line, one side per player-stat and per game
  line, conviction first with the raw sim win rate as tie-breaker. Raw sim rate, blended rate and break-even rate sit
  side by side. Lines shorter than -200 are kept but not ranked. `tools/sim_all.js` writes `ranked.json` (today) and
  `ranked_log.json` (45 days, graded nightly into a record by rank: #1-10, #11-30, #31+). The phone re-price builds
  the same board.
- **Player search** (Players tab, or the magnifier in the header): two or more letters pause every filter and list
  each matching player's every stat: DraftKings line and both prices, our line, side, sim and blended rate,
  conviction, rank. Accents and one-letter typos are forgiven; a team code lists the roster.
- **Schedule-adjusted numbers** (display and tracking only): `Model.schedule()` measures how tough a player's last 40
  opponents were for his position and stat. The player card shows schedule-adjusted average and hit rate for the
  selected games, and tonight vs his schedule; list rows flag gaps of 8%+. `agent/sostrack.py` saves the projection on
  a neutral schedule next to the real one and grades both nightly (`sos_track.json`). `tests/backtest_schedule.py`:
  the adjusted projection had a lower average miss on 5 of 6 stats (Feb 2026 cut) and 6 of 6 (Nov 2025 cut), by
  0.1-0.5%. It does not feed projections or picks until the owner switches it on.

## Perseverance City (Nov 16)

`docs/city.html` (the atom button in the dashboard header) draws the whole model as a night city: 10 companies, 50
desks (one per module or key function), 50 documents passed between them on 49 routes, the outside data sources as
portals, and the Chairman's Spire holding the bylaws, the clock (every schedule and the next chime) and the bulletin.
Views: **Live** (which desks worked in the last 3 hours or today, which routes carry fresh documents), **Trace a bet**
(every Best Bets pick for 14 days, every agent bet and every slip you logged, replayed desk by desk as a qubit that
collapses to won or lost at the Settlement Clerk) and **Coherence** (self-checks, records, the understudy audition,
probation and vacant desks, overdue documents, and drift between the map and the code). Growth, Replay the day and a
3D city come later.

`tools/orgmap.js` builds it after every agent run from `docs/city/cast.json` (titles, jobs, which documents each desk
reads and writes) plus everything it can measure: code size, the Actions schedule, git history, document freshness and
the bet ledgers. It writes `docs/city/org.json`, `docs/data/city_live.json` and `docs/data/city_trace.json`. A module
without a desk shows up as a new hire, and `node tools/check.js` fails until it gets one. Team Comeback HQ may edit the
cast; `docs/city/HQ.md` says how.

### The city in 3D and live status (Nov 17)
- **3D city.** The 2D / 3D switch on the map (bottom right) loads `docs/city3d.js` and three.js r128 from cdnjs on demand and draws the same city from the same two files: one tower per company, one floor per desk with its worker behind the glass, document routes as arcs (brighter with moving qubits when fresh), the outside portals in the sky and the Chairman's Spire in the middle. Drag to turn, pinch to zoom, or use the buttons (zoom, turn, tilt, reset); tap a tower or a floor to go inside. The choice is remembered on the device, `city.html#3d` opens it directly, and the 2D map stays when WebGL or the library is unavailable. Bet traces play on the 2D map.
- **Run log.** `agent/citynow.py` writes `docs/data/city_now.json` during every run (not probe or manual-issue): which desk started what, in order, with the second it started. It is saved with the run's other files, so it adds no pushes, no network calls and no credits, and it can never fail a run (every call swallows its own errors). The City Planner signs off as the last step.
- **On the page.** The city checks the run log every 20 seconds. When a new run lands it loads the fresh numbers straight away and replays the run across the city, desk by desk (window flash in 2D, a beam in 3D, the room if that building is open). "▶ replay" next to the clock plays the last run again.
- **A run in progress.** GitHub's public API (no key) says whether the Agent workflow is running; the page asks about every 3 minutes, more often just after each quarter hour when the timer fires, and every 8 seconds during a run, staying under GitHub's 60-an-hour limit for anonymous requests. While a run is going the Spire pulses and the strip says so. The desk-by-desk detail arrives when the run's files do: runs take 20 to 60 seconds and GitHub Pages needs about 40 more to publish.

## Daily Briefing (Nov 16; first edition Nov 17)

One report a day at the top of the Tonight tab (`agent/briefing.py`, `docs/data/briefing/YYYY-MM-DD.json`).
- **Morning edition, about 7am ET:** a 6:57am run (mode `briefing`, also triggered by the outside timer's auto run)
  refreshes research if it is stale and publishes tonight's Best Bets props and game-line leans. One phone alert.
- **All day:** every agent run updates the file: line and price moves, conviction changes, injury and minutes changes for
  the player and the rotation players around him, picks added or removed. Phone alerts only when a pick is added,
  removed or passes its play-to line (6 a day at most).
- **Each card:** the bet, a play-to line (break-even at tonight's line, and the worst line still +EV at −115, read off
  the simulation's own distribution), conviction, sim, DraftKings, Kalshi and our sealed line, the case for and against
  with each reason's record, what would kill it, who to watch, and when and where it was published.
- **Written editions (7:22am, 2:41pm, 6:33pm):** a scheduled Claude session follows `agent/BRIEFING_WRITER.md`, reads
  `python -m agent.briefing brief`, checks the news, and saves with `python -m agent.briefing narrate FILE`, which
  rejects any number that is not in the facts. It may flag or demote a pick with a source, never add one; flags are graded.
- **Record (`briefing_track.json`):** morning picks graded at the line they were published at (the headline record),
  picks at tip, picks added later, removed picks, leans, closing-line direction on morning picks, writer flags.
- Game lines are shown first as **leans** with their record (8-16 since Nov 11) and never count as best bets.

**Sticky Best Bets props (stage 0 study):** plays dropped because their conviction dipped went 30-27 afterwards, so a
prop pick now stays until a kill condition: it fails the checks (injury, minutes), the ranked board's side flips, or it
is no longer +EV at tonight's line. It is carried at tonight's line and price.

**Inside the buildings (Nov 16).** Every window in the city shows its worker (typing if the desk worked in the last 3
hours). Tapping a building in the Live view opens it floor by floor: each desk is a room with an inbox (documents
coloured by the company that wrote them), the worker, a hologram with a small animated chart of that desk's real
numbers (10,000-world histograms, matchup effects, the injury report, log loss, bankroll, checks), an outbox, and a line
that cycles through what the desk did last. "Documents arrive from / leave for" chips and "Follow the work" walk the
pipeline building to building. `tools/orgmap.js` writes each desk's activity lines and chart data into
`city_live.json` (`desks[id].work`) after every run; a "now" strip above the city cycles through them.

## The agent team and the paid odds plan (Nov 17)
The owner bought The Odds API's 20K plan ($30/month, 20,000 credits a billing cycle, renewing on the 17th). The old
free key's remaining balance belongs to the 2H-Comeback tracker: the budget refuses to spend from any key whose plan
(used + remaining) is under 1,000, so even a stale secret can't touch it.

**Budget** (`agent/odds.py`): what's left above a 300-credit floor and the Backtester's untouched 5,000 is divided
by the days left in the cycle. Scans keep to an even pace from 9am to 1am ET (15% headroom), prop refreshes and
closing prices only to the day's budget, and no run spends more than 150. Spend is logged by agent (credits card,
Agent tab).

**In-program agents** (ride the 15-minute outside timer, no new runs):
- **Scout**: NBA board every run in the 4 hours before the first tip, every other board hourly.
- **Closer**: a closing-line scan for any board with an open bet tipping within 20 minutes, and closing prices for open props.
- **Prop Pricer**: 11am, 2pm, 5pm ET and ~1 hour before the first tip; up to 5 stat markets per game.
- **Shopper**: every bet records its best-of-ten-books price against the typical book (`shop` on the leg).
- **Backtester** (`agent/backtest.py`, Sundays ~3:23am ET or `mode: backtest`): historical closing prices for past
  bets (merged into the books by the next run) and the prop lean study. Report under Model › Health.

**Claude agents** (scheduled tasks, shadow mode; instructions in `agent/team/`, module `agent/agents.py`):
Newsroom (11:04am, 5:04pm ET), Skeptic (6:17pm, 9:17pm), Strategist (5:12am), Auditor (Sundays 12:23pm). Each
writes one file in `docs/data/agents/`. Every run tags the agent's open bets with what the Newsroom and Skeptic
would have held (only calls made before tip count), and the scorecard (`agents.json`, Model › Health) grades them.
Nothing they write changes a bet or a setting until the owner promotes an agent (`agents.LIVE`).

## Players tab filters, simplified (Nov 24)
- Bet label on each row has its own class (`.ubt`); it had reused the box-score table's full-width `.bt`, which squeezed the player name away.
- One sort (top bar: Best, Hit chance, Conviction, Edge, Tip time). Hit chance / Conviction / Edge list only props that have that number, each player's best prop by it, so the list changes.
- One matchup dropdown (Any / Soft / Tough, position matchup). The "More matchup filters" section, presets, pace/defense/line filters and the second sort are gone; a one-line graded record shows under the list when a matchup is set.
- Old saved settings (`mxSort`, `mxDir`, `mxPace`, `mxDef`, `mxLine`, `mxAll`, sort `mx`) are stripped on read.

## Hit chance and price filters, Value preset (Nov 27)
- Two top-bar dropdowns on the Players tab: **Hit chance** (55% / 60% / 65%+, the model's win chance for the side shown) and **Price** (-110 / -130 / -150 or better, +100 or better; American odds of the side shown, `row.am >= limit`). They apply in every preset and combine with the matchup, side, stat and sort filters.
- **Value** preset: hit 55%+, price -130 or better, sorted by hit chance. Clear resets everything.
- When the limits leave nothing, the empty state says how many props pass each limit alone and what to loosen.
- On Nov 27 the slate had no props at 60%+ hit chance with a price better than -140: the market charges more for the likelier props.

## Simulation on the player card (Nov 27)
- The player card ("The bet" section, under the stat tiles) has a **Simulation** box built from the saved overnight sims (`sims.json`: average, deciles, outcome counts, game correlations): average, range (8 in 10 games), Over % and Under % at the card's line (counted from the outcome counts, so they move with the − / + line and show push % on whole-number lines), a bar chart of simulated outcomes with the line marked and the bet side colored, and a game-flow note (pts / reb / ast only, from the saved margin and total correlations) when the link is strong.
- A player without a saved sim shows a gray "No sim yet for this player tonight".
- Sim tab: "10–90%" is now "Typical range", with a one-line explanation. The game-level parts and script chips are unchanged.
- `tools/check.js` step 5c.

## Color rules, simulation chart, line history fill-in (Nov 27)
- **Colors.** Green = winning / hitting / positive; red = losing / missing / negative. Over and Under tags are neutral (blue `--over`, lavender `--under`). The brand pink is now `--accent` (buttons, selected filters, nav); `--gold` is real amber (notes, "small sample", warnings, matchup dots) and no longer the pink. Matchup arrows and chips are neutral (they say the stat goes up or down, not good or bad). Positive EV / injury-opportunity deltas / winning scores are green. Line history O / U is neutral (it is which side of the line he finished on, not a win).
- **Simulation chart (player card).** One-sentence summary on top ("Under 10.5 cashes in 53% of simulated games. A typical night is 5–17; he averages 10.6."), cash side green and miss side red with percentages labeled over each side, dashed line marker with its number, average marker, value ticks, and faded bars for the rare games outside the typical range.
- **DraftKings line history (player card).** Lists his last games this season: the line where DraftKings posted one, "no line posted" with what he scored where it did not.
- `tools/check.js` step 5d.

## Live record by sim edge size (Nov 27)
The Trends live tracker now shows how live bets did by how big the sim's edge was (none, under 5%, 5-10%, 10-20%, 20%+). Each bet counts once per game per bucket, at the first snapshot with that much edge. It compares hit rate to what the sim said and to what the price needs. Built by `edge_record()` in `agent/dk.py`, saved as `edge` in `live_track.json` each morning. The live table's old "CLV" column is renamed "Move vs pregame": it only shows how far the number moved since pregame, not value.

## Calibration shadow (Nov 27)
`agent/calib.py` runs every night after live grading (called from `dk.grade`). It learns, per market (spread, total, moneyline), how much of the sim's live chance to keep versus DraftKings' no-vig number: `calibrated = w * sim + (1 - w) * market`. Each day is scored with a weight learned from the other days (leave-one-day-out), so the shadow record can't see its own answers. Output is `calibration.json`, shown in the Trends live tracker. **Shadow only**: no bet, verdict or setting uses it. It flags itself ready for the owner to review after 150 graded games, if its out-of-sample log loss beats the raw sim's and its 5%+ edge bets hit at least as often. Promotion is always the owner's call; it can never touch ALLOWED_BOOKS, bylaws, stakes or the $5 minimum.

## Backtester catch-up (Nov 28)
GitHub's Sunday schedule can drop, and the outside 15-minute timer (`auto`) never ran the Backtester, so the report once went 11 days stale. Now `auto_run` calls `backtest_catchup()`: if `backtest.json` is older than 6.5 days, it is past 3:23am ET, and there was no attempt in the last 6 hours (`tried` is stamped in the report), it runs the Backtester inside its own credit allotment (`backtest_run` still refuses when the key is locked or out of credits). Model > Health lists "Backtester (weekly)" in data freshness and flags the report "overdue" after 8 days.

## Edge Lab (Nov 30): an always-learning search for points-prop edges (Model > Edge Lab)
`agent/edgelab.py` is a trial agent (28 days, points props with Kalshi as the second price). It reads files the agent
already saves (`dk/<day>.json`, `kalshi/<day>.json`, the box-score store), so it **spends no Odds API credits and never
places or changes a bet**. Runs inside the nightly job (after grading and box scores) and at the end of every research
run (to lock the day's paper picks).
- **Rows:** one per points prop: DraftKings morning and closing line + prices, final points, Kalshi's chance of the over at
  that line (needs 1,000+ contracts traded), and features from games before the prop (last 5/10 average, minutes trend,
  rest, usual starter, opponent points allowed, spread, total, home).
- **Rules:** 28 plain-English conditions (`ATOMS`) as singles and as pairs of different features, each as an over or an
  under bet (~780 rules). A rule that needs closing information (Kalshi gap, line move, our model) is bet at the closing
  price; the rest at the morning price.
- **Scoring:** profit beyond what the no-vig price promises (z-test), so a rule must beat the market, not just win.
  p-values go through Benjamini-Hochberg (q = 10%) across every rule with 40+ bets.
- **Stages:** 0 tracking, 1 candidate (60+ bets, beats the price, passes the correction), 2 replicated (positive in both
  halves), 3 confirmed (50+ bets over 10+ days after the rule was registered, one-sided p < 10%), 4 ready for paper bets
  (needs the owner's OK). A rule that wins on old games and loses on fresh ones is retired. Nothing is auto-applied.
- **Paper picks:** rules at stage 1+ get 1-unit paper picks, locked the first time they show up and graded the next night.
- **Researcher loop:** `python -m agent.edgelab brief` (what is known, what is untried) and
  `python -m agent.edgelab add ideas.json` (new rules `{id, side, when: [[feature, ge|le|eq, value]], label, why}`;
  each starts its own fresh-games test the day it is added). `docs/data/edgelab_ideas.json` holds them.
- **Files:** `edgelab.json` (what the tab shows), `edgelab_state.json` (the day each rule was registered, history),
  `edgelab_picks.json`, `edgelab_ideas.json`. Tests: `python -m pytest tests/test_edgelab.py -q` (maths, a no-edge world,
  a planted edge, fresh-games gate, no look-ahead, picks locking).
- **Honest limits:** with 23 days of history nothing should pass yet. About 8% of no-edge test worlds still flagged
  something, and a planted 5-point edge was caught in 3 of 6 worlds of 60 days. A "Ready" rule has shown an edge on one
  trial month, nothing more.

## Patterns (Nov 30): its own agent for named game and prop trends (`patterns/`, page `docs/patterns.html`)
A separate agent next to `agent/`. It finds, follows, tracks, studies, dissects and assembles **named trends**
("rested team against a back-to-back", "cleared this 3PM line in 8 of his last 10") for game sides, game totals, 3PM
and R+A, and only surfaces high-conviction ones. Zero Odds API credits: it reads the files Perseverance already saves
(box scores with the DraftKings game line, the daily prop files, Kalshi, lineups). Never places or changes a bet.

    python -m patterns daily          # light run: live records, today's matches, page data (workflow: ~6:35am ET so the 7am briefing has it, and ~noon ET)
    python -m patterns weekly         # same full re-test, labelled the weekly review (workflow: Sundays)
    python -m patterns brief          # what the research task needs: feature language, what is already tried, intake caps
    python -m patterns lead FILE.json # register outside "leads" (capped 5/day, 15/week), each starts its own clock

* **Five desks**: Scout (finds, plus outside leads), Tracker (registration date; only games AFTER it count as live),
  Analyst (hit rate shrunk toward the market price, Benjamini-Hochberg across every trend tried, split stability),
  Dissector (mechanism tag, why it can hit / why it may not), Closer (matches today's slate, checks context, stacks
  agreeing trends, flags conflicts).
* **Conviction 0-100**: shrunk edge 30, live record 25, mechanism 8, stability 10, market has not moved 15, context 7,
  agrees with the model/Kalshi 5. **Confident** = 70+, 25+ live bets, a surviving correction, a mechanism, positive live
  edge. **Consider** = 50+, nominal p under 0.15, 10+ positive live bets. Everything else is Building/Watching/Retired.
* **Files** (all in `docs/data/patterns/`): `patterns.json` (the page), `state.json` (registration dates, paper picks),
  `leads.json`, `top.json` (the best cards, for the briefing).
* **Honest limits**: game lines are saved without juice (priced flat at -110); the ESPN line matches the DraftKings
  closing line on most games; prop history starts Nov 5. A few weeks of fresh games is a small sample.
* **In the app**: Model > Patterns (the same data as `docs/patterns.html`), and the Daily Briefing carries a Patterns
  section (facts from `docs/data/patterns/top.json`; the writer may add a `patterns_note`, numbers checked like the rest).
* **Outside trends**: a scheduled Claude task reads published trend pages and registers leads with
  `python -m patterns lead FILE.json` (runbook: `patterns/RESEARCH_TASK.md`).

## Sim top 5, ATS home/away, Edge Lab fits (Dec 1)
- **Sim top 5** (`agent/simtop.py`, Today tab): the five props the Monte Carlo sims like most against DraftKings' price (all six stats), -130 or better, one per player, 45%+ calibrated chance, players projected 15+ minutes. Shows the sim's chance, a calibrated chance (blend of the sim and DraftKings' no-vig number; the sim weight starts at a stated 25% guess and is learned once 1,500 props are graded) and both edges. A pick locks when its game tips. Every priced prop is logged nightly (`simtop_log.json`) and graded from the DraftKings day files; the top 5's record is shown. Research only. Runs after the sims and in `nightly()`; zero credits.
- **ATS home/away** (Model > Trends > Team table): ATS overall, home, away with cover %, plus average ATS margin. ESPN pregame spreads, pushes left out of the %.
- **Edge Lab fits** (`fits_today` in `agent/edgelab.py`): tonight's points props that fit a tracked or tested rule, plus Patterns' 3PM and R+A prop trends, only where the fitting side is -130 or better. Rules that already lose (tested, below the market) and retired rules are left out. Research only, never a pick.

## Sharp books (research only, Dec 2 2026)
`agent/sharp.py` reads Circa, Pinnacle, Novig, ProphetX, LowVig and BetOnline game lines (live included) in one call (3 credits), de-vigs and weights them (Circa/Pinnacle 3, Novig/ProphetX 2, others 1), and compares the consensus with DraftKings and Kalshi: win chance, fair spread, fair total, flags (1 pt spread, 1.5 pt total, 3% win) and sharp-EV at DraftKings' price. None of these books is bettable and `ALLOWED_BOOKS` is untouched. Own credit ledger `SHARP_MONTHLY` 3,000 per cycle and `SHARP_DAILY` 150 (`docs/data/sharp_state.json`), subtracted from the daily pacing like the Backtester's. Snapshots: first look (pre), every ~12 min inside the last 75 min before tip (the last one is the close), every ~25 min live, else every 3 hours. Files: `docs/data/sharp/<day>.json`, `docs/data/sharp.json`, probe in `docs/data/sharp/probe.json`. Modes: `sharp` (snapshot now), `sharp-probe`. Shown on the game brief (Sharp check), player cards (Trends tonight) and Model > Edge Lab.

## Matchup top 5: softest overs and toughest unders, -120 or better (Dec 2)
Two cards under **Sim top 5** on the Today page, from `agent/matchtop.py` (local files only: no Odds API credits, research
only, never places a bet). **Softest** = players facing the defenses that give up the most to their position (bet the
over); **Toughest** = players facing the defenses that shut their position down (bet the under). The matchup % is the same
number as the Trends "Softest/Toughest matchups" lists, for the same four stats (R+A, assists, threes, PRA), read from
`players.json` (new field `dvpf`: `[how far the opponent moves the stat for his position, games behind it]`).
- **Price rule (owner rule):** the side we would bet must be **-120 or better** (DraftKings prices are saved to two decimals,
  so 1.83 is the -120 mark). The list is walked strongest matchup first: a spot with no posted prop, or a price worse than
  -120 on that side, is skipped and the next one down is tried, until five qualify. Fewer than five is fine; a card can show 3.
- **Other rules (shown on the card):** a matchup of 8%+ against the norm, 8+ games behind it, 20+ projected minutes, not ruled
  out, game not tipped, one pick per player (his strongest qualifying spot), and the model's projection on the same side of
  the line as the pick. The card also says how many spots were skipped for no prop, price, or the model disagreeing.
- **Grading:** picks lock when their game tips and are graded the next day from the saved DraftKings day files, with a flat
  1-unit W-L record per card (`matchtop_state.json`), to learn whether matchup alone beats the market.
- Runs in every research refresh (after the sims) and nightly. Tests: `python -m pytest tests/test_matchtop.py -q`.

## The Overseer (Dec 5 2026)

`agent/overseer.py`: one agent that watches the whole model and every agent inside it. It runs a pulse at the end of every agent run (local files, 0 Odds API credits) and writes `docs/data/overseer.json` (state, issues, every agent's status, holds, approvals, the morning report) and `overseer_log.json` (events, 14 days of metrics).

- **Every agent reports to it.** Each of the 25 registered agents and data files is checked against its own timestamp; every `[agent] ... failed` line a run prints is captured and filed under the agent that wrote it; agents can call `overseer.report(id, status, detail)` themselves.
- **Five check families:** A pipeline (timer gaps, GitHub failures, repeated errors), B data integrity (the Inspector's 15 self-checks, the $5 minimum, the ten books, sharp books never bettable, the ledger adding up, last night's games graded), C performance against the market, D credits (forecast and per-job spikes), E the learning loop (calibration, backtest, Edge Lab, agents on time).
- **Automatic, inside hard limits.** Tier 1: re-dispatch a missed nightly/research/auto run (once per mode per 6 hours, 3 a day, logged). Tier 2: hold Sharp Watch's flags while its data is clearly wrong (consensus far from DraftKings on many games) and hold the research credit jobs `sharp` and `backtest` for the rest of the ET day when they burn credits at over twice their normal rate; bet-placing jobs (Scout, Prop Pricer) are alert-only. Tracking and learning continue while held, and holds release on their own. Tier 3: promotions, credit moves and code changes become `approvals` and go to the phone.
- **Phone alerts** (agent/alerts.py): a new red issue, a fix, a hold, an approval needed, a big change (a tracked edge moving 15 points or more), a new discovery, and one morning report a day (first pulse after 6:30am ET).
- **Where to look:** Model > Health, top card. City desk: Overseer (ops).
- Tests: `tests/test_overseer.py`.

### The Overseer's learning layer (agent/overlearn.py)

How the model's self-improvement is watched, graded and shown (Model > Health > Overseer > "Improvement over time"):

- **Series:** one point a day (and one per pulse for 48 hours) for the headline numbers: calibrated sim vs market, prop model vs market, Conviction model vs market (log-loss gaps, lower is better), agent CLV and ROI, live sim and game-script edge ROI, bankroll, agents on time. Backfilled from history on day one. Gold ticks mark days something changed.
- **Change ledger** (`overseer_ledger.json`): every merged code change (GitHub commits that are not the agent's own saves), promotion (Conviction switch, agents going live), learning-loop tuning (settings drifting 3% or more in a day), calibration refit and Overseer threshold change is written down with the headline numbers from before it, then reviewed 14 days later (7 for tuning and thresholds): improved, no clear change or worse, with how many other changes overlapped.
- **Alarm grading:** every alarm is graded when it clears (real if it lasted past 2 pulses or a fix cleared it, otherwise a blip). A part with at least 8 graded alarms and 60%+ blips gets its lateness limit raised 0.25x per 4 further alarms (max 2.5x); one with 10% or fewer blips gets it back. Each change goes in the ledger.
- **Experiment queue** (`overseer_experiments.json`): ideas, backtests, shadows, promotions and rejections with their gate and live progress (for example 83 of 150 graded calls). It is the backlog for a future Professor agent.
- **Weekly review:** a scheduled Claude task (Sundays ~1:40pm ET, runbook `agent/team/OVERSEER.md`) reads `python3 -m agent.overseer brief`, writes `overseer_review.json` through `python3 -m agent.overseer review <file>`. The next run applies it: new ideas join the queue (max 3 a week), status moves apply up to shadow (never promotion), `approve` and `rollback` recommendations become approvals on your phone.
* **Keeping it current (Dec 7)**: GitHub's own schedule for `patterns.yml` ran hours late or skipped (Dec 2-7), so the
  agent now refreshes Patterns itself: at the end of every research run and the nightly run, before the 7am briefing is
  written, and on any run where research has today's slate but Patterns still shows an earlier day
  (`agent/run.py: patterns_run, patterns_new_day`). A failure is caught and printed, never failing the agent run.
  `patterns.yml` stays as a backup.

## The Sentinel (Dec 9): victory against the books (agent/sentinel.py)

Owner: "an agent that is always working on the model ... ensuring every task and every statistical data input leads to a
winner. Its sole purpose is victory against the books." The engine runs on every agent run, just before the Overseer
(0 credits, local files, under a second). Model > Sentinel shows it.

- **Archive** (`sentinel_archive.json`): every graded priced prop and game line from `case_log.json`, kept for good
  (case_log keeps 30 days), with the reasons for and against it.
- **Input ledger:** each reason scored against the price two ways: the raw lift (hit rate minus the chance the price
  needs) and the marginal effect with every other reason held fixed (logistic fit on top of the price, ridge, Newton).
  An out-of-sample check refits without the latest 7 days and scores them. Verdicts (beats the books / adds edge /
  costing / warning works / warning misleads / dead weight / unclear / too early) need 300+ props and z 3, because about
  50 reasons are tested at once.
- **Silent veto** (`sentinel_veto.json`): before tip, back / veto / neutral on every priced prop from the reasons with
  proven value only; frozen on first sight, graded after. Scored only, never blocks a bet.
- **Agent report card:** every agent graded on its record vs the price it would have bet at.
- **Market intel:** stat, side, price band and conviction band cells vs the average priced prop (so the vig alone does
  not make a cell look bad).
- **Proposals, the Overseer decides** (`overseer.decide_sentinel`): study, press, avoid, runbook and the Sentinel's own
  thresholds (inside fixed bounds) are approved when the evidence clears the gate (300+ and |z| 2+; runbook 30+) and
  rejected when it does not. Anything that would change a bet (for example letting the veto skip bets) is escalated to
  the owner's approvals. Approved items become guidance shown in that agent's brief (`sentinel_guidance`), study items
  for the Professor, and lean notes for the Strategist.
- **Self-improvement:** each verdict is checked 14 days later; if fewer than half hold, it proposes raising its own bar,
  and if 85%+ hold over 20+ checks, lowering it.
- **The mind:** scheduled Claude runs (daily ~5:52am ET, Sundays ~2:27pm ET), runbook `agent/team/SENTINEL.md`, brief
  `python3 -m agent.agents brief sentinel`, save `python3 -m agent.agents save sentinel /tmp/sentinel.json`.
- Run by hand: `python3 -m agent.sentinel` (forces the fit) or the workflow's `sentinel` mode. Tests: `tests/test_sentinel.py`.

## Per-leg settled-bet analysis (Dec 7)
After a bet settles, every leg gets its own analysis, computed from that leg's player, team, side and line using ESPN play-by-play, substitutions and the box score (`docs/legstory.js`, used by the page and, through node, by the agent in `agent/recap.py`).
- Props: path to the number by quarter and when it crossed; minutes versus projection with the reason (foul trouble with the timestamp, garbage-time sit, early exit, or plain rotation); the stat driver (shots and efficiency, rebounds on the floor, teammates' shooting on his passes, threes by half); teammates and who was out; the pre-game read against what happened; one verdict badge.
- Spreads, totals, team totals, moneylines: cover/total path by quarter, when it was decided, pace and shooting.
- The shared game summary shows once per game (first leg). `tools/check.js` step 2b fails if two legs of one game share an analysis line.
- Your own bets fill in when My bets opens; the agent's settled bets are rebuilt by the agent run.

## The Storyteller (Dec 8 2026)
Every card tells its own story instead of the slate's (`docs/story.js`, run by `tools/sim_all.js`, the phone re-price and the player card). On Dec 7 the top reason was the simulation, the projection or recent form on 71% of priced props, and every game line carried the same backtest sentence.
- **Reads the whole board first:** how often each reason appears tonight (`best.json` → `days[date].story`).
- **Folds the same-thing reasons:** sim average, projection and last-10 average become one "the numbers" line.
- **Says repeats once:** a sentence word for word the same on cards from 2+ games moves to a note at the top of Props or Spreads & totals.
- **Ranks by rarity × record:** each reason's weight times how rare it is tonight, nudged by how that reason has paid in the case log (shrunk toward the base rate). Reasons on 60%+ of cards are dimmed and sorted last, never deleted.
- **New reason, game script:** his 10,000 sims split by how the game goes for his team (wins by 10+, within 9, loses by 10+) with his hit rate at the line in each, kept only when the scripts differ by 12+ points.
- **Clearer tags:** teammate-out (on/off) and home/away signals were filed as "matchup"; now "teammate out" and "venue".
- **The lead:** each card shows its angle (Role, Matchup, Form, Spot, Script, Market, Minutes, Schedule, Model), the top distinctive reason and the main risk; the verdict line is rebuilt from the same reasons. The Daily Briefing writer gets the story line and is told no two cards should open the same way.
- **Learning:** every priced prop's angle is logged (`case_log.json` row[8]) and graded; "Which stories have paid" sits under Best Bets → What the model has learned.
- It never changes a probability, pick or price. `tools/check.js` step 2c fails if two picks open with the same story.

## Trend of the game (Dec 8 2026)
On each game's Overview, right under the summary, plus one line on the game's tile (`patterns/game_trends.py` → `docs/data/patterns/game_trends.json`, built on every Patterns run).
- **Every side and total trend that fires on the game**, written as a fact about tonight with its own numbers: streaks, head-to-head runs ("Under is 4-1 in the last 5 lined BOS-ATL meetings"), line moves, rest.
- **Proof label on each:** Holding (Confident/Consider in Patterns), No edge yet (tested on 40+ games without beating the price), Watching (too few games). Head-to-head trends also carry `h2h.json`'s own test (past meetings vs the next one). Tap a trend for its record.
- **Ranked proof first**, then how far tonight's number is past the rule, with a nudge for situation and head-to-head trends; situations that fire on a big share of all games and haven't beaten the line sink. Two rules on the same fact merge (the other shows as "Also").
- **Model's read** beside each trend (Our Book: agrees / disagrees / no lean), and a note when the top trends split.
- **New Patterns rules** (tested from Dec 8): favorite off 2+ straight losses, underdog facing one, underdog on a 3+ win streak, 4+ game win/loss streaks, revenge spot, ATS runs in the last meetings, over/under runs in the last meetings. New features: `streak`, `opp_streak`, `lost_last_mtg`, `h2h_cov5`, `h2h_ou5`.
- **Graded:** each game's headline trend is logged (`game_trends_log.json`) and graded on ESPN's closing line; the record shows on the card.

## Game page data fix (Dec 8 2026)
Sections (Patterns, Sharp check, Against the spread, Head to head, Trends tonight) vanished on the first game opened and after every 5-minute soft refresh. The shared research loader only redrew the first screen to ask (and its game-page redraw pointed at a function it couldn't see); the soft refresh emptied sims and research before reloading them. Now every waiting screen is redrawn, and the refresh loads the new copy before swapping it in. `tools/check.js --ui` opens two games and refreshes, and fails if any section is lost.

## Strength vs weakness (Dec 10)
`docs/svw.js` sets what a player (or a team's offense) is good at against how tonight's opponent defends that same thing.
- Player card → Matchup → "Strength vs weakness": shot zones (his volume zones vs what the defense gives up there), each stat vs players at his position against defense vs position, offensive glass, who his assists go to vs how that shot is defended, free throws, pace.
- Game page → Matchup: each offense's four factors, three-point %/volume and rim attack against the other defense, plus pace, with a side picker (either spread, total Over/Under).
- Charts (Dec 10): the Matchup tab shows a quadrant (across = offense vs league, up = how much the other defense gives it up; circles = away offense, squares = home offense, gray marks in the even zone; filter to one offense; tap a mark for its numbers). Player cards show a heat grid (his skill | their D | verdict, darker = stronger pull) under a meter summing the lean for the bet side.
- Labels: Feast (strength into weakness), Clash (strength into strength), Open door (they give up what he rarely does), Shut down (weak spot into their strength), Soft/Tough spot, Fast/Slow game. Gold = helps the side, red = works against it; rows that don't matter for the side fold away.
- Tracked, not applied: `tools/svw_log.js` (run after the sims) logs each prop's gold-minus-red balance and grades past days against DraftKings results into `docs/data/svw_track.json`; the card shows the record. Promote it only if it beats the base rate.

## Live calibration gate: spread and total (Dec 10, owner approved)
`agent/calib.py` `LIVE = ("spread", "total")`. Each night (inside `dk.grade`) the gate checks the last 50 graded games per
market: if the calibrated chance (out-of-sample, leave-one-day-out) has a log loss no worse than DraftKings' no-vig number,
the market is **ON** and the live value box (`docs/sim.js` `calP`/`calGate`) uses `w x sim + (1 - w) x DraftKings` for its
EV and verdict, with the raw sim shown under it; the "Price the line you see" form does the same (market chance from the
entered price with a 4.5% two-way margin). Behind DraftKings -> off (raw sim) automatically; it turns back on by itself.
Switches are logged in `calibration.json` `live.<market>.switches` and shown on Model > Trends (calibration card, "Live gate").
Moneyline stays shadow only. Grading records (`live_track.json`) still grade the raw sim, so the two stay comparable.
Tests: `python -m pytest tests/test_calib_gate.py -q`; `node tools/check.js --ui` (5g).

## Form ladder (Dec 10)
Player card → Matchup → "Form ladder · L5 to L20": L5, L10, L15, L20 and season side by side (average, hits at tonight's line for the bet side, minutes, per-36 rate, how soft or tough his opponents were at his position).
- One shape label from `docs/form.js`: Role up/down (minutes moved 4+ vs L20), Heater/Slump (per-minute rate moved 15%+ with steady minutes), Soft-schedule heater/Tough-schedule slump (that move came against soft/tough defenses), Rising/Falling (L5 > L10 > L20 or the reverse, 8%+), Steady. Plus tonight's defense vs his last 10 opponents (Easier / Tougher / Similar).
- `agent/form.py` grades every DraftKings prop in `dk_recent.json` with the same rules, using only games before that night (11,394 props on Dec 10), into `docs/data/form_study.json`; runs after the sims. `tests/test_form.py` checks the Python and JS rules agree.
- Colors (owner rule, Dec 10): green = points toward the bet side, red = away from it, gold (★) only for a model advantage, i.e. the study's record for that label leans the bet's way by 2+ standard errors over the base rate. Strength vs weakness moved from gold to green for the same reason.
- Tracked, not applied: no projection or pick reads it.

## The game behind the game (Dec 13)
`agent/spots.py` (nightly after the sims) adds the spots `agent/travel.py` doesn't cover: last game of a road trip, middle/start of a long trip, first game home, a road game before a homestand, back-to-back tomorrow, next game vs a top-5 team, off a win over a top-5 team, off overtime, off a 20-point loss/win, 4+ game losing / 5+ game winning streaks, lost the last meeting by 15+, rest edge, tank race and seeding race (50+ games), plus player spots (first game back after 5+ missed games, first 5 games with a new team). Upcoming games come from ESPN's daily scoreboard.
- Every spot has two readings (one says it helps the team, one says it hurts) and is measured four ways: margin vs season-to-date expectation (3 seasons, with the per-season direction), against DraftKings' closing spread, closing totals, and that team's DraftKings props. Results in `docs/data/spots.json`.
- Game page → Overview → "The game behind the game": each team's spots, both readings, which one the data sides with, the four records, and a tag in the team's color when the data leans. Gold ★ only for a proven spot (2+ standard errors at the close and the same direction every season). Player card → Form ladder → "Spots tonight".
- Tracked, not applied. Dec 13: 20 spots measured, none proven; leaning: win streaks fade against the spread (59-80), tank-race teams 57-76 ATS with totals over 79-54; off-overtime totals under 25-46 (one season of lines). Contract years left out for now (owner, Dec 13).
