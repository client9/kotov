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
- **Separate data from presentation.** `analyze()` returns a plain dict; `report()` turns it into text. New layers (summary, candidates, explanations) consume the dict.
- **Compute perception directly.** Attacks, defenders, pins and exchanges are cheap for a computer, so compute them exactly rather than approximating with patterns. Knowledge-heavy concepts (plans for a pawn structure) will need explicit encoding later. A pawn-structure classifier with a table of plans is the intended route (see Flores Rios, *Chess Structures*).
- **Salience matters as much as features.** Most features are irrelevant in a given position. Intended ranking rules:
  1. *Imbalance*: report a feature only when the sides differ on it.
  2. *Urgency first*: alarm features (checks, hanging pieces, pins, threats) dominate when they fire.
  3. *Actionability*: a feature matters if some move can change it.
  4. *Sensitivity*: rank features by how much the evaluation would move if they changed.
  5. *Features suggest moves*: each feature has a small move generator (weak square → knight routes; open file → rook moves). Candidates = top features' suggestions + forcing moves.
- **Frame features from the side to move.** The same fact is an *opportunity* for one side and a *problem* for the other.
- **Check overrides everything.** If the side to move is in check, other features are secondary.
- **Book knowledge where humans use it.** Opening theory comes from real master games (`book.py`), offered as candidates with frequencies; the search still checks every book move.

## Setup and workflow

- `make env` creates `.venv` (python-chess, pytest, numpy; numpy only for `fit_weights.py`). Run code with `.venv/bin/python`. Optional PyPy: `make env-pypy`, then `PY=.venv-pypy/bin/python` on any target.
- Data in git (not reproducible, or needed by the engine and tests): `data/positions/` (the game-position benchmark sets), `data/puzzles_bench.csv` (the benchmark puzzles, first 5,000 of the sample, frozen: Lichess regenerates its puzzle file monthly), `data/book/book.json`, `data/openings/`. Downloaded and git-ignored, rebuilt by make: `make puzzles` (full 300k sample, for theme searches), `make evals` (Stockfish evaluations for fitting), `make broadcast` / `make broadcast-feb` (master test games, January / February 2024), `make games`, `make openings`, `make book` (12 months of master games → `data/book/book.json`). `data/cache/` (results, generator and Stockfish caches) and `data/played/` (our games) are git-ignored; `data/cache/stockfish.sqlite` saves hours of Stockfish time, worth a backup.
- **Play:** `make play` (us vs Stockfish 1320), `make bench-play` (the phase 2 sweep: 20 games per level vs Stockfish 1320/1600/2000, ~35 min), or `python play.py --white human --black us`; `--depth`, `--book-choice weighted`, `--moves "e4 c5"`, `--fen`. A GUI loads `./human-chess-uci` as the engine. Read a game: `python export.py data/played/<game>.pgn` writes `<game>.html`. Diagnose a run's blunders: `make blunder-report RUN=data/played/<run>` writes `<run>/blunders/index.html`.
- **Tests:** `make test` (~25 s, skips tests marked `slow`), `make test-all` (~1 min).
- **Benchmarks** (how changes are tested, current understanding and an index of everything tried: `docs/experiments.md`; full details of earlier experiments: `docs/experiments-archive.md`):
  - Puzzles, the primary benchmark: `make bench-dev` (first 500; `COMPARE=1` compares with the last run), `make bench-search` (first 2,000), `make bench-heldout` (2,001–4,000, see the rule below). `bench_search.py --save/--compare` gives the paired comparison: puzzles newly solved / lost and the sign test z.
  - Master games (January 2024 broadcasts, classical, ≥ 2400): `make bench-masters` (does our move match the master's?) and `make bench-stockfish` (Stockfish 19 judges our move, the master's and a random one; needs `stockfish` on PATH). `--plies 0-23` = opening slice (moves 1–12; default moves 9–40); `--no-book` turns the book off.
  - **Game positions** (`make bench-positions`, ~10 min; `bench_positions.py`): 1,000 fixed positions where our engine moved in its games against Stockfish (out of book, from six sweeps; `data/positions/game_positions.json`), re-searched and judged by Stockfish, paired with `--compare` (sign test on positions whose loss changed by > 2 win%). Deterministic, unlike sweeps: the unchanged engine replayed a 60-game sweep 27.5 / 60 after 31.5, so sweeps are a rating check, not a keep test. Baseline (commit 06a944a): mean loss 3.61 (middlegame 4.78), 98 moves losing 10+, 26 losing 30+. A second, disjoint set (`game_positions_b.json`, `--positions`) confirms a change: baseline 3.55, 104 / 16. `--set NAME=VALUE` switches a search.py constant for an A/B run.
  - Others: `bench_candidates.py`, `bench_explain.py` (explanations match the score), `bench_structures.py` (structure classifier), `make fit` (`fit_weights.py`: Texel fit of the weights, `--only TERM...` to fit new terms without rescaling the rest).
- **Caches** (`data/cache/`, git-ignored): `gencache.py` stores the candidate generator's output per position (90% of search time), keyed by a hash of the code and weights it depends on, so edits start a fresh cache. A search-only change reruns 2,000 puzzles in ~2 min; a change to features/evaluation/weights runs cold (~15 min). Stockfish results are cached per (engine, nodes, FEN, move), so reruns analyse only changed moves.
- **Rule for keeping a change** (choosing among variants on the same puzzles overfits them):
  1. Paired comparison on the first 2,000 puzzles: sign test z = (solved − lost) / √(solved + lost) ≥ 2. Below 2 is noise.
  2. Then it must hold on the held-out puzzles 2,001–4,000. Look at the held-out set only after a change is accepted, never to choose between variants.
  3. Master games (Stockfish) are a regression guard before commits; a second month (February 2024) confirms changes measured on January.
  For changes aimed at play, the game-position benchmark is the main test: the same sign test, z ≥ 2. Sweeps only as an occasional rating check.
  4. Neutral changes are kept only when explanations need them, and the docs say so.
- Keep new examples as move sequences in `EXAMPLES` (easier to verify than hand-written FENs). Test assertions use `square`/`uci` fields, not display labels.
- Record every experiment (including negative results) in `docs/experiments.md`.

## Architecture

| module | role |
|---|---|
| `features.py` | Tactical perception: attack map, hanging pieces, trapped pieces (en prise, no safe square), double attacks (two pieces en prise at once; description only, a double-attack evaluation term was worse in games), SEE on real legal moves, king safety, mate-in-1 threats (opponent's view via null move), material. Piece values P 100, N 320, B 330, R 500, Q 900. |
| `positional.py` | Positional terms (pawn structure, mobility, rooks, outposts, king safety, king stuck in the centre (neutral on benchmarks; kept for explanations), bad bishop, endgame terms) and the evaluation: material + Σ term × weight, blended middlegame/endgame by game phase (24 = all pieces, 0 = kings and pawns). Every score decomposes exactly into named terms. Weights: `fitted_weights.json` from `fit_weights.py`. |
| `candidates.py` | Candidate moves, generated by reason only (mates, checks (discovered and double checks named), captures, promotions, threats, threat answers, castling, up to 3 positional suggestions, plan moves); ranked by a one-reply safety check. |
| `search.py` | Shallow selective search over candidates (depth 3; full generation at plies 1–2, forcing moves after, all checks, check / mate-threat extensions, null-move "pass", quiescence, repetition of a game position = draw). Before searching it reads the opponent's threat (their best move if we passed, `find_threat`), tries it first against every candidate, and marks candidates "stops threat X" / "allows X". Outputs win %, stability across depths, classification (only move / best of several good / several equal) and the opening-book decision. |
| `structures.py` | Pawn-structure classifier (15 named structures, readable rule table) and plans per structure (after Flores Rios). Plans suggest moves; the search decides. |
| `openings.py` | Opening names (Lichess table, 3,865 lines), by position, so transpositions are named correctly. |
| `book.py` | Opening book from 31,230 master games (moves 1–12); book moves join the root candidates, played if the search finds them within 10 win% of its best. |
| `explain.py` | Explanations: opening, structure and plans, book moves, then why the best move beats the alternatives, by feature differences at the end of each main line. |
| `play.py` | Full games (our engine, Stockfish at a set Elo or skill, any UCI engine, or a human) written as PGN with our reasoning as comments and the next candidates' lines as variations; a referee Stockfish adds `[%eval]` and adjudicates. Games go to `data/played/`. |
| `export.py` | A played game's PGN → one self-contained HTML viewer (board per move, our reasoning split into verdict / reasons / expected line / feature differences / alternatives, referee eval graph with each side's mistakes marked). `python export.py <game>.pgn`. |
| `uci.py` | UCI front end (`./human-chess-uci` for GUIs and lichess-bot): search in a worker thread, `stop` returns the last completed depth, simple clock-based depth choice, the move's reasoning as `info string`. |
| `blunder_report.py` | A match run's blunders (loss ≥ 30) → one HTML page: each diagnosed with Stockfish and the current engine, sorted by cause (threat on the board / refutation not searched / best move not generated / misjudged), with a game viewer per game. `make blunder-report RUN=data/played/<run>` (~2 min). |
| `bigloss_report.py` | The game-position benchmark's big losses (≥ 20) → one HTML page: our candidates' win% beside Stockfish's loss, our expected line with our score and Stockfish's at each step, the first opponent reply our line got wrong (its generator rank, searched or not), and the end of our line (terms, en prise, trapped, checks). `python bigloss_report.py data/cache/pos_<x>.json`. |
| `gencache.py`, `bench_*.py`, `fit_weights.py` | Cache, benchmarks and weight fitting. |

Language: staying in Python for now; the reasons and when to revisit a Rust port are in `docs/plan-games.md`.

Run any module on a position: `python <module>.py "<FEN>"` (`openings.py` / `book.py` also take moves: `"e4 e6 d4"`).

## Current results

**These results and the weaknesses below were measured on the old depth-3 tree** (the opponent got one quiet move per line, we got two). They are being replaced by the symmetric tree (`docs/plan-symmetric-search.md`); until step 5 of that plan is done, treat conclusions about the evaluation and depth as unconfirmed.

| benchmark | result |
|---|---|
| Puzzles, first 2,000 (top-1 / top-3 / top-5) | 86.1% / 93.3% / 95.8% (from 51% top-1 for the candidate order alone) |
| Puzzles, held-out 2,001–4,000 | 85.8% / 92.7% / 94.5% |
| Puzzles by type (top-1) | mate puzzles 100%; non-mate middlegame/opening 84.4%; non-mate endgame 74.8% (56% at rating 2000+) |
| Master games moves 9–40: master's move in our top-1 / top-5 | 37.3% / 67.2% |
| Master games moves 9–40, Stockfish loss (win%): ours vs masters | mean 4.4 vs 1.2; our move loses ≥ 20 in 5.7% vs 1.0% |
| Master games moves 1–12, with book | loss 1.5 (masters 0.3), master's move = ours 52% (without book: 3.0, 22%); February confirms (1.9, 44%) |
| Games vs Stockfish (0.2 s/move, 20 games per level) | 1320: 90%; **1600: 52.5% (≈ equal)**; 2000: 15% (second sweep; first: 97.5 / 52.5 / 2.5%). Our middlegame moves lose 3.8 win% on average; 27 of 32 blunders were classified "several equal moves". In blunder positions our candidate ranking barely agrees with Stockfish's (the refutation is usually searched; the position after it is misjudged: see `docs/experiments-archive.md`) |
| Explanations | 100% faithful: every main line ends in a position whose named terms add up to the score |

## Where the engine is weak (see `docs/experiments-archive.md` for the diagnoses)

1. **Endgames.** Non-mate endgame puzzles trail the rest by 10 points at top-1, 18 points at rating 2000+. Near-ties (solution within 5 win% of our move) are mostly endgames and trades into won endings: the end-of-line evaluation misjudges them. Endgame terms (material lead, king race in pawn endings, rule of the square) improved calibration but not play; search-side fixes only reshuffled near-ties.
2. **Quiet middlegame moves.** In master games our moves lose ~4× more than the masters'. The bottleneck is choosing among quiet moves, not generating them (raising the number of positional candidates didn't help); about a quarter of master moves aren't generated (prophylaxis, multi-move plans).
3. **Depth.** Depth 3 with extensions; depth 4 was worse (the extra ply mostly gives the opponent a last move in this lopsided tree). Long quiet lines (king walks, pawn races) are beyond reach.
4. **Leaving the book.** The opening is good while the book lasts (moves 1–6); moves 9–12 are as weak as before.
5. **Perception gaps:** only mate-in-1 is scored as a threat (a double-attack term was tried: worse in games); forks, skewers, discovered attacks and overloaded defenders aren't named features (trapped pieces are named, description only: `features.trapped`); salience rules aren't applied to the feature report; the waiting side's threats aren't computed when in check.
6. **Games:** about Stockfish's 1600 setting. Most game-losing mistakes are middlegame moves the engine called "several equal moves" (`make bench-play`; `docs/experiments-archive.md`).

## Next steps

The working backlog (ordered, open items only) is `docs/todo.md`. Which named chess concepts the engine knows, with our puzzle accuracy per Lichess theme: `docs/chess-concepts.md`.


1. **Play games**: plan in `docs/plan-games.md` (game driver + UCI interface done; games against Stockfish at set Elo levels for a rating and a per-phase loss profile; export to Lichess / chess.com / a web page; optional Lichess bot).
2. Endgame judgement at the end of lines (the near-tie gap), tested on endgame puzzles with the keep rule above.
3. Choosing among quiet moves in the middlegame.

## Possible future directions (not current work)

- **Port to Rust with `shakmaty`** (same author as python-chess) once feature definitions settle, for speed.
- **Minimal rule set** (separate project, on hold): distill a strong engine into the smallest readable rule set and measure strength against rule count. Do the discovered rules match textbook principles?
- **Constrained engines**: best play under a fixed budget of nodes, time, code size or energy.
- **Human perception model**: test on Lichess game data whether humans miss certain move geometries (long diagonals, backward moves) more often. If so, a human-like bot needs a "probability of noticing" each move.

## References

- Schut, Tomašev, McGrath, Hassabis, Paquet, Kim. "Bridging the human–AI knowledge gap through concept discovery and transfer in AlphaZero." *PNAS* 122(13), 2025. doi:10.1073/pnas.2406675122 (preprint arXiv:2310.16410).
- McGrath et al. "Acquisition of chess knowledge in AlphaZero." *PNAS*, 2022.
- Chase & Simon, "Perception in Chess," 1973; de Groot, *Thought and Choice in Chess*; Gobet & Simon, template theory, 1996; Bilalić et al. on the Einstellung effect, 2008.
- Flores Rios, *Chess Structures: A Grandmaster Guide*.
- Chess Programming Wiki: https://www.chessprogramming.org (SEE, evaluation, search).
