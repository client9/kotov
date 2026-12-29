# Where the engine stands

A self-contained account of the engine as it is now, the numbers any change is measured
against, how changes are tested, what limits the engine, and what has already been tried.
Read it before changing the search or the evaluation. The ordered backlog is
`docs/todo.md`.

History is in git, not here:
- `git show aebce50:docs/plateau.md`: why progress stopped on 2026-12-10, the comparison
  with Stockfish 11 and Clockwork, and the full log of the evaluation rebuild (steps 0–7,
  the withdrawn first keep run, the keep run).
- `git show cc9485d:docs/experiments.md` and `git show cc9485d:docs/experiments-archive.md`:
  every experiment before 2026-12-10.
- `docs/plan-eval-rebuild.md`: the rebuild's plan (done). Where it cites
  `docs/plateau.md`, read the version in git above.

## 1. The engine

- **Search** (`rust-engine/src/search/alphabeta.rs`): alpha-beta over every legal move,
  with iterative deepening within a node budget. It uses principal-variation search, a
  transposition table, killers and history, null move, late-move reductions, reverse
  futility, late-move pruning and a check extension. A capture search runs at the line
  ends, with "escapes" (a piece left en prise may move away) and a mate-in-1 probe, so that
  no explained line ends in a hanging piece or a missed mate. The capture search is 69% of
  the nodes.
- **Play mode** (`Explain=false`, the UCI default; `--set PLAY_MODE=True` in benchmarks;
  `search::Options::play_mode`): all the time goes to the decision, and since 2026-12-12 the
  search prunes more (a plain capture search without the escapes, Stockfish-11-style
  reductions, SEE and futility pruning). Explained mode keeps the escapes, so the two modes
  can choose different moves (decided by the user).
  **Explained mode** (the reports, the puzzle benchmarks): a threat search first, then the
  decision, then the generator's top 9 alternatives re-searched with full windows, so each
  rejected move has an exact score and a main line.
- **Evaluation** (`rust-engine/src/positional.rs`, weights in `fitted_weights.json`,
  version 2; rebuilt 2026-12-11):
  - Named chess concepts, each a term with one or more fitted parameters (a table by rank,
    count or kind) and a middlegame/endgame pair per parameter, tapered by phase (0–24).
  - 52 fitted terms, 190 parameters, plus `promotion_next` (a pawn that queens next move;
    hand-set at 700, outside the fit).
  - Families:
    - material (fitted values per piece) and imbalance (knights / rooks with many pawns,
      the rook pair, the bishop pair);
    - mobility tables per piece by safe squares;
    - piece placement by named rules (centralised and rim knights, centralised bishops,
      long diagonals, outposts, advanced centre and wing pawns);
    - king safety: an attack curve (danger units, squared in the middlegame), the pawn
      shelter by file and rank, pawn storms;
    - threats by attacker and target, hanging pieces, safe pawn pushes that attack;
    - passed pawns by rank (free path, safe advance, king distances, blockade);
    - pawn structure (isolated, doubled, backward on open files, connected, islands,
      holes);
    - pieces (rook on open files and the 7th, rook behind a passer, minor behind a pawn,
      trapped rook, bad bishop);
    - king activity and the endgame terms (centre distance, passer race, rule of the
      square).
  - 19 defined terms carry no weight: the old linear terms the tables replaced
    (`mobility_*`, `king_shield`, `king_zone_attacks`, `king_open_files`, `passed_pawns`,
    `passed_advance`, `threat_by_*`, `king_danger`, `restricted_pieces`), terms the fit
    set to zero (`king_corner`, `passed_supported`, `backward_pawns`, `space`,
    `material_lead`) and `endgame_scaling` (dropped, section 6).
  - Score in win%: Lichess's curve on `scale × cp`, scale 1.6. The fitted piece values
    stay near the textbook ones (endgame pawn 86, knight 296, bishop 328, rook 506, queen
    934). This matters because the search's capture code still uses textbook values (delta
    pruning, a piece en prise at a line's end, the candidate generator).
  - Fitted jointly (`fit_eval.py`, `make fit`) to Stockfish 19 at 50k nodes on 241k
    positions: our own game positions (11k), positions sampled inside our search (110k) and
    the first 120k Lichess positions. Held-out error 14.0 win%.
- **Explanations:** every main line ends in a position whose named terms add up to the
  score (100% faithful on 8,537 lines). Differences between lines are named by family (king
  safety, threats, pawn structure, ...; `positional::Family`), with the largest terms behind
  each.
- **Speed:**
  - The evaluation takes about 815 ns, 1.45x the previous one's 562 ns.
  - A search takes 1.2–1.4x the previous engine's time per node: 1.39x in play mode at
    200k nodes, 1.23x at 2M.
  - Nodes per depth are unchanged. On 300 set C positions, the median nodes to complete
    depth 7 / 10 / 13 are 44,810 / 325,481 / 973,923, against 45,397 / 331,625 before.
  - Play mode searches about 1,000 nodes per ms (median of 40 positions; 10th to 90th
    percentile 870 to 1,415). Since 2026-12-12 its timed moves stop on the clock, not on a
    node rate; explained mode still turns time into nodes (`NODES_PER_MS` 300).

## 2. The baseline

The evaluation of 2026-12-11 (aebce50, `fitted_weights.json`); play mode with the pruning of
2026-12-12, the search round of 2026-12-16 and, since 2026-12-21, ProbCut and the code
review's fixes (sets D and F: files `*_play4.json`, at 576k `*_play4_576k.json`; the other sets
and earlier: `*_play3.json`; `*_play2.json` before the search round). Explained mode is unchanged since aebce50 (files
`*_ev2.json`). The games row was played before the pruning. Saved runs are in `data/cache/`;
compare a change against them with `--compare`.

| benchmark | result | file |
|---|---|---|
| Game positions, set D (10,000; dev set), play mode at 144k nodes | mean loss 1.69 win%: middlegame 2.04, late middlegame 1.44, endgame 1.13; 425 moves lose 10+, 29 lose 30+ (before ProbCut and the fixes: 1.73, 438 / 39; before the search round: 1.85, 485 / 40; before the pruning: 1.99, 527 / 59) | `posd_play4.json` |
| Set F (16,613; confirmation), same settings | 1.69: middlegame 2.02, late middlegame 1.33, endgame 1.08; 732 / 54 (before ProbCut and the fixes: 1.74; before the search round: 1.81) | `posf_play4.json` |
| Set D / set F at 576k nodes (for changes whose effect grows with depth) | D 1.39: middlegame 1.71, late 1.17, endgame 0.90; 325 / 12. F 1.43: 1.73 / 1.10 / 0.91; 581 / 32 (before ProbCut and the fixes: 1.46 / 1.46) | `posd_play4_576k.json`, `posf_play4_576k.json` |
| Set G (16,072), same settings | 1.67: middlegame 1.96, late middlegame 1.39, endgame 1.14; 676 / 55 (before: 1.76) | `posg_play3.json` |
| Set E (8,155), same settings | 1.83: middlegame 2.29, late middlegame 1.41, endgame 0.82; 366 / 24 (before: 1.91) | `pose_play3.json` |
| Set A / set B (1,000 each), same settings | 1.39 (26 / 3) / 1.47 (36 / 1) (before: 1.64 / 1.63) | `posa_play3.json`, `posb_play3.json` |
| Puzzles 1–2,000, explained at 50k (top-1 / 3 / 5) | 96.5 / 98.7 / 99.2% (since the ranking fix of 2026-12-21; before 96.2 / 98.5 / 99.2) | `search_rank.json` (before: `search_ev2.json`) |
| Puzzles 2,001–4,000 (held-out) | 96.9 / 98.9 / 99.3% (before 96.7 / 98.8 / 99.3) | `heldout_rank.json` (before: `heldout_ev2.json`) |
| Hard puzzles, dev / held-out (top-1) | 92.1% / 93.0% (before 91.2 / 92.6) | `hard_rank.json`, `hard_heldout_rank.json` |
| Endgame puzzles, dev / held-out (top-1) | 93.6% / 94.5% (before 93.2 / 93.8) | `endgame_rank.json`, `endgame_heldout_rank.json` |
| Masters January 2024, moves 9–40 (600 positions): Stockfish loss, ours vs the masters' | 2.63 vs 1.20; our move loses 20+ in 2.0% (masters 1.0%); master's move our top-1 / top-5 45.3 / 78.2% | `sf_jan_ev2.json` |
| Masters February 2024 | 2.55 vs 1.83; 2.2% (1.8%); 49.7 / 80.0% | `sf_feb_ev2.json` |
| Explanations (1,000 puzzles) | 8,537 / 8,537 lines faithful | |
| Line-end R², test 2 (1,229 line ends) | 0.480 (Stockfish 11's static evaluation 0.491) | |
| Near-ties and control, tests 3 and 4 (set C's even half, explained at 50k) | 76.6% of positions have 2+ moves within 5 win% of the best (3.46 moves in the band); knight mobility x0.67 changes 21.8% of moves | `bands_ev2.json` |
| **Rating**, play mode at 120 s + 1 s, 160 games per level (e688908, 2026-12-16) | **2877 on Stockfish 19's `UCI_Elo` scale (95% 2845 .. 2909)**, about Skill Level 11: 72.5% against 2700, 61.9% against 2800. Our moves lose 1.0 win% (middlegame 1.2, late middlegame 0.8, endgame 0.5); 8 blunders (30+) in 15,482 judged moves. Before the search round (20a1494, 2026-12-12): 2813 (2782 .. 2843); paired by game 113 better, 77 worse (z +2.6) | `data/played/rating-20261216-120+1` |
| **Against full-strength Stockfish 19** limited by nodes per move, play mode at 120 s + 1 s, 160 games per count (e688908, 2026-12-17) | 65.3% against 2,000 nodes, 45.3% against 4,000: **even at about 3,400 nodes per move** (95% about 3,000 .. 4,100), against our ~2.4M (measured). On the clock at full strength: 1 draw, 39 losses in 40 games | `data/played/sfnodes-20261217-120+1`, `sffull-20261216-120+1` |
| **Against Stockfish 11** (hand-written evaluation) limited by nodes per move, same conditions (2026-12-17) | 54.4% against 40,000 nodes, 27.2% against 80,000: **even at about 44,000 nodes per move** (95% 38,000 .. 50,000), against our 2.2M (50x); Stockfish 19 needs 13x fewer than Stockfish 11. Full strength on the clock: 1 draw, 39 losses in 40 games | `data/played/sf11nodes-20261217-120+1`, `sf11full-20261217-120+1` |
| Against Stockfish 11 with us at 0.2 s per move (about 140k nodes), 160 games per count (2026-12-17) | 68.8% against 11,000 nodes, 35.0% against 23,000: **even at about 16,600 nodes per move** (95% 14,900 .. 18,500), against our 140k (8.4x, against 50x at 120 s + 1 s): the gap grows with time | `data/played/sf11nodes-20261217-02s` |
| **Against Clockwork** (modern search, hand-written evaluation, about our speed) limited by nodes per move, play mode at 120 s + 1 s, 160 games per count (2026-12-18) | 51.2% against 62,000 nodes, 31.6% against 125,000: **even at about 65,000 nodes per move** (95% 50,000 .. 76,000), against our 2.3M (35x). Full strength on the clock: 2 draws, 38 losses in 40 games | `data/played/cwnodes-20261218-120+1`, `cwfull-20261217-120+1` |
| Games vs Stockfish, play mode, 0.2 s per move each, 160 games per level (e688908, 2026-12-16) | 1600 97.5%; 2000 89.1% (+364 Elo); 2400 75.9% (+200, 95% +152 .. +256); one rating fitted to all three 2527 (95% 2479 .. 2576). Our moves lose 1.5 win% (middlegame 1.8, late middlegame 1.1, endgame 0.7); 35 blunders (30+) in 16,762 moves. Before the search round (`sweep-20261212-play2`): 98.4 / 88.8 / 70.6%, 2498; paired by game 74 better, 60 worse (z +1.2) | `data/played/sweep-20261216-play3` |

Against the previous engine (2026-12-08 evaluation, 23 fitted parameters), at equal time:
- set D 2.25 → 1.99 (z +4.1); A + B pooled z +2.2;
- puzzles z +3.1, held-out +1.3; hard +2.6 / +1.3; endgame +2.4 / +1.5;
- masters top-5 73.0 → 78.2% / 78.2 → 80.0%;
- the same 480 sweep openings: 2000 75.9 → 86.6%, 2400 45.0 → 67.2%; paired by game 131
  better, 66 worse (z +4.6), about +140 Elo.

Not re-measured since the rebuild: the masters' opening slice (moves 1–12, with the book:
loss 1.6 against the masters' 0.3 before).

## 3. How a change is tested

The rule is in `CLAUDE.md` ("Rule for keeping a change"). The working details:

- **The scorecard** (`scorecard.py run --old BUILD [--confirm]`, since 2026-12-22) measures a
  change on everything at once, the old build against the new one. One measure decides; with
  every measure voting, seven independent ones would pass a useless change about 15% of the
  time.

  | measure | role |
  |---|---|
  | mean loss on set D, then set F, at equal time | decides: paired t ≥ 2 on both |
  | moves losing 20+ win%; each game phase | veto when clearly worse (t ≤ -2) |
  | explained lines add up to their score | veto below 100% |
  | time per node | sets the new build's nodes (equal time) |
  | moves a small weight change flips, depth, nodes per depth, 10+ / 30+ counts, near-ties | diagnosis only |
  | Elo | not in the scorecard: a match, on bundles that passed |

  - **No keeping for explanations alone** (decided by the user, 2026-12-28): a new evaluation
    term that doesn't improve play is noise in the explanation. The rule of 2026-12-22
    allowed it if the explanations clearly improved and play was shown safe; nothing was kept
    under it.
  - **Mean loss already is a blunder measure:** moves losing under 2 win% make 8% of set D's
    total, moves losing 5+ make 71%. Ignoring the first 2 win% of each loss gave
    nearly the same t on eight past comparisons (1.48 → 1.51, 2.15 → 2.21, 10.5 → 9.6). Blunder counts are too rare to decide: 29 moves losing
    30+ on set D, and ProbCut with its fixes took them 39 → 29 on set D but 48 → 54 on set F.
  - Each side's results are cached by a hash of the build and the settings. Keep a copy of the
    build of `main` to compare with: `data/cache/engines/kotov-<commit>`.

- **Game positions** (`bench_positions.py`): our move in fixed positions from our games
  against Stockfish, judged by Stockfish 19, paired with `--compare`.
  - **The test (since 2026-12-15): the paired mean** of the loss change over all positions,
    t = mean / standard error ≥ 2, on set D, then one run on set F. It needs 200+ changed
    moves (`MIN_CHANGED`). Calibrated on null changes (log, 2026-12-15): on set D its
    standard error (about 0.03 win% for 2,000 changed moves) matches the spread of null
    runs' means, so it resolves about 0.06 win%. The sign test (positions whose loss changed
    by more than 2 win%) is still printed but no longer decides: changes of 2-5 win% are
    mostly swaps among near-equal moves, half its count, and they dilute it.
  - **Set D** (`game_positions_d.json`, 10,000 positions from a 480-game sweep of the
    previous engine) is the dev set. A run
    takes 10–20 minutes, mostly Stockfish judging the changed moves (cached in
    `data/cache/stockfish.sqlite`).
  - **Set F** (`game_positions_f.json`, 16,613 positions from `sweep-20261214-f`, opening
    seed 23, none in sets A-E) confirms, since 2026-12-15. Use it once per change, never to
    choose. Baseline `posf_play4.json`. The first run on it takes hours (Stockfish judges
    every position once); later runs take about as long as set D's.
  - **Set E** (`game_positions_e.json`, 8,155 positions from the rebuilt engine's sweep)
    confirmed from 2026-12-12 to 2026-12-14 (twice, for bundles not kept).
  - **Sets A and B** (1,000 each) confirmed before that, pooled. They are small: a true effect
    at z 2 on set D shows about z 0.9 on them.
  - **Set C** (5,000) is spent as a dev set: about ten variants were chosen on it. It
    remains the home of offline tests 2–4.
  - Standard settings, the baseline's: play mode at 144k nodes, `--set
    PLAY_MODE=True --set AB_NODES=144000`. A change that alters
    speed is compared at equal time: scale its node count by its measured time ratio
    (time 40 positions at 200k nodes, as in the rebuild).
- **Puzzles** (`bench_search.py`, explained mode at 50k nodes): the first 2,000 to choose,
  the held-out 2,001–4,000 only after acceptance. Hard and endgame sets the same way.
- **Masters** (`bench_stockfish.py`) at milestones only.
- **Evaluation changes have offline tests too** (`eval_checks.py`, `fit_eval.py`); they
  cost minutes, not hours:
  1. held-out fit error in win% (`fit_eval.py fit` prints it);
  2. line-end R² (`eval_checks.py lineends [--weights FILE]`): how much of Stockfish's
     deep evaluation at our search's line ends the static evaluation explains,
     scale-free;
  3. near-ties (`eval_checks.py bands`): the share of positions with 2+ moves within 5
     win% of the best, by our own scores;
  4. control stability (`bands --control TERM_knight_mobility=0.67`; the control must scale
     a term that carries weight, or it changes nothing): the share of chosen
     moves a small irrelevant change flips.

  Tests 1 and 2 choose between fits; set D decides.
- **Rating sweeps** (`bench_play.py --play-mode`) are a rating check, not a keep test: the
  unchanged engine replayed a 60-game sweep 27.5 after 31.5. Two sweeps of the same openings
  and seed pair game by game, which makes a sweep a test of large effects (2026-12-11:
  z +4.6). Run with `--jobs 4` or fewer, alone on the machine. More parallel games starve
  the engines: at 10 games on 10 cores each searched a quarter of its nodes.

**Pitfalls learned:**
- **Never test by order agreement with Stockfish** (decided by the user, 2026-12-10).
  Picking a different move, or ranking near-equal moves in a different order, isn't wrong
  in itself. Test by Stockfish's loss on the move we play.
- **Churn is large.** A control change that should do nothing (knight mobility x0.67)
  changes about 22% of the chosen moves (21.8% now, 22.7% with the previous evaluation),
  with as many better as worse. A real gain must exceed that churn, which is why set D is
  10,000 positions.
- **Selected positions flatter any change.** Positions chosen because the engine blundered
  there improve under any perturbation (regression to the mean): 6–8 of 31 sweep blunders
  were "fixed" by neutral changes. Use the control on selected positions.
- **Benchmarks can't see a won position played badly.** A move that keeps a win loses
  almost nothing by Stockfish's measure. The first rebuild passed every benchmark while
  refusing to promote in K+P v K (section 6). Check won endings by hand (the tests in
  `rust-engine/tests/` now do) after any evaluation change.
- **Build from the commit being measured.** An engine built from a stale branch once
  overstated a gap 2–3x. `rust_client.py` refuses a stale build of the main tree, but not
  an engine passed with `HUMAN_CHESS_ENGINE`.
- **Don't rebuild while a benchmark runs:** later steps of a chained run load the new
  binary.

## 4. What limits the engine now

- **Middlegame choices.** The middlegame is now most of the loss:
  - set D: middlegame 2.04 (59% of the total loss) against late middlegame 1.44 and endgame
    1.13;
  - masters: our moves lose 2.6 against the masters' 1.2–1.8.

  Our losses of 5+ on set D are still about half search errors and half misjudged line ends
  (606 and 522 of 1,128, `loss_causes.py --play`, 2026-12-22; 659 and 635 of 1,294 on
  2026-12-11; 325 and 291 on set C before the rebuild). Among losses of 10+, search errors
  lead 268 to 157. By family, our king safety and threats vary half as much between the line
  ends as Stockfish 11's (log, 2026-12-22).
- **Search efficiency.** Measured on 2026-12-10/11, before play mode's extra pruning
  (`search_stats.py` and `uci_depths.py`, the same 300 set C positions, median nodes to
  complete a depth):

  | depth | 4 | 7 | 10 |
  |---|---|---|---|
  | ours (2026-12-11) | 4,590 | 44,810 | 325,481 |
  | Stockfish 11 | 413 | 3,430 | 23,802 |
  | Clockwork | 297 | 2,558 | 16,751 |

  - Ours needed about 14x Stockfish 11's nodes and 20x Clockwork's per depth.
  - In games (2026-12-17, play mode at 120 s + 1 s): Stockfish 11 matches us at about 44k
    nodes per move against our 2.2M (50x), Stockfish 19 at 3,400 (650x). Stockfish 11
    gains 202 Elo per doubling against us there, so the ratio grows with time: at 0.2 s per
    move it is 8.4x (log). Clockwork, as fast as we are per node, matches us at about 65k
    (35x, 2026-12-18).
  - Move quality at equal nodes (set A): Stockfish 11 loses 2.01 at 13k nodes and 1.33 at
    50k; Clockwork the same, 2.04 / 1.32.
  - Ours: 1.39 at 144k nodes since the search round of 2026-12-16, close to Stockfish 11 at
    50k. On 2026-12-11 it was 1.70, Stockfish 11's quality at about 24k (6x the nodes); with
    the previous evaluation, our 200k matched their 11.5k (17x).
  - So the evaluation closed much of the gap; the search is the larger part of what is
    left.
  - Raw speed (`bench`, one thread): Stockfish 11 5.1M nodes per second, the previous
    engine 2.0M (now about 1.4x slower per node), Clockwork 0.95M (an ARM build without
    its SIMD).
  - Where our nodes go: the capture search is 69% (3.05 nodes per line end, 0.95 of them
    escapes, plus 2.9 uncounted mate probes). A plain capture search costs 1.5 per line
    end. (Measured 2026-12-10/11, before play mode's plain capture search, extra pruning,
    aspiration windows and ProbCut; razoring, singular extensions and history in the
    reductions were tried and not kept.)
  - Untested hypothesis: pruning is only as safe as the static evaluation it trusts.
    Futility, reverse futility, null move and late-move pruning all trust the static
    score. With the previous evaluation, everything beyond late-move pruning gained
    0.1–0.8 ply and no play. Those switches still exist (section 7), and the evaluation is
    now at Stockfish 11's static quality on our line ends. The retest
    paid: four of them together passed on sets D and E (log, 2026-12-12).
- **What nodes are worth: 0.17 win% per doubling** (set D, play mode, 2026-12-11): mean loss
  1.99 at 144k nodes, 1.83 at 288k, 1.66 at 576k, with no sign yet of flattening.
  - A change that only saves nodes can't gain more than the nodes it saves. A ply costs about
    1.9x the nodes, so a switch worth 0.1–0.2 ply can gain 0.03 at most, below what set D
    resolves (about 0.07).
  - With the previous evaluation, on other sets and budgets: set C, twice the nodes (200k to
    400k) 2.00 → 1.96 (z +2.1); set A, 4x the nodes, 0.15 (50k to 200k) and 0.55 (200k to
    800k; 1,000 positions, so noisy).
  - Stockfish 11 and Clockwork on set A, 4x the nodes: about 1.0 (3k to 13k) and 0.7 (13k to
    50k).
- **Near-ties.** Before the rebuild, 79% of positions had 2+ moves within 5 win% of our
  best. Stockfish's own top two moves are that close in 79% of game positions, so a band
  this wide is mostly real. What was wrong was inside the band:
  - our pick lost 2.87, a random pick from the band 4.87, the band's best by Stockfish
    0.75;
  - Stockfish's spread over the same moves was 1.5x ours.

  The rebuild improved the choice inside the band (set D) but hardly narrowed it (76.6%),
  and the choice is still about as easy to flip (test 4: 21.8% against 22.7%).
- **Known evaluation oddities:**
  - `promotion_next` (700) is outside the fit and the promotion cap. With the pawn on a7
    in K+P v K, the candidate generator lists king moves before a8=Q (the search plays
    a8=Q).
  - The fitted middlegame pawn is worth 22: the pawn's value is spread over the pawn
    terms (centre, advance, connected). The capture code uses 100.
  - Endgame scaling is dropped. Drawish endings (opposite bishops, rook endings with
    pawns on one wing) have no term.
- **Leaving the book:** before the rebuild, moves 9–12 were as weak as before the book
  existed. Not re-measured.

## 5. Comparison with Stockfish 11 and Clockwork

Stockfish 11 (2020) has the last hand-written Stockfish evaluation. Clockwork
(`/Users/nickg/projects/Clockwork`, github.com/official-clockwork/Clockwork, AGPL-3.0) is a
collaborative engine aiming to pass Stockfish 11 with a hand-crafted evaluation.
- **Licences:** Clockwork is AGPL-3.0 and Stockfish GPL-3.0. Study them for ideas and
  structure; never copy their code or tuned values.

| | ours | Stockfish 11 | Clockwork |
|---|---|---|---|
| Evaluation parameters | 190 fitted (middlegame/endgame pairs) | on the order of 1,000 | ~1,350 (670 pairs) |
| Piece placement | named rules | piece-square tables | piece-square tables (368 pairs) |
| King safety | danger units, squared; shelter and storm tables | danger units, squared | ring attacks, shelter and storm tables, through a sigmoid |
| Endgame scaling | none (dropped) | scale factors | "winnable" plus scaling |
| Tuning | jointly, to Stockfish 19's evaluations (projected Adam, in win%) | SPSA in games over years | jointly, to its own self-play game results (autograd, AdamW) |
| Search constants | ~10; 7 tuned by SPSA in self-play (2026-12-16) | many, SPSA-tuned | 104, SPSA-tuned |
| Pruning | PVS, TT, null move, reductions, reverse futility (depth ≤ 3), late-move pruning; play mode adds aspiration, futility, SEE pruning and ProbCut | all of these, plus razoring, singular extensions, history in reductions | adds the same, plus multicut and double / triple extensions |
| Capture search | play mode: captures; explained mode: captures + escapes + mate probe (3.05 nodes per line end) | captures (+ checks at its first ply) | captures |
| Set A loss at equal nodes | 1.39 at 144k | 1.33 at 50k, ~1.70 at ~24k | 1.32 at 50k |

Builds used for the measurements are in scratch space: Stockfish 11 at
`data/cache/engines/stockfish11` (git-ignored, since 2026-12-17), Clockwork 4194bd6 at
`data/cache/engines/clockwork` (git-ignored, since 2026-12-17). Section 7 says how to rebuild them if
the scratch space was cleared.

## 6. Refitting the evaluation: what the rebuild taught

`make fit` reproduces the bundled weights:
1. `fit_eval.py export` counts every parameter for both sides (`human-chess-analyze
   --export-params`, cached in `data/cache/fit/`).
2. `fit_eval.py fit` fits them by Adam with projection after each step:
   - each parameter keeps its chess sign;
   - tables stay monotone where chess says so;
   - the mobility tables are anchored;
   - passed-pawn bonuses are capped.

The training data: `eval_corpus.py` builds the corpora (`data/cache/corpus/`); labels are
in `data/cache/labels.sqlite`, Stockfish 19 at 50k nodes, 1.13M positions.

What went wrong in the first fit, and why the settings are what they are:
- **Mates and big scores must be in the training** (`--all-labels`). The loss is in win%,
  which saturates in won positions, and the first fit never saw one: a pawn on a7 was
  worth more than a queen, and the engine didn't promote.
- **Anchor the mobility tables** (`fit_eval.ANCHORS`: knight 4, bishop 6, rook 7, queen 13
  squares at 0). A piece is in exactly one entry of its table, so unanchored tables absorb
  the piece values (an endgame bishop came out at 45).
- **Cap the passer bonuses** (`fit_eval.PASSER_BONUSES`): a 7th-rank passer's bonuses stay
  below queen minus pawn minus 100.
- **Keep the scale near 1.6**, so the fitted piece values stay near the textbook values the
  capture code uses. At scale 0.5 they came out 2.5x larger, and a hanging piece was
  undercharged 2.5x.
- **Don't drown our positions in Lichess positions.** Line-end R² by the number of Lichess
  positions in the fit: 0.488 with 60k or 120k, 0.485 with 300k, 0.475 with all 1M.
  Lichess positions come from human games, ours from our search.
- **Endgame scaling** (6 features, code kept, weight 0): it scaled K+Q v K to a sixth.
  Restricted to small leads, it put its weight on "few pawns" and K+R v K scored +282.
  It was neutral on the endgame puzzles. A version that only scales known drawish endings
  is open.
- **Choosing fits:** tests 1 and 2 only. Set D decides once, at the end; puzzles never
  choose.
- Line-end R² by family (fit of 162k positions; the step numbers are `fit_eval.STEPS`):
  - the previous evaluation 0.227;
  - its terms refit to Stockfish 0.336;
  - adding material, mobility tables and placement 0.371;
  - the king attack curve, shelter and storm 0.426;
  - threats, passed pawns, structure and pieces 0.489;
  - space and endgame scaling 0.488.

## 7. Tools and reproduction

- **Game positions:**
  `bench_positions.py run --positions data/positions/game_positions_d.json --set
  PLAY_MODE=True --set AB_NODES=144000 --jobs 9 --save out.json --compare
  data/cache/posd_play4.json`. Set F (the confirmation): `game_positions_f.json` against
  `posf_play4.json`; at 576k nodes against `pos{d,f}_play4_576k.json`. Play mode before
  ProbCut (`*_play3.json`): add `--set AB_PROBCUT=False`. Sets E / G against `pos{e,g}_play3.json`. Sets A / B: `game_positions.json` /
  `game_positions_b.json` against `posa_play3.json` / `posb_play3.json`. Play mode before the
  search round of 2026-12-16 (`*_play2.json`): add `--set AB_COUNTER=False --set
  AB_ASPIRATION=0 --set QS_DELTA=False --set AB_RFP_MARGIN=120 --set AB_FUT_BASE=100 --set
  AB_FUT_SLOPE=150 --set AB_SEE_SLOPE=100 --set AB_LMR_BASE=0.5 --set AB_LMR_DIV=1.65 --set
  AB_NULL_BASE=3`. The play mode before 2026-12-12 (the `*_ev2.json` runs): `--set
  THREAT_SEARCH=False --set AB_EXPLAIN=0` in place of `PLAY_MODE`.
- **Puzzles:** `bench_search.py data/puzzles_bench.csv --limit 2000 --jobs 9 --save
  out.json --compare data/cache/search_rank.json`. Held-out: `--offset 2000 --limit 2000`
  against `heldout_rank.json` (the hard and endgame sets likewise against `*_rank.json`). Hard: `data/puzzles_hard.csv`, `--limit 800`, then `--offset
  800 --limit 800`. Endgame: `data/puzzles_endgame.csv`, 2,000 + 2,000.
- **Masters:** `bench_stockfish.py data/broadcast/broadcast_2024-01.pgn --source broadcast
  --positions 600 --jobs 9 --save out.json` (February: `broadcast_2024-02.pgn`).
- **Explanations:** `bench_explain.py data/puzzles_bench.csv --limit 1000 --jobs 9`.
- **Rating sweep, paired with the baseline:** `bench_play.py --play-mode --levels 1600 2000
  2400 --openings 80 --seed 11 --jobs 4 --out data/played/<run>`. It takes about 2 hours
  (the last one's game files span 1.7).
  Pair it with `sweep-20261216-play3` by game index (same opening and colour).
- **A rating:** `bench_play.py --play-mode --clock 120+1 --levels L1 L2 --openings 80 --jobs 4`,
  at levels we score near 50% against. The machine has 4 fast cores: no more than 4 games at
  once, and nothing else running.
- **A candidate without rebuilding:** `HUMAN_CHESS_WEIGHTS=path` (any weights file
  version); `--set TERM_<key>=factor` scales one term; `HUMAN_CHESS_ENGINE=path` runs
  another engine build (e.g. a clone with a code change) under every Python tool.
- **Self-play** (search changes, screening): `selfplay.py match --a SETTINGS --b SETTINGS
  --nodes 50000 --pairs 1600 --sprt 0 10 --jobs 10` (switches as `NAME=VALUE,...`; at most
  an hour). Tuning: `selfplay.py spsa --params FILE --steps N`. Openings:
  `data/cache/selfplay_openings.json` (`selfplay.py openings`, 14 minutes).
- **Nodes per depth and where nodes go:** `search_stats.py --positions
  data/positions/game_positions_c.json --n 300 --set AB_NODES=2000000 --set
  THREAT_SEARCH=False` (9 minutes). The same for another UCI engine: `uci_depths.py ENGINE`.
- **Another engine on the game positions:** `bench_positions.py run --uci PATH --go
  nodes=N`.
- **Causes of losses** (line end misjudged or search error, with Stockfish 11's view):
  `loss_causes.py run <saved bench_positions run> --play --set AB_NODES=144000 --sf11
  <stockfish11> --save out.json`, then `loss_causes.py report out.json`.
- **Search-shape switches** (off in explained mode; play mode turns on `AB_LMR_SF`,
  `AB_FUTILITY`, `AB_SEE` and `STAND_PAT_ESCAPES=False`): `AB_MARGIN_SCALE` (a factor on
  the futility and reverse-futility margins), `AB_LMR_SF`, `AB_RFP_DEPTH`,
  `AB_NULL_SF`, `AB_FUTILITY`, `AB_SEE`, `AB_COUNTER`, `QS_ORDER`, `QS_SAFE_ESCAPES`,
  `QS_DELTA`, `STAND_PAT_ESCAPES=False` (a plain capture search, +0.8 ply).
  `rust_client.switches()` lists them all.
- **Another engine at fixed nodes** (2026-12-17): `bench_play.py --play-mode --seed 11
  --jobs 4 --clock 120+1 --levels nodes:N:PATH ...` (or `sfnodes:N` for Stockfish 19).
  Scout at 4x steps with `--openings 10`, then play `--openings 80` at two counts a factor 2
  apart around the scouting's 50% point, and run `fit_nodes.py RUN` (the 50% node count,
  Elo per doubling, 95% intervals by resampling openings). The engines are in
  `data/cache/engines/`.
- **Building Clockwork** (commit 4194bd6, natively on Apple Silicon, without `cmake`):
  1. `git archive 4194bd6` into `data/cache/engines/src/clockwork-4194bd6`.
  2. Clone `github.com/87flowers/lps` at the commit in `vendor/lps_commit.txt` into
     `vendor/lps`.
  3. Delete the unused x86 includes at the top of `src/movepick.cpp`.
  4. Write `gen/util/version.cpp` from `src/util/version.cpp.in`.
  4b. Give the search thread a large stack. `Worker` in `src/search.{hpp,cpp}` starts a
     `std::thread`, which on macOS gets 512 KB, and deep endgame searches overflow it. The
     engine dies with SIGBUS (exit -10) at a selective depth of 34 to 52, for example
     `8/k7/3p4/p2P1p2/P2P1P2/8/8/K7 w` at `go nodes 8000000`. On 2026-12-17 this crash killed the
     first scouting run. The fix: start the thread with `pthread_create` and a
     `pthread_attr_setstacksize` of 64 MB (a static trampoline calls `thread_main`), and join
     it with `pthread_join`. The bench count does not change.
  5. Compile with `clang++ -std=c++20 -O3 -DNDEBUG -mcpu=native -flto -Isrc
     -Ivendor/lps/include -Ivendor/Pyrrhic`: every `src/*.cpp` except `evaltune_main.cpp`,
     plus `src/tuning/{graph,value}.cpp`, `gen/util/version.cpp` and
     `vendor/Pyrrhic/tbprobe.cpp`.
  6. Output `data/cache/engines/clockwork` (in zsh, split the source list with `bash -c`).
     Check: `clockwork bench` must print 11,536,935 nodes (about 1M nodes per second).
- **Stockfish 11:** build from the `sf_11` tag (the source tarball from
  `codeload.github.com/official-stockfish/Stockfish/tar.gz/refs/tags/sf_11`, unpacked in
  `data/cache/engines/src/sf11`): `make -C src all ARCH=general-64 COMP=clang arch=arm64
  EXTRACXXFLAGS="-DUSE_POPCNT -mcpu=native"` (`all`, not `build`: its sanity check doesn't
  know arm64), then copy `src/stockfish` to `data/cache/engines/stockfish11`. Check: `bench`
  prints 5,156,767 nodes (5.2M nodes per second).

## 8. Tried and not kept

Details are in the git history above. Items marked † were tried only with the previous
evaluation. They may deserve a retest now, since the reasons they failed (an evaluation
that couldn't separate moves) no longer hold to the same degree.

- **Search, kept:**
  - alpha-beta over every move (replaced a candidate tree of 3–5 moves per ply);
  - late-move pruning;
  - play mode;
  - exact capture-search speed-ups;
  - check extension, repetition as a draw, the opening book;
  - stand-pat escapes and the leaf mate probe (needed by the explanations).
- **Search, neutral:**
  - futility pruning †, SEE pruning †, margins x2 †;
  - Stockfish-11-style reductions †, null move †, reverse futility to depth 6 †;
  - counter-move and continuation history †;
  - a plain capture search † (+0.8 ply, z +0.2);
  - captures before escapes †, SEE-safe escapes †, delta pruning in the capture search †;
  - an evaluation cache † (1.04x);
  - deepening close calls; generator order inside alpha-beta.
- **Evaluation, before the rebuild:** single new linear terms (double attack, fork threat,
  loose pieces, passer with the king in front, hunted queen, restrained passers) and
  reweightings of the old terms. They reshuffled near-ties. Four reweighting methods found
  a flat optimum: a static fit, a line-end fit, coordinate descent on games, and
  `tune_eval.py` with Stockfish's value of every move. The rebuild replaced this line of
  work: refined concepts, fitted jointly.
- **Rebuild variants:**
  - endgame scaling (above);
  - all 1M Lichess positions (worse on our line ends);
  - scale 0.5 (piece values off the textbook scale).

## 9. Log since 2026-12-11

Record every experiment here, including negative results. Write what was changed, what was
decided in advance, the numbers (mean loss, 10+ / 30+, better / worse, z) and the verdict.
Update section 2 when a change is kept.

### 2026-12-11: Baseline re-measured for this document

- Nodes per depth with the new evaluation (300 set C positions, 2M nodes): unchanged from
  the previous engine. Depth 7 / 10 / 13 median 44,810 / 325,481 / 973,923.
- Time per node: 1.23x the previous weights at 2M nodes (100 positions; 164 s against
  202 s, run side by side).
- Line-end R² of the bundled weights: 0.480 (Stockfish 11's static evaluation 0.491; the
  previous evaluation 0.227).
- Tests 3 and 4 on the bundled weights (set C's even half, explained mode at 50k nodes,
  `data/cache/bands_ev2.json`):
  - near-ties: 76.6% of 2,495 positions have 2+ moves within 5 win% of the best (3.46
    moves in the band); the previous evaluation had 79.0% (3.55);
  - control: knight mobility x0.67 changes 21.8% of 2,500 moves (previously 22.7%).
  - The old control, `TERM_mobility_knight=0.67`, now changes 0.0%: it scales a replaced
    term that carries no weight. The new control scales the knight mobility table. The two
    perturbations are not identical: the table is anchored at 0 for four squares, so the
    same factor moves fewer centipawns.
  - Reading: the choice among near-equal moves is better (set D) but no more stable. A
    perturbation of one term still flips one move in five.

### 2026-12-11: What each pruning switch is worth in depth (probe)

`search_stats.py` on the first 100 set C positions, play mode at 144k nodes, one switch at a
time. Depth only; no move quality was measured. Mean completed depth, baseline 8.39:

| switch | mean depth | gain (plies) |
|---|---|---|
| `STAND_PAT_ESCAPES=False` (a plain capture search) | 9.13 | +0.74 |
| `AB_MARGIN_SCALE=0.31` | 8.89 | +0.50 |
| `AB_FUTILITY` with `AB_MARGIN_SCALE=0.5` | 8.73 | +0.34 |
| `AB_LMR_SF` | 8.64 | +0.25 |
| `AB_MARGIN_SCALE=0.5` | 8.60 | +0.21 |
| `AB_SEE` | 8.55 | +0.16 |
| `AB_FUTILITY` | 8.53 | +0.14 |
| `AB_RFP_DEPTH=6` | 8.45 | +0.06 |
| `AB_NULL_SF` | 8.42 | +0.03 |

- **The margins date from win% scale 0.5.** The scale is 1.6 now, so the same centipawn
  margin is 3.2x wider in win%. Reverse futility still cuts at a similar rate: 39.8% of
  interior nodes, against 43.3% with the previous weights in the same engine. So nothing
  broke, but there is room to tighten. `AB_NULL_SF`'s 370 cp step (Stockfish 11's 185 at
  scale 0.5) would be about 116.
- **Verdict:** `AB_RFP_DEPTH=6` and `AB_NULL_SF` leave the list of switches to retest;
  `AB_MARGIN_SCALE` joins it (tested 2026-12-12, next entry).

### 2026-12-11: Search or evaluation next? Search

No engine change. The rule was fixed before the results: gain per doubling = half the drop in
set D's mean loss from 144k to 576k nodes; 0.10 or more means search, under 0.05 evaluation,
in between the larger loss cause decides.

- **Nodes** (set D, play mode, against `posd_ev2.json`; `posd_ev2_n288k.json`,
  `posd_ev2_n576k.json`):

  | nodes | mean loss | middlegame | late middlegame | endgame | 10+ / 30+ | better / worse | z |
  |---|---|---|---|---|---|---|---|
  | 144k | 1.99 | 2.47 | 1.68 | 1.22 | 527 / 59 | | |
  | 288k | 1.83 | 2.31 | 1.47 | 1.12 | 472 / 44 | 513 / 350 | +5.5 |
  | 576k | 1.66 | 2.08 | 1.35 | 1.04 | 402 / 32 | 780 / 474 | +8.6 |

  - Gain per doubling 0.170 (standard error 0.018): 0.167, then 0.173.
  - The middlegame gains most over the two doublings (0.40, against 0.33 and 0.18).
- **Loss causes** (`loss_causes_d_ev2.json`; 1,294 losses of 5+, none skipped): search 659
  (our line refuted 317, the line for the best move too pessimistic 235, both 107); line ends
  misjudged 635. In the middlegame 426 and 393; among losses of 10+, 314 and 213.
  - In the misjudged group Stockfish's deep search prefers the end of its own line in 91%;
    our evaluation prefers our line's end in 57% (median margin 7 cp; 66% and 19 cp on set C
    before the rebuild). Stockfish 11's static evaluation sides with Stockfish in 65%.
  - The table by category was ignored: most new terms have no category in the tool.
- **Verdict:** search next, by the rule. The evaluation causes as many of the losses, so its
  second round follows.
- **Reading:** a doubling gained 0.04 with the previous evaluation and 0.17 now. That fits the
  idea that depth pays only when the evaluation can separate moves, but the two were measured
  on different sets and budgets, so it isn't a controlled comparison. Nor does it show that
  depth bought by pruning is worth as much as depth bought by nodes.

### 2026-12-12: Pruning on the new evaluation: confirmed, on in play mode

Three runs fixed in advance, set D in play mode at 144k nodes against `posd_ev2.json`.

| variant | mean loss | middlegame / late / endgame | 10+ / 30+ | better / worse | z |
|---|---|---|---|---|---|
| baseline | 1.99 | 2.47 / 1.68 / 1.22 | 527 / 59 | | |
| bundle: plain capture search, margins x0.31, `AB_LMR_SF`, `AB_SEE`, `AB_FUTILITY` | 1.91 | 2.29 / 1.71 / 1.19 | 495 / 48 | 771 / 681 | +2.4 |
| plain capture search alone (`STAND_PAT_ESCAPES=False`) | 1.92 | 2.38 / 1.60 / 1.19 | 518 / 41 | 731 / 672 | +1.6 |
| margins x0.31 alone (`AB_MARGIN_SCALE=0.31`) | 2.02 | 2.46 / 1.79 / 1.21 | 528 / 51 | 625 / 688 | −1.7 |

- Time per node (40 set C positions at 200k, one thread, idle machine), against the baseline:
  bundle 0.94x, plain capture search 0.98x, bundle without the margins 0.98x. Equal nodes
  slightly understates the variants.
- The tighter margins buy half a ply and lose play, if anything. The current margins stay.
- **Next step, fixed before its result:** one ablation, the bundle without the margin change.
  Whichever bundle has the higher z on set D gets one confirmation run on set E, which it must
  pass at z ≥ 2.

Results:

| run | mean loss | middlegame / late / endgame | 10+ / 30+ | better / worse | z |
|---|---|---|---|---|---|
| set D, bundle without the margins | 1.99 → 1.85 | 2.25 / 1.61 / 1.18 | 527 → 485 / 59 → 40 | 753 / 625 | +3.4 |
| **set E, the same (the one confirmation run)** | 2.06 → 1.91 | 2.57 → 2.39 / 1.61 → 1.48 / 0.93 → 0.87 | 463 → 394 / 44 → 32 | 666 / 568 | **+2.8** |

- **Confirmed:** `STAND_PAT_ESCAPES=False`, `AB_LMR_SF`, `AB_SEE`, `AB_FUTILITY` together. The
  gain is 0.14 win% on set D (standard error 0.04) and 0.15 on set E (0.05), nearly a
  doubling of the nodes. Set D's figure is the best of four variants, so set E's is the one
  to quote.
- Taking the margins out of the bundle gained 0.06 (standard error 0.04): not significant by
  itself, but it agrees with the margins' own run.
- With the previous evaluation the same kind of bundle was neutral (z +0.9, set C).
- **Switched on in play mode only** (decided by the user). `search::Options::play_mode` is the
  one definition, used by the UCI engine and by `--set PLAY_MODE=True`. Explained mode keeps
  the escapes: without them a line can end with a piece silently left en prise.
- **Checks of the switch:**
  - sets D and E through `PLAY_MODE` reproduce the confirmed runs, every move;
  - sets A and B: 1.70 → 1.64 and 1.73 → 1.63 (z +1.4 each);
  - explained mode gives identical responses on 150 positions, and the UCI engine's moves
    equal `PLAY_MODE`'s on the same 150.
- **Won endings played out** against full-strength Stockfish (144k nodes against 100k; 10
  textbook endings and 60 set D endings that Stockfish scores at +2.5 or more): the old search
  won 56 of 70, the new one 58, and each lost 2. All the textbook wins were won except queen
  against rook, which both drew by the 50-move rule. About a fifth of the game endings aren't
  converted by either (`data/cache/won_endings/`).
- Not tested: explained mode with the three switches that don't touch the escapes.

### 2026-12-12: The UCI clock, and a game clock for rating runs

- **The fault:** play mode turned time into nodes at 1,900 per ms, and the engine now searches
  about 1,000. With a game clock it overspent its plan 1.8x (20 s + 0.1 s: 1.93 s for a planned
  1.08 s). At 120 s + 1 s the 5M-node cap stopped it early. At a fixed time per move the hard
  deadline ended the search, which discards a better move found in the unfinished depth.
- **The fix:** `Extras::time_up` ends the decision on the clock as if the node budget had run
  out, so that move counts. A timed move is capped at 30M nodes (about 430 MB). Measured on 25
  positions: 0.195 s for 0.2, 1.075 s for 1.08, 6.795 s for 6.8. The effect on play wasn't
  measured by itself. Fixed-node results (every benchmark) are unchanged.
- `bench_play.py --clock 120+1` plays with a game clock (a flag loses), and the summary fits
  one rating to all levels.
- **Why 120 s + 1 s:** Stockfish 19 fits `UCI_Elo` to CCRL Blitz approximately (`search.h`),
  and a limited level picks its move at depth 1 + level. On 60 set D positions it got there
  within 0.2 s every time at 2400 and 2600, 34 times at 2800 and 3 times at 3000 (the machine
  was busy). So up to about 2600 more time helps only us, and 0.2 s is too short from 2800.
- **The old "about 2500" is soft:** the sweep's levels imply 2053 (1600), 2324 (2000) and 2524
  (2400); one rating fitted to all three is 2436 and fits them badly. Lopsided scores don't
  rate us; the levels must be near 50%.

### 2026-12-12: Rating pilot at 120 s + 1 s, and the book under a clock

`data/played/pilot-20261212-120+1` (194521c, 20 games per level, 82 minutes, no time losses):

| level | W-D-L | score |
|---|---|---|
| 2400 | 19-0-1 | 95.0% |
| 2600 | 12-7-1 | 77.5% |
| 2800 | 4-7-9 | 37.5% |

- One rating fitted to all three: 2777 (95% 2700 .. 2854). It only chooses the levels for
  the full run: 2700 and 2800 are nearest 50%. It isn't comparable with the sweep's 2436:
  the time control, the pruning and the clock handling all changed.
- Our moves lose 1.1 win% (middlegame 1.4), 4 blunders (30+) in 2,554 moves.
- **A fault it showed:** 72 of our moves took 7 to 12.8 s against a plan of at most 6.8. In a
  book position the decision is followed by a check of each book move, each with the
  decision's whole budget. That ran into the hard time limit, which also discards the book's
  choice, so timed play-mode games (the earlier sweeps too) mostly didn't play the book.
- **Fixed:** in book positions the decision gets a third of the time, and the book moves
  together as many nodes as it took. On the pilot's 10 openings the engine now plays a book
  move every time, in 0.08 s of 0.2 and 3.6 s of 6.8. Fixed-node results are unchanged.
- Still open: explained mode has the same fault under a clock (12.3 s of a planned 6.8 in book
  positions).

### 2026-12-12: The rating at 120 s + 1 s

`bench_play.py --play-mode --clock 120+1 --levels 2700 2800 --openings 80 --seed 11 --jobs 4`
at 20a1494 (7.8 hours), `data/played/rating-20261212-120+1`:

| level | W-D-L | score | rating it implies |
|---|---|---|---|
| 2700 | 83-48-29 | 66.9% | 2822 |
| 2800 | 46-70-44 | 50.6% | 2804 |

- **2813 (95% 2782 .. 2843)**, about Skill Level 10 (10.0 .. 10.9). Resampling whole openings
  gives the same range. The two levels agree, unlike the old sweep's.
- No time losses; no move over its plan (longest 6.8 s): the clock and book fixes hold.
- We score 66% with White and 52% with Black over both levels.
- **What it isn't:** a human or Lichess rating. `UCI_Elo` approximates the CCRL Blitz list,
  and all the opponents are weakened Stockfish. The range covers chance only. Four games at
  once cost each engine 13% of its speed (909 nodes per ms against 1,045), which makes it
  slightly low if anything.
- It doesn't say how much today's changes gained: the sweep's 2436 was at 0.2 s per move, with
  the old pruning and the book mostly lost. The paired 0.2 s sweep (next entry) does.

### 2026-12-12: The 0.2 s sweep after the pruning, clock and book fixes

`bench_play.py --play-mode --levels 1600 2000 2400 --openings 80 --seed 11 --jobs 4` at e9ff378
(engine as 20a1494), `data/played/sweep-20261212-play2`, paired by game index with
`sweep-20261211-ev2` (all 480 games: same colour, same opening moves):

| level | before | after | games better / worse | sign z |
|---|---|---|---|---|
| 1600 | 93.1% | 98.4% | 13 / 2 | +2.84 |
| 2000 | 86.6% | 88.8% | 30 / 25 | +0.67 |
| 2400 | 67.2% | 70.6% | 53 / 45 | +0.81 |
| all | 82.3% | 85.9% | 96 / 72 | +1.85 |

- One rating fitted to all three levels: 2436 → 2498 (95% 2452 .. 2544); to 2000 and 2400
  only: 2470 → 2504. About +35 to +60, short of z 2 overall; only the 1600 games alone pass.
- Our moves' loss 1.8 → 1.6 win% (middlegame 2.4 → 2.0, late middlegame 1.4 → 1.2, endgame
  1.0 → 1.1); blunders (30+) 53 → 55, endgame 8 → 12. These are different games, so
  the per-move numbers aren't paired.
- Consistent with the game positions (set D z +3.4, set E z +2.8 for the pruning): a gain, but
  480 games at these levels can't resolve one this size. Not a keep test; the change was kept on
  the game positions.
- At 0.2 s per move we rate about 2500; at 120 s + 1 s, 2813. The limited levels pick their
  move within 0.2 s either way, so the extra time helps only us.

### 2026-12-12: Set E, a confirmation set

`data/positions/game_positions_e.json`: 8,155 positions from `sweep-20261211-ev2`, all the
out-of-book positions of 39 of its 80 openings that aren't in sets A–D. Baseline
`data/cache/pose_ev2.json`: mean loss 2.06 (middlegame 2.57, late middlegame 1.61, endgame
0.93), 463 losing 10+, 44 losing 30+.

- `bench_positions.py build --half 1` splits the openings. Those whose games share a position
  stay together (51 groups), so no position is in both halves.
- The set records its openings, and `eval_corpus.py games` leaves their games out: the sweep
  gives 246 games for training, 18,565 positions before filtering, none of them in set E.
- It isn't fully independent of set D: both sweeps used the same 80 openings. No position is
  shared.
- It has more middlegame than set D (57% against 49%), so its mean loss is higher. Compare
  only within a set.

### 2026-12-13: Search round: self-play as the instrument, first screening

Item 3 of `docs/todo.md`. Set D resolves about 0.07 win%, about 0.4 of a node doubling; single
search constants and techniques are usually worth less. So changes are screened by self-play
first (`selfplay.py`) and confirmed together, as a bundle, on sets D and E (as the pruning
bundle was).

- **Tools:** the search's constants are switches (`AB_RFP_MARGIN`, `AB_FUT_BASE`,
  `AB_FUT_SLOPE`, `AB_FUT_DEPTH`, `AB_PRUNE_DEPTH`, `AB_LMP_BASE`, `AB_SEE_SLOPE`,
  `AB_LMR_BASE`, `AB_LMR_DIV`, `AB_LMR_MIN_DEPTH`, `AB_NULL_BASE`, `AB_NULL_DIV`,
  `AB_NULL_STEP`; defaults the old constants: fixtures and set D's first 1,000 moves
  unchanged). The UCI option `Set` (`NAME=VALUE,...`) applies switches over play mode.
  `selfplay.py`: our engine against itself at a fixed node count per move (the same games
  whatever the load, so all 10 cores play), 1,658 balanced openings of 8-10 plies, each
  played with both colours (a pair); Elo with a 95% interval from the pairs, an SPRT, and
  SPSA. New switches, off by default: `AB_ASPIRATION` (half-width; aspiration windows from
  depth 4), `AB_IIR`, `AB_LMR_HISTORY` (divisor: a late quiet move is reduced history /
  divisor plies less, at most 2 either way).
- **Calibration:** 100k against 50k nodes per move, 600 pairs: **+160 Elo per doubling**
  (95% +143 .. +179). A 1,000-pair match resolves about ±15 Elo, a tenth of a doubling.
  Equal time: 1% more time per node costs about 2.3 Elo.
- **Screening at 50k nodes, against play mode** (SPRT 0 against +10 Elo, at most 1,600 pairs;
  time per node from 40 set C positions at 200k, idle machine):

  | B (switch) | pairs | Elo (95%) | verdict | time per node |
  |---|---|---|---|---|
  | `AB_NULL_SF` with `AB_NULL_STEP=116` | 476 | −21 (−40 .. −3) | worse | |
  | `AB_NULL_SF` (step 370) | 468 | −22 (−40 .. −3) | worse | |
  | `AB_RFP_DEPTH=6` | 621 | −2 (−11 .. +7) | no gain | |
  | `AB_COUNTER` | 1,097 | +16.5 (+4 .. +29) | gain | 1.015x (about −3.5 Elo) |
  | `QS_DELTA` | 1,600 | +10.8 (+1 .. +20) | undecided (LLR +2.32) | 1.010x |

  `AB_ASPIRATION=30`, `AB_IIR` and `AB_LMR_HISTORY=40` cost 0.997-1.004x per node.
- A transposition table hashed by the Zobrist key itself (no SipHash) was exact and 0.5%
  faster: not kept.
- **Second screening, on top of `AB_COUNTER`** (50k nodes):

  | B adds | pairs | Elo (95%) | verdict |
  |---|---|---|---|
  | `AB_ASPIRATION=30` | 239 | +46 (+23 .. +70) | gain |
  | `QS_DELTA` | 1,600 | +10.5 (+1 .. +20) | undecided again (LLR +2.26); with the first run, 3,200 pairs at about +10.6 |
  | `AB_LMR_HISTORY=40` | 1,600 | +8.9 (−1 .. +19) | undecided |
  | `AB_IIR` | 1,600 | +1 (−9 .. +11) | no gain |

- **Third screening.** Aspiration at 150k nodes (on top of `AB_COUNTER`): +79 (+47 .. +112)
  in 132 pairs, so the gain grows with the nodes. The window, on top of `AB_COUNTER`,
  `AB_ASPIRATION=30` and `QS_DELTA`: 15 −12 (−27 .. +3), 60 −13.5 (−29 .. +2); 30 stays.
  `AB_LMR_HISTORY=40` on that base +4 (−5 .. +14) in 1,600 pairs: dropped.
- Aspiration's gain is larger than its depth. Mean completed depth on 200 set C positions
  (play mode): 72k 8.55, 144k 9.68, 288k 10.83 (a doubling is +1.14 ply); at 144k `AB_COUNTER`
  9.71, with `AB_ASPIRATION=30` 9.87 (+0.16 ply, about 0.14 of a doubling, ~+22 Elo, against
  the +46 .. +79 measured), with `QS_DELTA` too 9.93. Not yet explained.
- **Bundle so far:** `AB_COUNTER`, `AB_ASPIRATION=30`, `QS_DELTA`; 1.023x time per node (40
  set C positions at 200k). Set D at equal time (140,800 nodes against 144k):

  | run | mean loss | middlegame / late / endgame | 10+ / 30+ | better / worse | z |
  |---|---|---|---|---|---|
  | set D | 1.85 → 1.74 | 2.25 → 2.17 / 1.61 → 1.44 / 1.18 → 1.06 | 485 → 440 / 40 → 34 | 693 / 563 | +3.7 |
  | set E (the one confirmation run) | 1.91 → 1.85 | 2.39 → 2.29 / 1.48 → 1.42 / 0.87 → 0.92 | 394 → 388 / 32 → 29 | 584 / 520 | +1.9 |

  **Not confirmed:** set E falls just short of z 2, so the bundle isn't switched on. Next:
  SPSA on the constants over this bundle, then the larger bundle on sets D and E.
- **SPSA over the bundle** (`selfplay.py spsa --params data/tuning/spsa_search.json --fixed
  AB_COUNTER=true,AB_ASPIRATION=30,QS_DELTA=true --steps 15000 --nodes 50000`, 9.3 hours,
  `data/played/spsa-20261213-search1`): nine constants, 15,000 pairs. Most moved little; the
  steady drifts were the null move's base reduction (3 → 2.35, rounded to 2) and the reverse
  futility margin (120 → 108):

  | constant | before | tuned |
  |---|---|---|
  | `AB_RFP_MARGIN` | 120 | 108 |
  | `AB_FUT_BASE` / `AB_FUT_SLOPE` | 100 / 150 | 94 / 146 |
  | `AB_LMP_BASE` | 5 | 5 (4.80) |
  | `AB_SEE_SLOPE` | 100 | 99 |
  | `AB_LMR_BASE` / `AB_LMR_DIV` | 0.5 / 1.65 | 0.558 / 1.587 |
  | `AB_NULL_BASE` / `AB_NULL_DIV` | 3 / 4 | 2 (2.35) / 4 (4.11) |

  Tuned against the bundle (self-play, SPRT 0 against +10; a match has at most 1,658 pairs,
  one per opening): at 150k nodes **+16 Elo (+4 .. +28)**, H1 after 923 pairs; at 50k +6.8
  (−2.9 .. +16.6) in 1,658 pairs, undecided; the same with `AB_NULL_BASE=3` +6.3 (−3.3 ..
  +15.9), so the null move's 2 or 3 makes no measurable difference (2 kept, as tuned).
  Time per node (40 set C positions at 200k, idle): bundle 1.025x, bundle with the tuned
  constants 1.018x.
- **The larger bundle** (`AB_COUNTER`, `AB_ASPIRATION=30`, `QS_DELTA` and the tuned constants)
  at equal time, 141,450 nodes against 144k (`data/cache/posd_bundle3.json`,
  `pose_bundle3.json`):

  | run | mean loss | middlegame / late / endgame | 10+ / 30+ | better / worse | z |
  |---|---|---|---|---|---|
  | set D | 1.85 → 1.73 | 2.25 → 2.15 / 1.61 → 1.40 / 1.18 → 1.22 | 485 → 439 / 40 → 39 | 693 / 539 | +4.4 |
  | set E (confirmation) | 1.91 → 1.82 | 2.39 → 2.28 / 1.48 → 1.40 / 0.87 → 0.82 | 394 → 365 / 32 → 24 | 585 / 548 | +1.1 |

  **Not confirmed by the rule** (set E z +1.1). Set E's mean loss fell more than with the
  smaller bundle (−0.09 against −0.06), and the sign test depends on where it cuts: positions
  whose loss changed by 5+ win% 316 / 259 (z +2.4), by 10+ 139 / 97 (z +2.7); 2-5 win%
  269 / 289. Paired t on the loss: set D −3.4, set E −2.2. These thresholds were looked at
  after the run, so they are not the test.
- **The whole bundle against play mode in self-play at equal time** (50k against 49,116
  nodes, 1,658 pairs, `data/played/selfplay-20261213-total-eqtime`): **+61 Elo (+52 .. +71)**,
  about 0.4 of a node doubling. The bundle stays off (switches) until the user decides.
- **Decided with the user (2026-12-14): a fresh confirmation set, set F**, instead of
  accepting on the evidence above. Fixed before any game is played:
  - Source: a new 480-game sweep made the same way as set D's and set E's (play mode, 0.2 s per
    move, Stockfish 1600 / 2000 / 2400, 80 openings, `--jobs 4`) but with opening seed 23
    (earlier sweeps used 7 and 11), played by the current play mode (the bundle off):
    `data/played/sweep-20261214-f`.
  - Set F (`data/positions/game_positions_f.json`): every position of that sweep that
    `bench_positions.py build` takes, leaving out those in sets A-E (`--exclude`).
  - Baseline `data/cache/posf_play2.json`: play mode at 144k nodes.
  - The test, run once: the bundle (`AB_COUNTER`, `AB_ASPIRATION=30`, `QS_DELTA` and the
    tuned constants) at 141,450 nodes, the usual sign test (positions whose loss changed by
    more than 2 win%). Kept if z ≥ 2; otherwise not kept. No other variant is run on set F.
  - The sweep (`data/played/sweep-20261214-f`, 2026-12-14): 1600 97.2%, 2000 89.4%, 2400
    68.8%; one rating 2483 (2437 .. 2530; the last sweep, other openings, 2498). Our moves
    lose 1.5 win%; 30 blunders in 17,240 moves.
  - Set F: 16,613 positions (all the sweep's, none in sets A-E).
  - Baseline `posf_play2.json`: mean loss 1.81 (middlegame 2.13, late middlegame 1.50, endgame
    1.13), 810 losing 10+, 53 losing 30+.

  | run | mean loss | middlegame / late / endgame | 10+ / 30+ | better / worse | z |
  |---|---|---|---|---|---|
  | **set F, the bundle (the one run)** | 1.81 → 1.74 | 2.13 → 2.09 / 1.50 → 1.36 / 1.13 → 1.08 | 810 → 745 / 53 → 48 | 1,076 / 1,006 | **+1.5** |

  **Not kept**, by the rule fixed above: the switches stay off and play mode is unchanged.
  For information only (not the test): paired t on the loss −2.7 (−0.072, standard error
  0.027); changes of 2-5 win% 508 / 511, of 5+ 568 / 495, of 10+ 248 / 190.
- **Reading.** Three sets, one pattern: the mean loss falls (D −0.12, E −0.09, F −0.07; paired
  t −3.4, −2.2, −2.7) and the bigger changes favour the bundle, but the changes of 2-5 win%
  split evenly, and they are about half of the sign test's count. Self-play gives +61 Elo at
  equal time. The gain is real in self-play; against Stockfish's judgement it is at most about
  0.4 of a node doubling, which the sign test resolves only on 10,000+ positions, and not
  reliably. Whether to test future changes with a different statistic (the paired mean, or
  a sign test from 5 win%) is the user's decision, to be made before the next test, not
  applied to this one.

### 2026-12-15: The keep test becomes the paired mean (decided with the user)

The sign test missed the search bundle on sets E and F although the mean loss fell on all
three sets. Before switching, the paired t was checked on changes that should do nothing
(`bench_positions.py --compare` now prints it; the sign test is still printed).

- **Node-count nulls** (play mode at 142k, 143k, 145k, 146k against 144k): only 11-56 of
  10,000 moves changed. Both statistics misfire on so few: t −2.0 and −2.3 (142k, 143k),
  sign z −1.7 and −2.7. Hence the minimum of 200 changed moves.
- **High-churn nulls** (evaluation terms scaled: knight mobility x0.85, x1.15, x0.67,
  bishop mobility x0.85, x1.15; about 2,000 moves changed each, as many better as worse):

  | against the baseline | changed | paired mean | t | sign z |
  |---|---|---|---|---|
  | knight mobility x0.85 | 1,982 | +0.021 | −0.66 | −0.2 |
  | knight mobility x1.15 | 1,921 | −0.043 | +1.36 | +1.5 |
  | bishop mobility x0.85 | 2,209 | −0.011 | +0.37 | −0.4 |
  | bishop mobility x1.15 | 2,212 | +0.008 | −0.27 | +1.7 |
  | knight mobility x0.67 | 2,000 | −0.048 | +1.59 | +0.8 |

  None reaches |t| 2. The five means spread by 0.030 win%, the size of the standard error t
  uses (0.030-0.032): the t is calibrated for changes that swap many moves. Among the 15
  pairs of runs, two reach t 2.0 and 2.3 (knight mobility x0.85 against x1.15 and x0.67;
  sign z 1.5 and 1.9), about what chance gives over 15 correlated comparisons. Capping each
  change at ±20 win% changed little either way; the plain mean stays.
- **Earlier changes under both tests:** the pruning bundle (2026-12-12) set D t +3.8 (sign z
  +3.4), set E t +3.4 (+2.8); a node doubling t +5.6 (+5.6). They agree when few near-equal
  moves are swapped. The search bundle swapped more (1,232 moves changed by more than 2 win%
  on set D, against 863 for a doubling) and the sign test fell behind on sets E and F (t +2.2
  against z +1.1, t +2.7 against +1.5), though not on set D (t +3.4, z +4.4).
- **The rule** (`CLAUDE.md`): paired mean t ≥ 2 on set D, then one run on set F at t ≥ 2;
  at least 200 changed moves. It applies from here on; the bundle's runs stay judged by
  the sign test, under which it was not kept. Re-testing it under the new rule would need a
  fresh set (sets D, E and F have all seen it).
- **The bundle re-tested under the new rule (decided with the user, 2026-12-15).** Fixed
  before any game is played. Set D already passes the new test (t +3.4, 2,694 changed moves);
  the confirmation is a fresh set G, made like set F: a 480-game play-mode sweep (0.2 s per
  move, Stockfish 1600 / 2000 / 2400, 80 openings, `--jobs 4`) with opening seed 29 (earlier:
  7, 11, 23), `data/played/sweep-20261215-g`; set G = its positions not in sets A-F
  (`game_positions_g.json`); baseline `posg_play2.json` (play mode at 144k); one bundle run at
  141,450 nodes. Kept if the paired t ≥ 2 with 200+ changed moves; otherwise not kept. No
  other variant is run on set G.
  - The sweep (`data/played/sweep-20261215-g`): 1600 98.4%, 2000 88.1%, 2400 76.6%; one
    rating 2532 (2481 .. 2582). Our moves lose 1.5 win%; 43 blunders in 16,800 moves.
  - Set G: 16,072 positions (all the sweep's, none in sets A-F). Baseline `posg_play2.json`:
    mean loss 1.76 (middlegame 2.02, late middlegame 1.55, endgame 1.16), 752 losing 10+, 61
    losing 30+.

  | run | mean loss | middlegame / late / endgame | 10+ / 30+ | changed | paired t | sign z |
  |---|---|---|---|---|---|---|
  | **set G, the bundle (the one run)** | 1.76 → 1.69 | 2.02 → 1.97 / 1.55 → 1.41 / 1.16 → 1.15 | 752 → 685 / 61 → 56 | 4,321 | **+2.49** | +1.0 (1,038 / 994) |

  **Kept** (paired mean −0.072, standard error 0.029). On in play mode since 2026-12-16
  (`Options::play_mode`): `AB_COUNTER`, `AB_ASPIRATION=30`, `QS_DELTA`, `AB_RFP_MARGIN=108`,
  `AB_FUT_BASE=94`, `AB_FUT_SLOPE=146`, `AB_SEE_SLOPE=99`, `AB_LMR_BASE=0.5581`,
  `AB_LMR_DIV=1.5868`, `AB_NULL_BASE=2` (`AB_LMP_BASE` 5 and `AB_NULL_DIV` 4 stay). Explained
  mode is unchanged (fixtures unchanged); plain `PLAY_MODE` at 141,450 nodes plays the
  bundle run's moves on set D's first 300 positions exactly.
- **New baselines at 144k nodes** (`*_play3.json`, paired t against `*_play2.json`): set D
  1.85 → 1.73 (t +3.5), E 1.91 → 1.83 (+2.0), F 1.81 → 1.74 (+2.8), G 1.76 → 1.67 (+2.9),
  A 1.64 → 1.39 (+2.2), B 1.63 → 1.47 (+1.6). Not a test (sets D-G have seen the bundle).

### 2026-12-16: Ratings after the search round

- **0.2 s sweep** (`data/played/sweep-20261216-play3`, e688908, the same 80 openings as
  `sweep-20261212-play2`): 1600 97.5%, 2000 89.1%, 2400 75.9% (was 98.4 / 88.8 / 70.6%); one
  rating 2527 (2479 .. 2576; was 2498). Paired by game: 74 better, 60 worse (z +1.2; at 2400
  48 / 36). Our moves lose 1.5 win% (was 1.6); blunders 35 in 16,762 moves (was 55 in
  16,956). In the expected direction; 480 games can't resolve a gain of this size (the
  pruning's sweep reached z +1.85).
- **Rating at 120 s + 1 s** (`data/played/rating-20261216-120+1`, e688908, about 8 hours, the same
  command and openings as `rating-20261212-120+1`):

  | level | W-D-L before | W-D-L after | score | games better / worse | sign z |
  |---|---|---|---|---|---|
  | 2700 | 83-48-29 | 93-46-21 | 66.9% → 72.5% | 52 / 41 | +1.14 |
  | 2800 | 46-70-44 | 65-68-27 | 50.6% → 61.9% | 61 / 36 | +2.54 |
  | all | | | 58.8% → 67.2% | 113 / 77 | +2.61 |

  - **2813 → 2877 (95% 2845 .. 2909)**, +64, about Skill Level 11 (10.9 .. 12.0). The levels
    agree (2700 implies 2868, 2800 implies 2884).
  - Our moves lose 1.0 win% (was 1.1; middlegame 1.3 → 1.2, late middlegame 0.9 → 0.8, endgame
    0.8 → 0.5); 10+ losses 287 → 240; blunders (30+) 13 → 8. No time losses.
  - White 65.9% → 70.3%, Black 51.6% → 64.1%: most of the gain is with Black.
  - Unlike the 0.2 s sweep (z +1.2), the paired games pass z 2 here, mostly from the 2800
    games, where more games were close. Consistent with self-play (+61 at equal time). Not a keep test (the bundle was
    kept on the game positions).


### 2026-12-16: Against full-strength Stockfish 19

The `UCI_Elo` levels weaken Stockfish by choosing worse moves at random. A different measure:
full-strength Stockfish 19 (one thread, 16 MB hash) limited only by its nodes per move
(`bench_play.py --levels sfnodes:N`, since fdf729b), against our play mode at 120 s + 1 s
(about 3 s and 2.4M nodes per move, measured later), the rating's openings (`--seed 11`), e688908.

| Stockfish | games | our W-D-L | score | Elo vs it (95%) |
|---|---|---|---|---|
| 1,000 nodes | 20 | 13-6-1 | 80.0% | +241 (+125 .. +444) |
| 2,000 nodes | 20 | 9-9-2 | 67.5% | +127 (+22 .. +261) |
| 4,000 nodes | 20 | 2-10-8 | 35.0% | −108 (−230 .. −7) |
| 16,000 nodes | 20 | 0-1-19 | 2.5% | |
| 64,000 nodes | 20 | 0-2-18 | 5.0% | |
| 256,000 nodes | 20 | 0-2-18 | 5.0% | |
| on the clock, 120 s + 1 s | 40 | 0-1-39 | 1.2% | about −760 or worse |

(`data/played/sfnodes-scout-20261216`, `sfnodes-scout2-20261216`, `sffull-20261216-120+1`.)
- **Stockfish matches us somewhere between 2,000 and 4,000 nodes per move**, against our
  2.4M (the match in the next entry: 3,400). Its evaluation (a network) and its search
  both count; this doesn't separate them.
- From 16k nodes on it wins nearly every game; 20 games can't tell 16k from 256k there.
- Against full strength: one draw (threefold repetition) in 40 games. The referee (Stockfish
  at 200k nodes) finds our moves losing only 0.9 win% on average, with no blunders, against
  any opponent: it can't see the small losses that full strength turns into wins. Per-move
  loss isn't comparable across opponents.
- The scouting (20 games per count) only brackets 50%; the match at 2,000 and 4,000 nodes,
  160 games each, measures it (next entry).

### 2026-12-17: Full-strength Stockfish 19 at 2,000 and 4,000 nodes

`bench_play.py --play-mode --clock 120+1 --levels sfnodes:2000 sfnodes:4000 --openings 80
--seed 11 --jobs 4` at e688908 (the engine; the runner at eff84e8), about 8 hours,
`data/played/sfnodes-20261217-120+1`:

| Stockfish | games | our W-D-L | score | Elo vs it (95%) | White / Black |
|---|---|---|---|---|---|
| 2,000 nodes | 160 | 77-55-28 | 65.3% | +110 (+67 .. +157) | 64.4 / 66.2% |
| 4,000 nodes | 160 | 41-63-56 | 45.3% | −33 (−75 .. +9) | 48.1 / 42.5% |

- **We score 50% against Stockfish at about 3,400 nodes per move** (95% about 3,000 ..
  4,100; Elo linear in log nodes between the two counts, resampling whole openings). Our
  play mode searches 2.4M nodes per move here (mean of the searched moves, median 2.3M;
  measured in the Stockfish 11 games of the next entries, same clock and four games at
  once): **Stockfish 19 gets the same result from about 700 times fewer nodes.** Its doubling from 2k to 4k is worth 143 Elo against us.
- For scale: at 3,400 nodes Stockfish reaches depth 10 (median; mean 9.8 on 300 set D
  positions); our play mode reaches 9.7 at 144k nodes, 40x more. It measures evaluation and
  search together and can't separate them.
- Our moves lose 0.9 win% (middlegame 1.1, late middlegame 0.9, endgame 0.6); 11 blunders
  (30+) in 16,246 moves; no time losses.
- Ties to the `UCI_Elo` rating (2877, same openings and clock): full Stockfish at 3,400 nodes
  per move plays about as well as its `UCI_Elo` 2877 setting on the clock. Not an independent
  check of that scale: both are Stockfish.

### 2026-12-17: Stockfish 11 at fixed nodes, bracketing and a 40-game sample

The same test against Stockfish 11 (the last hand-written Stockfish evaluation, no network),
to see how much of Stockfish 19's lead is search and how much evaluation. Since 89cc725 our
UCI engine reports its nodes (`info nodes` before `bestmove`), and `bench_play.py` plays any
UCI engine at fixed nodes (`--levels nodes:N:PATH`) and summarizes our nodes per move.
Play mode at 120 s + 1 s, the rating's openings, engine as e688908:

| Stockfish 11 | games | our W-D-L | score | Elo vs it (95%) |
|---|---|---|---|---|
| 8,000 nodes | 20 | 19-1-0 | 97.5% | |
| 32,000 nodes | 20 | 11-8-1 | 75.0% | +191 (+85 .. +346) |
| 128,000 nodes | 20 | 0-6-14 | 15.0% | −301 (−513 .. −190) |
| 512,000 nodes | 20 | 0-3-17 | 7.5% | |
| 2,000,000 nodes | 20 | 0-0-20 | 0.0% | |
| on the clock, 120 s + 1 s | 40 | 0-1-39 | 1.2% | about −760 or worse |

(`data/played/sf11nodes-scout-20261217`, `sf11full-20261217-120+1`.)
- **Our nodes per move, measured:** mean 2.47M, median 2.31M (searched moves, 4,669 in the
  scouting); 2.42M / 2.27M in the full-strength games. The earlier estimate of 2.7M was a
  little high.
- Stockfish 11 matches us between 32k and 128k nodes per move: 10 to 40 times what
  Stockfish 19 needs (3,400), and still 20 to 70 times fewer than ours. The match at 40k
  and 80k nodes, 160 games each, measures it (next entry).
- Full-strength Stockfish 11 on the same clock (one thread, 5.2M nodes per second, about
  5x our speed) wins as surely as Stockfish 19: one draw in 40 games.

### 2026-12-17: Stockfish 11 at 40,000 and 80,000 nodes

`bench_play.py --play-mode --clock 120+1 --levels nodes:40000:data/cache/engines/stockfish11
nodes:80000:data/cache/engines/stockfish11 --openings 80 --seed 11 --jobs 4` at 1190fd9
(engine as e688908 plus the nodes report), about 8 hours, `data/played/sf11nodes-20261217-120+1`:

| Stockfish 11 | games | our W-D-L | score | Elo vs it (95%) | White / Black |
|---|---|---|---|---|---|
| 40,000 nodes | 160 | 58-58-44 | 54.4% | +30 (−12 .. +74) | 58.8 / 50.0% |
| 80,000 nodes | 160 | 10-67-83 | 27.2% | −171 (−215 .. −132) | 30.6 / 23.8% |

- **We score 50% against Stockfish 11 at about 44,000 nodes per move** (95% 38,000 ..
  50,000; fitted as for Stockfish 19). Our nodes per move in these games: mean 2.20M, median
  2.04M. **Stockfish 11 needs about 50 times fewer nodes than we do; Stockfish 19 about 13
  times fewer than Stockfish 11** (3,400), about 650 times fewer than ours.
- The 13x between the two Stockfishes is the network plus four years of search changes, so
  it is an upper bound on the network's share. The 50x between us and Stockfish 11 is
  between two hand-written evaluations: search, and the evaluation's detail.
- **Depth at the break-even budgets** (300 set D positions, completed depth, median / mean):
  Stockfish 19 at 3,400 nodes 10 / 9.8; Stockfish 11 at 44k 12 / 11.9; ours at 2.2M 14 /
  15.0 (100 positions). At equal nodes we are shallower: at 44k we reach 8 / 8.0 (Stockfish 11
  12), at 3,400 4 / 4.3 (Stockfish 19 10). Depth labels aren't comparable across engines
  (Stockfish extends and reduces far more), but at equal strength we search 3 plies deeper
  than Stockfish 11 by our count: our plies are worth less.
- **Our branching factor is no longer the gap.** From 3,400 to 44k nodes we gain 3.7 plies
  (2.0 per ply), from 44k to 2.2M 7 plies (1.75 per ply); Stockfish 11 measured 1.97 per
  ply from depth 4 to 10 (section 4). The gap is mostly a constant factor (we need about 10x
  Stockfish 11's nodes to reach depth 8) plus what each ply finds.
- **Stockfish 11 gains more per doubling than we do.** Its doubling from 40k to 80k is worth
  202 Elo against us (Stockfish 19's from 2k to 4k: 143). At equal move quality on set A we
  needed 6x Stockfish 11's nodes at 144k (section 4); in games at 2.2M we need 50x. If both
  hold, the gap widens with time: Stockfish 11 turns extra nodes into strength faster than
  we do, which points at selectivity (what gets searched deeper) more than at the static
  evaluation, whose gap would stay a constant factor. Untested: the same match with us at
  0.2 s per move (about 200k nodes) would show whether the ratio shrinks.
- Our moves lose 1.2 win% (middlegame 1.5, late middlegame 1.0, endgame 0.8); in endgames
  21 of the 60 mistakes (20–30) and 5 of the 13 blunders, out of proportion to the endgame's
  22% of the moves. Stockfish 11 has endgame scaling and specialised endgame code; we have
  neither.
- What Stockfish 11 has that we don't (section 5): razoring, ProbCut, singular extensions,
  history in the reductions (we tried it, 2026-12-13, and dropped it), checks in the first
  ply of its capture search, about 1,000 evaluation parameters against our 190, endgame
  scaling. The search items are in `docs/todo.md` item 3; endgame scaling under "Later".

### 2026-12-17: Stockfish 11 at 0.2 s per move: the gap grows with time

Does the 50x hold at a smaller budget? The same test with our play mode at 0.2 s per move
(`--movetime 0.2`, about 140k nodes) instead of 120 s + 1 s; the rating's openings, engine as
e688908. Scouting (20 games per count, `data/played/sf11nodes-scout-20261217-02s`): 2k 100%,
4k 95%, 8k 72.5%, 16k 50%, 32k 32.5%. Then 160 games at each of the two counts placed around
the scouting's 50% point (`data/played/sf11nodes-20261217-02s`):

| Stockfish 11 | games | our W-D-L | score | Elo vs it (95%) |
|---|---|---|---|---|
| 11,000 nodes | 160 | 88-44-28 | 68.8% | +137 (+91 .. +188) |
| 23,000 nodes | 160 | 32-48-80 | 35.0% | −108 (−156 .. −63) |

- **Even at about 16,600 nodes per move** (95% 14,900 .. 18,500), against our 140k (mean;
  median 135k): **8.4x**. At 120 s + 1 s it was 44k against 2.2M, 50x. Set A's move
  quality gave 6x at 144k (section 4), consistent with this.
- **Our doubling is worth about a third of Stockfish 11's.** From 0.2 s to 120 s + 1 s we
  multiply our nodes by 15.7 (4.0 doublings); Stockfish 11 needs 2.7 times more (1.4
  doublings) to keep level. Its doubling is worth about 200–230 Elo against us at both
  budgets (230 here, 202 at 120 s + 1 s), so ours is worth roughly 75–85 Elo against it,
  far below the +160 our self-play measures (self-play exaggerates gains against oneself).
- So the gap between us and Stockfish 11 isn't a constant factor: it is small at low budgets
  and grows with time. A weaker static evaluation would cost a roughly constant factor; a gap
  that grows with time points to how the search spends added depth: what gets extended and
  what gets reduced (singular extensions, check extensions, ProbCut, history-driven
  reductions), and how much each added ply resolves (section 4: our plies are worth less).
  An inference from two budgets, not a proof.
- Our moves at 0.2 s lose 1.5 win% (middlegame 1.9); 25 blunders in 15,508 moves.

### 2026-12-17: Clockwork at fixed nodes, bracketing and a 40-game sample

The same test against Clockwork (commit 4194bd6, built as in section 7). Clockwork pairs a
modern search with a hand-written evaluation, and its speed is close to ours: about 1M
nodes per second against our 0.75M. A first run on 2026-12-17 died at game 71, when
Clockwork crashed with SIGBUS: its search thread overflowed the 512 KB stack macOS gives a
thread. The fix is in section 7, step 4b. A crash ends the whole run, so no finished game
was affected. The run was repeated from the start (the crashed games are in
`data/played/cwnodes-scout-20261217-crashed`). Play mode at 120 s + 1 s, the rating's
openings, engine as e688908:

| Clockwork | games | our W-D-L | score | Elo vs it (95%) |
|---|---|---|---|---|
| 8,000 nodes | 20 | 17-3-0 | 92.5% | +436 (+297 .. +636) |
| 32,000 nodes | 20 | 15-2-3 | 80.0% | +241 (+99 .. +557) |
| 128,000 nodes | 20 | 5-5-10 | 37.5% | −89 (−248 .. +40) |
| 512,000 nodes | 20 | 0-4-16 | 10.0% | −382 (−636 .. −255) |
| on the clock, 120 s + 1 s | 40 | 0-2-38 | 2.5% | −636 (−759 .. −482) |

(`data/played/cwnodes-scout-20261217`, `cwfull-20261217-120+1`.)
- **Our nodes per move:** median 2.21M, mean 2.31M in the scouting (3,609 searched moves);
  2.26M / 2.40M in the full-strength games.
- **Interpolated between 32k and 128k, the 50% point is near 88,000 nodes**, about 25x
  fewer than ours. Stockfish 11 needed 44,000, so Clockwork's nodes are each worth about
  half of Stockfish 11's. The match at 62,000 and 125,000 nodes, 160 games each, measures it.
- Full-strength Clockwork on the same clock wins almost as surely as Stockfish 11 (two
  draws in 40). Its speed is about ours, so its lead comes from the search and the
  evaluation, not from speed.

### 2026-12-18: Clockwork at 62,000 and 125,000 nodes

The match placed around the scouting's 50% point (88k, the previous entry): play mode at
120 s + 1 s, the rating's openings, 160 games per count, engine as e688908
(`data/played/cwnodes-20261218-120+1`).

| Clockwork | games | our W-D-L | score | Elo vs it (95%) |
|---|---|---|---|---|
| 62,000 nodes | 160 | 52-60-48 | 51.2% | +9 (−34 .. +52) |
| 125,000 nodes | 160 | 23-55-82 | 31.6% | −134 (−182 .. −91) |

- **We score 50% against Clockwork at about 65,000 nodes per move** (95% 50,000 .. 76,000;
  Elo linear in log nodes, openings resampled 4,000 times), against our 2.28M (mean; median
  2.13M): **about 35x fewer nodes than ours.** The scouting's 88k was high.
  Clockwork gains 141 Elo per doubling against us (95% 86 .. 199); Stockfish 11 gains 202
  (143 .. 259). The intervals overlap.
- **Against Stockfish 11:** Clockwork needs about 1.5x Stockfish 11's nodes (65k against
  44k; the intervals touch at 50k). At 44k Clockwork would be about 75 Elo below Stockfish 11
  against us. On set A's move quality at fixed nodes the two were equal (section 4), so the
  difference shows up in games, not in single positions. One candidate is endgames, where
  Stockfish 11 has specialised code.
- **Two independent hand-written engines** with different evaluations (Stockfish 11's of
  about 1,000 parameters tuned in games, Clockwork's 1,350 tuned to self-play results) both
  need 35 to 50 times fewer nodes than we do. Clockwork runs at about our speed (1M nodes per
  second against our 0.75M), so at equal time the factor stays: on the clock it scored 38
  wins and 2 draws. What both have and we don't (section 5): singular extensions, ProbCut,
  razoring, history in the reductions (tried 2026-12-13 and dropped), and many more
  SPSA-tuned search constants (Clockwork has 104; we tuned 7 on 2026-12-16). Clockwork also
  has multicut and double and triple extensions. Together with the
  previous entries (the gap to Stockfish 11 grows with time; our plies are worth less), this
  points at selectivity: what gets extended and what gets reduced.
- Our moves lose 1.1 win% (middlegame 1.3, late middlegame 1.0, endgame 0.7). 47 moves lose
  20+, 16 of them in endgames, which are 21% of the moves. 12 blunders, 4 in each phase.
  Endgames take a disproportionate share of the mistakes again, as against Stockfish 11.

### 2026-12-20: Search round 3: ProbCut and singular extensions

Item 3 of `docs/todo.md`, motivated by the engine comparisons (log of 2026-12-17 and
2026-12-18): Stockfish 11 and Clockwork need 35 to 50 times fewer nodes than we do, and the gap
grows with time. Both have ProbCut and singular extensions; we had neither. Ideas only, from
reading about them, in our own code (c6803e7; switches off by default, fixtures unchanged):
- `AB_PROBCUT`: at a non-PV node of depth `AB_PROBCUT_DEPTH` (5)+, not in check, up to three
  captures whose static exchange reaches beta + `AB_PROBCUT_MARGIN` (100) less the static
  evaluation are searched against that raised beta, first by the capture search and then
  `AB_PROBCUT_DEPTH - 1` plies shallower; one that holds cuts the node.
- `AB_SINGULAR`: from depth `AB_SE_DEPTH` (6), when the table's move has a lower (or exact)
  bound searched to depth - 3 or more, every other move is searched at half depth against
  that score less `AB_SE_MARGIN` (2) per ply. If none reaches it, the table's move is extended
  a ply; if the lowered bound is itself at or above beta, a non-PV node returns it (multicut).
  The excluded-move search takes no cutoffs from the table and stores nothing.
- Starting margins: Stockfish 11's margins (189 and 2 per ply in its internal units) are about
  57 and 0.6 in ours (our centipawn is about 3.3 of its units, `scale` 1.6); our tuned
  pruning margins are about 1.7x their Stockfish 11 conversions, hence 100 and 2.
- Time per node (40 set C positions at 200k, play mode, idle): ProbCut 1.022x, singular
  1.018x, both 1.034x. Mean completed depth 10.43 → 10.70 (ProbCut), 9.40 (singular).

Self-play at 50k nodes against play mode (SPRT 0 against +10, at most 1,600 pairs):

| B | pairs | Elo (95%) | verdict |
|---|---|---|---|
| `AB_PROBCUT` (margin 100) | 1,600 | +7.6 (−1.8 .. +17.0) | undecided (LLR +1.14); about +2.5 at equal time |
| `AB_PROBCUT` margin 60 | 811 | **+19.7 (+6.0 .. +33.5)** | gains (H1) |
| `AB_PROBCUT` margin 160 | 1,600 | +3.8 (−5.1 .. +12.7) | undecided (LLR −0.58) |
| `AB_PROBCUT` margin 30 | 1,247 | +14.2 (+3.4 .. +25.1) | gains (H1) |
| `AB_SINGULAR` (margin 2 per ply) | 335 | −31.7 (−53.9 .. −9.8) | worse |
| `AB_SINGULAR` margin 20 | 860 | −7.7 (−20.6 .. +5.2) | no gain (H0) |
| `AB_SINGULAR` margin 60 | 1,402 | −2.7 (−12.7 .. +7.2) | no gain (H0) |

Then, past the 50k screens:

| A | B | nodes | pairs | B's Elo (95%) | verdict |
|---|---|---|---|---|---|
| ProbCut margin 60 | the same with `AB_SINGULAR` margin 60 | 150k | 562 | −13.9 (−29.7 .. +1.8) | no gain (H0) |
| ProbCut margin 60 | ProbCut margin 30 | 50k | 339 | +16.4 (−4.1 .. +37.0) | margin 30 better (SPRT −10 against +10) |

- **Why singular extensions lose here** (30 set C positions at 50k nodes, play mode): the
  table's move is extended on 48% of the tries (multicut on 35%), and the mean depth falls
  from 7.87 to 7.40. With a margin of 10,000 (searches but almost no extension) the depth is
  7.73, so the searches cost 0.14 ply and the extensions 0.33. Margin 8: 34% extended; 20: 26%;
  60: 13% (multicut 20%), depth 7.70. At 50k nodes the extension only acts near the root
  (depth 6+ of about 8).
- **Margins** (the four later screens): ProbCut gains more the smaller the margin (160: +3.8,
  100: +7.6, 60: +19.7), so margin 30 is screened next. Wider singular margins lose less
  (2: −32, 20: −8, 60: −3) but none gains at 50k nodes, where the extension acts only in the
  first two or three plies. Next: ProbCut margin 30 against play mode at 50k; singular margin
  60 at 150k nodes on top of ProbCut margin 60 (both sides with ProbCut); then the kept
  setting on set D at equal time (ProbCut costs about 2% per node, about 5 Elo in self-play),
  then set F.
- **Decisions:** singular extensions are dropped for this round (no gain at any margin, at 50k
  or at 150k nodes, where the extension reaches deeper); the switch stays, off. ProbCut margin
  30 is the candidate: the head-to-head SPRT favours it, and every narrower margin did better
  from 160 down. Time per node (40 set C positions at 200k, idle): margin 60 1.019x, depth
  10.43 → 10.80; margin 30 1.020x, depth 10.90. Set D at equal time: 141,200 nodes against
  144k.
- **Set D at equal time** (ProbCut margin 30, 141,200 nodes against play mode at 144k;
  `data/cache/posd_probcut.json`): mean loss 1.73 → 1.70 (middlegame 2.15 → 2.07, late
  middlegame 1.40 → 1.44, endgame 1.22 → 1.15), 10+ 438 → 429, 30+ 39 → 31; move changed in
  2,220, better / worse by 2+ win% 511 / 522; **paired mean −0.029 (standard error 0.031),
  t +0.93: noise. Not kept** (switch stays, off). Set F was run in the same chain
  (`posf_probcut.json`) but not read: it confirms only a set D pass, and stays clean for a
  later ProbCut variant or bundle. As with the bundle of 2026-12-16, self-play's gain (+14 to
  +20 Elo at 50k nodes) shows up on set D at 144k as at most a small mean-loss gain.
- **Nodes to reach a depth** (`search_stats.py`, 300 set D positions, play mode at 1M nodes;
  median nodes to complete depth d, without → with ProbCut margin 30): d6 8,935 → 8,179
  (−8%), d8 35,064 → 29,226 (−17%), d10 114,331 → 93,040 (−19%), d11 204,532 → 157,122
  (−23%), d12 352,302 → 262,690 (−25%); mean completed depth 13.46 → 14.11. The saving grows
  with depth. 25% fewer nodes is about 0.4 of a doubling: if that depth were as good as more
  nodes it would be worth about +65 Elo in self-play and 0.07 win% on set D (a doubling gained
  0.17 there before 2026-12-12); measured +14 Elo and 0.03 ± 0.03. So most of the depth is paid
  back by wrong cuts, and the rest is too small for set D at 144k. Since the saving grows with
  depth, set D at more nodes would be the fairer test of ProbCut alone (a second try, so set F
  would have to confirm it).
- **At 4x nodes** (decided with the user before the runs: play mode at 576k against ProbCut
  margin 30 at 564,700, equal time; set D t ≥ 2, then set F t ≥ 2; new baselines
  `data/cache/pos{d,f}_play3_576k.json`, `pos{d,f}_probcut_576k.json`):

  | run | mean loss | middlegame / late / endgame | 10+ / 30+ | changed, better / worse | paired mean (se), t |
  |---|---|---|---|---|---|
  | set D | 1.46 → 1.40 | 1.83 → 1.71 / 1.13 → 1.18 / 1.07 → 0.93 | 336 → 326 / 23 → 13 | 2,303, 505 / 464 | −0.060 (0.029), **+2.03** |
  | set F | 1.46 → 1.44 | 1.76 → 1.73 / 1.10 → 1.11 / 0.96 → 0.90 | 589 → 578 / 32 → 33 | 3,984, 905 / 894 | −0.023 (0.022), +1.04 |

  **Set D passes, set F does not confirm: ProbCut is not kept alone.** All four measurements
  point the same way (set D −0.03 at 144k and −0.06 at 576k, set F −0.02 at 576k, self-play
  +14 Elo), so the gain is probably real but small, about 0.02 to 0.04 win%; set D's +2.03
  just at the threshold is what a gain that size gives on a lucky draw. Set F at 144k stays
  unread. ProbCut is the first candidate for a bundle with the rest of the round.

### 2026-12-20: Search round 3 bundle: improving, razoring, cut nodes, table-capture reduction

Decided with the user: ProbCut (margin 30) is carried unconfirmed as the base, the rest of the
round is screened on top of it, and the bundle is tested once on set D, then set F, at 576k
nodes and equal time; then each piece is switched off in self-play to check it helps. History
in the reductions was re-screened on top of counter-move history on 2026-12-16 (+4, dropped),
and double extensions need singular extensions, so neither is in the round. New switches
(ideas shared by Stockfish 11 and Clockwork, our own code; off by default, fixtures unchanged):
- `AB_IMPROVING`: the static evaluation is compared with the one two plies earlier (four
  when that one was in check). Not improving: late quiet moves are reduced a ply more and
  move-count pruning starts at half the count. Improving: reverse futility's margin is a ply
  smaller. The static evaluation is now computed at PV nodes too when the switch is on.
- `AB_RAZOR` (`AB_RAZOR_MARGIN` 200 per ply, `AB_RAZOR_DEPTH` 2): at a non-PV node whose static
  evaluation is that far below alpha, a capture search at or below alpha ends the node.
- `AB_CUT_REDUCTION` (plies; 0 off): `search` now knows expected cut nodes (a reduced
  zero-window child is one; a full-depth zero-window child alternates; PV children are not),
  and late quiet moves there are reduced this much more.
- `AB_LMR_TT_CAPTURE`: late quiet moves are reduced a ply more when the table's move is a
  capture.
- Time per node on top of ProbCut margin 30 (40 set C positions at 200k, idle; mean completed
  depth 10.90): improving 0.975x, depth 11.62; razoring 0.991x, 10.85; cut reduction 2 1.000x,
  10.93 (90% of cutoffs come on the first move, so few late moves remain at cut nodes); table
  capture 1.000x, 11.00.

Screens on top of ProbCut margin 30 (self-play at 50k nodes, SPRT 0 against +10, at most 1,600
pairs):

| B adds | pairs | Elo (95%) | verdict |
|---|---|---|---|
| `AB_IMPROVING` | 592 | **+24.7 (+8.8 .. +40.7)** | gains (H1) |
| `AB_RAZOR` (200 per ply, depth 2) | 1,523 | −2.7 (−12.8 .. +7.3) | no gain (H0) |
| `AB_CUT_REDUCTION=2` | 1,266 | **+13.7 (+3.1 .. +24.4)** | gains (H1) |
| `AB_LMR_TT_CAPTURE` | 1,600 | +8.6 (−0.9 .. +18.1) | undecided (LLR +1.52) |

- **The bundle:** ProbCut margin 30, `AB_IMPROVING`, `AB_CUT_REDUCTION=2` and
  `AB_LMR_TT_CAPTURE` (undecided but costless and leaning positive; the ablations decide it).
  Razoring is left out. Time per node against play mode 0.982x, mean completed depth 10.43 →
  11.85 (40 set C positions at 200k, idle). Equal time on the game positions: 586,600 nodes
  against play mode's 576k (baselines `data/cache/pos{d,f}_play3_576k.json`).
- **The bundle against play mode:** self-play at 50k **+9.1 (−0.4 .. +18.6)**, 1,600 pairs,
  undecided (LLR +1.76), far below its pieces alone (ProbCut +14, and on top of it improving
  +25, cut nodes +14, table capture +9). Set D at equal time (586,600 against 576k;
  `data/cache/posd_bundle_576k.json`): mean loss 1.46 → 1.50 (middlegame 1.83 → 1.87, late
  1.13 → 1.22, endgame 1.07 → 0.94), 10+ 336 → 366, 30+ 23 → 26; move changed in 2,708,
  better / worse 563 / 574; paired mean +0.034 (standard error 0.031), **t −1.07: not kept**;
  set F not run. ProbCut alone gave 1.40 on the same baseline, so the three reductions undo
  its gain while the bundle reaches 1.4 ply deeper. Suspected: the reductions add up (not
  improving +1, cut node +2, table capture +1 on the same late move), and self-play at 50k
  rewards depth that set D at 576k doesn't. Next, which piece: set D at 576k for ProbCut with
  improving alone (580,600 nodes, 0.992x) and with the cut-node reduction alone (566,900,
  1.016x).
- **Which piece** (set D at 576k, equal time, against play mode's 1.46; files
  `data/cache/posd_pc30_improving_576k.json`, `posd_pc30_cut2_576k.json`):

  | B | mean loss | changed | paired mean (se), t |
  |---|---|---|---|
  | ProbCut alone | 1.40 | 2,303 | −0.060 (0.029), +2.03 |
  | ProbCut + improving | 1.43 | 2,715 | −0.035 (0.031), +1.10 |
  | ProbCut + cut-node reduction 2 | 1.46 | 2,359 | −0.003 (0.031), +0.10 |
  | the bundle (both, and the table-capture reduction) | 1.50 | 2,708 | +0.034 (0.031), −1.07 |

  Each added reduction takes away part of ProbCut's gain, and together they lose; each step
  is within about one standard error, but all go the same way. **Self-play at 50k and set D
  at 576k disagree about reductions:** in self-play each gained 9 to 25 Elo. Self-play is
  symmetric, so depth bought by reducing more pays there; set D judges single moves by
  Stockfish, where a move searched too shallowly is simply missed. Set F is still unused for
  any of these.

### 2026-12-21: Code review of the Rust engine: fixes

A review of `rust-engine/` found nine problems; all are fixed.
- **Fixes that leave normal output unchanged** (846e1f3; fixtures unchanged, regression tests
  added): the reduction cap panicked at depth 1 when `AB_LMR_MIN_DEPTH` was below 2; the
  transposition table had no bound without a node limit (`go infinite`, `go depth`), now at
  most 2^23 entries (about 0.5 GB), cleared when full; history scores could overflow in
  hours-long searches (now saturating); the book panicked when no move had been searched; a
  budget of 1 to 3 nodes gave the threat search no limit (a quarter rounded to 0); the UCI
  `Set` option rejected `TERM_<key>` (it upper-cased the key) and never passed the scaled
  weights to the search.
- **Mixed depths in the ranking.** When the budget ran out mid-iteration, the decision was
  often a move of the unfinished iteration (depth `completed + 1`), but the alternatives
  were re-searched only to `completed` and then sorted together with it, so an alternative
  could replace the decision on a score from a different depth. Now the alternatives are
  searched to the decision's depth, and one whose budget left it shallower is ranked after
  the rows that reached it; the threat comparison keeps its depth. First 2,000 puzzles
  (explained, 50k nodes; a fresh baseline of the previous code, which matches
  `search_ev2.json`): top-1 1,925 → 1,931 (12 newly solved, 6 lost, z +1.4: noise), top-5
  1,983 → 1,984. Held-out 2,001-4,000 against `heldout_ev2.json`: top-1 1,933 → 1,937 (10 / 6,
  z +1.0), top-5 1,986 → 1,986. Set D in play mode at 144k: no move changed. Explanations
  8,537 / 8,537 faithful. Focused sets (top-1, against their `*_ev2.json`): hard 730 → 737
  (12 / 5) and held-out 741 → 744 (9 / 6); endgame 1,865 → 1,872 (18 / 11) and held-out
  1,877 → 1,891 (16 / 2, z +3.3). Kept as a correctness fix (rule 4: neutral, and the explanations
  need rows scored at one depth). New baselines: `data/cache/*_rank.json` for the six
  puzzle runs (section 2).
- **Aspiration fail-high cut short.** When a root move failed high and the budget ran out in
  the widened re-search, the decision fell back to the iteration's earlier exact best move,
  which the fail-high had just beaten. Now a fail-high move is kept as the fallback too (its
  lower bound beats every exact score of the iteration). Play mode only (aspiration is off in
  explained mode). Set D, play mode: at 144k move changed in 77, better / worse by 2+ win%
  17 / 10, mean loss 1.73 → 1.73 (`data/cache/posd_failhigh.json`); at 576k changed in 59,
  20 / 5 (z +3.0), 1.46 → 1.44 (`posd_failhigh_576k.json`). Under 200 changed moves, so not
  a t test; kept as a correctness fix, not worse.
- **Stability ignored the unfinished iteration.** When the move played came from the
  unfinished iteration and differed from the last completed one's, the check compared only
  completed depths and could call it stable. Now that switch is recorded in
  `best_by_depth` (an entry for the unfinished depth), so the move is not stable. Explained
  mode at 50k: 18 of 400 set D positions; regression test
  `a_decision_changed_in_the_unfinished_iteration_is_not_stable`. First 2,000 puzzles: the
  same 1,931 solved (no move changes); unstable 62 → 68, accuracy stable 97.6 → 97.8%,
  unstable 64.5 → 61.8% (`search_stable.json`). Both fixes together are what the two set D
  runs above measured.

### 2026-12-21: Stockfish 11 at fixed nodes: play mode against ProbCut, paired by game

To settle which measure to trust for search changes (self-play at 50k rewarded ProbCut,
+14 Elo; set D at 576k passed it, t +2.03; set F didn't, t +1.04), each setting played
Stockfish 11 with both sides at fixed nodes: us 576,000 per move, Stockfish 11 27,000 (a
scout of 20 games per count: play mode 50.0% against 27k, 30.0% against 54k), the same 500
openings (seed 31) with both colours, 1,000 games each, the code of 2ac199b (with the two
fixes above). Fixed nodes on both sides make the games deterministic (a smoke test ran twice
gave identical PGNs), so a pair differs only where our setting changed a move. New:
`bench_play.py --our-nodes N --our-set NAME=VALUE,...` (with `--play-mode`) and
`pair_games.py RUN_A RUN_B` (pairs by level, opening and colour; mean score difference, its
t, Elo with 95%). About 3.6 hours per arm on 10 jobs.

| arm | W-D-L | score | Elo vs Stockfish 11 at 27k | our mean loss | blunders 30+ |
|---|---|---|---|---|---|
| play mode (`data/played/sf11fixed-play-20261221`) | 368-338-294 | 53.7% | +26 (+8 .. +43) | 1.3 | 54 in 50,781 moves |
| ProbCut margin 30 (`sf11fixed-probcut-20261221`) | 405-347-248 | 57.9% | +55 (+38 .. +73) | 1.3 | 63 in 49,561 |

**Paired:** ProbCut better in 344 games, worse in 298, the same in 358; mean score
+0.0415 per game (se 0.0171), **t +2.42, +29 Elo (95% +5 .. +54) at equal nodes.**
Time: in the games ProbCut took about 5% more time per move in the same phase (1.37 against
1.30 s; 10 games at once with Stockfish on 10 cores, so per-node times were 2.5x the
single-process ones and noisy); alone, 100 set D positions at 576k, 3 runs interleaved, it is
1.018x per node (0.949 against 0.933 us), as at 200k (1.02x). A doubling of our nodes is worth
about 80 Elo against Stockfish 11, so 2-5% costs 2-6 Elo: at equal time about +23 to +27,
still above zero.

**Which measure to trust.** For ProbCut all four measures agree in sign: self-play +14 Elo
at 50k, set D at 576k t +2.03, set F t +1.04, Stockfish 11 at 576k +29 Elo (t +2.42). Set F
didn't contradict set D; it fell short of t 2 on a gain of this size (mean −0.023, se 0.022).
The keep rule's two hurdles of t ≥ 2 each would have rejected a change that gains about 25
Elo against an outside engine: for a true effect near t 2 per set, passing both happens about
a quarter of the time. The gain is larger here than in self-play at 50k, although a doubling of nodes is worth
half as much against Stockfish 11 as against ourselves: consistent with ProbCut's gain growing with depth
(set D t +0.93 at 144k, +2.03 at 576k). This match doesn't settle the disagreement about the
extra reductions (self-play for them, set D at 576k against): for ProbCut the measures never
disagreed. The test that would is a third arm, ProbCut with the improving reduction (self-play
+25 over ProbCut; set D 1.40 → 1.43), paired with the ProbCut arm.

**Kept (decided by the user):** ProbCut margin 30 is on in play mode (7a9b898), on the
strength of the games, although set F alone didn't reach t 2. Play mode with it searches
exactly as the explicit switches did (same nodes and depth on a test position). The
play-mode baselines (`*_play3.json`, `pos{d,f}_play3_576k.json`) predate it and the code
review's fixes; new ones are to be run when the games below are done. The third arm (ProbCut
+ improving, `data/played/sf11fixed-improving-20261221`) started right after.
- **Third arm: ProbCut + improving** (`data/played/sf11fixed-improving-20261221`, same
  openings and nodes, `--our-set AB_PROBCUT=true,AB_PROBCUT_MARGIN=30,AB_IMPROVING=true`):
  413-335-252, 58.1%, +56 (+39 .. +74). Paired with the ProbCut arm: better 304, worse 303,
  same 393; +0.0020 per game (se 0.0170), **t +0.12, +1 Elo (95% −22 .. +25)**. Against play
  mode: +31 (+6 .. +56). Time: 0.972x per node against ProbCut at 576k (100 set D positions,
  depth 13.12 → 13.90), worth about 3 Elo, so about +4 at equal time. **Neutral; not kept.**
  Which measure was right about this reduction: self-play at 50k said +25 Elo (in self-play
  Elo, about +12 in Stockfish 11 terms); set D at 576k said slightly worse (1.40 → 1.43,
  about −0.8 standard errors); against Stockfish 11 it is +1 ± 24. Self-play's estimate is
  the farther one, but neither is ruled out: a 1,000-game arm resolves about ±24 Elo, and
  the effects in question are about 10. What the three runs show: self-play gains of 15-25
  Elo at 50k aren't evidence for a reduction, and the paired fixed-node match is the measure
  that reached t 2 where the position sets didn't (ProbCut).
- **New play-mode baselines** (play mode with ProbCut, 7a9b898, and the code review's
  fixes; paired against the `*_play3` files, so ProbCut and the fixes together):

  | run | mean loss | changed, better / worse | paired mean (se), t | file |
  |---|---|---|---|---|
  | set D, 144k | 1.73 → 1.69 | 2,228, 522 / 517 | −0.047 (0.032), +1.48 | `posd_play4.json` |
  | set F, 144k | 1.74 → 1.69 | 3,757, 964 / 849 | −0.050 (0.023), +2.15 | `posf_play4.json` |
  | set D, 576k | 1.46 → 1.39 | 2,284, 502 / 453 | −0.069 (0.029), +2.38 | `posd_play4_576k.json` |
  | set F, 576k | 1.46 → 1.43 | 3,991, 906 / 881 | −0.027 (0.022), +1.24 | `posf_play4_576k.json` |

  All four improve, two of them past t 2; set F at 576k is again the weakest, as for ProbCut
  alone. Sets A, B, E and G keep their `*_play3` baselines (not re-run).

### 2026-12-22: Explanations by family, and which families misjudge the line ends

**Families.** Every evaluation term now has a family in the term table
(`positional::Family`: material, imbalance, mobility, placement, pieces, pawns, passed, king
safety, threats, space, tempo, scaling). The explanations compare lines by family and name
the largest terms behind each, for example "king safety (Nbd7 +10, Bxb3 +40: attack on the
king -25, pawn shelter -5)": each line's score, then the terms as the difference between the
lines. The JSON has the families too (`families` per line, `family` per term). The terms'
labels are shorter. A family whose terms differ but cancel is still cited, last.
- The engine's play is unchanged: the weights are identical, the two rewritten golden fixtures
  differ only in labels, and all 1,128 set D moves checked below were reproduced.
- `bench_explain.py` (1,000 puzzles): 8,537 / 8,537 lines faithful, now by family as well.
  Theme agreement: material puzzles explained by material gain 94 → 95%, others 88 → 89%.

**Loss causes on the current baseline** (`posd_play4.json`, play mode at 144k;
`data/cache/loss_causes_d_play4.json`). `loss_causes.py` had its own term table, which lacked
31 of the rebuilt terms (77% of the non-material score in the 2026-12-11 run); it now takes the
engine's families.
- 1,128 losses of 5+ (1,294 before the pruning): search 606 (our line refuted 290, the line
  for the best move too pessimistic 200, both 116), line ends misjudged 522. In the
  middlegame 368 and 325; among losses of 10+, 268 and 157.
- **King safety and threats carry too little.** Spread (sd, cp) of our line's end minus the best
  move's, ours against Stockfish 11's static evaluation, over all middlegame losses with both
  evaluations (692; bootstrap 95% of the ratio):

  | family | ours | Stockfish 11 | ratio |
  |---|---|---|---|
  | king safety | 65 | 139 | 0.47 (0.40 .. 0.56) |
  | threats | 35 | 69 | 0.51 (0.48 .. 0.55) |
  | passed | 19 | 38 | 0.51 (0.45 .. 0.57) |
  | pieces | 29 | 37 | 0.79 (0.74 .. 0.84) |
  | material | 109 | 133 | 0.82 (0.79 .. 0.86) |
  | mobility | 34 | 39 | 0.86 (0.81 .. 0.92) |
  | imbalance | 35 | 38 | 0.92 (0.87 .. 0.97) |
  | pawns | 31 | 30 | 1.06 (0.99 .. 1.13) |

  The 2026-12-11 run gives the same for king safety (0.51) and threats (0.47). In the 324
  misjudged middlegame ends, king safety is also the largest gap in the mean: ours +1 cp for
  our line, Stockfish 11's -20 (gap 20.7, standard error 6.3); threats 10.1 (2.9).
- **What it doesn't show:** the positions are ones we lost, and Stockfish 11 is a yardstick,
  not the truth (it orders the misjudged ends as Stockfish 19 does in 64%). Our weights were
  fitted to Stockfish 19, so a small spread probably means that the terms miss something
  (which attacks matter), not that they should be scaled up. The offline tests decide.

### 2026-12-22: King safety, what the attack terms miss: better statically, no gain in play

**Headroom.** On the fit's held-out positions (51,846), Stockfish 11's evaluation was added
family by family to ours (refit weights per family; a measuring tool only). Its king safety
lowers our held-out error most among the middlegame families: by 0.29 win% in the middlegame
(z +8.9), 0.40 on our middlegame line ends; threats by 0.14 and 0.21 (z +10.5, +9.4);
mobility 0.06, pieces 0.03, pawns and space nothing. So our king and threat terms miss
something, beyond their scale.

**Candidates.** 29 king-attack counts, fitted in the danger curve against a control refit and
chosen stepwise on a validation fold of the training data. Kept in the new set: squares
attacked, attacked twice and defended on the king's wing (the largest single gain), a supported
queen check next to the king, discovered checks, pinned pieces in front of the king,
undefended squares two ranks ahead of the king, a king without a safe square, sliders aimed
through an own piece; and "a safe check with this piece exists" (also on squares only their
king or queen defends once and we attack twice) replaces the count of safe checks. No gain: undefended ring
squares, the number of attackers, a defending knight. 17 → 26 entries, 1.043x time per node.

**Joint refit** (`make fit`'s settings; the control is the old terms with 1,500 more steps):

| | bundled | control | new |
|---|---|---|---|
| held-out error, all | 14.049 | 14.062 | 13.851 (z +9.0) |
| middlegame | 12.949 | 12.947 | 12.573 (z +9.2) |
| endgame | 14.755 | 14.809 | 14.751 |
| line-end R² (test 2) | 0.480 | 0.480 | 0.487 |

**Set D** (play mode, equal time: 138,000 nodes against 144,000;
`data/cache/posd_kingattack.json`): mean loss 1.69 → 1.69, 2,888 moves changed, 667 better and
672 worse, paired mean +0.003 (0.035), **t -0.09: not kept.** Set F not run. By phase:
middlegame 2.04 → 2.09, late 1.44 → 1.38, endgame 1.13 → 1.15, none past one or so standard errors.
- Not the search: at equal nodes the mean depth is 10.27 against 10.34 (500 set C positions).
- Probably the size: the rebuild gained 0.26 win% on set D for 0.253 of line-end R². At that
  rate, 0.007 is worth about 0.01; at the rate measured by switching king safety off (next
  entry) about 0.04. Set D resolves about 0.07, so either is too small to show. Evaluation
  changes have to be bundled until their R² gain is a few hundredths, or tested another way.
- The Bf6 position (`bf6_forces_rg8_and_is_best`) gets worse: play mode now prefers c4 at 200k
  to 800k nodes, where the old evaluation found Bf6 from 100k. Four other tests need new
  examples if the terms are kept (they pin exact lines).
- The code and the fit are on the branch `king-attack-terms`.

### 2026-12-22: King safety switched off: worth 0.47 win%, and search doesn't replace it

**Question** (the user's): is king safety of little use here because the search finds the
threats by itself, and do other engines gain from it by cutting search paths?

**Setup.** `main`'s evaluation and search in play mode, set D, with the four king safety terms
that have a weight at 0 (`--set TERM_king_attack=0 --set TERM_king_shelter=0 --set
TERM_pawn_storm=0 --set TERM_king_stuck_centre=0`), against the baselines at the same nodes. The
build reproduced both baselines on the first 400 positions (0 moves changed). Files
`data/cache/posd_noking.json`, `posd_noking_576k.json`.

| set D mean loss | 144k: on | off | cost (se) | 576k: on | off | cost (se) |
|---|---|---|---|---|---|---|
| all | 1.69 | 2.15 | 0.468 (0.045), t 10.4 | 1.39 | 1.77 | 0.374 (0.038), t 9.9 |
| middlegame | 2.04 | 2.83 | 0.792 (0.075) | 1.71 | 2.36 | 0.649 (0.066) |
| late middlegame | 1.44 | 1.67 | 0.232 (0.066) | 1.17 | 1.35 | 0.176 (0.050) |
| endgame | 1.13 | 1.12 | -0.006 (0.072) | 0.90 | 0.86 | -0.033 (0.058) |
| moves losing 30+ | 29 | 60 | | 12 | 31 | |

- **King safety matters**, and 4x the nodes don't make up for it: off at 576k (1.77) is no
  better than on at 144k (1.69).
- **Depth replaces a little of it:** the cost shrinks by 0.094 (se 0.044, t 2.1), a fifth, about
  as much as the whole loss shrinks (1.69 → 1.39).
- **It helps the search cut:** 300 set C positions at 600k nodes: median nodes to complete depth
  8 / 10 are 28,180 / 82,660 with it, 31,843 / 104,454 without; reverse futility cuts 38.2% /
  35.8% of interior nodes; mean depth 12.95 / 12.76.
- Line-end R² without it 0.393 (with it 0.480): 5.4 win% per unit of R², against 1.0 for the
  rebuild. R² isn't a fixed exchange rate for play; king safety is worth more than its share.
- An upper bound: the other weights were fitted with king safety present and not refitted.

### 2026-12-22: The scorecard, and its first run on the king attack terms

`scorecard.py` (rules in section 3; asked for by the user: measure a change on everything at
once). First run: the build of `main` (81a2fa7) against the 26 king attack entries, 18 minutes;
`data/cache/scorecard_kingattack.json`.

| | old | new | |
|---|---|---|---|
| set D mean loss, equal time (144,000 / 138,300 nodes) | 1.69 | 1.69 | t -0.02: **not kept for play** |
| middlegame / late / endgame | 2.04 / 1.44 / 1.13 | 2.08 / 1.38 / 1.15 | t -0.8 / +1.1 / -0.3 |
| moves losing 10+ / 20+ / 30+ | 425 / 96 / 29 | 428 / 98 / 31 | no veto |
| explained lines that add up | 100% | 100% | 21,659 of 21,659 |
| moves a small weight change flips | 20.1% | 20.3% | t -0.2 |
| positions with 2+ moves within 5 win% | 75.8% | 76.2% | |
| time per node | 988 ns | 1,029 ns | x1.041 |
| mean depth at 600,000 nodes | 12.95 | 13.03 | t +1.4 |

- **Neutral on every measure, 4% slower per node.** The same terms as in the entry above, on the
  same positions (6 moves differ from that run), so not independent evidence.
- **The explanations gain nothing from the new entries:** all 26 are shown as one term, "attack
  on the king". Naming the entries behind it (a pinned defender, a safe knight check) is a
  change to the explanations, possible with the current evaluation too.
- The old side reproduced `posd_play4.json` exactly; a build against itself changes nothing.

### 2026-12-22: Threats, bundled with the king attack terms: better statically, not kept

**New terms** (`positional::tactical_threats`), chosen stepwise from 30 candidate counts on a
validation fold, with the 26 king attack entries in the base: `queen_chased` (safe squares to
attack the queen from; knight, bishop or rook), `knight_forks`, `pinned_attacked`,
`loose_pieces`, `hanging_pawns`, `king_attacks_weak` (endgame). Each is a named term, so the
explanations can cite it. No gain: two threats at once, overloaded defenders, discovered attacks
on a rook, squares contested, threats counted only for the side not to move. The Rust counts
equal the prototype's on all 240,986 positions.

| | main | + king attack | + king attack and threats |
|---|---|---|---|
| held-out error, all | 14.049 | 13.851 | 13.717 |
| middlegame | 12.949 | 12.573 | 12.385 |
| endgame | 14.755 | 14.751 | 14.682 |
| line-end R² (Stockfish 11: 0.491) | 0.480 | 0.487 | 0.502 |

**Scorecard of the bundle against `main`** (`data/cache/scorecard_king_threats.json`):

| | main | bundle | |
|---|---|---|---|
| set D mean loss, equal time (144,000 / 134,900 nodes) | 1.69 | 1.66 | -0.024 (0.035), **t +0.68: not kept**; set F not run |
| middlegame / late / endgame | 2.04 / 1.44 / 1.13 | 2.01 / 1.41 / 1.13 | t +0.5 / +0.5 / 0.0 |
| moves losing 10+ / 20+ / 30+ | 425 / 96 / 29 | 427 / 98 / 32 | no veto |
| explained lines that add up | 100% | 100% | 21,639 of 21,639 |
| moves a small weight change flips | 20.1% | 20.3% | t -0.2 |
| time per node | 983 ns | 1,049 ns | x1.067 |

- **What it says about R²:** 0.022 of line-end R² gave 0.024 win% (95% -0.045 .. +0.093), near
  the rebuild's rate (1.0 win% per unit), not the 5.4 of switching king safety off. At that rate
  set D would need about 0.07 more R² to show a gain, and we're already past Stockfish 11's.
  Refining these families further is unlikely to pass the play test.
- **Explanations:** 60% of 2,500 set C positions now cite a new threat term (loose pieces 31%,
  attacks on the queen 20%, undefended pawns 19%, king 10%, forks 4%, pins 1%).
- **Dropped** (decided by the user, 2026-12-28): without better play the added reasons are
  noise. No blind comparison and no set F run. The code stays on branch `king-attack-terms`.
- Tests: the same 8 Rust tests fail as with the king attack terms alone. The Bf6 position in
  play mode: Bf6 at 50k-200k and 800k nodes, c4 at 400k.

### 2026-12-28: Where the search falls behind Stockfish 11: memory between moves, and later returns

A measurement, no engine change. Scripts and data: `data/cache/search_measure_20261228/`. Counters
were added to scratch copies of both engines; neither changed its search (same moves and
statistics as our build on 15 positions; Stockfish 11's `bench` count identical).

- **Nodes per depth, now** (300 set C positions, play mode at 2M nodes; median nodes to complete
  depth 7 / 10 / 13): ours 16,250 / 98,588 / 421,450, Stockfish 11 3,430 / 23,802 / 125,356. We
  need 3.4 to 4.7 times its nodes, and the ratio doesn't grow with depth.
- **Tactics aren't most of the gap** (600 puzzles rated 2200+, outside our benchmark sets). At
  equal depth we solve more (depth 10: ours 91%, Stockfish 11 84%, Clockwork 71%). By nodes:

  | nodes | 20k | 50k | 100k | 200k | 400k | 800k |
  |---|---|---|---|---|---|---|
  | ours | 80.7% | 86.3% | 88.7% | 91.7% | 93.5% | 95.2% |
  | Stockfish 11 | 82.8% | 87.3% | 92.3% | 95.3% | 96.8% | 97.7% |
  | Clockwork | 72.7% | 78.5% | 84.8% | 88.8% | 93.5% | 95.5% |

- **Move quality on isolated positions** (set D's first 2,500, each searched from an empty table):

  | | all | middlegame | late | endgame | 20+ |
  |---|---|---|---|---|---|
  | ours, 144k | 1.58 | 1.90 | 1.34 | 1.19 | 18 |
  | ours, 576k | 1.26 | 1.61 | 1.00 | 0.78 | 9 |
  | ours, 2.2M | 1.14 | 1.51 | 0.81 | 0.74 | 6 |
  | Stockfish 11, 16.6k | 2.28 | 2.88 | 2.05 | 1.07 | 48 |
  | Stockfish 11, 44k | 1.65 | 2.19 | 1.28 | 0.85 | 24 |
  | Stockfish 11, 150k | 1.09 | 1.42 | 0.84 | 0.65 | 9 |
  | Clockwork, 65k | 1.60 | 2.12 | 1.30 | 0.74 | 26 |

  - Our 144k equals Stockfish 11 at 44k (-0.06, 95% ±0.18): 3x its nodes, against 8.4x in games.
    Our 2.2M equals it at about 150k (+0.05 ±0.12): about 15x, against 50x in games.
  - Our returns shrink: 144k to 576k gains 0.33 (±0.13), 576k to 2.2M 0.12 (±0.09). Stockfish 11
    gains 0.56 (±0.15) from 44k to 150k. What is left at 2.2M is mostly quiet middlegame moves
    losing 5-20, not blunders.
- **Memory between moves may explain part of the difference between positions and games** (built
  and tested in the next entry: at most a small part). Our search
  starts each move with an empty transposition table and history. Stockfish 11 and Clockwork keep
  theirs (`play.py` never sends `ucinewgame` between moves). Along the match games, nodes to reach
  the same depth, cleared / kept: Stockfish 11 1.86x at 16.6k and 1.99x at 44k, Clockwork 1.86x at
  65k. A prototype that keeps ours (scratch copy, 991 and 338 moves): **1.64x at 140k, 1.66x at
  1M**. That is depth, not yet play. Set D can't see it (isolated positions): it needs games.
- **Where nodes go by remaining depth** (160 positions, 600k each): a node with depth 8 left costs
  us 320 nodes, Stockfish 11 65. At nodes that search moves (depths 4-7) we try 7 to 10, it 3 to
  4; the excess is late quiet moves. Its late moves are reduced by about one ply more and searched
  again 5 to 10 times as often (2-4% against 0.3-0.5%); it extended 461,000 singular moves.
- **Existing switches don't close that:** `AB_PRUNE_DEPTH=6` (alone or with `AB_FUT_DEPTH=6`) and
  `AB_RFP_DEPTH=6` change nodes per depth by 0-6%. With `AB_IMPROVING` and depth 8 it takes 36% fewer
  nodes, but `AB_IMPROVING` was already neutral in games (2026-12-21).

### 2026-12-28: Search memory kept between moves (`AB_KEEP`): deeper, but not clearly better

With `AB_KEEP=true` the UCI engine keeps the transposition table and the
move-ordering scores (`search::Memory`) for the whole game; a new game or a changed setting
empties them. When a search starts with more than 2M entries, those the last search didn't use
are dropped. History scores are divided by 8 between moves.

- **Depth at equal nodes:** 11.19 -> 11.77 at 144k and 14.42 -> 15.18 at 576k (571 moves each). Time
  per node unchanged at 576k (0.733 / 0.732 us), so equal nodes are equal time.
- **Variants, all within noise:** history kept whole, halved or divided by 8 (cleared was slightly
  behind); a deeper entry protected from a shallower one by a margin of 2, 4 or 6 plies.
- **Self-play at 50k** (`data/played/selfplay-20261228-keep`): +89 Elo (+55 .. +126), 115 pairs,
  stopped by the SPRT.
- **Stockfish 11 at fixed nodes** (`data/played/sf11fixed-keep-20261228`, 576k against 27k, 1,000
  games): 428-338-234, 59.7%. Paired with `sf11fixed-probcut-20261221` (12 of 12 games replayed
  identically with `AB_KEEP=false`, so it is the baseline): better 332, worse 299, same 369;
  **t +1.08, +13 Elo (-11 .. +38)**. Endgame moves losing 20+ rose from 61 to 103 (t +2.1; 11 of
  them in one game).
- **New test, set D with a history** (`data/cache/keep_memory_20261228/replay.py`, `report.py`): our
  moves in the 320 games of `sf11nodes-20261217-120+1` chosen again with the memory off and on,
  each game replayed from its start, the moves that differ judged by Stockfish 19 (1M nodes).
  16,561 moves at 576k, 4,630 changed; standard errors by game:

  | | loss change | t (+ is better) | 20+ off / on |
  |---|---|---|---|
  | all | -0.029 | +1.24 | 72 / 61 |
  | middlegame | -0.048 | +1.38 | 41 / 30 |
  | late middlegame | -0.032 | +0.72 | 16 / 15 |
  | endgame | +0.019 | -0.52 | 15 / 16 |

- **Verdict: doesn't meet the rule** (t 2 in neither test), so `AB_KEEP` is off by default and the
  switch stays (decided by the user). The rise in endgame blunders didn't
  repeat. Both tests lean the same way, so there may be a small gain; the match excludes one
  above about 40 Elo.
- **What it teaches:** 1.65x fewer nodes to the same depth would be worth about 60 Elo if that depth
  were as good as searched depth (a doubling is worth about 80 against Stockfish 11). It isn't:
  **depth reached isn't a measure of strength across a change to the table.** Self-play exaggerated
  again. Most of the difference between positions (3x) and games (8.4x) is still unexplained: it is
  worth about 120 Elo, the memory at most about 40.
- 12 games at 10 s + 0.1 s (`data/played/clock-check-keep-20261228`): no losses on time.
