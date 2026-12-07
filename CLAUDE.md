# human-chess

An explainable, "human-shaped" chess engine. The goal is **not** to beat Stockfish. The goal is an engine whose reasoning a person can read: it summarizes a position in chess terms, says why one move is better than another, and says *by how much* (a real difference vs. noise).

## Vision

The engine is modeled on a simplified account of how strong humans play (from the supplement to Schut et al., PNAS 2025):

1. **Extract important features** of the position: the threats (what the opponent wants to do next, as a human asks before choosing a move), the opportunities, and the lasting features (structure, king safety, piece activity).
2. **Generate a few candidate moves** (about 3–5), suggested by those features plus forcing moves.
3. **Calculate**: what's the reply? Re-extract features (back to 1).

Because the search only considers a handful of candidates, the search tree itself is small enough to show the user. The explanation *is* the search, not a story told afterward.

Planned output for any position:
- A short summary of the position and its important features.
- Candidate moves with their scores as **win probability**, not just centipawns.
- A **stability check**: whether the top move stays best across search depths. If it keeps switching and the gap is small, report "roughly equal" rather than a false preference.
- **Move classification**: only move / best of several good moves / several equal moves. The second-best move gets a label such as fine, inaccurate or losing.
- **Explanations by feature differences**: play out each candidate's main line, extract features at the end, and report which features differ ("A is better mainly because Black's king shelter breaks").

## Design principles

- **Every evaluation term must be human-readable.** No neural networks in the evaluation. Features are named chess concepts, and so is any score built from them.
- **Separate data from presentation.** The search (`search::analyze`), the position summary (`features::analyze`) and the explanations return data; the JSON responses and the text report (`report::report`) present it. New layers (summary, candidates, explanations) consume the data.
- **Compute perception directly.** Attacks, defenders, pins and exchanges are cheap for a computer, so compute them exactly rather than approximating with patterns. Knowledge-heavy concepts (plans for a pawn structure) will need explicit encoding later. A pawn-structure classifier with a table of plans is the intended route (see Flores Rios, *Chess Structures*).
- **Salience matters as much as features.** Most features are irrelevant in a given position. Intended ranking rules:
  1. *Imbalance*: report a feature only when the sides differ on it.
  2. *Urgency first*: alarm features (checks, hanging pieces, pins, threats) dominate when they fire.
  3. *Actionability*: a feature matters if some move can change it.
  4. *Sensitivity*: rank features by how much the evaluation would move if they changed.
  5. *Features suggest moves*: each feature has a small move generator (weak square → knight routes; open file → rook moves). Candidates = top features' suggestions + forcing moves.
- **Frame features from the side to move.** The same fact is an *opportunity* for one side and a *problem* for the other.
- **Check overrides everything.** If the side to move is in check, other features are secondary.
- **Book knowledge where humans use it.** Opening theory comes from real master games (`book.py` builds `data/book/book.json`, bundled into the engine), offered as candidates with frequencies; the search still checks every book move.

## Setup and workflow

- `make env` creates `.venv` with Homebrew Python 3.15 (`PYTHON=` to override; the system python3 is 3.9, too old) (python-chess, pytest, numpy; numpy only for `fit_weights.py`). Run code with `.venv/bin/python`.
- Data in git (not reproducible, or needed by the engine and tests): `data/positions/` (the game-position benchmark sets), `data/puzzles_bench.csv` (the benchmark puzzles, first 5,000 of the sample, frozen: Lichess regenerates its puzzle file monthly), `data/puzzles_hard.csv` and `data/puzzles_endgame.csv` (focused sets, `puzzle_sets.py`), `data/book/book.json`, `data/openings/`. Downloaded and git-ignored, rebuilt by make: `make puzzles` (full 300k sample, for theme searches), `make evals` (Stockfish evaluations for fitting), `make broadcast` / `make broadcast-feb` (master test games, January / February 2024), `make games`, `make openings`, `make book` (12 months of master games → `data/book/book.json`). `data/cache/` (results, generator and Stockfish caches) and `data/played/` (our games) are git-ignored; `data/cache/stockfish.sqlite` saves hours of Stockfish time, worth a backup.
- **The engine is Rust** (`rust-engine/`; `cargo` from rustup). `make rust` builds it (`cargo build --release --locked --manifest-path rust-engine/Cargo.toml`); the make targets that use it rebuild it first when a source or a bundled data file (`fitted_weights.json`, the book, the opening tables) changed, and `rust_client.py` refuses a stale build. Point a GUI at `./human-chess-uci`. The text report for one position (opening, structure and plans, the position summary for both sides, the candidates with scores and lines, why the best move beats each other one): `./human-chess-report [--depth N] [--no-book] [--moves "e4 e5 Nf3"] [FEN]` (`human-chess-analyze --report`). Benchmarks, games, reports and the weight fit drive the engine through `rust_client.py`, the only Python module that talks to it (the 2,000 puzzles in 23 s, a game-position set in 10–20 s, our moves in games 0.1 s, a big-loss report in 16 s). `--set NAME=VALUE` switches the engine's settings by name (`search::Options::set`; `rust_client.switches()` lists them). The Python engine was retired on 2026-12-06 (it was the parity reference for the port; ~100x slower).
- **Play:** `make play` (us vs Stockfish 1320), `make bench-play` (the phase 2 sweep: 20 games per level vs Stockfish 1320/1600/2000, ~35 min), or `python play.py --white human --black us`; `--depth`, `--book-choice weighted`, `--moves "e4 c5"`, `--fen`. Read a game: `python export.py data/played/<game>.pgn` writes `<game>.html`. Diagnose a run's blunders: `make blunder-report RUN=data/played/<run>` writes `<run>/blunders/index.html`.
- **Tests:** `make test` runs both suites: the engine's (`make test-rust`, `cargo test`, ~130 tests) and the Python tools' (`pytest`, under a second). Tests for engine behaviour go in `rust-engine/` (the module's `tests` for private parts such as quiescence, `rust-engine/tests/` otherwise); Python tests cover the Python tooling. The golden fixtures in `rust-engine/tests/fixtures/` (positional, candidates, search, features; first exported from the Python reference) pin the engine's exact output: after a deliberate change, `UPDATE_FIXTURES=1 cargo test --release --manifest-path rust-engine/Cargo.toml` rewrites them; review the diff like any other change.
- **Benchmarks** (how changes are tested, current understanding and an index of everything tried: `docs/experiments.md`; full details of earlier experiments: `docs/experiments-archive.md`):
  - Puzzles, the primary benchmark: `make bench-dev` (first 500; `COMPARE=1` compares with the last run), `make bench-search` (first 2,000), `make bench-heldout` (2,001–4,000, see the rule below). Focused sets (`puzzle_sets.py`; each a dev half, then a held-out half; same rule): `make bench-hard` / `bench-hard-heldout` (800 + 800 rated ≥ 1500 without mateIn1 / mateIn2 / oneMove, which are saturated at 100%; top-1 78.1% / 79.4%) and `make bench-endgame` / `bench-endgame-heldout` (2,000 + 2,000 endgame puzzles without mates, from the 300k sample, disjoint from the benchmark; 83.2% / 82.5%); baselines `data/cache/{hard,hard_heldout,endgame,endgame_heldout}_relsafe.json`. `bench_search.py` searches every legal move when the generator has none, as games do (since 2026-12-06; puzzle baselines now `search_relsafe.json`, `heldout_relsafe.json`, 89.7% / 90.1%). `bench_search.py --save/--compare` gives the paired comparison: puzzles newly solved / lost and the sign test z.
  - Master games (occasional, see rule 3 below; January 2024 broadcasts, classical, ≥ 2400): `make bench-masters` (does our move match the master's?) and `make bench-stockfish` (Stockfish 19 judges our move, the master's and a random one; needs `stockfish` on PATH). `--plies 0-23` = opening slice (moves 1–12; default moves 9–40); `--no-book` turns the book off.
  - **Game positions** (`make bench-positions`, 10–20 s; `bench_positions.py`): 1,000 fixed positions where our engine moved in its games against Stockfish (out of book, from six sweeps; `data/positions/game_positions.json`), re-searched and judged by Stockfish, paired with `--compare` (sign test on positions whose loss changed by > 2 win%). Deterministic, unlike sweeps: the unchanged engine replayed a 60-game sweep 27.5 / 60 after 31.5, so sweeps are a rating check, not a keep test. Baseline (the current engine: `data/cache/pos_relsafe.json`): mean loss 3.14 (middlegame 4.14), 83 moves losing 10+, 17 losing 30+. A second, disjoint set (`game_positions_b.json`, `--positions`) confirms a change: baseline 3.18, 96 / 11 (`posb_relsafe.json`). `--set NAME=VALUE` switches a search setting for an A/B run.
  - Reference engines: `bench_positions.py run --uci PATH --go depth=N|nodes=N` lets another UCI engine (Stockfish 11, built from the `sf_11` tag; Stockfish 19) pick the move on the game positions; `compare_eval.py [--uci stockfish11]` compares static evaluations with the deep Lichess evaluation on quiet positions (2026-12-07 results in `docs/experiments.md`).
  - Others: `bench_candidates.py` (the generator alone, top-k on puzzles), `bench_puzzles.py` (en prise list on hangingPiece puzzles), `bench_explain.py` (explanations match the score), `make fit` (`fit_weights.py`: Texel fit of the weights, `--only TERM...` to fit new terms without rescaling the rest; the term values and textbook weights come from the engine's `"evaluate"` and `"terms"` requests; the next build bundles the new `fitted_weights.json`).
- **Caches** (`data/cache/`, git-ignored): Stockfish results are cached by engine, node limit, starting FEN, move history and requested move. (`data/cache/generate.sqlite*`, 9.9 GB, is the retired Python generator's cache and can be deleted.)
- **Alpha-beta search** (switch `ALPHABETA`, 2026-12-07; `rust-engine/src/search/alphabeta.rs`): every legal move, iterative deepening within `AB_NODES`, then the generator's top `AB_EXPLAIN` alternatives re-searched for exact scores and lines (explanations after the fact). At 50k nodes, equal time to the tree: game positions A / B 2.60 / 2.47 (z +3.3 / +3.6), puzzles 94.2% (held-out 95.0%), endgame puzzles 91.2% (92.5%); off by default until the user switches it (`docs/experiments.md`). E.g. `--set ALPHABETA=True --set AB_NODES=50000`.
- **Engine changes** (search, evaluation, candidates) are made in `rust-engine/` and judged with `--set NAME=VALUE` A/B switches (add a switch to `search::Options::set` for a new one). Baselines for comparison are the `*_relsafe.json` runs.
- **Rule for keeping a change** (choosing among variants on the same puzzles overfits them):
  1. Paired comparison on the first 2,000 puzzles: sign test z = (solved − lost) / √(solved + lost) ≥ 2. Below 2 is noise.
  2. Then it must hold on the held-out puzzles 2,001–4,000. Look at the held-out set only after a change is accepted, never to choose between variants.
  3. Master games (Stockfish) are run occasionally, not for each change (decided 2026-12-04): at milestones (a depth or evaluation overhaul, before a large commit), or when game-position sets A and B disagree. Kept because they are the only human-likeness measure (master's move in our top 5), an outside sample (sets A and B come from our own games), and the only test of leaving the book (moves 1–12). February 2024 confirms January.
  For changes aimed at play, the game-position benchmark is the main test: the same sign test, z ≥ 2. Sweeps only as an occasional rating check.
  4. Neutral changes are kept only when explanations need them, and the docs say so.
- Set up test positions as move sequences where possible (`Game::from_san_moves`, `rust_client.board_from_moves`; easier to verify than hand-written FENs). Test assertions use `square`/`uci` fields, not display labels.
- Record every experiment (including negative results) in `docs/experiments.md`.

## Architecture

Each module's docstring describes its role.

The engine is in `rust-engine/` and uses shakmaty for chess rules. The Python tooling (benchmarks, game scripts, Stockfish judging, reports, weight and book generation) drives it through `rust_client.py`. The `human-chess-analyze` binary reads one JSON request per line and writes one JSON response. Requests can provide `fen`, a list of UCI `moves`, and `depth`. Omitting `fen` starts from the initial position. Instead of a search, `"features": true` returns the position summary (`features::analyze`), `"evaluate": true` the raw term values for the weight fit, `"terms": true` the terms with their textbook weights, `"candidates": {...}` the generator's list and `"switches": true` the search settings. `human-chess-uci` is the UCI engine.

Run on a position: `./human-chess-report "<FEN>"` (or `--moves "e4 e6 d4"`); `openings.py` / `book.py` take a FEN or moves too.

## Current results

Measured on the symmetric depth-4 tree with stand-pat escapes (2026-12-03, `docs/plan-symmetric-search.md`; full generation at every ply, each side two quiet moves per line; a piece en prise at a line's end must escape or is counted as lost) and leaf mate-in-1 (2026-12-04, switch `LEAF_MATE`: a quiet mate for the side to move at a line's end is scored as mate; puzzles z +2.1, held-out z +2.1, game positions neutral) and two promotion fixes (2026-12-04/05): the term `promotion_next`, a pawn that queens next move and no quiet reply stops (checks only delay it), fixed weight 700 (puzzles z +2.6, held-out z −0.4, game positions neutral: kept because a line ending one move before an unstoppable promotion was scored and explained as a queen down, 00EUu); and the candidate generator counts a queen promotion as a threat to win material (`tactics::best_reply`; puzzles z +1.7, held-out +1.8, set A z +2.0, sets A+B 11 better / 2 worse, 00AuR). Then 4 extensions (2026-12-05, switch `EXTENSIONS`: puzzles z +3.9, held-out z +3.3, set A z +2.0) and the quiescence draw fixes (stalemate and bare kings scored as draws; found by the Rust port). Baselines, from Rust (2026-12-05; identical to Python on all 4,000 puzzles, sets A and B and the 600 master positions): `data/cache/search_rustbase.json`, `heldout_rustbase.json`, `pos_rustbase.json`, `posb_rustbase.json`, `sf_jan_rustbase.json`. Earlier saved runs (`pos_promothreat.json`, `posb_promothreat.json`, `search_promothreat.json`, `heldout_promothreat.json`; masters: `sf_*_d4e.json`; before the promotion fixes: `*_leafmate.json`; before leaf mate: `*_d4e.json`; before escapes: `*_d4.json`); the depth-3 runs are in `data/cache/old/`. Then relative safety in the candidate generator (2026-12-06, switch `RELATIVE_SAFETY`, on): a quiet move is unsafe only if it loses more than the opponent could already win, so a pawn already en prise no longer rules out every quiet move (puzzles z +1.7, held-out +1.4, hard +1.4 / +1.3, endgame +0.9 / +1.6 (top-5 +2.3 / +3.5), sets A / B +1.7 / +1.1; below z 2 but every set the same way; kept as a bug fix). Current baselines: `data/cache/*_relsafe.json` (puzzles, held-out, hard, endgame, sets A and B). The weaknesses below were diagnosed on the old depth-3 tree unless marked.

| benchmark | result |
|---|---|
| Game positions (the main test for play) | set A mean loss 3.14 (middlegame 4.14), 83 moves losing 10+, 17 losing 30+; set B 3.18 (depth 3: 3.61 / 3.55) |
| Puzzles, first 2,000 (top-1 / top-3 / top-5) | 89.7% / 95.5% / 97.0% (depth 3: 86.1 / 93.7 / 95.9); candidate order alone 47.8% top-1 |
| Puzzles, held-out 2,001–4,000 | 90.1% / 95.2% / 96.5% |
| Puzzles by theme (top-1) | mate 99.8%; endgame theme 83.2%; rating 2000–2499 72.1%, 2500+ 47.1% |
| Master games moves 9–40: master's move in our top-1 / top-5 | 40.0% / 68.3% (current engine, 2026-12-05; February 42.0% / 73.0%, measured before stand-pat escapes) |
| Master games moves 9–40, Stockfish loss (win%): ours vs masters | January 3.8 vs 1.2, our move loses ≥ 20 in 5.0% vs 1.0% (current engine); February 4.2 vs 1.8 (depth 3: 4.24 / 4.77) |
| Master games moves 1–12, with book | loss 1.6 (masters 0.3), master's move = ours 52%; February 1.7, 46% |
| Games vs Stockfish (0.2 s/move, 20 games per level; depth 3, not yet re-run) | 1320: 90%; **1600: 52.5% (≈ equal)**; 2000: 15% (second sweep; first: 97.5 / 52.5 / 2.5%). Our middlegame moves lose 3.8 win% on average; 27 of 32 blunders were classified "several equal moves". In blunder positions our candidate ranking barely agrees with Stockfish's (the refutation is usually searched; the position after it is misjudged: see `docs/experiments-archive.md`) |
| Explanations | 100% faithful: every main line ends in a position whose named terms add up to the score (draws by repetition, stalemate or bare kings, and a piece given up at the line's end, are named as such) |

## Where the engine is weak (see `docs/experiments-archive.md` for the diagnoses)

1. **Endgames.** Non-mate endgame puzzles trail the rest by 10 points at top-1, 18 points at rating 2000+. Near-ties (solution within 5 win% of our move) are mostly endgames and trades into won endings: the end-of-line evaluation misjudges them. Endgame terms (material lead, king race in pawn endings, rule of the square) improved calibration but not play; search-side fixes only reshuffled near-ties.
2. **Quiet middlegame moves.** In master games our moves lose ~4× more than the masters'. The bottleneck is choosing among quiet moves, not generating them (raising the number of positional candidates didn't help); about a quarter of master moves aren't generated (prophylaxis, multi-move plans).
3. **Depth.** Depth 4 on the symmetric tree (each side two quiet moves) with extensions; better than depth 3 on puzzles and masters, neutral on game positions; ~4x the time. Long quiet lines (king walks, pawn races) are still beyond reach. Depth-4 big losses (≥ 20, 44 on set A): 29 are the end of the line misjudged, and in 26 Stockfish's move is a quiet move we never generate (5 king tucks such as Kh8): evaluation and generation, not depth (`docs/experiments.md`).
4. **Leaving the book.** The opening is good while the book lasts (moves 1–6); moves 9–12 are as weak as before.
5. **Perception gaps:** only mate-in-1 is scored as a threat (a double-attack term was tried: worse in games); forks, skewers, discovered attacks and overloaded defenders aren't named features (trapped pieces are named, description only: `features.trapped`); salience rules aren't applied to the feature report; the waiting side's threats aren't computed when in check.
6. **Games:** about Stockfish's 1600 setting. Most game-losing mistakes are middlegame moves the engine called "several equal moves" (`make bench-play`; `docs/experiments-archive.md`).

## Next steps

The working backlog (ordered, open items only) is `docs/todo.md`. Which named chess concepts the engine knows, with our puzzle accuracy per Lichess theme: `docs/chess-concepts.md`.


1. **Play games**: plan in `docs/plan-games.md` (game driver + UCI interface done; games against Stockfish at set Elo levels for a rating and a per-phase loss profile; export to Lichess / chess.com / a web page; optional Lichess bot).
2. Endgame judgement at the end of lines (the near-tie gap), tested on endgame puzzles with the keep rule above.
3. Choosing among quiet moves in the middlegame.

Longer-term directions (Rust port, minimal rule set, constrained engines, human perception model) and references (Schut et al. PNAS 2025, Flores Rios, ...): `docs/background.md`.
