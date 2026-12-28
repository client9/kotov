# human-chess

An explainable, "human-shaped" chess engine. The goal is **not** to beat Stockfish. The goal is an engine whose reasoning a person can read: it summarizes a position in chess terms, says why one move is better than another, and by how much (a real difference or noise).

This file holds what every session needs. Details, measurements and history are in `docs/status.md`; the ordered backlog is `docs/todo.md`. Keep history out of this file.

## Vision

Modeled on a simplified account of how strong humans play (Schut et al., PNAS 2025):

1. **Extract the important features:** threats (what does the opponent want to do next?), opportunities, and lasting features (structure, king safety, piece activity).
2. **Generate a few candidate moves** from those features, plus forcing moves.
3. **Calculate** the replies, and look at the features again.

The engine chooses its move with a full alpha-beta search and explains it afterwards: the chosen move and the generator's top candidates are searched exactly, and their main lines are compared by named features. The requirement (decided with the user): the chosen move and the rejected ones are explainable, even after the fact; the whole tree need not be shown.

For any position it reports a summary, the candidates as **win probability**, whether the choice is **stable** across depths, a **classification** (only move / best of several good moves / several equal moves), and the **feature differences** between the lines.

## Design principles

- **Every evaluation term is human-readable.** No neural networks. Every score is built from named chess concepts, and an explained line's terms must add up to its score.
- **Separate data from presentation.** The search (`search::analyze`), the position summary (`features::analyze`) and the explanations return data; the JSON responses and the text report present it.
- **Compute perception directly.** Attacks, defenders, pins and exchanges are computed exactly, not approximated by patterns.
- **Salience matters as much as features.** Report what differs between the sides, what is urgent, what a move can change, and what moves the evaluation most. (Not yet applied to the feature report.)
- **Frame features from the side to move:** the same fact is an opportunity for one side and a problem for the other. Being in check overrides everything else.
- **Book knowledge where humans use it.** The opening book comes from master games; the search still checks every book move.

## Setup

- `make env` creates `.venv` (Homebrew Python 3.15; the system python3 is too old). Run Python as `.venv/bin/python`.
- `make rust` builds the engine (`cargo` from rustup). The make targets rebuild it when a source or bundled data file changed, and `rust_client.py` refuses a stale build.
- `make test` runs everything: `make test-rust` (engine) and `pytest` (Python tools).
- Benchmark positions, puzzles, the book and opening names are in git. Other data is downloaded (`make puzzles`, `evals`, `broadcast`, `broadcast-feb`, `games`) and git-ignored, as are `data/cache/` and `data/played/`. In `data/cache/`, `stockfish.sqlite` and `labels.sqlite` hold days of Stockfish's work: never delete them.

## Architecture

The engine is Rust (`rust-engine/`, chess rules from shakmaty). Python tools drive it only through `rust_client.py`. Each Python file's docstring says what it does and how to run it.

- **Search** (`src/search/alphabeta.rs`): alpha-beta over every legal move within `AB_NODES`. It has two modes, which can choose different moves (decided by the user):
  - **Play mode** (UCI default, `Explain=false`; `--set PLAY_MODE=True` in benchmarks; `Options::play_mode` is its one definition): all the time goes to the decision, with more pruning.
  - **Explained mode** (reports, puzzles): a threat search, the decision, then the top alternatives searched again for exact scores and lines.
  - `src/search.rs` also holds the old candidate tree (`--set ALPHABETA=False`), kept for its fixtures. `--depth` affects only that tree.
- **Evaluation** (`src/positional.rs`, weights in `fitted_weights.json`): 52 named terms with 190 parameters, grouped in families (`positional::Family`) and fitted jointly to Stockfish 19 (`make fit`).
- **Other modules:** `features.rs` (position summary), `candidates.rs` (move generator), `explain.rs` and `report.rs` (explanations and text report), `tactics.rs` (exchanges), `structures.rs` (pawn structures and plans), `book.rs`, `openings.rs`.
- **Binaries:** `human-chess-analyze` (one JSON request per line, one JSON response; `./human-chess-report` is its text report) and `human-chess-uci` (`./human-chess-uci`).
- **Settings:** `--set NAME=VALUE` changes a search switch (`rust_client.switches()` lists them; add one there for a new experiment); `--set TERM_<key>=factor` scales an evaluation term. `HUMAN_CHESS_WEIGHTS=path` uses another weights file and `HUMAN_CHESS_ENGINE=path` another build, both without a rebuild.

## Testing a change

- Engine tests go in `rust-engine/` (a module's `tests` for private parts, otherwise `rust-engine/tests/`); Python tests cover only the tools.
- Golden fixtures pin the engine's exact output. After a deliberate change, `UPDATE_FIXTURES=1 cargo test --release --manifest-path rust-engine/Cargo.toml` rewrites them; review the diff.
- Set up test positions as move sequences where possible (`Game::from_san_moves`, `rust_client.board_from_moves`), not hand-written FENs. Assert on `square`/`uci` fields, not display labels.
- **Start with the scorecard:** `scorecard.py run --old data/cache/engines/kotov-<commit>` compares a build of `main` with the current one on everything at equal time (about 18 minutes; `--confirm` adds set F).
- Never rebuild the engine while a benchmark runs: later steps would load the new binary.
- Other benchmarks, exact commands and baseline files: `docs/status.md`, sections 2, 3 and 7.

### Rule for keeping a change

1. **Play decides.** The paired mean loss on game positions, judged by Stockfish 19 at equal time, must improve with t ≥ 2 on set D (development), then in one run on set F (confirmation). It needs at least 200 changed moves.
2. **Vetoes:** clearly more moves losing 20+ win%, a clearly worse game phase (t ≤ −2), or an explained line that doesn't add up.
3. **Everything else is diagnosis.** Don't keep a change because one of many measures improved.
4. **A new evaluation term must improve play.** Better explanations alone don't keep it: a term that doesn't improve the choice of move is noise (decided by the user, 2026-12-28).
5. **Held-out sets (set F, held-out puzzles) are used once,** after a change is accepted, never to choose between variants. Choose between evaluation fits with the offline tests (`eval_checks.py`, `fit_eval.py`).
6. **For changes to explained mode,** the puzzles: sign test z ≥ 2 on the first 2,000 (`make bench-search`), then the held-out 2,001–4,000.
7. **Never test by agreement with Stockfish's move or move order** (decided by the user): a different move isn't wrong in itself. Judge the loss of the move we play.

Self-play gains are only a screen: they have misled us. How to judge search changes that set F can't resolve is open (`docs/todo.md`, item 3). After an evaluation change, check won endings by hand, since the benchmarks can't see a won position played badly.

Record every experiment, including failures, in `docs/status.md` ("Log since 2026-12-11"). When a change is kept, update the baseline there (section 2) and the numbers below.

## Current results

| measure | result |
|---|---|
| Rating at 120 s + 1 s (Stockfish's `UCI_Elo` scale, not a human rating) | 2877 (95% 2845 .. 2909) |
| Nodes per move at which another engine is even with our ~2.2M, same clock | Stockfish 11: 44,000; Clockwork: 65,000; Stockfish 19: 3,400 |
| Mean loss per move, play mode at 144k nodes, sets D / F | 1.69 / 1.69 win% |
| Set D by phase: middlegame / late middlegame / endgame | 2.04 / 1.44 / 1.13 |
| Puzzles solved, first 2,000 / held-out | 96.5 / 96.9% |
| Share of Stockfish's deep evaluation our static one explains at line ends (R²) | 0.480 (Stockfish 11: 0.491) |
| Explained lines whose terms add up to the score | 100% |

## Where the engine is weak

1. **Search efficiency.** Stockfish 11 needs about 50x fewer nodes to match us, and the gap grows with time.
2. **Middlegame choices.** The middlegame is most of our loss. Our large losses are about half search errors and half misjudged positions.
3. **Fragile choices.** In about three quarters of positions several moves are within 5 win%, and a small weight change flips about a fifth of our moves.
4. **Endgames:** drawish endings (opposite bishops, rook endings) aren't scaled down.
5. **Unnamed tactics:** forks, skewers, discovered attacks and overloaded defenders aren't named features.

## Other documents

`docs/chess-concepts.md` (which concepts the engine knows; its measurements are dated), `docs/plan-games.md` (playing people and bots), `docs/background.md` (longer-term ideas and references).
