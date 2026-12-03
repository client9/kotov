# Experiments

The current record: how changes are tested, the current understanding, and an index of
everything tried. Full details of every earlier experiment, and module design notes, are in
`docs/experiments-archive.md` (all measured on the old depth-3 tree; see its header).
Record every new experiment here, including negative results.

## 1. How changes are tested

**Keep rule** (choosing among variants on the same data overfits it):
1. Main test for play: the game-position benchmark (below), paired sign test
   z = (better - worse) / sqrt(better + worse) >= 2 on set A; set B confirms. A combined
   A + B test is allowed when fixed before B is run.
2. Puzzles 1-2,000: paired comparison (solved / lost), z >= 2 for puzzle-aimed changes;
   held-out puzzles 2,001-4,000 only after a change is accepted, never to choose.
3. Master games (Stockfish) are a regression guard; February 2024 confirms January.
4. Neutral changes are kept only when explanations need them, and the docs say so.

**Benchmarks**
- **Game positions** (`bench_positions.py`, `make bench-positions`): 1,000 fixed positions
  where our engine moved in its games against Stockfish (out of book; set A
  `data/positions/game_positions.json`, seed 1; set B `game_positions_b.json`, seed 2,
  disjoint). Our top move is judged by Stockfish 19 (1M nodes): loss = Stockfish's win%
  for its best move minus win% for ours. Deterministic, unlike game sweeps (the unchanged
  engine replayed a 60-game sweep 27.5 / 60 after 31.5). It detects known-worse engines
  (depth 2: z -3.8; material-only evaluation: z -4.3). `--set NAME=VALUE` switches a
  search.py constant for an A/B run; `--depth N`.
- **Puzzles** (`data/puzzles_bench.csv`, the first 5,000 of the Lichess sample, frozen):
  `make bench-dev` (1-500), `make bench-search` (1-2,000), `make bench-heldout`
  (2,001-4,000). `bench_search.py --save/--compare` gives the paired comparison.
- **Master games** (January 2024 broadcasts, classical, >= 2400): `make bench-masters`
  (master's move in our top 1/3/5), `make bench-stockfish` (Stockfish loss: ours, the
  master's, a random move). `--plies 0-23` = opening slice.
- **Candidate ranking yardstick** (`rank_data.py`, `rank_fit.py`, `move_features.py`):
  every root candidate of the game positions with our score, our line and Stockfish's
  win% (~7,900 candidates per set, ~15,000 pairs). Tests in a minute whether named
  features order candidates the way Stockfish does (pairs, "near" pairs within 15 win% of
  the best candidate, and the loss of the model's pick vs the search's, sign test).
- **Diagnostics:** `bigloss_report.py` (game-position losses >= 20: candidates, our line
  vs Stockfish at each step, the first wrong opponent reply, the line's end), 
  `blunder_report.py` (a match run's blunders), `bench_explain.py` (faithfulness: every
  main line ends in a position whose named terms add up to the score).
- Others: `bench_candidates.py`, `bench_structures.py`, `fit_weights.py` (`make fit`,
  `--only TERM`), game sweeps (`make bench-play`: a rating check only, too noisy to judge a
  change).

**Infrastructure**
- `make test` (~25 s, skips `slow`), `make test-all` (~1 min).
- Caches (`data/cache/`, git-ignored): `gencache.py` stores the generator's output per
  position (90% of search time), keyed by a hash of `candidates.py`, `features.py`,
  `positional.py`, `structures.py`, `fitted_weights.json` and the generator constants; don't
  edit those (or `search.py`) while a benchmark runs. Stockfish results are cached per
  (engine, nodes, FEN, move) with the hash cleared before each analysis, so reruns are
  reproducible and analyse only changed moves.
- PyPy (`make env-pypy`, `PY=.venv-pypy/bin/python`): same results, 1.2x with 10 workers.

## 2. Current understanding (2026-12-03)

**The old tree was lopsided.** With depth 3 and full generation at plies 1-2 only, every
line gave us two quiet moves (the candidate, our answer at ply 2) and the opponent one
(ply 1); ply 3 was captures only. Measured on the 2,000 game positions: in the 294 where
our pick is >= 5 win% worse than the best move on our own list, we over-prefer our pick by
16.6 win% on average. Split with Stockfish at the end of each line: the line not being best
play 10.0, the end position misjudged 6.6; in the 74 worst cases 25.2 vs 6.2. Of 89 picks
whose line was >= 10 too optimistic: Stockfish's refutation was searched but scored lower
than the reply we expected in 40; same first reply, error later in 19; generated but
outside the 5 replies searched in 16; not generated in 14. Data:
`data/cache/split_error.json`, `split_error2.json` (not in git).

**Symmetric tree: neutral for play, better for explanations.** Depth 4 with full
generation at plies 1-3 (each side two quiet moves, then captures until quiet;
`--depth 4 --set FULL_PLIES=3`): set A 71 better / 62 worse (z +0.8), loss 3.61 -> 3.48;
set B 72 / 65 (z +0.6), 3.55 -> 3.38; combined (fixed before B) 143 / 127, z +1.0, mean
loss -0.15 on both sets. ~4x the time. Worst new loss: a king move in a pawn race (71), a
line ending with us to move and standing pat. Decided: adopt it as the baseline, for the
explanations (keep rule 4); plan in `docs/plan-symmetric-search.md` (even depths only;
depth 6 as the check).

**What still holds from before (no search involved):**
- The static evaluation vs Stockfish on 863 quiet Lichess positions: median bias 0, mean
  |error| 179 cp, correlation 0.43. EVAL_SCALE (0.5) compresses win%: at +5 pawns our cp
  matches Stockfish's but reads 89% vs 98%, so every win% threshold (EQUAL_GAP 5) is about
  double on Stockfish's scale.
- Our candidate list is usually good enough: Stockfish's best move is generated in 68% of
  game positions, and the best move on our list loses ~1.2 win% on average vs our pick's
  3.6 (within 5 of Stockfish's best in 94%). The loss is in choosing, not generating.
- Positions where our pick loses 20+ (4% of positions) carry ~40% of the total loss.
- Named move features (pieces attacked, pinned pieces defended, king-zone squares covered,
  safe squares, ...) alone order 78% of near pairs the way Stockfish does.

**Old baselines (depth-3 tree, commit 06a944a)**, to be replaced by step 5 of the plan:
game positions A 3.61 (middlegame 4.78), B 3.55; puzzles 1-2,000 top-1/3/5 86.1% /
93.3% / 95.8%, held-out 85.8% / 92.7% / 94.5%; masters (moves 9-40) loss 4.4 vs masters'
1.2.

## 3. Tried before

All on the old depth-3 tree unless marked. "Re-test?" marks evaluation and search ideas
whose verdict may change on the symmetric tree. Details: `docs/experiments-archive.md`.

| idea | verdict (old tree) | re-test? |
|---|---|---|
| Positional evaluation (named terms, Texel-fitted) vs material only | kept: puzzles 78.2 -> 80.8% top-1 | |
| Root checks, check / mate-threat extensions, all checks at plies 1-2 | kept: puzzles 80.6 -> 86.1% | |
| Depth 4 with full generation to ply 2 only | worse on puzzles (79.3 vs 80.6%) | superseded by the symmetric tree |
| Deeper search of close calls (puzzles; later game positions: +2 plies, wider replies) | neutral both times | yes, as depth 6 |
| Reply width 5 -> 8 | puzzles z 1.3, masters Jan+Feb z 2.0; not kept | yes |
| Endgame terms (material lead, king race, unstoppable passers) | neutral; kept for explanations | |
| Full weight refit with the endgame terms | worse in play (scale fell, terms doubled) | |
| Fitting endgame terms on endgame positions | neutral, reverted | |
| Structure-specific terms (IQP, hanging pawns, plan squares) | removed: no change | |
| Raising the positional-suggestion cap; targeted piece routes | no gain: choosing, not generating | |
| Castling always a candidate | kept: masters loss 4.7 -> 4.6 | |
| Opening book (master games, moves 1-12) | kept: opening loss 3.0 -> 1.5 (z 11.8) | |
| Pawn-structure plans as candidates | neutral; kept for explanations | |
| `king_stuck_centre` (d/e files) | neutral; kept for explanations | yes |
| Repetition of a game position = draw | kept (game bug fix) | |
| Opponent's threat at the root (`find_threat`), threat-ordered replies | kept: neutral, fixes game blunders | |
| Trapped pieces, discovered/double check labels | kept, description only | |
| Double-attack term (plain and checked) | removed: games looked worse (within sweep noise); game positions z +1.3 | yes |
| King-attack term | removed: game positions z -0.9 | yes |
| Halved weights; textbook weights | neutral (weights not the lever) | yes |
| Queen-raid extension | rejected: pooled z +1.1 | maybe |
| Hunted-queen term | pooled z +3.0, dropped by decision (patch for one symptom) | if the symptom remains |
| Stand-pat escapes (`STAND_PAT_ESCAPES`) | neutral, switched off | yes |
| Candidate ranking fitted to Stockfish (linear, and gradient-boosted trees) | no gain over the search's own ranking (z +0.1 to +2.1, inconsistent) | yes, the end-of-line features came from lopsided lines |
| Deepening the top 3 candidates (`DEEPEN`) | neutral (z 0.0 to +0.9) | superseded by the symmetric tree |
| **Symmetric tree, depth 4 (full generation plies 1-3)** | **neutral for play (z +1.0 on 2,000); adopted for explanations** | the new baseline |
