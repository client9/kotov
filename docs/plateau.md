# Why progress stopped (2026-12-10)

A self-contained account of where the engine stands, why the last round of changes stopped
improving it, and how it compares with two classical (hand-crafted evaluation) engines:
Stockfish 11 and Clockwork. Written so that someone with no earlier context can check the
claims and decide what to do next.

The experiment logs that led here (`docs/experiments.md`, `docs/experiments-archive.md`,
about 155 KB together) were removed on 2026-12-10. They are in git:
`git show cc9485d:docs/experiments.md` and `git show cc9485d:docs/experiments-archive.md`.
Everything needed to evaluate this document is summarised below; go to the logs only for the
details of one experiment.

## 1. The engine today

- **Search:** alpha-beta over every legal move (`rust-engine/src/search/alphabeta.rs`). It
  uses iterative deepening within a node budget, principal-variation search, a
  transposition table, killers and history, null move, late-move reductions, reverse
  futility, late-move pruning and a check extension. A capture search runs at the line ends.
  In play mode (`Explain=false`, the UCI default) all the time goes to the decision: 1,900
  nodes per ms, about 2M nodes per second on one core.
- **Explanations:** after the decision, the generator's top 9 alternatives are searched
  again with full windows, so each rejected move has an exact score and a main line. That is
  explained mode, used by the reports and the benchmarks below unless "play mode" is named.
- **Evaluation:** named chess terms, tapered between middlegame and endgame, weights fitted
  to Stockfish evaluations (`rust-engine/src/positional.rs`, `fitted_weights.json`). Section 3
  has the details.
- **Strength:** 240 games at 0.2 s per move for each side (2026-12-08,
  `data/played/sweep-20261208-play`):

  | opponent | score |
  |---|---|
  | Stockfish 1600 | 93.8% |
  | Stockfish 2000 | 76.9% (+209 Elo) |
  | Stockfish 2400 | 50.6% |

  So the engine plays at about Stockfish's own 2400 setting at this time control. That is
  Stockfish's `UCI_Elo` scale, not a human rating. The sweep ran 10 games at once on 10
  cores, so each engine searched about a quarter of its nominal nodes (our moves: ~100k
  instead of 380k).
- **Benchmarks** (`CLAUDE.md` has the commands):
  - Puzzles, top-1: 94.9% (held-out 96.1%); hard set 88.6% / 91.2%; endgame set 91.8% /
    93.0%.
  - Game positions, mean loss in win% judged by Stockfish 19: set C (5,000 positions, the
    development set) 2.34 explained at 50k nodes; **2.00 in play mode at 200k nodes**
    (`data/cache/posc_play200k.json`). Sets A and B: 2.57 / 2.16 explained.

## 2. The plateau

Every change tried since late-move pruning (2026-12-07) has been neutral by the keep rule:
z ≥ 2 on set C, then confirmation on sets A and B. Here z is the sign test on positions whose
loss changed by more than 2 win%.

| change (2026-12-07 .. 12-08) | effect on set C | z |
|---|---|---|
| Futility pruning, SEE-safe escapes (with late-move pruning on) | | 0.0 / +0.8 |
| Counter-move and continuation history | | −0.7 |
| Captures before escapes in the capture search | +0.26 ply | +0.6 |
| Five Stockfish-11-style terms (threats, king danger, restricted pieces), static fit | | +0.4 (12-07); +1.4 (12-08, with late-move pruning) |
| Full middlegame/endgame refit of all weights | A + B didn't confirm (+0.3) | +2.0 |
| Weights tuned by the search's chosen moves (`tune_eval.py`) | best of 44 trials, rejected | −0.8 |
| Stockfish-11-style reductions / reverse futility to depth 6 / null move (play mode, 200k) | +0.12 to +0.17 ply each | −0.5 / +1.2 / −0.5 |
| Plain capture search (no escape moves at line ends) | **+0.8 ply** | +0.2 |
| King-safety weights from a line-end fit (K1) | | +1.0 |
| K1 plus threat terms and tempo (K2) | | +0.1 |
| Evaluation cache | 1.04x speed, exact | not kept |
| **Twice the nodes (200k → 400k, play mode)** | 2.00 → 1.96 | **+2.1** |

Typically 1,100–1,800 of the 5,000 moves change, and about as many get better as worse.

## 3. Why: three causes

### 3.1 The evaluation has too few, too simple parameters, tuned the wrong way

**What it contains:**

| part | count | how it's set |
|---|---|---|
| Material: P 100, N 320, B 330, R 500, Q 900 | 5 | fixed, the same in middlegame and endgame |
| Positional terms defined | 31 | |
| …active (non-zero fitted weight) | 22 | 38 non-zero numbers |
| …at weight 0 | 9 | `threat_by_pawn`, `threat_by_lesser`, `hanging`, `king_danger`, `restricted_pieces`, `passed_pawns`, `king_centre_distance`, `unstoppable_passers`, `promotion_next`* |
| Pawn about to queen (`promotion_next`) | 1 | fixed at 700 |
| Scale from centipawns to win% | 1 | fitted, 0.5 |

\* `promotion_next` is absent from the fitted file but used at its fixed weight of 700.

Each term is a linear count: number of squares, number of open files, advancement in
squares. The fit (`fit_weights.py`, Texel-style) keeps each term's textbook
middlegame/endgame ratio and fits **one multiplier per term**. So the evaluation has 22
fitted multipliers plus the scale: **23 free parameters**. The fit targets Stockfish's
evaluations of quiet positions (Lichess cloud evaluations, `data/evals/`), not game results,
and not the positions our search actually judges.

**Evidence that this caps strength:**
- **Reweighting finds nothing.** Four independent methods found no weight change that helps
  play: the static fit and its middlegame/endgame split refit; a refit on our own line-end
  positions (A fitted, B tested: calibration improved, choice didn't); coordinate descent on
  set A's game results with the old tree; and coordinate descent with Stockfish's value of
  every legal move in 2,500 positions (`tune_eval.py`). The optimum is flat. With linear
  counts there is little to tune.
- **Single new terms reshuffle near-ties.** The earlier line-end terms (`passer_king_front`,
  `passer_blockaded`, `fork_threat`, `loose_pieces`; set A z −2.6), the king-danger term
  (z −2.2 on set A, an earlier version), and K1 / K2: each changes about 30% of moves, with
  fixes and new errors in balance. Static fits on line ends don't predict how the search's
  choices change (found three times).
- **Moves are separated by noise.** "Several equal moves" covers 76% of positions, and
  Stockfish agrees that 79% of them are close. But our centipawn gaps under about 50 cp carry
  almost no information about Stockfish's gaps (Spearman 0.53 overall).
- **Where our evaluation is wrong** (`loss_causes.py --play` on set C,
  `data/cache/loss_causes_c_play.json`): of 616 positions where our move loses 5+ win%, 291
  are misjudged line ends and 325 are search errors.
  - Over 1,229 line ends, our static evaluation explains R² 0.21 of Stockfish's deep
    evaluation; Stockfish 11's static evaluation explains 0.31.
  - Our error correlates most with Stockfish 11's **king safety** (+0.27), then material
    (+0.24) and mobility (+0.18).
  - The worst cases are a king exposed to the enemy queen. We score +900 to +1300 cp in
    positions that are mate or a perpetual; Stockfish 11's king safety says −663 in one case.
  - Our `king_danger` term (Stockfish 11's formula, weight 0) tracks Stockfish 11's king
    safety (r 0.69). The knowledge exists, but as a single weighted term it doesn't move the
    benchmark (K1).

### 3.2 The search needs about 13x Stockfish 11's nodes for the same depth

Nodes to complete each depth (median):

| depth | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| ours (play mode, set C, 2026-12-08) | 90 | 488 | 1,799 | 4,452 | 10,223 | 21,336 | 45,397 | 98,546 |
| Stockfish 11 (set A, 2026-12-07) | 54 | 114 | 206 | 424 | 820 | 1,626 | 3,552 | |
| ratio | 1.7 | 4.3 | 8.7 | 10.5 | 12.5 | 13.1 | 12.8 | |

The two rows come from different position sets (C and A, similar positions from our own
games). The gap builds at depths 2–4 and then stays about 13x. Both grow about 2x per
iteration from depth 5 on.

**Where our nodes go:**
- **The capture search is 70% of nodes:** 3.2 nodes per line end. 0.94 of them are
  "escape" moves: a piece left en prise at a line's end may move away, so a line doesn't end
  with a piece hanging. On top of that come 2.9 mate-probe moves per line end, which cost
  time but are not counted as nodes. Both exist for the explanations: a line must not end in
  a hanging piece or a missed mate-in-1. A standard capture search (captures only) costs
  1.5 nodes per line end.
- **Pruning is light:** 0.36 reduced moves per interior node; null move tried at 5% of
  interior nodes; no aspiration windows, ProbCut, razoring or singular extensions; no
  history in the reductions or pruning.
- **Raw speed:** 2.0M nodes per second. The evaluation takes 26% of the time, legal-move
  generation 14%, position copies 8%, the mate probe's check test 7%. An evaluation cache
  gained only 4%.

**Depth per ply:** Stockfish 11 searching to *our* depth (about 1.5k nodes against our 50k)
lost 3.53 on set A against our 2.59. So per ply our search plus evaluation is not worse. The
whole edge is that Stockfish 11's depth is cheap: at 13k nodes it reaches depth ~9.5 and
loses 2.01; at 50k, 1.33.

**Why importing its pruning didn't help:**
- **Late-move pruning** helped: z +3.1, on since 2026-12-07.
- **Everything else** gained 0.1–0.8 ply and no play: futility, SEE pruning, Stockfish-11
  reductions, reverse futility to depth 6, Stockfish-11 null move, a plain capture search.
- **Nodes help us much less than they help Stockfish 11.** For it, 4x the nodes took the
  loss from 2.01 to 1.33. For us, 2x took it from 2.00 to 1.96. And at 200k nodes we still
  lose 2.00, against Stockfish 11's 1.33 at 50k.
- **Untested hypothesis:** pruning is only safe when the static evaluation is accurate.
  Futility and reverse-futility margins, null move and late-move pruning all trust the
  static score. A coarse evaluation makes those prunings as wrong as the depth they buy is
  right. Stockfish 11 and Clockwork tune their pruning margins *together with* their
  evaluation (SPSA on games). Ours were set by hand (some after Stockfish 11) and never
  tuned.

### 3.3 The benchmark can't see small gains, and set C is used up

- **Resolution:** set C (5,000 positions) resolves about 0.1 win% of mean loss at z 2. The
  effects being tested are now 0.03–0.05. Doubling the nodes, a sure gain, reaches only
  z +2.1.
- **Multiple comparisons:** about 10 variants were tried on set C on 2026-12-08 alone. One
  of them passing at z 2 by chance is likely. Set C is spent as a development set.
- **Game sweeps** (`bench_play.py`) are a rating, not a test. The same engine replayed a
  60-game sweep as 27.5 and 31.5 points. They are also CPU-bound: 10 parallel games on 10
  cores (4 performance, 6 efficiency) give each engine about a quarter of its nominal nodes.
- **Selected positions flatter any change.** The 43 sweep blunders were chosen because the
  engine blundered there, so any perturbation "fixes" 6–8 of 31 (regression to the mean).
  Use a control change (knight mobility x0.67 or tempo x1.5, both neutral on set C) when
  testing on selected positions.

### 3.4 Constraints that are choices, not bugs

- **Every evaluation term must be a named chess concept** (no neural networks). That rules
  out NNUE, the reason modern Stockfish is far stronger. It doesn't rule out tables and
  non-linear functions of named concepts (section 4).
- **Explanations shape the search:** escape moves and the mate probe in the capture search,
  and in explained mode an explanation pass that takes 61% of a move's time. Play mode
  removes the explanation pass but keeps the capture search's escapes.

## 4. Comparison with Stockfish 11 and Clockwork

Stockfish 11 (2020) has the last hand-written Stockfish evaluation. Clockwork
(`/Users/nickg/projects/Clockwork`, github.com/official-clockwork/Clockwork, AGPL-3.0) is a
collaborative engine aiming to pass Stockfish 11 with a hand-crafted evaluation. Its README
puts other modern hand-crafted-evaluation engines at 50–150 Elo short of Stockfish 11.
- **Sources:** Clockwork's numbers below are counted from its source (commit 4194bd6:
  `src/eval_constants.hpp`, `src/evaluation.cpp`, `src/search.cpp`, `src/tuned.hpp`,
  `src/evaltune_main.cpp`). Stockfish 11's are from memory of its source; check them against
  the `sf_11` tag before relying on exact counts. A build of Stockfish 11 used for
  measurements is at `/tmp/claude-501/sf11/stockfish11` (scratch; rebuild from the tag if
  gone).
- **Licences:** Clockwork is AGPL-3.0 and Stockfish GPL-3.0. Study them for ideas and
  structure; don't copy their code or tuned values.

| | ours | Stockfish 11 | Clockwork |
|---|---|---|---|
| **Evaluation parameters** | ~40 numbers, **23 fitted** (22 multipliers + scale) | on the order of 1,000 (approximate) | **~1,350** (670 middlegame/endgame pairs + 9) |
| Material | fixed, the same in middlegame and endgame | middlegame/endgame values + quadratic imbalance table | tuned middlegame/endgame values + 6×6 imbalance table |
| Piece placement | outposts, undeveloped minors | piece-square tables (all pieces) | piece-square tables (368 pairs) |
| Mobility | 1 linear weight per piece | table per piece by number of squares | table per piece by count (66 pairs), non-linear |
| Passed pawns | count, advancement | bonus by rank, king distances, free path, blockers | by rank: base, stoppers, clear path, defended push, blocked; king distances (8 each) |
| Pawn structure | doubled, isolated, central | doubled, isolated, backward, connected by rank, weak | phalanx and defended pawns by rank, doubled, isolated, bishop pawns by count |
| Threats | at weight 0 | by piece type and target, hanging, restricted, safe pawn pushes, slider on queen | pawn / minor / rook threats per target and defended-ness, hanging, pawn-push threats, attacks on the queen |
| King safety | linear counts (shield, zone attacks, open files) | danger units (attackers, weights, safe checks, shelter, storm) **squared** | ring attacks per piece type, flank attack/defence, shelter and storm tables by file and rank, potential checkers, **summed then passed through a sigmoid** |
| Endgame scaling | none | scale factors (opposite bishops, pawnless, ...) | "winnable" (pawn count, symmetry, pawn endgame) + opposite-bishop / pawnless scaling |
| **Tuning target** | Stockfish evaluations of quiet positions (Lichess) | mostly SPSA in games over years (fishtest) | **game results** (win/draw/loss) of its own self-play at 25k nodes per move |
| **Tuning method** | one multiplier per term, least squares | many separate tests | **all parameters jointly**, autograd + AdamW from zero, 450 epochs; the data regenerated as the engine improves |
| **Search tunables** | ~10 constants, set by hand (some after Stockfish 11), never tuned | many, SPSA-tuned | **104**, SPSA-tuned (`src/tuned.hpp`) |
| Capture search | captures (SEE ≥ 0) + escapes + mate probe: 3.2 nodes per line end | captures (+ checks at its first ply) | captures |
| Pruning and reductions | PVS, TT, null move (depth ≥ 3), reductions (from the 4th move), reverse futility (depth ≤ 3), late-move pruning; no aspiration | aspiration, null move with verification, razoring, futility, reverse futility (depth < 7), ProbCut, singular extensions, history-adjusted reductions, move-count pruning, SEE pruning, countermove and continuation history | aspiration, reverse futility (depth ≤ 7), null move with verification, razoring, ProbCut, late-move pruning, futility and SEE pruning scaled by history, quiet-history pruning, singular / double / triple extensions, multicut, reductions adjusted by history, TT state, cut nodes and improving |
| Nodes for depth 7 | ~45,000 | ~3,500 | not measured (no `cmake` here; see section 6) |

**Reading:**
- **Size and shape:** Stockfish 11 and Clockwork have about 50x our evaluation parameters.
  More importantly, every concept has a shape: tables by rank, count or square, and a
  non-linear king safety. Clockwork's terms are still named chess concepts, so this is
  compatible with our design principle; the piece-square tables are the least explainable
  part.
- **Tuning against games, jointly:** both tune against games, not static scores, and tune
  the evaluation and search parameters as a whole. Clockwork fits all evaluation parameters
  at once to game results from its own play; we fit 22 multipliers to Stockfish's opinion of
  quiet positions.
- **Pruning on a trusted evaluation:** their pruning stack is deep and its margins are tuned
  against their own evaluation. Ours is shallow, and its margins were never tuned.

## 5. Proposed directions (not decided)

Listed with a test that could refute each. The user decides; the first two can be combined.

1. **Rebuild the evaluation in Clockwork's style, keeping named concepts.**
   - **What:** give each concept family a shape: mobility and passed pawns as tables,
     middlegame/endgame material, threats per piece type, king safety summed and passed
     through a sigmoid, endgame scaling. That is a few hundred parameters. Tune them jointly
     (logistic loss; numpy suffices for the linear part, the sigmoid needs gradients) on
     positions from our own games, labelled with game results or with Stockfish
     evaluations. Keep explanations by reporting per concept family ("king safety −1.8").
   - **Cost:** several days.
   - **Test:** a fresh development set (set C is spent), the keep rule, then sweeps.
   - **Refuted if:** the jointly tuned evaluation explains no more of Stockfish's deep
     evaluation at line ends than ours (R² 0.21 today; Stockfish 11's static evaluation
     gets 0.31), or it does but play doesn't improve.
2. **A standard capture search in the decision search, escapes only for explanations.**
   - **What:** gives +0.8 ply for free (z +0.2 alone, so neutral). Worth re-testing after
     item 1, since pruning and depth should pay more once the evaluation is better.
   - **Refuted if:** it is still neutral with a better evaluation.
3. **Tune the search constants against our evaluation** (SPSA on games or on set positions)
   instead of borrowing Stockfish 11's.
   - **Refuted if:** tuned margins don't beat the current ones on a fresh set.
4. **A more sensitive benchmark first:**
   - all game-position sets pooled (7,000), or a new set D of 10,000+ from fresh sweeps
     (run sweeps with `--jobs 4` or fewer so the engines aren't starved);
   - and, for search changes, a node-based self-play match (our engine vs itself).
5. **Accept the strength and return to the project's goal.** The engine is about
   Stockfish 2400 at 0.2 s. Explanation quality, salience rules and human-likeness may
   matter more than Elo now.

## 6. Cheap checks before deciding

- **Clockwork's nodes per depth** on our positions: `brew install cmake`, build it (the
  build clones `github.com/87flowers/lps`), then run
  `bench_positions.py run --uci <clockwork> --go nodes=50000` and its `info depth` lines.
  This confirms whether its search is as node-efficient as Stockfish 11's with a
  hand-crafted evaluation.
- **Stockfish 11 with its evaluation simplified** (e.g. material only via its source) at
  equal nodes: how much of its strength is the search alone? This tests the hypothesis that
  pruning needs an accurate evaluation.
- **Our search with a strong evaluation:** an engine-internal hook that asks Stockfish 11's
  `eval` at line ends is too slow for play. On 100 positions at fixed depth it would show
  whether our search plus a better evaluation closes the gap.

## 7. How to reproduce the key numbers

- **Set C in play mode, 200k nodes:**
  `bench_positions.py run --positions data/positions/game_positions_c.json --set
  THREAT_SEARCH=False --set AB_EXPLAIN=0 --set AB_NODES=200000 --compare
  data/cache/posc_play200k.json`. About 3 minutes when Stockfish's results are cached
  (`data/cache/stockfish.sqlite`).
- **Nodes per depth and node shares:** `search_stats.py --positions
  data/positions/game_positions_c.json --n 300 --set AB_NODES=380000`.
- **Causes of losses and the comparison with Stockfish 11:** `loss_causes.py run
  data/cache/posc_play200k.json --play --set AB_NODES=200000 --sf11 <stockfish11> --save
  out.json`, then `loss_causes.py report out.json`.
- **Weights from a file without a rebuild:** `HUMAN_CHESS_WEIGHTS=path` (same format as
  `fitted_weights.json`). Single-term scaling: `--set TERM_<key>=factor`.
- **Search only some root moves:** the analyze request's `root_moves` (UCI list), e.g. to
  score a played move and Stockfish's alone at the root.
- **Search-shape switches (off by default):** `AB_LMR_SF`, `AB_RFP_DEPTH`, `AB_NULL_SF`,
  `AB_FUTILITY`, `AB_SEE`, `AB_COUNTER`, `QS_ORDER`, `QS_SAFE_ESCAPES`, `QS_DELTA`,
  `STAND_PAT_ESCAPES=False`.
- **Rating sweep:** `bench_play.py --play-mode --levels 1600 2000 2400 --openings 40 --seed
  7` (~50 minutes; mind the CPU contention noted in 3.3).

## 8. Everything tried, in one list

Kept items are marked; everything else was neutral or worse and is off or removed. Details:
the removed logs (`git show cc9485d:docs/experiments.md`, section 3 there is the full
index).

- **Search, kept:**
  - alpha-beta over every move instead of the candidate tree (the largest gain: game
    positions z +3.3 / +3.6, puzzles +7);
  - late-move pruning (set C z +3.1);
  - play mode, the decision gets all the time (z +2.4 / +3.9);
  - exact capture-search speed-ups (1.4x);
  - root checks and extensions; opening book; repetition = draw; the threat at the root;
  - the mate proof (unproven mates marked);
  - stand-pat escapes and the leaf mate probe (for explanations).
- **Search, not kept:**
  - deeper or wider candidate trees; reply width 8;
  - deepening close calls;
  - futility, SEE pruning, margins x2;
  - counter-move / continuation history; generator order inside alpha-beta;
  - delta pruning, SEE-safe escapes, captures before escapes;
  - Stockfish-11-style reductions, null move, reverse futility to depth 6;
  - no escapes;
  - an evaluation cache.
- **Evaluation, kept:** the named positional terms (vs material only: z −3.9 inside
  alpha-beta); the endgame terms, pawn-structure plans and `king_stuck_centre` (for
  explanations); `promotion_next`.
- **Evaluation, not kept:**
  - double-attack, king-attack and king-danger terms (three versions);
  - restrained passers;
  - `passer_king_front`, `passer_blockaded`, `fork_threat`, `loose_pieces`;
  - hunted queen (z +3.0 but dropped as a one-symptom patch);
  - material at full scale;
  - the five Stockfish-11-style terms;
  - K1 / K2.
- **Weights, not kept:**
  - halved or textbook weights;
  - full refits (with endgame terms, middlegame/endgame split);
  - line-end refit;
  - search-tuned on the old tree (`TERM_`);
  - search-tuned with a Stockfish move table (`tune_eval.py`).
- **Measurements:**
  - Stockfish 11 as a yardstick;
  - "evaluation or search";
  - "several equal moves" is about right (`gap_study.py`);
  - line-end error analyses;
  - the blunder diagnosis (the sweep's 43 blunders are horizon errors: 4M nodes fixes 38;
    the games ran on ~100k nodes);
  - the line-end study of 2026-12-08 (`loss_causes.py --play`).

## 9. Recording new experiments

Add new results at the end of this file, under "Log since 2026-12-10": what was changed,
decided in advance, the numbers (mean loss, 10+ / 30+, better / worse, z) and the verdict,
including negative results.

## Log since 2026-12-10

(none yet)
