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

### 2.1 Near-ties: why every change is a coin flip

In most positions the engine scores its best few moves as nearly equal, where Stockfish often
separates them. This happens although we already search 5–25x the nodes Stockfish 11 and
Clockwork need for the same move quality (section 3.2): more search doesn't separate the
moves, so the evaluation of the positions they lead to can't tell them apart. Any change of
weights or search then reorders the near-ties, and it fixes about as many moves as it
breaks. This is the mechanism of the plateau.

Picking a different move from Stockfish's, or ranking the near-ties in a different order, is
not in itself a fault. The fault is how often the engine has no real preference.

Measured 2026-12-10 on set C's even half (2,500 positions, those of `tune_eval.py`). Stockfish
19 scored every legal move, each searched alone at 200k nodes
(`data/cache/move_table_c.json`). Our scores: explained mode at 50k nodes, the chosen move
and the 9 re-searched alternatives, each with an exact score
(`data/cache/near_ties_c.json`). "The band" means our candidates within 5 win% of our best
move by our own score.

- **We compress the top of the list.**
  - In 79% of positions (1,965) two or more candidates fall in the band (median 4 moves).
    Within 2 win%, 57% of positions qualify (median 3).
  - Over the same moves, Stockfish's spread is wider: median 5.6 win% against our 3.5, and
    10+ in 32% of positions. Within 2 win%: 3.3 against 1.3, and 10+ in 19%.
  - Over all 10 candidates, Stockfish's spread is 1.5x ours (sd 14.1 against 8.6 win%).
  - Our top two moves are within 1 win% in 40% of positions.
- **Most of the loss comes from inside the band.** Mean loss in these positions:
  - our pick: 2.87 win%;
  - a random pick from the band: 4.87;
  - the band's best move by Stockfish: 0.75.

  The better moves are usually already searched and scored. The engine just sees no
  difference between them and the move it picks.
- **Moves that lose 10+:** 176 of 2,500. Of these, 162 (92%) were labelled "several equal
  moves". In 90 (51%), Stockfish's best move was in our band: we searched it and called it a
  tie.
- **Not "the worst move":** our pick is Stockfish's worst of the band in 8% of positions
  (chance would give 29%), and its worst of all 10 candidates in 0.3%. In play mode at 200k
  nodes, the chosen move falls in Stockfish's bottom half of all legal moves in 2.1% of set
  C. The fault is resolution among near-equal moves, not a habit of picking bad ones. The big
  blunders (30+) are a separate problem: the 2026-12-08 sweep's 43 were horizon errors (4M
  nodes fixed 38).
- **Why every change looks random.** When the top moves differ by 1–2 win% of noise, any
  perturbation reorders them. Moves changed on set C, and how many got better / worse by
  more than 2 win% (play mode at 200k unless marked):

  | change | moves changed (of 5,000) | better / worse |
  |---|---|---|
  | K1 (king-safety weights) | 1,376 | 333 / 307 |
  | K2 (K1 plus threats and tempo) | 1,774 | 427 / 424 |
  | knight mobility x0.67, the control (explained, against `posc_lmp`) | 1,120 | 294 / 314 |
  | twice the nodes | 820 | 218 / 177 |

  A control change that should do nothing changes 22% of moves, about as many as the real
  candidates do. A choice that flips on so small a perturbation isn't robust, and a benchmark
  that counts only the flips can't find a gain smaller than the churn.
- **How this fits `gap_study.py` (section 3.1).** Stockfish's own top two moves are usually
  close too (79% within 5 win%). But our band also holds moves Stockfish rates 10+ worse, and
  we can't tell them from the best ones. So "several equal moves" is an honest statement of
  our uncertainty, not of the position.
- **What follows:** the evaluation needs more work, specifically its power to separate
  positions. Reweighting the current terms only reshuffles the band (section 3.1, four
  methods). The terms lack the information: our static evaluation explains R² 0.21 of
  Stockfish's deep evaluation at line ends, Stockfish 11's 0.31. An evaluation that works
  should leave fewer positions with a band and make the engine's choice stable under small
  perturbations such as the knight-mobility control. Both can be measured on our own scores
  alone, without comparing our order with Stockfish's. Comparing the order directly was
  considered and rejected: it is fragile, and a different order isn't wrong in itself.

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
  almost no information about Stockfish's gaps (Spearman 0.53 overall). Section 2.1
  measures it: in 79% of positions two or more moves fall within 5 win% of our best, where
  Stockfish's spread over the same moves is 10+ in a third of them.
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

### 3.2 The search needs 14x Stockfish 11's and 20x Clockwork's nodes per depth, and 5–25x their nodes for the same move quality

**Nodes to complete each depth** (median; the same 300 set C positions for all three
engines, one thread, up to 2M nodes, 2026-12-10; `search_stats.py` for ours in play mode,
`uci_depths.py` for the others; `data/cache/depthsc_*.json`):

| depth | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| ours | 90 | 488 | 1,799 | 4,452 | 10,223 | 21,336 | 45,397 | 103,384 | 192,783 | 331,625 |
| Stockfish 11 | 57 | 127 | 216 | 413 | 735 | 1,441 | 3,430 | 7,118 | 13,616 | 23,802 |
| Clockwork | 47 | 99 | 170 | 297 | 621 | 1,164 | 2,558 | 4,876 | 8,886 | 16,751 |
| ours / Stockfish 11 | 1.6 | 3.8 | 8.3 | 10.8 | 13.9 | 14.8 | 13.2 | 14.5 | 14.2 | 13.9 |
| ours / Clockwork | 1.9 | 4.9 | 10.6 | 15.0 | 16.5 | 18.3 | 17.7 | 21.2 | 21.7 | 19.8 |

Every position completes depth 10 for the reference engines, and 96% of ours do. The gap
builds at depths 2–5 and then stays about 14x (Stockfish 11) and 20x (Clockwork). **Median
depth completed within a node budget**, which doesn't depend on which positions complete a
depth:

| nodes | 1k | 5k | 13k | 50k | 200k | 400k | 1M | 2M |
|---|---|---|---|---|---|---|---|---|
| ours | 2 | 4 | 5 | 7 | 9 | 10 | 11 | 13 |
| Stockfish 11 | 5 | 7 | 8 | 11 | 13 | 15 | 17 | 19 |
| Clockwork | 5 | 8 | 9 | 12 | 15 | 17 | 19 | 22 |

**Nominal depth isn't the same across engines:** heavier reductions make a "depth" shallower.
Move quality at equal nodes is the comparable measure. Mean loss on set A (1,000 positions,
judged by Stockfish 19; ours in play mode; `data/cache/pos_{sf11,cw,play}_n*.json`;
Stockfish 11's 13k column is `pos_sf11_nodes.json`):

| nodes | 1k | 3k | 13k | 50k | 200k | 800k |
|---|---|---|---|---|---|---|
| Stockfish 11 | 3.76 | 3.07 | 2.01 | 1.33 | | |
| Clockwork | 4.19 | 3.04 | 2.04 | 1.32 | | |
| ours | | | | 2.26 | 2.11 | 1.56 |

- **The two reference engines are the same per node:** Clockwork completes 1–2 more plies
  than Stockfish 11 at every budget, but its moves are no better. Two independently written
  classical engines, with different evaluations and searches, fall on the same curve.
- **We need 5–25x their nodes for the same quality, more as the budget grows** (log-linear
  interpolation on their curve): our 50k nodes match their ~9k (5x), our 200k their ~11.5k
  (17x), our 800k their ~32k (25x). Our losses at 50k and 200k differ by 0.15, about the
  set's noise.
- **Raw speed of the three engines** (`bench`, one thread): Stockfish 11 5.1M nodes per second, ours 2.0M,
  Clockwork 0.95M. Clockwork's figure is probably low: on this ARM machine its SIMD library
  `lps` falls back to plain code, and Clockwork is written for AVX2. At 0.2 s per move we
  search about 380k nodes (set A loss about 1.85 by interpolation); Stockfish 11 searches
  about 1M.
- **A note on old builds:** `origin/main` was 15 commits behind main on 2026-12-10 (before
  late-move pruning). An engine built there lost 2.52 / 2.28 / 1.89 at 50k / 200k / 800k on
  set A. Build from the commit being measured.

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
- **Nodes help us less than they help Stockfish 11 and Clockwork.** For them, 4x the nodes
  gains about 1.0 win% (3k to 13k) and 0.7 (13k to 50k). For us on set A, 4x gains 0.15
  (50k to 200k) and 0.55 (200k to 800k); on set C, 2x gained 0.04 (200k to 400k, 2.00 to
  1.96). At 800k nodes we lose 1.56, still more than their 1.33 at 50k.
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
  the `sf_11` tag before relying on exact counts. The node and loss measurements of both
  (section 3.2) are from builds in scratch space: Stockfish 11 at
  `/tmp/claude-501/sf11/stockfish11`, Clockwork 4194bd6 at
  `/tmp/claude-501/clockwork/src-4194bd6/clockwork` (section 7 says how to rebuild them).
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
| Nodes to complete depth 7 / 10 (set C, median) | 45,397 / 331,625 | 3,430 / 23,802 | 2,558 / 16,751 |
| Depth completed within 200k nodes (median) | 9 | 13 | 15 |
| Mean loss on set A at 50k nodes | 2.26 (play mode) | 1.33 | 1.32 |
| Their nodes for our quality at 50k / 200k / 800k | | ~9k / ~11.5k / ~32k | ~9k / ~11.5k / ~32k |
| Nodes per second (`bench`, one thread) | 2.0M | 5.1M | 0.95M (ARM build without SIMD; see 3.2) |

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

**Decided 2026-12-10 (user): direction 1, rebuild the evaluation.** Directions 2–4 can't help
until the evaluation separates moves (section 2.1). Explanations (direction 5) also depend on
it: an explanation of "several equal moves" in most positions isn't good enough. Labels:
Stockfish 19. Piece placement: named rules, not free piece-square tables. The plan:
`docs/plan-eval-rebuild.md`.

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

- (Done 2026-12-10: Clockwork's nodes per depth and its move quality at equal nodes,
  section 3.2.)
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
  data/positions/game_positions_c.json --n 300 --set AB_NODES=2000000 --set
  THREAT_SEARCH=False`. The same for another UCI engine: `uci_depths.py ENGINE --positions
  data/positions/game_positions_c.json --n 300 --nodes 2000000` (about a minute; counts are
  deterministic, identical per position across runs).
- **Move quality at equal nodes:** `bench_positions.py run --uci ENGINE --go nodes=50000
  --save out.json` (set A by default), and ours with `--set THREAT_SEARCH=False --set
  AB_EXPLAIN=0 --set AB_NODES=50000`.
- **Building Clockwork** (commit 4194bd6, natively on Apple Silicon, without `cmake`):
  `git archive 4194bd6` into a scratch folder; clone `github.com/87flowers/lps` at the commit
  in `vendor/lps_commit.txt` into `vendor/lps`; delete the three unused x86 includes
  (`immintrin.h`, `emmintrin.h`) at the top of `src/movepick.cpp`; write
  `gen/util/version.cpp` from `src/util/version.cpp.in`; then `clang++ -std=c++20 -O3
  -DNDEBUG -mcpu=native -flto -Isrc -Ivendor/lps/include -Ivendor/Pyrrhic` on every
  `src/*.cpp` except `evaltune_main.cpp`, plus `src/tuning/{graph,value}.cpp`,
  `gen/util/version.cpp` and `vendor/Pyrrhic/tbprobe.cpp`. Check: `clockwork bench` must
  print 11,536,935 nodes, the count in the commit's message.
- **Stockfish 11:** built from the `sf_11` tag (the source used is in
  `/tmp/claude-501/sf11/Stockfish-sf_11`). Check: `stockfish11 bench` must print 5,156,767
  nodes, Stockfish 11's published bench count; the build used here does.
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

### 2026-12-10: Clockwork built and measured (section 3.2)

- **Build:** Clockwork 4194bd6, natively on Apple Silicon without `cmake` (section 7). It
  reproduces the commit's bench count exactly (11,536,935), and perft 5 is right.
- **Nodes per depth,** the same 300 set C positions for all three engines (`uci_depths.py`,
  new): Clockwork needs 16,751 nodes for depth 10, Stockfish 11 23,802, ours 331,625. Per
  depth we need ~14x Stockfish 11's nodes and ~20x Clockwork's. The old comparison used
  different sets (ours on C, Stockfish 11 on A) and stopped at depth 7; it gave 13x.
- **Move quality at equal nodes,** set A: Clockwork 4.19 / 3.04 / 2.04 / 1.32 at 1k / 3k /
  13k / 50k, against Stockfish 11's 3.76 / 3.07 / 2.01 / 1.33. The same curve, although
  Clockwork searches 1–2 plies deeper at each budget. Ours in play mode: 2.26 / 2.11 / 1.56
  at 50k / 200k / 800k, the quality of their ~9k / ~11.5k / ~32k. Our 50k result reproduced
  exactly in a second run: the search is deterministic at a fixed node count.
- **Tooling:** `bench_positions.py --uci` now clears the hash of engines without
  Stockfish's "Clear Hash" option by starting a new game for each position. Stockfish's
  behaviour is unchanged.
- **A measurement mistake caught:** the first run of our ladder used an engine built from
  `origin/main`, 15 commits behind main (before late-move pruning). It lost 2.52 / 2.28 /
  1.89 and overstated the gap (8–49x). Build from the commit being measured.
- **What it means for section 5:** the gap is in depth per node and in what each node is
  worth, and it grows with the budget. Two unrelated classical engines agree on the
  achievable curve, so it isn't specific to Stockfish. The cheap checks left are a
  simplified-evaluation Stockfish 11 at equal nodes and our search with a stronger
  evaluation (section 6).

### 2026-12-10: Near-ties measured against Stockfish's value of every move (section 2.1)

- **Question** (raised by the user): does the engine score its top moves as equal where
  Stockfish spreads them, so that any weight change reorders them at random?
- **Data:** set C's even half (2,500 positions) with Stockfish 19's value of every legal move
  (`move_table_c.json`, 200k nodes each), and our explained-mode candidates at 50k nodes
  with exact scores (`data/cache/near_ties_c.json`, about 4 minutes on one core).
- **Result:** confirmed for the top of the list; "picks the worst move" is not supported.
  - Inside our 5-win% band (79% of positions) Stockfish's spread is wider (median 5.6
    against 3.5; 10+ in 32%).
  - Our pick loses 2.87, a random pick from the band 4.87, and the band's best 0.75.
  - Of 176 moves losing 10+, 92% were labelled "several equal moves", and in 51%
    Stockfish's best move was in our band.
  - Our pick is Stockfish's worst of the band in 8% of positions (chance 29%).
  - Changed moves under weight changes, from the existing runs: the knight-mobility control
    changes 1,120 of 5,000 (294 better / 314 worse), K1 1,376 (333 / 307), K2 1,774
    (427 / 424).
- **Verdict:** this is the mechanism of the plateau. We already search 5–25x the nodes the
  reference engines need and still return near-ties, so the evaluation lacks resolution.
  That is a reason to work on the evaluation (direction 1), not on more reweighting.
  Comparing our order inside the band with Stockfish's was considered as a test and
  rejected (user, 2026-12-10): it is fragile, and a different order or move isn't wrong in
  itself.

### 2026-12-10/11: Evaluation rebuild, steps 0 and 1 (`docs/plan-eval-rebuild.md`)

- **Step 0, data:**
  - Set D's sweep: 480 games, levels 1600 / 2000 / 2400, 80 openings, seed 11,
    `--jobs 4` (`data/played/sweep-20261210-d`). Labelling and tests ran on 2–4 other cores
    at the same time, so the engines were not fully free (milder than set C's 10 games at
    once).
  - Training corpus (`eval_corpus.py`, `data/cache/corpus/`), all positions quiet and
    outside the benchmark sets:
    - 1,007,585 Lichess positions (the first 1.5M lines of the evaluation database);
    - 11,247 positions from our own games (`sweep-20261208-play`; set C's and set D's
      sweeps are excluded);
    - positions the search evaluates (`LEAF_SAMPLE`, a new switch: about one in N
      evaluated positions, chosen by hash), up to 10 per root, from the same game positions.
  - Labels: Stockfish 19 at 50k nodes (`data/cache/labels.sqlite`). Chosen on 300 quiet
    Lichess positions against their deep cloud evaluations: correlation 0.977 at 50k, 0.984
    at 200k, 0.986 at 1M, no bias at any count. 4x the nodes doesn't get closer to the deep
    reference. Stockfish 19 does about 0.5M nodes per second on one core here, so a label
    costs about 0.15 s.
- **Step 1, plumbing:**
  - A term now has one or more fitted parameters (a table) and a shape: linear, a curve of
    summed danger units, or endgame scaling.
  - Weights files version 2 (every parameter); version 1 still loads.
  - `human-chess-analyze --export-params`: every parameter's count for both sides, as flat
    binary arrays (a million positions in about a minute).
  - `fit_eval.py`: a joint fit of every parameter by projected Adam, in win% (gradients
    checked against finite differences: relative error below 1e-6).
  - `eval_checks.py`: tests 2–4.
- **Step 1, checks** (no change in play):
  - golden fixtures unchanged;
  - set A at 50k nodes: 0 of 1,000 moves changed;
  - the exported counts reproduce the engine's scores exactly (2,000 positions);
  - today's weights converted to version 2 give identical scores.
- **Baselines** for the offline tests, the current evaluation:
  - test 1: held-out error 12.03 win% on the old fit's Lichess positions; 21.8 on our game
    positions;
  - test 2: line-end R² 0.227, scale-free (each evaluation gets its best win% scale).
    Stockfish 11's static evaluation gets 0.491 by the same method, more than the 0.31 of
    section 3.1, which was measured another way. The target is near 0.49, not 0.31;
  - test 3: 79.0% of set C's even half have 2+ moves within 5 win% of the best (mean 3.55
    moves in the band);
  - test 4: the control (`TERM_mobility_knight=0.67`) changes 22.7% of 2,500 moves.

### 2026-12-11: Evaluation rebuild, steps 2–5 fitted (offline tests 1 and 2)

- **Data:** the fits use a fixed set while the Lichess labelling runs:
  - our game positions (11k);
  - positions sampled inside the search (110k);
  - the first 60k Lichess positions.

  162,538 positions in all; 22% held out, by game or by search root. Every label is
  Stockfish 19 at 50k nodes. 1,500 Adam steps per fit (`fit_eval.py fit games leaves
  lichess:60000 --step N`).
- **Results** (step N = step N's terms, `fit_eval.STEPS`):

  | evaluation | parameters | test 1: held-out error (win%) | test 2: line-end R² |
  |---|---|---|---|
  | today's (`fitted_weights.json`) | 25 terms | 18.63 | 0.227 |
  | step 1: today's terms, refit | 25 | 15.69 | 0.336 |
  | step 2: + material, mobility tables, placement | 40 terms, ~110 | 14.72 | 0.371 |
  | step 3: + king attack curve, shelter, storm | 40 terms, ~140 | 14.36 | 0.426 |
  | step 4: + threats, passed pawns, structure, pieces | 56 terms, ~210 | 13.64 | 0.489 |
  | step 5: + space, endgame scaling | 58 terms, ~215 | 13.27 | 0.488 |
  | Stockfish 11 static (reference) | | | 0.491 |

- **Reading:**
  - Refitting today's terms to Stockfish's labels (step 1) explains part of the gain: 0.227
    to 0.336.
  - The new families add the rest, every step in the same direction, and step 4 reaches
    Stockfish 11's static evaluation on our line ends.
  - Step 5 lowers the fit error but not R²: the line ends hold few drawish endings.
  - The refutation test of the plan ("line-end R² doesn't rise clearly above 0.21") is
    passed.
- **Checkpoint after step 3** (set D, play mode at 200k nodes, `--set THREAT_SEARCH=False
  --set AB_EXPLAIN=0 --set AB_NODES=200000`; the step-3 fit above, via
  `HUMAN_CHESS_WEIGHTS`):
  - Result: mean loss 2.25 to 2.05 win%; 1,160 positions better by more than 2 win%, 951
    worse (z +4.5).
  - Every phase improved: middlegame 2.65 to 2.48, late middlegame 2.00 to 1.75, endgame
    1.57 to 1.39. Losses of 10+ fell from 628 to 549.
  - The move changed in 41% of positions.
  - This is at equal nodes. Step 3's evaluation is about 20% slower (40 positions at 200k
    nodes), so equal time remains to be measured (step 6).
  - Not a keep decision: the plan's direction check before the remaining families.
  - Baseline: `data/cache/posd_base.json` (today's engine, the set D baseline from now on).
    Step 3: `data/cache/posd_step3.json`.
- **Test 3, near-ties** (set C's even half, explained mode at 50k nodes): the share of
  positions with 2+ moves within 5 win% of the best:

  | evaluation | share | mean moves in the band |
  |---|---|---|
  | today's | 79.0% | 3.55 |
  | step 3 | 77.5% | 3.54 |
  | step 4 | 76.2% | 3.46 |
  | step 5 | 76.0% | 3.44 |

  - The better evaluation hardly narrows the band, although it picks better moves within
    it (the checkpoint).
  - The 5 win% threshold is probably too coarse to show the change: by Stockfish 19's own
    scores, 79% of game positions have their top two moves within 5 win% (section 2.1), so
    a band this wide is mostly real.
  - What section 2.1 found wrong was inside the band (our pick vs a random pick from it),
    and the set D result measures that directly.

### 2026-12-11: Evaluation rebuild, step 6 (joint refit on all labels, speed)

- **Labels done:** 1,128,571 positions (Lichess 1,007,585, sampled search positions
  109,739, our game positions 11,247).
- **How much Lichess** (step 5's terms; test 2 decides, set D isn't used to choose):

  | Lichess positions in the fit | line-end R² |
  |---|---|
  | 60k | 0.488 |
  | 120k | 0.488 |
  | 300k | 0.485 |
  | all 1M | 0.475 |

  - With all of it, Lichess outnumbers our own positions 8 to 1 and pulls the fit toward
    human games: worse on our line ends and on our held-out positions.
  - Chosen: games + search positions + the first 120k Lichess positions (216,678; held-out
    error 13.03 win%).
- **Endgame scaling** (endgame puzzles, dev half, step 4 vs step 5): top-1 1,863 to 1,861
  (z −0.2), top-5 +4. Neutral. Kept: it is part of the fitted evaluation, and no step was
  chosen by the puzzles.
- **Speed:**
  - Evaluation alone (2,000 positions): today's 562 ns, step 3 602 ns, step 5 844 ns. The
    structure group (threats, passed pawns, pawn structure, pieces, space) costs 240 ns of
    that.
  - Removing an allocation and simplifying the holes count: about 815 ns.
  - In play mode at 200k nodes, the chosen weights take 1.33x today's time: about 80% of
    the nodes per second, and the search uses a few more nodes. So equal time is 150k nodes
    against today's 200k.
  - Above the plan's stop line (1.5M of today's ~2M nodes per second, 75%), so the pawn
    cache was left for later. By section 2.1, twice the nodes gains only 0.04 win%, so a
    quarter fewer costs about 0.015.
- **First keep run, then withdrawn** (the fit above: Lichess capped at 120k, scale 0.5, at
  150k nodes against today's 200k, equal time):
  - Results: set D 2.25 to 1.89 (z +6.1); A + B pooled z +2.6 (A +0.7, B +3.0); puzzles
    z +2.9 at 50k nodes (+2.0 at equal time); held-out +1.9 (+0.8); hard +2.8 / +1.8;
    endgame +3.1 / +3.3; masters January 2.94 to 2.28 (z +1.9), February 2.90 to 2.30
    (z +2.8); explanations 100% faithful.
  - Not kept: updating the tests showed the evaluation was wrong in won positions, where
    none of these benchmarks can see it (a winning move that keeps the win loses almost
    nothing by Stockfish's measure).
  - In K+P v K with the pawn on a7, the engine played Kb2, not a8=Q. On a7 the pawn's
    bonuses (passed rank, free path, safe advance, unstoppable) were worth about 1,500,
    more than a queen (1,165).
  - The piece values had also drifted (endgame bishop 45, knight 117): each piece counts
    in exactly one entry of its mobility table, so the tables had absorbed the piece
    values.
  - Cause: the loss is in win%, which saturates in won positions, and the training left
    out every position Stockfish scores as mate or beyond 1,000 cp, so the fit never saw a
    won ending.
- **Fixes:**
  1. The mobility tables are anchored at 0 for a typical mobility (knight 4, bishop 6,
     rook 7, queen 13 squares; `fit_eval.ANCHORS`). This loses nothing (the same scores),
     and the material term carries the piece value.
  2. Promotion cap (`fit_eval.PASSER_BONUSES`): a 7th-rank passer's bonuses stay below
     queen minus pawn minus 100.
  3. Scale 1.6 instead of 0.5. At 0.5 the fitted piece values came out 2.5x the textbook
     ones that the search's capture code still uses: delta pruning (captured value + 200),
     a piece left en prise at a line's end, and the candidate generator. Those
     undercharged a hanging piece by 2.5x. At 1.6 the fitted values are near the textbook
     ones (endgame pawn 86, knight 296, bishop 328, rook 506, queen 934).
  4. `--all-labels`: mates (as 100 / 0 win%) and scores beyond 1,000 cp go into the fit
     too (9% of the Lichess positions are mates).
  5. Endgame scaling dropped from the fitted evaluation (code kept, weight 0):
     - Its "no pawns" and "few pawns" features scaled K+Q v K to a sixth.
     - Restricting "no pawns" to leads below a rook made the fit put the weight on "few
       pawns" (0.7–0.8), and K+R v K scored +282.
     - It had been neutral on the endgame puzzles (z −0.2).
- **Result:** the bundled evaluation (`fitted_weights.json`): step 5's terms without
  endgame scaling, fixes 1–4, games + search positions + the first 120k Lichess positions.
  - Fit: held-out error 13.62 win% on the usual positions (13.03 before the fixes);
    line-end R² 0.480.
  - Won endings: it promotes; K+Q v K +1,417, K+R v K +592.
  - Speed: 1.39x today's time per search, so equal time is 144k nodes against 200k.
- **Keep run** (the bundled evaluation, play mode at 144k nodes against today's 200k,
  equal time; puzzles at 50k nodes, and at 36k as equal time):

  | test | before -> after | z |
  |---|---|---|
  | set D (10,000) | 2.25 -> 1.99 (middlegame 2.65 -> 2.47, endgame 1.57 -> 1.22) | +4.1 |
  | set A / B | 2.11 -> 1.70 / 1.87 -> 1.73 (pooled 225 better, 181 worse) | +2.2 / +0.9, pooled +2.2 |
  | puzzles 1–2,000 | 1,898 -> 1,925 (equal time 1,929) | +3.1 (+3.5) |
  | held-out 2,001–4,000 | 1,922 -> 1,933 | +1.3 (+1.2) |
  | hard / held-out | 709 -> 730 / 730 -> 741 | +2.6 / +1.3 |
  | endgame / held-out | 1,836 -> 1,865 / 1,861 -> 1,877 | +2.4 / +1.5 |
  | masters January / February | loss 2.94 -> 2.63 / 2.90 -> 2.55; top-5 73.0 -> 78.2% / 78.2 -> 80.0% | +0.3 / +1.9 |
  | explanations | 8,537 / 8,537 lines faithful | |

  - Kept by the rule: set D z ≥ 2, then A + B pooled ≥ 2, puzzles ≥ 2, and the held-out
    puzzles in the same direction.
  - The fixes cost some of the first run's margins (set D 1.89 then, 1.99 now), the price
    of an evaluation that is right in won endings.
- **Tests updated with the weights:**
  - Golden fixtures rewritten (`UPDATE_FIXTURES=1`).
  - The old tree's mechanics test (4 extensions, Lichess 00Upm) runs with the old weights
    (`tests/fixtures/weights_v1.json`).
  - Bf6 (game positions) holds at 200k nodes, not 50k.
  - The report's Scholar's-mate test now expects ...Qf6 (55.1%) over ...g6 (52.9%).
- **Fixes the tests found:**
  - A plan's move counts against the plan quota, so the stronger positional suggestions no
    longer crowd it out.
  - The material-mode explanation counts the old king terms although they carry no weight.
  - Endgame scaling shows its factor on both sides.
- **Follow-up:** in K+P v K with the pawn on a7, the candidate generator still lists king
  moves before a8=Q (the search plays a8=Q). `promotion_next`, a hand-set 700, is outside
  the fit and the promotion cap.

### 2026-12-11: Rating sweep of the rebuilt evaluation

- **Setup:** the same settings as set D's sweep of the previous engine
  (`sweep-20261210-d`): play mode, 0.2 s per move each, levels 1600 / 2000 / 2400, 80
  openings, seed 11, `--jobs 4` (`data/played/sweep-20261211-ev2`). The two sweeps played
  the same openings with the same colours, so they pair game by game.
  - Equal time: the UCI engine's node budget (200 ms × 1,900 nodes) is only a ceiling. A
    200 ms deadline stops the slower evaluation first: median 0.20 s per move in both
    sweeps. (The previous sweep's mean of 0.9 s comes from a few outliers, one of 995 s,
    probably the machine sleeping.)
  - The previous sweep shared the machine with labelling; this one ran alone.

  | level | before (W-D-L, score, Elo) | after | paired: better / worse, sign z |
  |---|---|---|---|
  | 1600 | 145-8-7, 93.1%, +453 | 146-6-8, 93.1%, +453 | 12 / 11, +0.2 |
  | 2000 | 110-23-27, 75.9%, +200 | 127-23-10, 86.6%, +324 | 44 / 26, +2.2 |
  | 2400 | 53-38-69, 45.0%, −35 | 89-37-34, 67.2%, +124 (95% +77 .. +177) | 75 / 29, +4.5 |
  | all | | | 131 / 66, +4.6 (mean score +0.11 per game, t 5.1) |

- **Rating:** about +120 to +160 Elo against Stockfish's 2000 and 2400 settings; the engine
  is now about Stockfish's 2500 setting (it was about 2400 on 2026-12-08, 50.6%).
- **Our moves** (Stockfish 19 referee, loss in win%):
  - mean 2.1 -> 1.8: middlegame 2.6 -> 2.4, late middlegame 1.8 -> 1.4, endgame 1.4 -> 1.0;
  - blunders (30+) 89 in 18,849 moves -> 53 in 17,973 (4.7 -> 2.9 per 1,000);
  - mistakes (20+) 221 -> 158.
- The gains are largest in the late middlegame and the endgame. That matches set D and
  the endgame puzzles: the fitted endgame terms (passed pawns, material) help most.
