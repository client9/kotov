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
3. Master games (Stockfish): occasional, not per change (since 2026-12-04). Run at
   milestones (a depth or evaluation overhaul, before a large commit) or when sets A and
   B disagree. Kept for human-likeness (master's move in our top 5), as an outside sample
   (sets A and B come from our own games) and for leaving the book (moves 1-12).
   February 2024 confirms January.
4. Neutral changes are kept only when explanations need them, and the docs say so.

**Benchmarks**
- **Game positions** (`bench_positions.py`, `make bench-positions`; baselines `pos_ab.json` /
  `posb_ab.json` since 2026-12-07): 1,000 fixed positions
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
- **Master games** (occasional, rule 3; January 2024 broadcasts, classical, >= 2400): `make bench-masters`
  (master's move in our top 1/3/5), `make bench-stockfish` (Stockfish loss: ours, the
  master's, a random move). `--plies 0-23` = opening slice.
- **Candidate ranking yardstick** (`rank_data.py`, `rank_fit.py`, `move_features.py`):
  every root candidate of the game positions with our score, our line and Stockfish's
  win% (~7,900 candidates per set, ~15,000 pairs). Tests in a minute whether named
  features order candidates the way Stockfish does (pairs, "near" pairs within 15 win% of
  the best candidate, and the loss of the model's pick vs the search's, sign test).
- **Diagnostics:** `miss_report.py` (since 2026-12-06; replaces `bigloss_report.py` and
  `puzzle_report.py`): `positions` (game-position losses >= 20) or `puzzles` (puzzle misses),
  one diagnosis for both: the cause (our move also good / good move searched / cut from the
  root / not generated), which side of the comparison is wrong, our line and the good
  move's line vs Stockfish at each step, the first missed opponent reply, each line's end;
  IDs: puzzle IDs, game positions as set + index (`A-0123`), 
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

**Symmetric tree implemented (2026-12-03, plan steps 1-4).** `search.py`: full generation
(top 5 + checks + threat move + pass) at every ply of the main search, then quiescence;
`FULL_PLIES` and the forcing-only stage are gone (dropped, not kept for extension plies:
extensions shift the full-generation window, so with full generation to depth - 1 the
forcing-only stage was already unreachable, extended plies included). `DEFAULT_DEPTH` 4.
The iterative search runs over depths of the target's parity (4 -> 2, 4; 3 -> 1, 3), and
"stable" compares d with d - 2; results carry `depths`. Check: the first 100 set-A
positions give identical rows (move, loss, classification) to the old code with
`--depth 4 --set FULL_PLIES=3`. UCI clock: falls back from 4 to 2 (two plies, never odd;
the old second step is gone), Depth option 1-6, assumed time per move 6 s (uncached depth 4:
1.4-14 s on six game positions, depth 2: 0.2-1.1 s). `bench_play.py` / `bench_games.py`
default to `DEFAULT_DEPTH` (were 3). `bigloss_report.py`: a missed reply past the nominal
depth is judged against quiescence (captures), not forcing moves. Tests changed (3):
`test_best_by_depth_recorded` (depths 2, 4 and 1, 3); `test_check_extension_sees_past_a_spite_check`
now at depth 2 (at depth 4 Qg5 is found even without extensions: the extra ply covers the
spite check); `test_explanation_counter_capture` checks Nxd5's score (+320), not the line
(White's reply is a material tie, Bxd8 Nxe3 vs Qc1 Qc7; depth 4 picks the second). Test
time: `make test` 25 -> 72 s, `make test-all` ~1 -> 4.5 min.

**New baselines, depth 4 (plan step 5; saved in `data/cache/`, old depth-3 files in
`data/cache/old/`).** Paired against the last depth-3 runs of the same engine:
- Game positions A (`pos_d4.json`, 70 min cold): loss 3.48 (middlegame 4.55, late 1.98,
  endgame 2.31; >= 10: 94, >= 20: 44, >= 30: 22). vs `pos_head` (3.61): 258 changed,
  71 better / 62 worse, z +0.8. Reproduces the experiment (`pos_sym4`: 1 move changed,
  no loss change).
- Game positions B (`posb_d4.json`, 62 min): 3.38 (middlegame 4.43, late 2.24, endgame
  1.88; 92 / 40 / 15). vs `posb_head` (3.55): 255 changed, 72 / 65, z +0.6. Reproduces
  `posb_sym4` (1 move changed).
- Puzzles 1-2,000 (`search_d4.json`, 2.4 h cold): top-1/3/5 87.5% / 94.4% / 95.9%
  (candidate order 47.0 / 69.7 / 83.1, unchanged). Paired vs the depth-3 run of the same
  generator (`old/speed_2000.json`: 86.1 / 93.7 / 95.9): top-1 65 solved / 38 lost,
  **z +2.7**; top-5 8 / 8. (CLAUDE.md's 93.3 / 95.8 at top-3/5 was an older generator,
  `book_2000`.) By type: mate 99.8%, endgame theme 83.2%, rating 2000-2499 72.1%,
  2500+ 47.1%. "several equal moves" 359 puzzles at 49.0% top-1; "only move" 99.2%.
- Held-out puzzles 2,001-4,000 (`heldout_d4.json`, 2.2 h): 87.9% / 94.0% / 95.3% (endgame
  theme 84.2%). Paired vs `old/heldout_results.json` (85.8 / 92.7 / 94.5; Nov 30, an older
  engine, so this also includes later changes): top-1 80 / 38, z +3.9; top-5 21 / 4, z +3.4.
- Masters, moves 9-40 (Stockfish, `sf_jan_d4.json`, `sf_feb_d4.json`): January our loss
  3.9 (masters 1.2), >= 20 in 5.7%; February 4.2 (masters 1.8), 5.5%. Paired vs the depth-3
  runs of the same generator (`old/sf_tord`, `old/feb_tord`, Dec 2): January 4.24 -> 3.90,
  47 better / 35 worse, z +1.3; February 4.77 -> 4.20, 64 / 37, z +2.7. Master's move in
  our top-1/3/5 (`bench_games.py`): January 40.2 / 61.0 / 68.3%, February 42.0 / 65.0 /
  73.0% (generated 69.3 / 74.3%). Old: 37.3 / - / 67.2% (January).
- Masters, moves 1-12 with book (`--plies 0-23`): January loss 1.6 (masters 0.3), our move =
  master's 52.0%; February 1.7 (0.5), 46.0%. vs `old/opening_after` / `old/feb_after`
  (Dec 1, older engine): 1.55 -> 1.62 (26 / 28, z -0.3), 1.92 -> 1.66 (30 / 27, z +0.4).
- Explanations (`bench_explain.py`, 1,000 puzzles): 8,341 of 8,349 main lines faithful
  (99.9%; depth 3: 100%). The 8 exceptions all score 0 and end in checks that repeat a
  position from the game before the root (`REPETITION_DRAW`; checked on 000jr: Qd5+ Kf8
  Qf5+ returns to the position before the puzzle). The search is right; `explain.py` has
  no "repetition (draw)" feature to name it. The deeper tree reaches such perpetuals more.
  Theme agreement: mate 100%, material 94%. Tie-breaking: 15 ties, context picks the
  solution alone in 0.

**Draws named in explanations (`explain.py`).** New scored feature `draw` (repetition of a
game position, stalemate, insufficient material), set only when the search scored the line
0 (quiescence checks none of these rules and evaluates such positions normally); a drawn
line zeroes every other term, and its impact in comparisons is the score it replaces.
Faithfulness 8,341 -> 8,349 of 8,349 (100%); the 8th case was king against king (00XCT).
Tests: `test_repetition_of_a_game_position_is_a_draw_feature`,
`test_draw_by_insufficient_material`, `test_explanation_names_the_repetition_draw` (slow).
Side note: quiescence scores a stalemate or a bare-kings position by the evaluation, not as
a draw (a search fix to test separately).

**Reply width 5 -> 8 at depth 4 (neutral).** `--set REPLY_WIDTH=8` (needed a fix:
`Searcher` read REPLY_WIDTH at import, so the override never reached it; now read at
construction, same results at the default). Set A (`pos_w8.json`): 87 moves changed,
29 better / 19 worse, z +1.4, loss 3.48 -> 3.40 (middlegame 4.55 -> 4.43). Set B
(`posb_w8.json`): 72 changed, 26 / 20, z +0.9, 3.38 -> 3.35. Combined (fixed before
either ran): 159 changed, 55 / 39, **z +1.7**, 3.43 -> 3.38. Below the bar; the user
decides. The big-loss case it was aimed at (Qxb2, refutation Qe3 ranked 7th) still loses
43 with Qe3 searched: scored wrongly, not unseen.

**Python 3.9 -> 3.15 (Homebrew; `make env`).** Same results: the first 100 set-A
positions give identical rows. Uncached depth 4 on six game positions 38.5 -> 24.2 s
(1.6x); `make test` 72 -> 52 s.

**Stand-pat escapes re-tested on depth 4 (neutral by the bar).** `--set
STAND_PAT_ESCAPES=True` vs `pos_d4` / `posb_d4`; set B regardless of A; combined A + B
z >= 2 passes (fixed before either ran). Aimed at lines that end with a piece pinned or
attacked (big loss h5, 43: Rb7 pins the queen at the last ply and Black stands pat).
Set A (`pos_esc_d4.json`): 175 changed, 57 better / 41 worse, z +1.6, loss 3.48 -> 3.24
(middlegame 4.55 -> 4.23; >= 20: 44 -> 38). Set B (`posb_esc_d4.json`): 193 changed,
57 / 54, z +0.3, 3.38 -> 3.31. Combined: 368 changed, 114 / 95, **z +1.3**, 3.43 -> 3.28
(-0.15). Fixes three of the big losses the user picked from the report: h5 43 -> 0 (Rg2+),
Qh6 38 -> 0 (Qf6), Qxb2 43 -> 8 (Bb7); new big losses include e3g5 (42), Qxc4 (51),
f4e3 (34). Runs took 5-7 min per set (warm generator cache, Python 3.15).
**Switched on (user, 2026-12-03), for explanations (keep rule 4):** a line no longer ends
with a pinned or attacked piece scored as safe. New baseline (`*_d4e.json`), vs step 5:
game positions A 3.24 / B 3.31 (identical to the `--set` runs); puzzles 1-2,000 87.4% /
94.2% / 96.1% (top-1 15 / 16, z -0.2; top-5 4 / 0, z +2.0); held-out 88.1% / 94.0% / 95.3%
(13 / 9, z +0.9); masters January 3.8 (>= 20 in 5.2%), February 4.2 (5.3%).
Explanations first fell to 97.8% faithful (8,163 / 8,349): a piece given up at the line's
end (stand_pat: static - SEE loss) is in the score but no move shows it. Fixed in
`explain.py`: scored feature `en_prise_end` (the side to move's largest en prise loss,
from `search.en_prise_losses`, factored out of `stand_pat` with identical results: set A
0 rows changed), set when the score shows the search counted it. Back to 100% (8,349).
Reads e.g. "vs Bf1 (11%): mainly piece left en prise at the line's end, counted as lost
(Bxg4: +0; Bf1: -500)". Test: `test_piece_given_up_at_the_line_end_is_named`.

Summary of step 5: on every benchmark depth 4 is at least as good as depth 3, and better
where the test has power: puzzles z +2.7 (first 2,000), held-out z +3.9 (older baseline),
February masters z +2.7, January z +1.3; game positions neutral (z +0.8, +0.6; combined
+1.0). The cost is ~4x time per move.

**Big losses on depth 4 (plan step 7, first part).** `bigloss_report.py` on `pos_d4.json`
(`pos_d4_bigloss.html/.json`; published as the artifact "Big Losses, depth 4"). 44 positions
losing >= 20 (depth 3: 43). Good move searched 31 / no good candidate 13 (depth 3: 30 / 13);
end misjudged 29 / line wrong 15 (27 / 16). First missed opponent reply (>= 10 win%) in 29
(26): searched 12, not searched 17, not generated 7 (16 / 10 / 6). Reading: the extra
opponent ply mostly moves the miss from "searched, scored too low" to "generated but outside
the 5 replies"; reply width is the obvious re-test on this tree. (Fixed on the way:
`blunder_report.py` used a backslash inside an f-string expression, valid only on Python
3.12+; the venv was 3.9.)

**Where the moves that change come from (2026-12-04, analysis of saved runs, no new
search).** Question: are game-position results noisy because small scoring changes flip
near-tied candidates? Yes. Our own classification calls 73% of positions "several equal
moves" (top candidates within EQUAL_GAP); those produce 89-95% of all changed moves in four
paired runs (escapes and width 8, sets A and B; flip rate 9-25% vs 2-5% for "best of
several good" and 0 for "only move"). In 37-48% of changed moves Stockfish's loss moves by
<= 2 win% (a true tie, ignored by the sign test); the rest split close to evenly (escapes
A 57 / 41, B 57 / 54; width 8 A 29 / 19, B 26 / 20). The "several equal" positions carry
82-84% of the total loss (mean 3.7 vs 1.8-2.4 elsewhere) and 70 / 84 of the moves losing
10+. So the evaluator calls moves equal that Stockfish separates, and a change is
measured mostly through which tied move it happens to pick. The sign test stays unbiased
(a change with no effect flips evenly), but its power is low: a real improvement shows as
a slight tilt in a coin-flip process. Script: scratchpad `flips.py` (`kind` field of
`pos_*.json`).

**Stockfish 11 as a yardstick (2026-12-07): the search, not the static evaluation, is
where we fall behind.** Question: our engine seems stuck (most changes are noise, 73% of
positions "several equal moves"); is the evaluation or the search the lever? Stockfish 11
(the last hand-written Stockfish evaluation; built from the `sf_11` tag, bench 5,156,767)
as a reference, on our benchmarks. Tools: `compare_eval.py` (static evaluation vs the deep
Lichess evaluation on quiet positions, with `--uci` a classical engine's `eval` alongside)
and `bench_positions.py run --uci PATH --go depth=N|nodes=N` (another engine picks the
move on the game positions, judged as ours).
- Static evaluation, 5,503 quiet positions (every 20th line of `data/evals`; our weights
  were fitted on this file, so ours is in-sample). Close pairs = position pairs 30-100 cp
  apart by the reference, share ordered the same way (50% = coin flip):

  | | ours | SF11 |
  |---|---|---|
  | all: correlation / close pairs / mean error | 0.59 / 63.0% / 8.9 win% | 0.59 / 66.0% / 8.3 |
  | middlegame (4,091) | 0.44 / 63.6% / 7.3 | 0.51 / 65.2% / 7.4 |
  | late middlegame (607) | 0.72 / 66.0% / 10.8 | 0.78 / 69.3% / 8.4 |
  | endgame (805) | 0.57 / 63.7% / 15.7 | 0.57 / 73.5% / 12.7 |

  SF11's evaluation is only a little better on quiet middlegames; clearly better in
  endgames (scaling, endgame code). Quiet positions only: threats and king danger, which
  matter in sharp positions, are mostly outside this test.
- Game positions, set A (ours 3.14 at a median of ~13,000 nodes per move, mean ~20,000):

  | mover | nodes (median) | mean loss | 10+ / 20+ / 30+ | vs ours |
  |---|---|---|---|---|
  | SF11 depth 4 | ~420 | 4.12 | 119 / 58 / 36 | 121 / 184, z -3.6 |
  | SF11 | 1,000 | 3.76 | 105 / 48 / 32 | z -2.1 |
  | SF11 | 3,000 | 3.07 | 90 / 38 / 24 | z +1.2 |
  | SF11 (depth ~9.5, seldepth 13) | 13,000 | 2.01 | 52 / 16 / 9 | 179 / 104, z +4.5 |
  | SF11 | 50,000 | 1.33 | 29 / 7 / 3 | 205 / 73, z +7.9 |
  | SF19 (NNUE) depth 4 | ~300 | 2.28 | 49 / 16 / 9 | 185 / 159, z +1.4 |
  | SF19 (NNUE) | 13,000 | 0.69 | 10 / 0 / 0 | z +11.5 (same engine as the judge: an upper bound) |

  Set B: SF11 depth 4 3.95 vs 3.18 (z -2.1); SF11 13,000 nodes 1.76 (z +6.8).
  Saved: `data/cache/{pos,posb}_sf11_{depth,nodes}.json`, `pos_sf11_n{1000,3000,50000}.json`,
  `pos_sf19_{d4,n13k}.json`, `eval_sf11.json`.
- Reading: (1) our engine plays like SF11 at ~3,000 nodes, a quarter of our budget; at
  equal nodes SF11 loses 36-45% less. (2) SF11 turns nodes into quality steadily (3.76 ->
  3.07 -> 2.01 -> 1.33 per 3-4x); ours didn't (depth 3 -> 4, 4x the time: game positions
  neutral). The narrow tree (top 10 / 5 candidates, cut, not reduced) is what doesn't
  scale; SF11 searches every move, ordered and reduced, and reaches depth ~9.5 on our
  budget. (3) A classical evaluation like SF11's is a modest step over ours on quiet
  positions; a far better evaluation (NNUE) is worth a lot even at 300 nodes. So adopting
  SF11's evaluation terms alone would likely move us a little; the search shape is the
  bigger lever.
- Open: the static test can't separate SF11's evaluation in sharp positions from its
  search. Decisive next experiment: our evaluation inside a conventional alpha-beta search
  (iterative deepening, transposition table, our candidate order as move ordering, late
  move reductions instead of width cuts, null move, quiescence) at 13,000 and 50,000 nodes.
  Near SF11's 2.0 / 1.3: the search is the lever. Near our 3.1: the evaluation is.

**Alpha-beta search with our evaluation (2026-12-07, switch `ALPHABETA`, off by default):
both the search and the evaluation matter; the full search is far better on every
benchmark.** The experiment named above. `rust-engine/src/search/alphabeta.rs`: every
legal move searched, iterative deepening within a node budget (`AB_NODES`), principal
variation search with a transposition table, killers and history, null move, late-move
reductions, reverse futility, a check extension; line ends use the candidate tree's
quiescence (same evaluation, stand-pat escapes, quiet mate at the end). The root list
starts with the generator's candidates. Explanations come after the fact: the
generator's first `AB_EXPLAIN` (4) alternatives and any book moves are searched again
with full windows, so each rejected move has an exact score and a complete main line
(principal-variation nodes take no table cutoffs and no pruning, so lines end where
their score comes from). Decided with the user: the move and the rejected moves must be
explainable, the whole tree need not be the explanation. Not in this mode: the tree's
50-move draw handling at the root (the shared conclusion still claims the draw).
- Game positions (vs `*_relsafe`, the current tree at ~13,000 nodes, 34 ms per move):

  | search | set A loss | z | set B loss | z | depth (median) | ms per move |
  |---|---|---|---|---|---|---|
  | alpha-beta 13,000 nodes | 2.97 | +1.4 | 3.02 | +1.7 | 4 | 13 (+ explanation) |
  | alpha-beta 50,000 nodes | 2.60 | **+3.3** | 2.47 | **+3.6** | 6 | 34 decision, 58 with explanations |
  | alpha-beta 200,000 nodes | 2.27 | +2.2 vs 50k | | | 8 | 225 |
  | SF11 13,000 / 50,000 nodes (above) | 2.01 / 1.33 | | 1.76 / - | | 9.5 at 13k | |

  At equal time per move (34 ms) alpha-beta at 50,000 nodes passes the keep rule on both
  sets; unlike the tree it keeps improving with nodes (3.14 tree; 2.97 -> 2.60 -> 2.27).
- Ablations on set A at 50,000 nodes (vs 2.60): material-only evaluation 3.28 (**z -3.9**:
  our named terms are worth a lot inside a real search; alpha-beta on material alone is
  about our old tree); stand-pat escapes off 2.61 (z -0.6), quiet mate at the line's end
  off 2.68 (z -1.0), generator order for quiet moves in the first 2 plies
  (`AB_GEN_PLIES=2`) 2.55 (z +0.4): all neutral.
- Puzzles at 50,000 nodes, paired vs `*_relsafe` (dev sets, then held-out after
  acceptance): 1-2,000 top-1 89.7% -> 94.2% (118 solved / 28 lost, z +7.4; top-5 z +2.0);
  hard 625 -> 698 / 800 (z +6.7); endgame 83.2% -> 91.2% (z +9.9; top-5 z +5.3).
  Held-out: 2,001-4,000 90.1% -> 95.0% (138 / 40, z +7.3); hard 635 -> 713 (z +6.5);
  endgame 82.5% -> 92.5% (243 / 43, z +11.8). Endgames, the weakest area, gain most: the
  depth the tree couldn't reach.
- Explanations (`bench_explain.py --set ALPHABETA=True --set AB_NODES=50000`, 1,000
  puzzles): 4,824 / 4,824 main lines faithful (100%); theme agreement mate 100%,
  material 96%.
- "Several equal moves" is unchanged on game positions (set A 742 / 1,000 vs 758; puzzles
  171 / 2,000 vs 359): the better search picks better moves, but the compressed win%
  scale (EVAL_SCALE 0.5) and the 5-win% gap still call most game positions ties. That is
  the evaluation's scale, a separate problem.
- Reading: our engine is at SF11's level per node only at ~3,000 nodes with the tree, and
  needs ~15x SF11's nodes with alpha-beta (200k: 2.27 vs SF11 13k: 2.01). The rest of the
  gap: search efficiency (depth 6 at 50k vs SF11's ~9.5 at 13k: no aspiration windows,
  futility or move-count pruning, a costly quiescence) and the evaluation (SF11's endgame
  knowledge; material-only costs us z -3.9, so terms matter).
- Saved: `data/cache/{pos,posb}_ab_n{13000,50000}.json`, `pos_ab_{n200k,n50k_*}.json`,
  `{search,heldout,hard,hard_heldout,endgame,endgame_heldout}_ab_n50k.json`.
- Next (user to decide): make alpha-beta the default (UCI time control by node budget or
  clock, `find_threat` in this mode, new baselines, masters run per rule 3); then the
  win% scale, so the classification separates moves Stockfish separates.

**Alpha-beta made the default (2026-12-07, decided by the user).** Changes on the way:
the opponent's threat (`find_threat`) is found by alpha-beta too (a quarter of the budget,
no explanation pass; with no budget, as in `go infinite`, a quarter of the default), and
each explained move gets its score against that threat (`vs_threat`), so the report's
"stops / allows the threat" works as before; the explanation pass covers 9 alternatives
(the tree's root width less the chosen move: the report again explains the tempting
...Nf6 in the Scholar position; 95 ms per move vs 72 ms with 4); UCI turns the time a move
should take into a node budget (450 nodes per ms, 5,000-5,000,000), with `go nodes`,
`go depth` and `go infinite`. Tests that pin the tree's mechanics (golden fixtures,
extensions, unproven mates, the candidate rows) run it with `alphabeta: false`; several
gained alpha-beta assertions (Qe8+, Ne2+ ... Qf4+, Kh6, Kxf7 mating). Final default, paired
vs `*_relsafe`:

| benchmark | tree (`*_relsafe`) | alpha-beta (`*_ab`) | z |
|---|---|---|---|
| game positions A / B, mean loss | 3.14 / 3.18 | 2.59 / 2.44 | +3.4 / +3.7 |
| puzzles 1-2,000 top-1 / top-5 | 89.7% / 97.0% | 94.5% / 98.8% | +7.8 / +5.6 |
| held-out 2,001-4,000 top-1 / top-5 | 90.1% / 96.5% | 95.5% / 98.8% | +8.1 / +5.7 |
| hard dev / held-out top-1 | 78.1% / 79.4% | 87.9% / 90.4% | +7.1 / +7.4 |
| endgame dev / held-out top-1 | 83.2% / 82.5% | 91.3% / 92.8% | +10.2 / +12.2 |
| masters January / February, our loss | 3.81 / 4.01 | 3.18 / 2.81 | +2.1 / +2.7 |
| masters: master's move in our top-5 | 69.0% / 73.7% | 72.7% / 77.5% | |
| explanations faithful (1,000 puzzles) | 100% | 100% (8,537 lines) | |

Top-5 gains more than with 4 explained alternatives (puzzles z +2.0 -> +5.6): more
moves get exact scores. New baselines: `data/cache/{pos,posb,search,heldout,hard,
hard_heldout,endgame,endgame_heldout}_ab.json`, `sf_{jan,feb}_ab.json`.

**Is "several equal moves" wrong? (2026-12-07, `gap_study.py`).** The classification
calls 760 of set A's 1,000 positions "several equal moves" (gap between our top two < 5
win%). Stockfish (1M nodes) judged each of our ranked moves and found its own second-best
move (a search with its best move excluded):

- **The 76% is about right.** Stockfish's own top two are within 5 win% in 79% of these
  positions (within 2 in 62%; middlegame 74%, endgame 88%). Our label matches Stockfish's
  in 74% of positions: of our 760 "equal", 658 are equal for Stockfish, 92 have a gap of
  5-20, 10 of 20+. We over-call gaps more than we miss them: of our 196 "best of several
  good moves", 119 are equal for Stockfish.
- **The scale is not the lever.** Reclassifying at scale 0.75 / 1.0 / 1.5 / 2.0 (instead of
  0.5) lowers "equal" to 71 / 68 / 66 / 66% and agreement with Stockfish to 72 / 71 / 69 /
  69%. Scale 1.0 fits the size of gaps slightly better (RMSE vs Stockfish's win% gap 15.3
  vs 16.9) but sorts positions worse. (The material-at-scale-1 experiment in section 3 found
  the same: fewer "equal", no better play.)
- **The problem is the evaluation's resolution.** Over 7,047 pairs (our move vs each
  re-searched alternative), our cp gap predicts Stockfish's win% gap weakly (Spearman 0.53):
  gaps under 25 cp mean nothing (Stockfish's mean gap 0.1-0.2 win%); at 50-100 cp our move
  is better by 5+ in only 32% of pairs, at 100-200 cp in 46%; only above 200 cp do we
  usually agree (70%).
- **Where it costs games.** 60 of the 69 moves losing 10+ were called equal (mean loss in
  "equal" positions 3.01 vs 1.27 elsewhere); 53 of the 60 are middlegames. In 24 of them our
  #2 also loses 10+ (both moves we thought best are bad), and Stockfish's best is not among
  our ranked moves in 20; where it is, we rank it below ours by 0-204 cp (median 46). So the
  label is honest about our evaluation's uncertainty; what's missing is an evaluation that
  separates moves Stockfish separates, mostly in the middlegame.
- Next: fit the weights on move pairs (the gap between sibling moves after a short search,
  Stockfish's gap as the target) instead of absolute evaluations, and compare named terms
  along our line and Stockfish's in the 60 positions, to find what we miss.
- Rows: `gap_study.py run --save data/cache/gap_a.json` (~25 min cold, minutes with the
  Stockfish cache; the second-best searches are cached under `"not:<move>"`).

**Evaluation or search? Two checks before adding Stockfish 11 terms (2026-12-07).**
1. *SF11 at our own depth.* Our search (50k nodes) reaches depth 1-12, median 6
   (middlegame 5.5, late middlegame 6.4, endgame 7.5). SF11 searching each set A position
   to exactly our depth there (median 1,470 nodes, mean 2,900) is *worse* than us: mean loss
   3.53 vs 2.59 (z -3.5; middlegame 4.74 vs 3.59). Depth units differ (SF11 reduces more),
   so this is indicative, but with the static comparison (middlegame correlation 0.51 vs
   0.44) it says SF11's edge at equal nodes (1.33 vs 2.59 at 50k) is mostly search
   efficiency (depth 6 in ~1.5k nodes, ours in 50k), not a better evaluation per ply.
2. *Causes of our losses* (`loss_causes.py`; the 150 set A positions where our move loses
   5+, 69 of them 10+). Stockfish evaluated the end of our main line for our move (A) and for
   its best move (B). Half are search errors: our line for A is refuted (Stockfish values its
   end 10+ above A itself; median +16) in 39, our line for B is too pessimistic in 26, both
   in 10. The other 75 (31 losing 10+, 62 middlegame) are evaluation errors: the two line
   ends are misjudged. Ours prefers A's end in 95% of them (median +53 cp), Stockfish B's in
   85% (mean 22 win%); SF11's static evaluation prefers B's in only 56% (by 30+ cp in 45%):
   many of these ends have dynamics no static evaluation sees (SF11 +468 cp where Stockfish
   deep says lost). By category (A's end minus B's), where SF11 disagrees with us: threats
   (SF11 favours B by 30+ in 41%; we have no static threat terms), king safety (ours +10 cp
   for A on average, SF11 -10), mobility (ours +17, SF11 0) and piece placement (ours +10,
   SF11 -3); material is the same in both (+21-24: lines that win material and are bad
   anyway).
- Conclusion: an SF11-style evaluation could fix at most about a quarter of the 5+ losses
  (half of the evaluation half); search errors are the other half. The largest evaluation
  gap is static threats, then king safety and mobility, which overrate our move (linear
  terms). The bigger lever for play is search efficiency: why our search needs ~30x SF11's
  nodes for the same depth (quiescence share, move ordering, aspiration windows, pruning).
- Run: `loss_causes.py run data/cache/gap_a.json --sf11 <stockfish11> --save
  data/cache/loss_causes_a.json` (~1 min with the Stockfish cache). SF11 at our depth: an
  ad hoc script (depth per position from `analyze`'s `depth`, then SF11 `go depth N`,
  judged as in `bench_positions.py`).

**Search efficiency (2026-12-07; `search_stats.py`, the decision search's counters).**
Where the 50k nodes go (300 positions of set A): quiescence 79% of nodes (2.3 per line
end: 0.5 escape moves per line end, each with its own quiescence), interior 21%. Move
ordering is fine (91% of cutoffs on the first move, mean cutoff index 0.38); reverse
futility cuts 50% of interior nodes, the table 10%, null move is tried at 2% (succeeds
67%). The nodes to complete each depth (median) show where SF11 gains:

| depth | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| ours | 78 | 516 | 3,020 | 8,029 | 16,775 | 24,174 | 27,076 |
| SF11 | 54 | 114 | 206 | 424 | 820 | 1,626 | 3,552 |

From depth 4 on we grow like SF11 (x2 per iteration); the 15x gap is built at depths 2-3
(x6 per iteration vs SF11's x2): nodes 1-2 plies from the leaves search every move into
quiescence.
- Pruning near the leaves (switches `AB_FUTILITY`: quiet moves at depth 1-2 whose static
  evaluation + 100 + 150 x depth can't reach alpha; `AB_LMP`: quiet moves after 5 + d^2 at
  depth 1-3; `AB_SEE`: captures losing more than 100 x depth at depth 1-3; all off the
  main line, never checks, killers or once a mate against us is on the board). Together:
  depth 6.04 -> 7.13 at 50k nodes (depth 5 at 8.1k nodes instead of 16.8k), but set A
  2.59 -> 2.53 (z -0.1). Alone: futility 2.60 (z +0.4), move count 2.57 (+0.5), SEE 2.68
  (+0.0). With margins x2 (`AB_MARGIN_SCALE=2`, SF11's margins in our centipawns, which are
  about twice Stockfish's): 2.56 (z -0.2); reverse futility at x2 alone 2.60 (+0.2).
  The existing pruning, each turned off: reverse futility 2.71 (z -1.4), null move 2.71
  (+0.1), reductions 2.72 (-0.7): each worth ~0.1, below what 1,000 positions resolve. A ply
  from pruning is worth much less than a ply from nodes (50k -> 200k: 2.60 -> 2.27), and a
  ply's whole value (~0.15) is near the benchmark's noise. Kept as switches, off (neutral;
  to re-test after move ordering or evaluation changes).
- Time, not nodes, is the lever in games. The decision search runs at 1.5M nodes per
  second (33 ms for 50k); the quiet-mate probes at line ends (47 moves played per line end)
  cost 20% of that time, escape moves 0.7 ply. The whole move takes 109 ms: decision 33,
  threat search 9, explanation pass 66 (61%). The explanation pass doesn't change the move
  for the better (off at 50k: 2.52, z -0.2), and the threat doesn't affect it. **Play mode**
  (no threat search, no explanation pass, the time spent on the decision: 165k nodes in
  109 ms, depth 7.7): set A 2.59 -> 2.28 (**z +2.4**, middlegame 3.59 -> 2.95), set B 2.44
  -> 2.02 (**z +3.9**), puzzles 1-2,000 top-1 94.5 -> 95.6% (**z +2.8**; top-5 drops: one
  move is ranked). Kept for UCI: `Explain=false` turns off the threat search and the
  explanation pass and gives the decision 1,450 nodes per ms (450 with explanations;
  1,900 since the capture-search speed-up below);
  `Explain=false` is the default (decided by the user, 2026-12-07). Games through `play.py` are limited by
  nodes, not time, and keep their explanations.
- Next: the quiescence (79% of nodes; escape moves and quiet-mate probes), and an
  explanation pass at a fraction of the decision's cost, so explained play loses less.

**Game-position set C (2026-12-07): 5,000 positions, the dev set.** A 240-game sweep with
the current engine (`make bench-play` settings, 80 games per level, depth/nodes as in
games; `data/played/sweep-20261207-c`): vs Stockfish 1320 97.5% (77-2-1), **1600 88.1%**
(70-1-9, +348 Elo), **2000 60.6%** (43-11-26, +75 Elo, 95% +5 .. +152). The depth-3 tree
scored 90 / 52.5 / 15%. Our moves lose 2.2 win% on average (middlegame 2.9, late middlegame
1.8, endgame 1.0); 51 blunders (30+), 44 of them called "several equal moves". From its
6,965 distinct out-of-book positions, 5,000 sampled (seed 1, excluding sets A and B):
`data/positions/game_positions_c.json` (2,797 middlegame, 1,431 late middlegame, 772
endgame). Baseline `data/cache/posc_ab.json`: mean loss 2.58 (middlegame 3.26), 407 moves
losing 10+, 126 20+, 50 30+, Stockfish's move 47.0%. Same level as set A (2.59) though
from a stronger sweep. With 5x the positions, an effect of ~0.1 win% reaches z 2 on C
(about z 0.9 on A or B). From now on: C chooses, A and B confirm (pooled, 2,000
positions), then puzzles. A run of C costs 10-15 minutes for the moves that change
(Stockfish at 1M nodes on each new move; 80 minutes the first time).

**Quiescence, move ordering and evaluation on set C (2026-12-07; switches off unless
kept).** Each against `posc_ab.json`:
- `gives_check` (`tactics.rs`): the quiet-mate probe at line ends plays only checking
  moves (tested without playing the move; exhaustively against playing it on 200 random
  games). Identical results (golden fixtures, set A unchanged); fewer moves played.
- `QS_DELTA` (delta pruning: a capture that can't raise the score to alpha even with
  the captured piece + 200 cp is skipped, not in check, not promotions): 2.58 -> 2.63,
  285 / 303 (z -0.7). Not kept.
- `QS_SAFE_ESCAPES` (stand-pat escapes only to squares where the escaping move doesn't
  lose material by SEE): 2.58 -> 2.45, 235 / 198 (**z +1.8**), 10+ 407 -> 369, 30+ 50 ->
  46, every phase better. Below the bar.
- `AB_COUNTER` (counter-move and continuation history for quiet-move ordering; the
  counter-move is ordered after the killers): 2.58 -> 2.58, 123 / 134 (z -0.7). Ordering
  already finds the cutoff first in 91% of nodes; not kept.
- New terms (`positional.rs`, from Stockfish 11's threats and king danger, named):
  `threat_by_pawn` (enemy pieces attacked by our pawns), `threat_by_lesser` (rooks / queens
  attacked by minors, queens by rooks), `hanging` (enemy pieces we attack that nothing
  defends), `king_danger` (nonlinear: attackers' weight x count / 2 + 69 per attacked zone
  square + 185 per weak zone square + safe-check bonuses, minus 873 without a queen;
  squared / 4096, in pawns; zero with fewer than two attackers and no queen),
  `restricted_pieces` (per missing safe square below 3, 4 for the queen). Fitted with
  `--only` (other terms unchanged; held-out win% RMSE 11.93 -> 11.81): `threat_by_lesser`
  x2.0, `hanging` x1.3, `threat_by_pawn` x0.7, `king_danger` x0.3, `restricted_pieces`
  x0.4. Set C 2.58 -> 2.55, 360 / 349 (z +0.4). Not kept as fitted.
- **mg/eg split refit** (`fit_weights.py --split`: a middlegame and an endgame multiplier
  per term, all 31 terms including the new ones; RMSE 11.93 -> 11.66, scale 0.50 -> 0.41):
  the fit moves rook terms (open file x5, 7th rank x6.8) and tempo to the middlegame only,
  knight outposts (x12.7), bad bishop (x17.8), hanging (x6.3), restricted pieces (x9.5) and
  passed-pawn advancement (x5.2) to the endgame; isolated pawns x5.4 in the endgame,
  doubled pawns mostly middlegame. Set C 2.58 -> 2.45, 492 / 430 (**z +2.0**; 10+ 407 ->
  370, 30+ 50 -> 42). Confirmation: set A 2.59 -> 2.60, 83 / 90 (z -0.5); set B 2.44 ->
  2.31, 86 / 74 (z +0.9); A + B pooled 169 / 164 (z +0.3); puzzles 1-2,000 top-1 1,890 ->
  1,913, 43 / 20 (**z +2.9**), top-5 z +1.1. Candidate file:
  `data/cache/fit_split.json` (the engine reads it with `HUMAN_CHESS_WEIGHTS=path`, no
  rebuild). With `QS_SAFE_ESCAPES` on top: set C 2.45 -> 2.38, 218 / 199 (z +0.9).
  Master games (rule 3, the sets disagreeing after an evaluation change; paired with
  `sf_{jan,feb}_ab.json`): January 3.18 -> 2.85, 72 / 61 (z +1.0), loss 20+ 20 -> 19,
  master's move = ours 251 -> 243; February 2.81 -> 2.86, 69 / 67 (z +0.2), 20+ 15 -> 20,
  266 -> 283. Held-out puzzles (allowed after puzzles passed): 1,910 -> 1,908, 19 / 21
  (z -0.3). **Not kept**: the gains on C and puzzles 1-2,000 don't hold anywhere else. A
  better fit to Stockfish's evaluations again doesn't change play (as the line-end refit
  and the tuned weights before it): the weights aren't the lever.
- **Leaf prunings re-tested on set C** (off by default, as in "Search efficiency" above):
  `AB_FUTILITY` 2.58 -> 2.48, 222 / 190 (z +1.6); **`AB_LMP` 2.58 -> 2.34, 457 / 367
  (z +3.1)**, 10+ 407 -> 348, 30+ 50 -> 38; all three 2.41, 480 / 401 (z +2.7). LMP
  (quiet moves after the first 5 + d^2 at depth 1-3, never checks, killers, captures or
  the first move) confirmed: set A 2.59 -> 2.57, 78 / 72 (z +0.5); set B 2.44 -> 2.16,
  83 / 59 (z +2.0); **A + B pooled 161 / 131, z +1.76** (C's effect predicts ~z 2.0 on
  2,000); puzzles 1-2,000 1,890 -> 1,898, 24 / 16 (z +1.3), top-5 unchanged. Master games
  (A and B disagree): January 3.18 -> 2.94, 56 / 36 (z +2.1), master's move = ours 251 ->
  262; February 2.81 -> 2.90, 54 / 56 (z -0.2), 266 -> 279; loss 20+ 20 -> 23 / 15 -> 19.
  Every set the same way or neutral, A + B just below the bar. **On by default since
  2026-12-07 (decided by the user)**, like relative safety on the same kind of evidence.
  After acceptance: held-out puzzles 1,910 -> 1,922, 25 / 13 (z +1.9); hard 703 -> 709
  (z +1.0) / held-out 723 -> 730 (+1.3); endgame 1,827 -> 1,836 (+1.3; top-5 +3.0) /
  held-out 1,855 -> 1,861 (+0.7); explanations 8,539 / 8,539 faithful. New baselines
  `*_lmp.json`: `pos{c,,b}_lmp`, `search_lmp`, `heldout_lmp`, `{hard,hard_heldout,endgame,
  endgame_heldout}_lmp`, `sf_{jan,feb}_lmp`.
- **Futility pruning and safe escapes on top of late-move pruning** (set C, against
  `posc_lmp.json`): `AB_FUTILITY` 2.34 -> 2.31, 162 / 162 (z 0.0); `QS_SAFE_ESCAPES`
  2.31, 282 / 263 (z +0.8); both 2.31, 302 / 296 (z +0.2). Alone, before late-move
  pruning, they scored z +1.6 / +1.8: late-move pruning took what they gained. Both stay
  off. Runs: `posc_lmp_{futility,safeesc,both}.json`.

**Capture search: fewer nodes and faster nodes (2026-12-07, task "trim the capture
search").** With late-move pruning on (500 positions of set C, `search_stats.py`):
quiescence 73.6% of nodes, 3.19 nodes per line end (escape moves 0.89, quiet-mate probes
2.6 checking moves); depth 6.74 at 50k nodes, 35 ms, 1.41M nodes per second. The probe
costs 11% of the time (LEAF_MATE off: 31 ms), escapes 0.7 ply (off: depth 7.43).
- `QS_ORDER` (switch, off): at a line's end with a piece en prise, captures before the
  escape moves, and escapes to SEE-safe squares first. Same scores (unit test on 150
  positions from random games), depth 6.74 -> 7.00 at 50k nodes, 3% slower per node. Set
  C 2.34 -> 2.31, 278 / 265 (z +0.6): a quarter ply is below what the benchmark resolves.
  Not kept.
- Exact speed-ups (always on; same moves on set A and puzzles 1-2,000, same fixtures
  except the counts below). A profile (`sample` on 40 long searches) showed sorting moves
  18% of the time and the evaluation 30%:
  - the capture search sorted every legal move into the canonical order at every node,
    then used only the checks, the escapes or the captures: it now sorts only those (the
    sort keys are unique, so each subset keeps its order); all moves only in check;
  - the five threat terms added at weight 0 (`threat_by_pawn` ... `restricted_pieces`)
    were counted at every evaluation: `Weights::breakdown` now counts them only when one
    has a weight; the weight fit's `evaluate` request uses `breakdown_all` (the positional
    fixture's counts for these terms under the fitted weights are now 0; scores unchanged);
  - the quiet-mate probe first checks whether the checked king can step to an
    unattacked square (exact; unit test against `is_checkmate` on every move of 200
    random games): 2%.
  Decision search 35.0 -> 24.5 ms at 50k nodes (1.41 -> 2.01M nodes per second); the
  explained move (threat, decision, 9 alternatives) is still ~112 ms: the explanation
  pass is the cost there. UCI play mode: 1,450 -> **1,900 nodes per ms**. At `go movetime
  100` (100 set-C positions) the old engine took 99 ms on average and was mostly stopped
  by the clock (median 104), the new one 90 ms (median 95); at 300 ms 275 vs 269 ms. So
  at equal time play mode searches ~30% more nodes (worth roughly a third of a ply; not
  re-benchmarked: the moves at a given node count are unchanged, and more nodes were
  measured to help before: 50k -> 200k, set A 2.60 -> 2.27).
- What's left (second profile): evaluation ~30% (`side_counts` 20%), position copies 9%,
  `gives_check` 7% (per-position check squares would cut it), move generation ~13%.

**Weights tuned by the moves the search chooses (2026-12-08, `tune_eval.py`, task
"evaluation by move pairs").** Static fits of the weights never improved play (line-end
refit, mg/eg split refit): changed weights change the search's lines. Here a weight vector
is judged by running the search. Stockfish 19 judged every legal move of set C's 2,500
even-indexed positions (each move searched alone, 200k nodes; 85,887 moves,
`data/cache/move_table_c.json`, ~3.5 h); any weight vector is then scored in ~45 s
(decision search, 50k nodes, loss of the chosen move from the table). Coordinate descent
over the 22 weighted terms (`TERM_<key>` x0.67 / x1.5, a step kept if the mean loss falls
and the paired sign test on the tuning positions has z >= 1), decided in advance:
baseline 2.548; pass 1 kept only `mobility_knight` x0.67 (2.541, 146 / 115, z +1.9),
pass 2 nothing. Many trials lowered the mean with more positions worse than better
(`mobility_queen` x0.67 2.483, z -0.2; `tempo` x1.5 2.495, z -0.5): a few large losses
move the mean. The benchmark on set C (1M-node judge, explained mode): knight x0.67 2.34
-> 2.40, held-out half 141 / 146 (z -0.3), **tuning half 153 / 168 (z -0.8)**. On the same
table, the same change scores z +1.9 in the decision-only mode and **z -1.2 with the
threat search and explanations** (`tune_eval.py score --explained`): the sign flips with
a small change of the search, so the per-position effects of a weight change are mostly
chaotic move changes, and z +1.9 is what the best of 44 trials reaches by chance
(multiple comparisons: about z 3 would be needed). **Not kept; the fourth way of tuning
the existing weights that finds nothing** (static fit, line-end fit, search-tuned on the
old tree, search-tuned with a move table). The weights are on a flat optimum for the
search's choices: better choices need new knowledge (terms the evaluation lacks) or more
search, not reweighting. The tool stays for testing new terms: score a candidate term in
both modes, with the number of trials fixed in advance.

**Status check and rating sweep in play mode (2026-12-08, `data/played/sweep-20261208-play`).**
Benchmarks reproduce the `*_lmp` baselines exactly (no move changed: puzzles 94.9 / 96.1%,
hard 88.6 / 91.2%, endgame 91.8 / 93.0%; game positions C / A / B 2.34 / 2.57 / 2.16, moves
losing 30+ 38 / 19 / 3). The sweep now plays our side as a GUI does (`bench_play.py
--play-mode`: `human-chess-uci` in play mode, the same 0.2 s per move as Stockfish; until
now the sweep searched 50k nodes with explanations, about 7x fewer nodes). 240 games, the
same 40 openings (seed 7), levels moved up one step: vs Stockfish **1600 93.8%** (75-0-5,
+470 Elo), **2000 76.9%** (57-9-14, +209, 95% +134 .. +306), **2400 50.6%** (32-17-31,
+4, 95% -64 .. +73): **about Stockfish's 2400 setting** at this time control (UCI_Elo is
Stockfish's own scale, not a human rating). Paired with yesterday's sweep game by game
(same opening and colour): 1600 9 better / 4 worse results (z +1.4), **2000 28 / 13 (z
+2.3)**. Two changes at once (late-move pruning and the capture-search speed-up, and play
mode's ~380k nodes per move instead of 50k explained), so this is a rating, not a test of
either. Our moves lose 2.0 win% (middlegame 2.6, late middlegame 1.7, endgame 0.9); 43
blunders (30+) in 9,316 moves (0.46%, yesterday 0.72%), 382 losing 10+ (4.1%, yesterday
4.4%). Play mode doesn't report book moves, so ~350 near-zero book moves are counted in the
middlegame (excluding them, middlegame ~2.8 vs 2.9). Time: median 0.21 s, 90th percentile
0.23 s per move; five moves took 2-390 s while the machine slept (07:02, `caffeinate`
exited), harmless (the node budget comes from the clock, and Stockfish's moves waited too).

**The sweep's 43 blunders: depth, not evaluation (2026-12-08).** `make blunder-report` on
`sweep-20261208-play`. Its causes are from the tree: with alpha-beta every legal move and
every reply is searched, so "best move not generated" (17) means Stockfish's move isn't in
the explained top 10, and "refutation not searched" (9) tests the tree's reply width;
nearly all 43 are scoring errors. In 32 a move within 10 win% of Stockfish's best is in our
explained top 6, and the played move is often the worst of those six by Stockfish (12 of
40). New request field `root_moves` (UCI `searchmoves` in `human-chess-analyze`) scores
chosen root moves with the full search. Two tests (scripts kept outside the repo):
- The full search in play mode, by node budget (plays the game's blunder / Stockfish's
  best / another move, of 43): 50k 28 / 6 / 9, **100k 31 / 2 / 10**, 200k 24 / 8 / 11,
  380k 19 / 11 / 13, 1M 12 / 14 / 17, **4M 5 / 19 / 19**. At 380k nodes with one pruning
  off: LMR 19 / 7, LMP 18 / 7, null move 17 / 10, reverse futility 17 / 11 (no pruning is
  the cause).
- The played move and Stockfish's alone at the root (exact scores for both), 380k / 2M /
  10M / 50M nodes: our search already prefers Stockfish's move in ~26 of 43 at 380k, and
  in all but 4 at 50M (132, 200, 189, 218: the evaluation errors; 189 and 218 within 1
  win%).
Conclusions. (1) **The games searched about 100k nodes per move, not 380k**: the
blunders reproduce best at 100k. The sweep runs 10 games at once on 10 cores (4
performance, 6 efficiency), each with our engine, the Stockfish opponent and the referee
on a 0.2 s clock. Stockfish was slowed alike, so the rating stands as a comparison, but
one game on an idle machine gives ~4x the nodes. (2) **Most blunders are horizon errors**:
4M nodes (~10x the game's) fixes 38 of 43, and at deep searches our evaluation agrees
with Stockfish's. The evaluation is wrong in the sense that it doesn't foresee what the
search finds deeper (the threat a human would see); only ~4 of 43 are wrong at any depth.
So the levers are the depth per node (search efficiency: SF11 reaches our depth on ~1/30
of the nodes) and evaluation terms that see deep threats statically (attacked and loose
pieces, threats by lesser pieces: the SF11-style terms at weight 0), measured by the nodes
our search needs to find Stockfish's move on these positions, then the usual benchmarks.
- Threat terms on the blunder positions (full search, play mode; plays the blunder /
  Stockfish's move at 100k nodes): bundled weights 31 / 2; the five SF11-style terms as
  fitted before (`data/cache/fit_new_terms.json`) 15 / 11; the mg/eg split refit
  (`fit_split.json`) 14 / 11. Controls, changes known to be neutral on set C: knight
  mobility x0.67 25 / 5, tempo x1.5 23 / 6. Positions chosen because the engine blundered
  there favour any change (regression to the mean): the controls fix 6-8 of 31. The threat
  terms fix twice that, at low budgets only (1M nodes: 10 blunders vs tempo's 8), and cost
  12% of the speed (1.19 -> 1.05M nodes/s here). **Set C with today's engine**
  (`HUMAN_CHESS_WEIGHTS=data/cache/fit_new_terms.json`; `posc_lmp_newterms.json`): 2.34
  -> 2.30, 426 / 385 (**z +1.4**), 10+ 348 -> 330, 30+ 38 -> 45. Not kept: the blunder
  set exaggerates, the benchmark doesn't confirm. Next: search speed and depth per node.

**Faster search at play budgets (2026-12-08).** Profile of the play-mode decision search
(380k nodes, set C, 2.0M nodes/s): evaluation 26% (`side_counts` 20%), legal move
generation ~14%, memory copies 8%, `gives_check` 7% (the line-end mate probe tests every
legal move), `recapture_gain`, ordering and sorting ~8%. Counters at 380k: depth ~10,
quiescence 70% of nodes (3.2 per line end, 0.94 escape moves), 92% of cutoffs on the
first move, 0.36 reduced moves per interior node, null move tried at 5% of interior nodes.
- Evaluation cache (by Zobrist hash, computed per call): exact (60 / 60 same move and
  score) but 1.04x at 2^16 entries (22% hits), 1.01x at 2^20 (30% hits, memory misses).
  Not kept.
- **New benchmark mode: set C in play mode** (no threat search, no explanation pass;
  `--set THREAT_SEARCH=False --set AB_EXPLAIN=0 --set AB_NODES=200000`; baseline
  `data/cache/posc_play200k.json`): mean loss 2.00 (middlegame 2.43), 284 losing 10+, 85
  20+, 26 30+. The search as games use it, between the sweep's ~100k and an idle
  machine's 380k.
- Search-shape switches after Stockfish 11 (off; depth at 200k on 100 positions, 8.83
  baseline), set C play mode at 200k vs baseline:
  `AB_LMR_SF` (reductions from the 2nd move at non-PV nodes, SF11's 0.6 ln d ln m): depth
  9.00, 2.03, 258 / 270 (z -0.5); `AB_RFP_DEPTH=6` (reverse futility to depth 6): 8.95,
  1.99, 76 / 62 (z +1.2); `AB_NULL_SF` (null move from depth 2, +1 ply per 370 cp above
  beta, at most 3): 9.00, 2.06, 262 / 274 (z -0.5); `STAND_PAT_ESCAPES=False` (a plain
  capture search: 1.54 nodes per line end instead of 3.19): 9.62, 1.94, 325 / 321 (z
  +0.2; 20+ 85 -> 72, 30+ 26 -> 22); all four: 2.00, 335 / 313 (z +0.9). None kept: as at
  50k (section "Search efficiency"), depth from pruning buys little.
- **Twice the nodes** (400k, `posc_play400k.json`): 2.00 -> 1.96, 218 / 177 (**z +2.1**),
  10+ 284 -> 270. At play budgets a search twice as fast is barely measurable on 5,000
  positions; exact speed-ups within reach (the profile: maybe 1.2-1.3x) are worth about
  a third of that. The blunders needed 10-40x (4M-50M nodes). The remaining loss at play
  budgets is mostly the evaluation's: SF11 at 50k nodes (similar depth) lost 1.33 on set
  A where we lost 2.59 at 50k explained; ours at 400k in play mode loses 1.96 on C.

**What the evaluation misses at line ends (2026-12-08; `loss_causes.py` on set C in play
mode).** `loss_causes.py` now takes `bench_positions` rows and `--play` / `--set`
(`data/cache/loss_causes_c_play.json`; SF11 at `/tmp/claude-501/sf11/stockfish11`, built
from the `sf_11` tag). 616 positions where our move loses 5+: evaluation (both line ends
misjudged) 291, search 325 (our line refuted 171, the line for Stockfish's move too
pessimistic 95, both 59). In the evaluation group Stockfish's deep search prefers the end
of Stockfish's line in 90%; ours prefers our line's end in 66% (median margin 19 cp),
SF11's static evaluation prefers Stockfish's line in 62%. Worst cases: a king exposed to
the enemy queen (Qxb2 lines: SF11 king safety -663 cp, ours -97; a queen against an open
king we score +931 or +1321 cp that is mate or a perpetual).
- Over all 1,229 line ends (truth = Stockfish's deep win% as cp): ours explains R^2 0.21,
  SF11's static 0.31. Our residual correlates with SF11's king safety +0.27, material
  +0.24, mobility +0.18; among our terms with `tempo` +0.24 (too small), `king_danger`
  raw +0.20 (weight 0; it tracks SF11's king safety, r 0.69), `passed_pawns` -0.17 and
  `passed_advance` -0.15 (too large), `bad_bishop` +0.15. A line-end fit of seven terms
  (changes in our cp per unit): `king_danger` +46, `king_zone_attacks` +25, `tempo` +102,
  `passed_pawns` -90, `passed_advance` -17, `hanging` +95, `threat_by_lesser` +79 (17.7%
  of the residual variance). The passed-pawn changes (a negative passed-pawn value) aren't
  explainable chess and were left out.
- Decided in advance, set C play mode at 200k vs `posc_play200k.json`: **K1** (king
  safety: `king_danger` 45.5 middlegame, `king_zone_attacks` -31.6 -> -6.1): 1.97, 10+
  294, 30+ 25, 333 / 307 (z +1.0). **K2** (K1 + `tempo` +102, `hanging` 95,
  `threat_by_lesser` 79): 2.01, 278 / 30, 427 / 424 (z +0.1). Not kept.
- Reading: the misjudgments are real and named (king safety against the queen, threats,
  passers), and the line-end fit finds them, but changing the weights of single concepts
  reshuffles the near-ties both ways (1,400-1,800 moves change, better ~ worse). This was
  about the tenth variant on set C today (pruning switches, nodes, threat terms, K1, K2):
  further variants on C risk fitting it by chance.

**What still holds from before (no search involved):**
- The static evaluation vs Stockfish on 863 quiet Lichess positions: median bias 0, mean
  |error| 179 cp, correlation 0.43. EVAL_SCALE (0.5) compresses win%: at +5 pawns our cp
  matches Stockfish's but reads 89% vs 98%, so every win% threshold (EQUAL_GAP 5) is about
  double on Stockfish's scale. The 0.5 is partly an artifact of the fit's data cut
  (|cp| <= 1000 drops most decided positions): on all quiet positions Stockfish's win% by
  material lead follows the curve at scale 1.0 (2026-12-06, section 3).
- Our candidate list is usually good enough: Stockfish's best move is generated in 68% of
  game positions, and the best move on our list loses ~1.2 win% on average vs our pick's
  3.6 (within 5 of Stockfish's best in 94%). The loss is in choosing, not generating.
- Positions where our pick loses 20+ (4% of positions) carry ~40% of the total loss.
- Named move features (pieces attacked, pinned pieces defended, king-zone squares covered,
  safe squares, ...) alone order 78% of near pairs the way Stockfish does.

**Old baselines (depth-3 tree, commit 06a944a)**, replaced by the depth-4 baselines above:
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
| Stand-pat escapes (`STAND_PAT_ESCAPES`) | depth 4: combined z +1.3, loss -0.15; **on since 2026-12-03, for explanations** | done |
| Candidate ranking fitted to Stockfish (linear, and gradient-boosted trees) | no gain over the search's own ranking (z +0.1 to +2.1, inconsistent) | yes, the end-of-line features came from lopsided lines |
| Deepening the top 3 candidates (`DEEPEN`) | neutral (z 0.0 to +0.9) | superseded by the symmetric tree |
| **Symmetric tree, depth 4 (full generation plies 1-3)** | **game positions neutral (z +1.0 on 2,000); puzzles z +2.7, Feb masters z +2.7; the baseline since 2026-12-03** | |
| Reply width 5 -> 8 on the symmetric tree | neutral: combined z +1.7, loss -0.05; not kept (user to decide) | |
| Depth 6 on the symmetric tree | dropped for now (big losses are evaluation and generation, not depth) | later |
| Mate proof against every legal defense (2026-12-06, review fix); a failed proof scores the line as an *unproven mate* (just below the mate range, ending `UnprovenMate`, shown `#n?`, 99.4%) | kept (correctness and explanations): puzzles 1,783 / 1,927 top-1 / top-5, identical to the baseline; held-out identical; explanations 100% faithful. The first fallback, re-searching with checkmate scored as static evaluation, lost 01273 (Kh6, Stockfish +9.95, scored 43% with a line ending in Black's mate) | |
| Benchmark parity: `bench_search.py` with `fallback_all` as in games (2026-12-06; the generator proposes nothing in some king-and-pawn endings) | kept (measurement): puzzles +3 (z +1.7), held-out +5 (z +2.2), hard +1 / +3, endgame +13 (z +3.6) / +11 (z +3.3), none lost; new baselines `search_parity`, `heldout_parity`, `{hard,endgame}*_base` | |
| Search every legal move for a side with only king and pawns (`PAWN_SIDE_ALL_MOVES`), or with <= 8 legal moves (`FEW_MOVES_ALL=8`); no pass for a king-and-pawn side (`PAWN_SIDE_NO_PASS`) (2026-12-06; from the easy-puzzle misses: 19 of 37 refuting replies never generated, 7 lines assumed a pass) | not kept: all moves z 0.0 / +0.6 / +0.1 (main / hard / endgame), <= 8 moves -0.3 / +0.8 / -0.2, no pass -2.2 / -1.9 / -2.0, all moves + no pass 0.0 / +0.3 / +0.6. All moves gains real puzzles (endgame: 18 of 30 gained were clearly behind before) but loses as many near-ties (23 of 29 within 5 win%): endgame evaluation is the limit | yes, after endgame evaluation work |
| King danger (2026-12-06; from A-0304, where 19...Qa5 20.Rh1 leads to mate in 11 that we scored as Black +5 pawns): term `king_danger` = (units of the enemy pieces reaching the king zone: N/B 2, R 3, Q 5)^2 when 2+ pieces, switch `KING_DANGER=cp` (0 = off, the default; weight chosen in advance: -3). A variant netting our own pieces reaching the zone against the attackers was 0 almost everywhere (pieces covering the zone from afar outnumber the attackers) and was dropped | not kept: puzzles z +2.1, hard +2.0 (overlapping sets), endgame -0.3, set A **-2.2** (mean loss 3.18 -> 3.52, 10+ 84 -> 99), set B -0.2. A-0304 fixed by luck (Bf8 trades queens, loss 65 -> 13.5); set A big losses: 2 of 39 fixed, 12 new. The term rewards our own attack as much as it fears theirs: of the 12 new big losses, 5 skip a free recapture and 4 are queen moves toward the enemy king. A static count can't tell a live attack (A-0304) from a neutralised one (the Rg7 line) | yes, with defence and attack asymmetry (only penalise our king; or condition on the attack being forcing) |
| Restrained passed pawns (2026-12-06; from A-0304: after 21.Qxd5 Nc7 Qxb7 Bg5+ Kc2 Rb8 Qxa7 we score Black -0.72, Stockfish +7.7; White's passers d4/e5 count -136, though Black's Nc7 controls both stop squares; passed-pawn advancement is the largest term at 19 of 71 big-loss line ends, fitted 3.6x textbook): term `passed_restrained` = advancement of passers whose stop square holds an enemy piece or is attacked by more enemy than own pieces (Nimzowitsch's restrain / blockade), weight = -f x passed_advance, switch `PASSED_RESTRAINED=f`, f = 0.5 and 1.0 chosen in advance | not kept: f 0.5: puzzles +0.9, hard +0.7, endgame 0.0, set A +0.9, set B +0.2; f 1.0: +0.1 / 0.0 / -1.2 / -0.6 / +0.7. Set A positions where we are 1+ pawn ahead (304): mean loss 3.58 -> 3.95 / 4.08. In A-0304 21...Nc7 rises 48.8 -> 54.2% (rank 6 -> 4), the root is unchanged (no passers in its lines) | maybe, with a better control count (attackers of any range count equally now) |
| Line-end term error analysis (2026-12-07; analysis, no engine change): every candidate line in game-position sets A and B played out, Stockfish (300k nodes) on each end position, `data/cache/line_ends.jsonl` (16,084 ends, 13,138 quiet and undecided); weights refit on A's line ends, tested on B's. Scale-free measures: within one root, pairs of line ends > 5 win% apart ordered as Stockfish does; line-end regret = Stockfish's best line end minus the chosen one | (1) Calibration: win% RMS 21.0 on B; the side ahead in material is underrated by 9 (0.5-1.5 pawns) to 17-20 win% (1.5-6 pawns); best scale at line ends 1.27 (fitted 0.5); a full refit on A gives B RMS 14.0. (2) Choice: the refit doesn't help (B regret 6.44 -> 6.66, pairs 87.7 -> 88.0%), no single term moves B regret by more than 0.16 (king_zone_attacks x3.95 -> x1.1 best); positional terms at x0.5 (= `MATERIAL_SCALE=1.0`, already tested, neutral for play) A 7.34 -> 6.80, B 6.44 -> 6.22. The search's own choice has regret 6.82 / 6.47 vs material alone (ties by search order) 6.98 / 6.50: the positional terms barely help choose among lines. (3) 310 choices with regret >= 10: our line end has the same material as the best one in 145, more in 117, less in 48; Stockfish's best move at our line's end is quiet in 276 (89%), so the misjudgment is positional, not a tactical horizon | the weights aren't the lever; the terms miss what separates good quiet positions (examples: `data/cache/line_end_regret_examples.json`) |
| What the line-end misjudgments are (2026-12-07; analysis, no engine change): the 145 choices with line-end regret >= 10 where our line end has the same material as the best one (`data/cache/same_material_cases.json`, Stockfish's line from our line end). 62 lose material for us within 12 plies of Stockfish's line, 68 stay level. 17 read by hand: passed pawn blockaded or with the enemy king in front (6: B-0607, B-0689, B-0756, A-0295, A-0040, B-0101); a quiet fork for the side to move, loose pieces (3: B-0156 Rb3, B-0990 ...e5-e4, B-0532); a piece out of play on the rim (3: Na7 / Na3); king caged in the centre (2: B-0068, B-0532); attack, bishop-pair and mobility bonuses without anything concrete (4: A-0735, A-0040, A-0722, A-0939). Detectors in Python on all line ends (`data/cache/line_end_detectors.json`), each fitted as one extra term on A's line ends, tested on B's (scale held at 1.27) | regret change A / B: enemy king in front of a passer -59 cp per square advanced, -0.20 / -0.27 (B RMS 16.52 -> 15.93, the best for calibration); blockaded passer (enemy piece on the stop square) -61, +0.11 / -0.39; fork threat (side to move has a safe quiet move hitting two targets: king, an undefended piece or one worth more) +164, -0.68 / -0.12; loose pieces (attacked and undefended, or attacked by a cheaper piece) -82 each, -0.54 / -0.07; trapped minor pieces nothing. All four: B regret 6.44 -> 5.71, roots better / worse by > 2 win% 84 / 64 (z +1.6), A 77 / 56 (z +1.8, in sample). Compare the existing terms reweighted: best single term -0.16, full refit +0.22. The fork threat is not the earlier `double_attack` term (two pieces already en prise) | next: engine terms for the fork threat, loose pieces and the king in front of a passer, A/B with the keep rule |
| Line-end concepts as engine terms (2026-12-07; from the line-end analysis above): terms `passer_king_front` (advancement of passers with the enemy king ahead on its file or next to it), `passer_blockaded` (enemy piece on the stop square), `fork_threat` (side to move has a safe quiet move hitting two targets), `loose_pieces`; switches `PASSER_KING_FRONT`, `PASSER_BLOCKADED`, `FORK_THREAT`, `LOOSE_PIECES` (cp, 0 = off); counts identical to the Python detectors on 3,000 line ends (after comparing pieces by coarse value: knight = bishop); with all off identical to the baseline, time unchanged. Weights from the line-end fit, three variants chosen in advance | not kept: all four (-48 / -46 / +174 / -88): set A z -2.6 (3.14 -> 3.65), B -0.3, puzzles -0.4, hard top-5 -2.3, endgame -1.7; fork + loose (+173 / -89): -1.4 / -0.9 / +0.7 / top-5 -2.0 / +0.8; passers (-46 / -44): -2.7 / +0.1 / -0.7 / -1.7 / -2.2. Worse on set A, whose line ends gave the weights. At the end of the newly chosen line the fork and loose terms are near 0 (+-3-6 cp on average), so moves change through the rest of the tree (the opponent's replies, quiescence stand-pat, the generator's positional ranking), which a static fit on our line ends can't foresee | no; static line-end fits don't predict search changes (third time: king danger, restrained passers) |
| Weights tuned by search results (2026-12-07): switch `TERM_<key>=factor` scales one term's weight (applied once per request in human-chess-analyze); one pass of coordinate descent over the 22 fitted terms on set A, each tried at x0.5 and x1.5, accepted if set A's mean loss falls by >= 0.03 with more positions better than worse (log: `data/cache/tune/log.jsonl`). Accepted: rook_open_file x1.5, undeveloped_minors x1.5, king_zone_attacks x0.5 (set A 3.14 -> 2.91). king_zone_attacks was also the line-end analysis's best single reweighting (x3.95 -> x1.1) | not kept (below z 2 on set B): all three: set A z +1.4 (in sample), set B 3.18 -> 2.98 (10+ 96 -> 86, 30+ 11 -> 9) z +0.7, puzzles +0.8, hard +1.0, endgame +1.1; king_zone_attacks x0.5 alone: A 3.09 z +1.5, B 3.07 z +1.6 (35 better / 23 worse), puzzles +0.9, hard +1.1, endgame +0.6. Every set the same way. Master games (outside sample; `bench_stockfish.py --set`, new): king_zone_attacks x0.5 January loss 3.81 -> 3.97 (>= 20: 30 -> 32), February 4.01 -> 3.98 (31 -> 32), master's move = ours 237 -> 234 / 255 -> 249, positions better / worse 42 / 39 (z +0.3). Current-engine master baselines: `data/cache/sf_jan_relsafe.json` (loss 3.81, master's move top-1 / top-5 39.5% / 69.0%), `sf_feb_relsafe.json` (4.01, 42.5% / 73.7%) | no: neutral on master games; the `TERM_` switch is a tool for later tuning |
| Relative safety in the generator (2026-12-06, switch `RELATIVE_SAFETY`): a quiet move is unsafe only if the best reply wins more than the opponent could already win before it. Before, anything already en prise ruled out every quiet move that left it there (A-0304: Kh8, because e6 hangs); 9 of the 45 never-generated refuting replies in the miss reports were rejected this way, 5 of them are now proposed | consistent but below z 2: puzzles top-1 +1.7 (15 / 7), top-5 +2.1; hard +1.4 / +1.9; endgame +0.9 / +2.3; set A +1.7 (26 / 15, mean loss 3.18 -> 3.14, 30+ 19 -> 17), set B +1.1 (25 / 18, 3.32 -> 3.18, 30+ 15 -> 11); sets A+B pooled 51 / 33, z 1.96. No set against. Held-out: puzzles +1.4 (12 / 6), hard +1.3 (10 / 5), endgame +1.6 (25 / 15; top-5 +3.5) | **kept** (on by default; bug fix, every set the same way); baselines `*_relsafe.json` |
| Material at full scale (2026-12-06; from A-0304, where every candidate read 56-62% while Stockfish's spread 20-87%). (a) Switch `MATERIAL_SCALE=1.0`: material on the win% curve at scale 1, each positional term keeping its fitted win% effect (positional cp x 0.5). (b) Refit with the scale held at 1.0 (`fit_weights.py --scale 1.0 --max-cp 100000`). (c) The same with mate-scored positions (`--mates` on all phases, a local change, reverted; held-out win% RMSE 14.71 vs the current fit's 14.69, cp MAE 560 vs 616; the endgame terms come back: unstoppable passers x1.12, was 0) | not kept for play: (a) puzzles z +0.8 (top-5 -2.4), endgame -2.3, hard +0.8, set A +0.1, set B +0.7; (b) +0.3 / -0.4 / +1.3 / -0.3 / +0.9; (c) +1.4 / +1.5 / +1.3 / -1.0 / +0.5 (top-5 not hurt), explanations 100% faithful. Calibration on set A (our win% vs Stockfish's for our top 3 moves): current slope 0.58, MAE 16.9 (22.0 in decided positions), top-3 spread 8.3 vs Stockfish's 12.3, "several equal moves" 728 of 1,000; (c) slope 0.74, MAE 13.9 (16.0), spread 10.7, 656 (only move 52 -> 72). (c) is saved as `data/cache/fitted_weights_scale1_mates.json`. Found on the way: the fit's +-1000 cp cut drops 54-99.6% of quiet positions with a material lead >= 3.5 pawns and keeps the compensated ones, so material alone fits at scale 0.64 (all quiet positions, mates as +-3000: 1.08); lifting the cut but fitting the scale goes the other way (scale 0.30, terms x1.5). A first run of (b) and (c) measured the textbook weights by mistake (`--out` writes `use: false` when rule 5 rejects the fit: set `use` to true by hand in an A/B file). The switch, `--mates` on all phases and the refit were reverted (2026-12-06): the scale is wrong, but not the lever now | not now; the cut and the scale need a principled fit later |
| Stockfish 11 as a yardstick (2026-12-07; `compare_eval.py`, `bench_positions.py --uci`) | measurement: SF11's static evaluation only slightly better than ours on quiet middlegames (correlation 0.51 vs 0.44, close pairs 65% vs 64%; endgames 73.5% vs 63.7%); on set A SF11 at depth 4 (~420 nodes) is worse than us (4.12 vs 3.14, z -3.6), at our ~13k nodes much better (2.01, z +4.5; set B 1.76, z +6.8), equal to us at ~3k nodes. The search shape is the bigger lever (section 2) | next: our evaluation in an alpha-beta search with reductions |
| Alpha-beta search with our evaluation (2026-12-07, switch `ALPHABETA`, `AB_NODES`; `src/search/alphabeta.rs`) | at equal time (50k nodes, 34 ms): game positions A 3.14 -> 2.60 (z +3.3), B 3.18 -> 2.47 (z +3.6); puzzles 89.7 -> 94.2% (z +7.4), held-out 90.1 -> 95.0% (z +7.3), endgame 83.2 -> 91.2% (z +9.9), held-out 82.5 -> 92.5% (z +11.8); explanations 100% faithful. Material-only inside it z -3.9. Section 2 | **kept: the default since 2026-12-07** (with the threat search and 9 explained alternatives: A / B z +3.4 / +3.7, masters z +2.1 / +2.7) |
| Win% scale for the classification (2026-12-07, `gap_study.py`): is "several equal moves" (76% of set A) wrong? | no: Stockfish's own top two are within 5 win% in 79% of the same positions; our label agrees with Stockfish's in 74%, and rescaling (0.75-2.0) lowers agreement (72-69%). The weakness is the evaluation's resolution: our cp gap predicts Stockfish's gap with Spearman 0.53, gaps under 50 cp carry almost no information; 60 of 69 moves losing 10+ were called equal (53 middlegame). Section 2 | no; next: fit weights on move pairs |
| Evaluation or search? (2026-12-07): SF11 at our per-position depth on set A; causes of our 150 losses of 5+ (`loss_causes.py`) | measurement: SF11 at our depth is worse than us (3.53 vs 2.59, z -3.5, on ~1.5k nodes vs our 50k): its edge is search efficiency. Our losses: half search errors (line refuted 39, best's line too pessimistic 26, both 10), half misjudged line ends (75), of which SF11's static evaluation orders only 56% right; its biggest differences from ours: threats, king safety, mobility. Section 2 | next: search efficiency (node use), then static threat terms |
| Pruning near the leaves (2026-12-07, switches `AB_FUTILITY`, `AB_LMP`, `AB_SEE`, `AB_MARGIN_SCALE`) | neutral: +1.1 ply at 50k nodes but set A 2.53 (z -0.1); alone 2.60 / 2.57 / 2.68; margins x2 2.56. Existing reverse futility, null move, reductions each worth ~0.1 (z -1.4 / +0.1 / -0.7 when off). Section 2 | kept as switches, off; re-test after ordering / evaluation changes |
| Game-position set C (2026-12-07): 5,000 positions from a 240-game sweep (1320 / 1600 / 2000: 97.5 / 88.1 / 60.6%) | measurement: baseline 2.58 (`posc_ab.json`); the dev set from now on, A + B confirm. Section 2 | |
| Quiescence: delta pruning (`QS_DELTA`), escapes only to SEE-safe squares (`QS_SAFE_ESCAPES`) (2026-12-07, set C) | not kept: delta z -0.7; safe escapes 2.58 -> 2.45, z +1.8 (every phase better, below the bar). Section 2 | safe escapes: yes, with other changes |
| Line-end evaluation study (2026-12-08, `loss_causes.py --play`, set C): what our evaluation misses; K1 king safety, K2 + threats + tempo from a line-end fit | losses 5+: half evaluation, half search; residual follows SF11's king safety (+0.27), material, mobility; our `king_danger` (weight 0) tracks it. K1 z +1.0, K2 z +0.1: not kept. Section 2 | a joint evaluation upgrade, not single terms |
| Faster search at play budgets (2026-12-08): evaluation cache; SF11-style LMR, reverse futility to depth 6, null move; escapes off; 2x nodes (set C play mode, 200k) | cache 1.04x, not kept; shape switches z -0.5 / +1.2 / -0.5 / +0.2, all four +0.9: not kept (switches off); 2x nodes z +2.1 (2.00 -> 1.96): speed is worth little at play budgets, evaluation is the limit. Section 2 | evaluation (the remaining loss); threads for real games |
| Blunder diagnosis, sweep 2026-12-08 (43 moves losing 30+; the full search by node budget; the two moves alone at the root to 50M nodes) | the games searched ~100k nodes (CPU contention); 4M nodes fixes 38 of 43; at 50M our search prefers Stockfish's move in all but 4. Horizon errors, not static misjudgments. Section 2 | diagnosis; adds `root_moves` |
| Weights tuned by the search's chosen moves (2026-12-08, `tune_eval.py`: Stockfish's value of every legal move in 2,500 set-C positions, coordinate descent over 22 terms) | not kept: one step passed on the tuning positions (knight mobility x0.67, z +1.9 = chance for the best of 44); benchmark z -0.8 on the same positions, -0.3 held out; the same change flips to z -1.2 with explanations on. The weights are on a flat optimum. Section 2 | no: new terms, not weights |
| Capture search: captures before escapes (`QS_ORDER`); exact speed-ups (sort only the moves used, skip unweighted threat terms, king-step test before the mate test) (2026-12-07) | `QS_ORDER` not kept (z +0.6, +0.26 ply). Speed-ups kept (same moves): decision 1.41 -> 2.01M nodes/s; UCI play mode 1,450 -> 1,900 nodes per ms at equal time. Section 2 | |
| Futility pruning, safe escapes on top of late-move pruning (2026-12-07, set C) | not kept: z 0.0 / +0.8, both +0.2 (alone, before it: +1.6 / +1.8). Section 2 | no |
| Leaf prunings re-tested on set C (2026-12-07) | futility z +1.6, all three z +2.7; **late-move pruning (`AB_LMP`) z +3.1** (2.58 -> 2.34), A + B pooled z +1.76 (A +0.5, B +2.0), puzzles +1.3, masters +2.1 / -0.2 (master's move = ours up in both). **On by default since 2026-12-07 (user's decision)**; after acceptance held-out puzzles +1.9, hard +1.0 / +1.3, endgame +1.3 / +0.7, explanations faithful. Section 2 | |
| Counter-move and continuation history (`AB_COUNTER`, 2026-12-07, set C) | not kept: z -0.7 (ordering already 91% first-move cutoffs) | no |
| Threat terms, nonlinear king danger, restricted pieces (SF11-style, named; 2026-12-07) fitted with `--only`; and a full mg/eg split refit (`fit_weights.py --split`) | not kept: new terms set C z +0.4; split refit set C z +2.0 and puzzles z +2.9, but A + B z +0.3, masters z +1.0 / +0.2, held-out puzzles z -0.3. Terms kept at weight 0 for explanations and later use; `--split` and `HUMAN_CHESS_WEIGHTS` kept as tools. Section 2 | the weights aren't the lever |
| Play mode: the time of the threat search and the explanation pass spent on the decision (2026-12-07; UCI `Explain=false`) | **kept for UCI, the default** (2026-12-07, decided by the user): at equal time (109 ms, 165k nodes) set A 2.59 -> 2.28 (z +2.4), set B 2.44 -> 2.02 (z +3.9), puzzles top-1 z +2.8. Section 2 | `Explain=true` for explained moves |
