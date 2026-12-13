# human-chess

An explainable, "human-shaped" chess engine. The goal is **not** to beat Stockfish. The goal is an engine whose reasoning a person can read: it summarizes a position in chess terms, says why one move is better than another, and says *by how much* (a real difference vs. noise).

## Vision

The engine is modeled on a simplified account of how strong humans play (from the supplement to Schut et al., PNAS 2025):

1. **Extract important features** of the position: the threats (what the opponent wants to do next, as a human asks before choosing a move), the opportunities, and the lasting features (structure, king safety, piece activity).
2. **Generate a few candidate moves** (about 3–5), suggested by those features plus forcing moves.
3. **Calculate**: what's the reply? Re-extract features (back to 1).

The explanation is the search's own numbers and lines, not a story told afterward. The move is chosen by a full alpha-beta search (every legal move, unlikely ones searched less deeply), and the explanation comes after the decision: the chosen move and the candidates a human would consider (the generator's top 10) are each searched with full windows, and their main lines are compared by named features. The requirement (decided with the user): the move and the rejected moves are explainable, even after the fact; the whole tree need not be shown.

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

- `make env` creates `.venv` with Homebrew Python 3.15 (`PYTHON=` to override; the system python3 is 3.9, too old) (python-chess, pytest, numpy; numpy for the evaluation fit). Run code with `.venv/bin/python`.
- Data in git (not reproducible, or needed by the engine and tests): `data/positions/` (the game-position benchmark sets), `data/puzzles_bench.csv` (the benchmark puzzles, first 5,000 of the sample, frozen: Lichess regenerates its puzzle file monthly), `data/puzzles_hard.csv` and `data/puzzles_endgame.csv` (focused sets, `puzzle_sets.py`), `data/book/book.json`, `data/openings/`. Downloaded and git-ignored, rebuilt by make: `make puzzles` (full 300k sample, for theme searches), `make evals` (Lichess evaluations), `make broadcast` / `make broadcast-feb` (master test games, January / February 2024), `make games`, `make openings`, `make book` (12 months of master games → `data/book/book.json`). `data/cache/` (results, Stockfish caches, the evaluation's training data) and `data/played/` (our games) are git-ignored. `data/cache/stockfish.sqlite` (Stockfish's judgements) and `data/cache/labels.sqlite` (1.13M Stockfish 19 labels, days of CPU) are worth a backup. (`data/cache/generate.sqlite*`, 9.9 GB, is a retired cache and can be deleted.)
- **The engine is Rust** (`rust-engine/`; `cargo` from rustup). `make rust` builds it (`cargo build --release --locked --manifest-path rust-engine/Cargo.toml`); the make targets that use it rebuild it first when a source or a bundled data file (`fitted_weights.json`, the book, the opening tables) changed, and `rust_client.py` refuses a stale build. Point a GUI at `./human-chess-uci`. The text report for one position (opening, structure and plans, the position summary for both sides, the candidates with scores and lines, why the best move beats each other one): `./human-chess-report [--depth N] [--no-book] [--moves "e4 e5 Nf3"] [FEN]` (`human-chess-analyze --report`). Benchmarks, games, reports and the evaluation fit drive the engine through `rust_client.py`, the only Python module that talks to it. `--set NAME=VALUE` switches the engine's settings by name (`search::Options::set`; `rust_client.switches()` lists them; add a switch there for a new experiment).
- **The search** (`rust-engine/src/search/alphabeta.rs`): alpha-beta over every legal move, iterative deepening within `AB_NODES` (default 50,000), late-move pruning (`AB_LMP`) on. Explained mode: a threat search, the decision, then the generator's top `AB_EXPLAIN` (9) alternatives re-searched for exact scores and lines (the explanation). Play mode (UCI option `Explain=false`, the UCI default; in benchmarks `--set PLAY_MODE=True`; `Options::play_mode` is the one definition): the whole time goes to the decision, and the search prunes more (since 2026-12-12: a plain capture search without the stand-pat escapes, `AB_LMR_SF`, `AB_SEE`, `AB_FUTILITY`). Explained mode keeps the escapes its lines need, so the two modes can choose different moves (decided by the user). With `Explain` off a timed UCI move stops on the clock; with it on, the clock becomes a node budget (`go nodes`, `go depth`, `go infinite` work too); `setoption name Explain value true` gives the explained move in an `info string`. `search_stats.py` shows where the nodes go. The old candidate tree (`search.rs`) survives as `--set ALPHABETA=False`, pinned by its golden fixtures and mechanics tests; its switches (`ROOT_WIDTH`, `REPLY_WIDTH`, `EXTENSIONS`, ...) and `Options::depth` only affect it.
- **The evaluation** (`rust-engine/src/positional.rs`, weights `fitted_weights.json`, version 2): named chess concepts refined into tables and curves, 52 terms and 190 parameters fitted jointly to Stockfish 19 (`docs/status.md`, sections 1 and 6). `make fit` refits (`fit_eval.py`; `eval_corpus.py` builds the training positions and labels; `eval_checks.py` runs the offline tests). `HUMAN_CHESS_WEIGHTS=path` makes the engine read another weights file without a rebuild; `--set TERM_<key>=factor` scales one term. The old Texel fit `fit_weights.py` reads only version-1 files and is retired.
- **Play:** `make play` (us vs Stockfish 1320), `python play.py --white human --black us` (`--depth`, `--book-choice weighted`, `--moves "e4 c5"`, `--fen`). Rating sweep: `bench_play.py --play-mode --levels 1600 2000 2400 --openings 80 --seed 11 --jobs 4` (~2 hours; a rating at a real time control: `--clock 120+1`; pairs game by game with the baseline's sweep, `docs/status.md` section 3). Read a game: `python export.py data/played/<game>.pgn` writes `<game>.html`. Diagnose a run's blunders: `make blunder-report RUN=data/played/<run>` writes `<run>/blunders/index.html`.
- **Tests:** `make test` runs both suites: the engine's (`make test-rust`, `cargo test`, ~130 tests) and the Python tools' (`pytest`, under a second). Tests for engine behaviour go in `rust-engine/` (the module's `tests` for private parts such as quiescence, `rust-engine/tests/` otherwise); Python tests cover the Python tooling. The golden fixtures in `rust-engine/tests/fixtures/` (positional, candidates, search, features) pin the engine's exact output: after a deliberate change, `UPDATE_FIXTURES=1 cargo test --release --manifest-path rust-engine/Cargo.toml` rewrites them; review the diff like any other change. `tests/fixtures/weights_v1.json` (the evaluation before 2026-12-11) keeps the old tree's mechanics test independent of the weights.
- **Benchmarks** (the baseline numbers, their files and the exact commands: `docs/status.md`, sections 2, 3 and 7). Baselines are `data/cache/*_play2.json` (play mode) and `*_ev2.json` (explained mode).
  - **Game positions** (`bench_positions.py`, `make bench-positions`), the main test for play: our move in fixed positions from our games against Stockfish, judged by Stockfish 19, paired with `--compare` (sign test on positions whose loss changed by more than 2 win%). Set D (`game_positions_d.json`, 10,000) is the dev set; set E (`game_positions_e.json`, 8,155) confirms since 2026-12-12 (sets A and B, 1,000 each, before that); set C is spent. Standard settings: play mode at 144k nodes.
  - **Puzzles** (`bench_search.py`, explained mode at 50k nodes): `make bench-search` (first 2,000), `make bench-heldout` (2,001–4,000), `make bench-dev` (first 500, `COMPARE=1`); focused sets `make bench-hard` / `bench-hard-heldout` (800 + 800 rated ≥ 1500, no short mates) and `make bench-endgame` / `bench-endgame-heldout` (2,000 + 2,000 endgame puzzles without mates). `--save/--compare` gives the paired comparison (newly solved / lost, sign test z).
  - **Master games** (January 2024 broadcasts, classical, ≥ 2400; February confirms): `make bench-stockfish` (Stockfish 19 judges our move, the master's and a random one) and `make bench-masters` (does our move match the master's?). `--plies 0-23` = opening slice (moves 1–12; default moves 9–40); `--no-book` turns the book off.
  - **Offline evaluation tests** (`eval_checks.py`, `fit_eval.py`; minutes): held-out fit error, line-end R², near-ties, control stability.
  - Others: `bench_explain.py` (explanations add up to the score), `bench_candidates.py` (the generator alone), `bench_puzzles.py` (en prise list on hangingPiece puzzles), `search_stats.py` / `uci_depths.py` (nodes per depth, ours / another UCI engine), `bench_positions.py run --uci PATH` (another engine on the game positions), `loss_causes.py` (line end misjudged or search error), `compare_eval.py` (static evaluations against deep ones).
- **Caches** (`data/cache/`, git-ignored): Stockfish results are cached by engine, node limit, starting FEN, move history and requested move.
- **Rule for keeping a change** (choosing among variants on the same puzzles overfits them):
  1. Paired comparison on the first 2,000 puzzles: sign test z = (solved − lost) / √(solved + lost) ≥ 2. Below 2 is noise.
  2. Then it must hold on the held-out puzzles 2,001–4,000. Look at the held-out set only after a change is accepted, never to choose between variants.
  3. Master games (Stockfish) are run occasionally, not for each change (decided 2026-12-04): at milestones (a depth or evaluation overhaul, before a large commit), or when game-position sets A and B disagree. Kept because they are the only human-likeness measure (master's move in our top 5), an outside sample (sets A and B come from our own games), and the only test of leaving the book (moves 1–12). February 2024 confirms January.
  For changes aimed at play, the game-position benchmark is the main test: the same sign test, z ≥ 2 on set D, then set E (sets A + B pooled until 2026-12-12). Sweeps only as an occasional rating check.
  4. Neutral changes are kept only when explanations need them, and the docs say so.
  Practice since the rebuild: compare at equal time when a change alters speed; choose between evaluation fits with the offline tests (fit error, line-end R²), not with set D or puzzles; check won endings by hand, which the benchmarks can't judge (`docs/status.md`, section 3). Never test by agreement with Stockfish's move order (decided by the user, 2026-12-10): a different move or order isn't wrong in itself.
- Set up test positions as move sequences where possible (`Game::from_san_moves`, `rust_client.board_from_moves`; easier to verify than hand-written FENs). Test assertions use `square`/`uci` fields, not display labels.
- Don't rebuild the engine (`make rust`, or a make target that rebuilds it) while a benchmark runs: later steps of a chained run would load the new binary. A development clone with `HUMAN_CHESS_ENGINE=path` avoids that.
- Record every experiment (including negative results) in `docs/status.md`, under "Log since 2026-12-11", and update its baseline (section 2) and this file when a change is kept.

## Architecture

Each module's docstring describes its role.

The engine is in `rust-engine/` and uses shakmaty for chess rules. The Python tooling (benchmarks, game scripts, Stockfish judging, reports, weight and book generation) drives it through `rust_client.py`. The `human-chess-analyze` binary reads one JSON request per line and writes one JSON response. Requests can provide `fen`, a list of UCI `moves`, and `depth`. Omitting `fen` starts from the initial position. Instead of a search, `"features": true` returns the position summary (`features::analyze`), `"evaluate": true` the raw term values, `"terms": true` the terms with their textbook weights, `"candidates": {...}` the generator's list and `"switches": true` the search settings. `human-chess-analyze --export-params` writes every evaluation parameter's counts for the fit. `human-chess-uci` is the UCI engine.

Run on a position: `./human-chess-report "<FEN>"` (or `--moves "e4 e6 d4"`); `openings.py` / `book.py` take a FEN or moves too.

## Current results

The baseline: the evaluation rebuilt on 2026-12-11, play mode's pruning of 2026-12-12 (the games were played before it; details, files and the comparison with the previous engine in `docs/status.md`, section 2):

| benchmark | result |
|---|---|
| **Rating** (play mode, 120 s + 1 s, 160 games each against Stockfish 2700 and 2800, 2026-12-12) | **2813 on Stockfish's `UCI_Elo` scale (95% 2782 .. 2843)**, about Skill Level 10; not a human rating |
| Games vs Stockfish, play mode, 0.2 s per move each, 160 games per level, 2026-12-12 (`data/played/sweep-20261212-play2`) | 1600 98.4%; 2000 88.8% (+359 Elo); **2400 70.6%** (+152, 95% +104 .. +206); one rating fitted to all three 2498 (`UCI_Elo` scale, not a human rating). Our moves lose 1.6 win% (middlegame 2.0, endgame 1.1); 55 blunders (30+) in 16,956 moves. Before the pruning and the clock and book fixes, same openings: 93.1 / 86.6 / 67.2%, 2436 (paired z +1.85) |
| Game positions, play mode at 144k nodes | set D (dev, 10,000) mean loss 1.85 (middlegame 2.25, endgame 1.18), 485 losing 10+, 40 losing 30+; set E (confirmation) 1.91; set A 1.64; set B 1.63 |
| Puzzles, first 2,000, explained at 50k nodes (top-1 / 3 / 5) | 96.2 / 98.5 / 99.2%; held-out 2,001–4,000: 96.7 / 98.8 / 99.3% |
| Hard / endgame puzzles (top-1, dev / held-out) | 91.2 / 92.6%; 93.2 / 93.8% |
| Master games moves 9–40 (Stockfish loss in win%, ours vs masters; master's move in our top-1 / top-5) | January 2.63 vs 1.20, 45.3 / 78.2%; February 2.55 vs 1.83, 49.7 / 80.0% |
| Evaluation quality: line-end R² (how much of Stockfish's deep evaluation at our line ends the static evaluation explains) | 0.480 (Stockfish 11's static evaluation 0.491; the previous evaluation 0.227) |
| Explanations | 100% faithful (8,537 / 8,537 lines on 1,000 puzzles): every main line ends in a position whose named terms add up to the score (draws by repetition, stalemate or bare kings, and a piece given up at the line's end, are named as such) |

## Where the engine is weak (`docs/status.md`, section 4)

1. **Middlegame choices.** The middlegame is most of the remaining loss (set D 2.25 against 1.18 in endgames; 37 of the sweep's 53 blunders; against masters 2.6 vs their 1.2–1.8). Our losses of 5+ are half search errors (659) and half misjudged line ends (635; `loss_causes.py`, 2026-12-11). Twice the nodes gained 0.17 win% on set D (before the pruning of 2026-12-12).
2. **Search efficiency.** About 14x Stockfish 11's nodes per depth; at equal move quality on set A, about 6x Stockfish 11's nodes (17x before the rebuild). (Both measured before play mode's pruning of 2026-12-12, which gained about 0.15 win%, nearly a doubling of nodes.) The evaluation is ~1.4x slower per node than before.
3. **Explanations.** 190 parameters are listed term by term; the report doesn't yet group them into families ("king safety −1.8"). Salience rules aren't applied to the feature report. Most positions still have several moves within 5 win% ("several equal moves", 76.6%; Stockfish's own top two are that close in 79%), and the choice among them is fragile: scaling one term (knight mobility x0.67) flips 21.8% of chosen moves. The rebuild made the choice better, not more stable.
4. **Evaluation gaps:** no endgame scaling for drawish endings (opposite bishops, rook endings); `promotion_next` is hand-set outside the fit; forks, skewers, discovered attacks and overloaded defenders aren't named features.
5. **Leaving the book.** Moves 9–12 were as weak as before the book existed (not re-measured since the rebuild).

## Next steps

Read `docs/status.md` (where the engine stands, how changes are tested, what has been tried), then take the next item from `docs/todo.md` (the ordered backlog). Which named chess concepts the engine knows, with our puzzle accuracy per Lichess theme: `docs/chess-concepts.md` (dated: measured on the old candidate tree, before alpha-beta and the rebuilt evaluation; refreshing it is in `docs/todo.md`). Playing games against people and bots: `docs/plan-games.md`. Longer-term directions (minimal rule set, constrained engines, human perception model) and references (Schut et al. PNAS 2025, Flores Rios, ...): `docs/background.md`.
