# Plan: playing games

Status: **phase 1 in progress** (written 2026-12-01; revised the same day after review). Read CLAUDE.md first: its design
principles and the rule for keeping a change apply here too. Record results in
`git show cc9485d:docs/experiments.md`.

## Why

Every benchmark so far scores single moves: puzzles (one solution), master games (does our
move match the master's; how much win% does Stockfish say it loses). We don't know how
*games* play out: whether small per-move losses add up to lost games, which phase games are
lost in, whether won positions get converted, and what rating the engine plays at. The user
also wants to see the engine's games and its reasoning on a board, on Lichess or chess.com.

## Language: stay in Python for now (decided 2026-12-01)

A Rust port (`shakmaty`) was considered before starting and deferred:

- **Speed is not the bottleneck for strength.** Depth 4 was worse than depth 3, and deeper
  re-search of close calls only reshuffled near-ties. The known weaknesses (endgame
  judgement, quiet moves, missing tactical features) are evaluation and perception problems.
- **The code that would be ported is the code still changing.** The next steps all edit
  `features.py` / `positional.py` / `candidates.py`; porting now means paying for every
  design change twice. CLAUDE.md already says to port once feature definitions settle.
- **Games don't need speed.** 2-6 s per move suits 10+5 and rapid Lichess play; 100 games
  run in ~30-40 min on 10 cores. python-chess supplies PGN, the UCI client, SVG and draw rules.
- **Where Python does hurt** is iteration: a cold benchmark after a feature change takes
  20-30 min (~1 ms per node, 90% in `candidates.generate`). First remedy: profile
  `generate()` (likely repeated attack maps / SEE / null-move threat checks). Second: move
  only the perception kernel (attack maps, SEE, pins) to Rust via PyO3 + shakmaty, keeping
  search, explanations and benchmarks in Python.
- **Revisit a full port when** the feature set has been stable for a while *and* games or
  benchmarks show that more search would help (e.g. phase 2 finds losses come from tactics
  just beyond the horizon). Verify any port by parity: identical analysis dicts on a few
  thousand puzzles.

## What exists (the pieces to build on)

- `search.analyze_moves(board, depth=3, ..., book_choice="popular" | "weighted", rng=None)`
  returns a plain dict: `ranked` (each move with `move` SAN, `uci`, `score` cp, `win` %,
  `reasons`, `pv` SAN main line), `classification`, `stable`, `verdict`, `book` (None out
  of book; else book moves, chosen move, rejected moves). `ranked[0]` is the move to play.
  `report_search()` formats it.
- `explain.explain(board, analysis=None)` returns opening name, pawn structure and plans,
  and why the best move beats the alternatives (feature differences at the end of each
  line). Pass the `analyze_moves` result as `analysis` to avoid searching twice.
  `report_explanations()` formats it.
- `openings.opening(board)` names the opening (uses the board's move history).
- `book.py`: opening book (moves 1-12). `book_choice="weighted"` gives varied play.
- Speed: ~2-6 s per move with CPython (most time in `candidates.generate`). `gencache` is
  for benchmarks only; leave it off in play (positions rarely repeat across games).
- No time management, no pondering, no UCI interface, no game loop yet.
- `analyze_moves` can return **no candidates** in quiet positions (e.g. a symmetric pawn
  ending: `8/2p5/3k4/8/8/3K4/2P5/8 w`). A game engine must always move, so play needs a
  fallback that searches all legal moves (`fallback_all=True`; off by default so the
  benchmarks are unchanged).
- `stockfish` (19) is on PATH. Its strength limit: `UCI_LimitStrength` + `UCI_Elo`
  (min 1320, max 3190), or `Skill Level` 0-20 (below 1320).
- Known weaknesses that games will likely expose (CLAUDE.md "Where the engine is weak"):
  endgame judgement, quiet middlegame moves, play just after the book runs out.

## Phase 1: game driver and UCI interface

Everything else builds on this. Small.

1. **`play.py`**: play one full game and write it as PGN.
   - Players: our engine, a UCI engine (Stockfish via `chess.engine`, optionally with an Elo
     limit), or a human typing SAN moves in the terminal.
   - Options: starting position (FEN or moves; default the start), our search depth,
     `book_choice`, a seed, max moves; adjudication to save time (e.g. both sides agree in
     a separate **referee** Stockfish at fixed nodes, never the strength-limited opponent,
     rates the position beyond ±1000 cp for 5 consecutive plies → that side wins; plus the
     draw rules python-chess reports: threefold, 50-move, insufficient material).
   - **PGN with our reasoning** (the point of the project): for each of our moves, a comment
     from the analysis dict, short and readable, e.g. `{book: 48% of 31120 master games}`,
     `{only move (gap 34 win%): wins a knight}`, `{roughly equal: Nf3 52%, Bd3 51%}`; the
     top 2-3 candidates' main lines as PGN variations; win% as a comment value. Keep the
     data/presentation split: a function turns the analysis dict into comment text.
   - Headers: players, our engine's version (git short hash + depth + book setting),
     opening name from `openings.py`, result, termination reason.
   - Output: `data/played/` (git-ignored; `data/games/` already holds the Lichess sample) plus stdout.
2. **`uci.py`**: a UCI front end (~100 lines; python-chess has a UCI *client* but no
   server, so write the loop: `uci`, `isready`, `ucinewgame`, `position startpos|fen ...
   moves ...`, `go` (with `wtime/btime/winc/binc/movetime/depth`), `stop`, `quit`).
   - Expose options: `Depth`, `BookChoice` (popular/weighted), `Book` (on/off).
   - Run the search in a worker thread so `stop`, `isready` and `quit` are answered while
     searching. The search is iterative (depths 1..d), so `stop` can return the last
     completed depth; GUIs send `stop` at the end of games.
   - Time management, first version: search at depth 3 by default; drop to depth 2 when
     the remaining clock is short (e.g. < 20 × the average time per move so far). Measure
     the time per move by phase before designing anything smarter.
   - `info` lines: send `info depth d score cp X pv ...` for the best move, and
     optionally `info string <one-line explanation>` (GUIs show it; harmless otherwise).
   - Run as `python uci.py` (add a small shell wrapper `human-chess-uci` that calls the venv
     python, since GUIs need one executable).
3. **Tests**: a game against itself at depth 1 finishes with a legal PGN; `uci.py`
   answers a scripted UCI session (`uci` → `uciok`, `position ... moves ...` + `go
   depth 1` → a legal `bestmove`); the PGN comments parse back with `chess.pgn`.

Done when: you can play the engine in the terminal, it plays Stockfish to the end, and a
GUI (Cute Chess, En Croissant or Arena) can load `uci.py` as an engine.

Built 2026-12-01: `play.py`, `uci.py`, `human-chess-uci`, `tests/test_play.py`,
`make play`; `analyze_moves` gained `fallback_all` and `on_depth` (both off by default, so
benchmarks are unchanged). Not yet checked: loading `human-chess-uci` in a GUI.

## Phase 2: measure games (the main goal)

1. **Match runner** (`bench_play.py`, or reuse `play.py` in a process pool):
   - Opponent: Stockfish with `UCI_LimitStrength` at 2-3 levels (start with 1320, 1600,
     2000) and a fixed short time per move (e.g. 0.1-0.5 s), so its strength is the Elo
     setting, not the clock.
   - **Bracket first**: a quick sweep of ~20 games per level before the 100-game runs. With
     a mean loss of 4.4 win% per move and 5.7% blunders we may score near 0% even at 1320;
     then add `Skill Level` 3-8 below it (a 0% score carries no rating information).
   - Local **Maia** (`brew install lc0` + the Maia weights) is cheap to set up and a
     closer human comparison than Stockfish; worth adding as an opponent here rather than
     waiting for phase 4.
   - **Profile one game** (cProfile over our moves by phase) to see whether speed matters
     in play and what the hot spots are (feeds the language decision above).
   - Openings: balanced positions after the book's first 4-8 plies, taken from master games
     (book moves weighted by frequency, or positions from master games that are **not**
     in the test months 2024-01/2024-02, to keep the test sets clean). Each opening is
     played twice with colours swapped (pairs remove the opening's own bias).
   - Our engine: `book_choice="popular"` for reproducibility (the openings already give
     variety), depth 3.
   - 10 games in parallel (10 cores); ~60 of our moves × ~3 s ≈ 3 min per game, so 100
     games ≈ 30-40 min. Save every PGN.
2. **Rating estimate**: score p against each level → Elo difference = −400·log10(1/p − 1),
   with error bars (report the 95% interval; with ~100 games it is roughly ±70 Elo, so
   only big differences are visible). Report per level; the levels where we score ~50%
   bracket our rating. Caveat: `UCI_Elo` is calibrated against engine rating lists at a
   set time control, not human Lichess ratings, and a fixed movetime shifts it further;
   report "Elo relative to Stockfish's limited levels", not a human rating.
3. **Game review with Stockfish** (reuse `bench_stockfish.py`'s cached analysis): per game
   and per phase (opening = book / just after book / middlegame / endgame by `game_phase`)
   the mean win% loss of our moves and blunders (loss ≥ 20); where the decisive mistake
   happened (first move after which Stockfish's eval for us stays below 20% win); missed
   conversions (positions where we were ≥ 90% and didn't win). Tag each decisive mistake
   with our own classification of that move (only move / several equal / unstable / first
   move out of book), to tie game losses to the near-tie and book-exit diagnoses. This
   connects game results back to the known weaknesses and tells us what to work on next.
4. **Version vs version**: the same runner with two versions of our engine (e.g. book on
   vs off, or a candidate change vs the current engine), colour-swapped pairs. Use it as a
   game-level check for big changes; game results are noisy, so it only detects large
   effects (say 50+ Elo with a few hundred games). Puzzles stay the primary fast benchmark.
5. Add the results and a `make bench-play` target; record in `git show cc9485d:docs/experiments.md`.

## Phase 3: show games and analysis to people

1. **Lichess import**: PGN (with our comments and variations) pasted at
   https://lichess.org/paste gives a game page with board, moves, our comments and
   Lichess's own computer analysis. Lichess also has an import API endpoint (check the
   current API docs at https://lichess.org/api before using it; a token may be needed for
   some calls). Any single position opens directly as
   `https://lichess.org/analysis/<FEN with spaces replaced by _>`.
2. **Lichess studies** (best for explanations): one chapter per game or per analysed
   position, our explanation as the chapter comment, candidate lines as variations. The API
   can import PGN into a study with a token that has study write permission (verify the
   exact endpoint and scope in the API docs). Ask the user before sending anything to
   Lichess: it publishes the content under their account; studies can be private.
3. **chess.com**: no API for this. The user pastes PGN or FEN into chess.com's analysis
   board by hand. Comments may not all display; Lichess shows them more completely.
4. **A local or published web page**: a game viewer showing the board move by move with
   our candidates, win% and explanation per move (python-chess `chess.svg` renders boards;
   or a small HTML page with a JS board library). In Claude Code this can be published as
   an Artifact; no accounts needed.
   Built 2026-12-01 as `export.py` (HTML viewer from a play.py PGN; boards drawn in the
   page from FENs, ~65 KB per game).
5. An `export.py` that writes these formats from saved games / analysis dicts (PGN with
   comments; FEN links; study-ready PGN; the HTML page) keeps the data/presentation split.

## Phase 4 (optional): a Lichess bot

- Use the open-source **lichess-bot** bridge (github.com/lichess-bot-devs/lichess-bot): it
  runs any UCI engine (`uci.py` from phase 1) on a Lichess BOT account. Check its README
  for the current setup steps.
- **The user must do the account part**: create a new Lichess account that has never played
  a game, upgrade it to a BOT account via the API, and create an API token with bot
  permissions. Never ask for or store the token in the repository; keep it in the
  lichess-bot config outside git.
- The bot can then accept challenges from humans and other bots, including the human-like
  **Maia** bots (trained to play like humans at given ratings), a natural comparison for a
  "human-shaped" engine. At 2-6 s per move it suits rapid/classical time controls, not
  blitz or bullet; configure lichess-bot to accept only those.
- Fair play: bot accounts are labelled as computers, so this is within Lichess's rules.
  The engine must never be used to assist a human in their own games on Lichess or
  chess.com (cheating); chess.com has no third-party bot accounts.

## Order and checkpoints

1. Phase 1 → show the user a full game PGN with comments (and a Lichess paste of it).
2. Phase 3's web viewer (item 4) right after phase 1: looking at a few games with our
   reasoning beside the board will likely show problems faster than statistics.
3. Phase 2 bracket sweep, then the full runs against Stockfish → report the rating bracket
   and the per-phase loss profile; update CLAUDE.md "Current results" and "Where the
   engine is weak". Revisit the language decision with the profile.
4. The rest of phase 3 alongside phase 2, so the user can browse the games.
5. Phase 4 only if the user wants the engine online, after it plays full games reliably.

## Open questions for the user

- Time control for engine games (fixed depth vs a real clock such as 10+5).
- Which Stockfish levels matter most, and whether to also run local Maia (needs lc0 and
  the Maia weights; Maia on Lichess is easier via phase 4).
- Whether analysed games should go to a Lichess study automatically (needs their token)
  or be pasted by hand.
