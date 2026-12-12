# Plan: rebuild the evaluation

Status (2026-12-11): done and kept. Steps 0–7 ran; the bundled evaluation is step 5's terms
without endgame scaling (dropped: it scaled won pawnless endings down, and it was neutral on
the endgame puzzles), with the fixes the first keep run showed were needed (mobility anchors,
a promotion cap, scale 1.6, mates in the training). The engine as it is now, and the open
items: `docs/status.md` and `docs/todo.md`. This plan is kept as a record. Its references to
`docs/plateau.md` mean the version in git, `git show aebce50:docs/plateau.md`: the results
of every step ("Log since 2026-12-10") and why the rebuild was chosen (section 2.1
near-ties, section 3.1 the evaluation, section 4 the comparison with Stockfish 11 and
Clockwork).

Tools: `eval_corpus.py` (training positions and their Stockfish labels), `fit_eval.py` (the
joint fit; `--step N` fits step N's terms), `eval_checks.py` (tests 2-4), set D
(`data/positions/game_positions_d.json`).

## Why

In 79% of game positions the engine scores two or more moves within 5 win% of its best,
although it already searches 5–25x the nodes Stockfish 11 and Clockwork need for the same
move quality. More search doesn't separate those moves, so the evaluation can't tell the
positions after them apart. Weight changes then only reshuffle the near-ties: a control
change that should do nothing changes 22% of moves, about as many better as worse.
Explanations suffer in the same way: "several equal moves" in most positions isn't good
enough.

The evaluation has 22 terms that count something linearly (squares, files, pawns), each
with one fitted multiplier. Most of them don't change after a quiet move, so sibling moves
score alike. The rebuild keeps the same chess concepts and refines them: more specific
parameters (per piece type, rank, count) and a shape where chess calls for one (tables,
king safety that grows faster than linearly). Every parameter is fitted jointly.

## Decisions (user, 2026-12-10)

- **Rebuild the evaluation** (`docs/plateau.md` section 5, direction 1). Directions 2–4
  wait until it separates moves.
- **Labels: Stockfish 19's evaluation** of each training position. Labels are training data
  only. Training on game results later would change the data, not the evaluation.
- **Piece placement by named rules**, not free piece-square tables. Each piece's square
  value comes from a few named measurements (distance from the centre, rim, advancement,
  long diagonal, king's corner or centre by phase), each with its own weight. About 40
  numbers instead of 384–768, and the explanation reads "knight centralised +12".
- **No test compares our move order with Stockfish's.** A different move or order isn't
  wrong in itself.
- **Unchanged principles:**
  - Every parameter belongs to a named concept (`CLAUDE.md`, design principles).
  - Explanations stay faithful: the concept families' contributions add up exactly to the
    score.

## Design

### Structure

The evaluation is a sum of **concept families**. Each family has named parameters and
returns one centipawn contribution, tapered between middlegame and endgame, plus the
components behind it, for explanations. Non-linearity stays inside a family, such as king
safety's curve. Endgame scaling multiplies the endgame part of the total. To keep the sum
exact, it appears as its own line: the scaled total minus the unscaled one ("opposite-
coloured bishops: −40").

**Sign and shape constraints,** like rule 4 of `fit_weights.py` today:
- Each parameter keeps the direction chess gives it. An explanation must never cite a
  reason backwards.
- A table is monotone where chess says so: mobility doesn't fall as squares are added, and
  a passed pawn's bonus doesn't fall with its rank.
- The fit enforces both (projected gradient descent).

### Families

Parameter counts are estimates, as middlegame/endgame pairs. "Replaces" names today's terms
that the family absorbs.

| family | parameters | about | replaces |
|---|---|---|---|
| Material | piece values (mg/eg); imbalance: knight and rook value by own pawn count, bishop pair, redundant rooks or queen and rook | 12 | fixed P/N/B/R/Q, `bishop_pair` |
| Piece placement (named) | per piece: distance from the centre, on the rim, advancement; bishop on a long diagonal; king distance from its castled corner (mg) and from the centre (eg); pawns by advancement and file group | 40 | `central_pawns`, `undeveloped_minors`, `king_centre_distance` |
| Mobility | table per piece by number of safe squares (not attacked by enemy pawns, not blocked by own pawns or king): knight 9, bishop 14, rook 15, queen 28 entries; rare high counts pooled | 66 | `mobility_*`, `restricted_pieces` |
| King safety | danger units: attackers on the king zone by type, attacks by type, safe checks by type, weak squares in the zone, no enemy queen; shelter and storm by file group and rank (storm split by blocked or not); king on an open or half-open file. Units pass through a curve (squared, as in Stockfish 11, or a sigmoid, as in Clockwork; chosen by the fit) for the middlegame; small linear endgame part | 60 | `king_shield`, `king_zone_attacks`, `king_open_files`, `king_danger`, `king_stuck_centre` |
| Threats | attacks by attacker type (pawn, minor, rook, queen) on target type, by whether the target is defended; hanging pieces; safe pawn-push threats; attacks on the queen | 20 | `threat_by_pawn`, `threat_by_lesser`, `hanging` |
| Passed pawns | bonus by rank; extras by rank for a free path, a safe next square, being supported; penalty when blockaded; each king's distance to the square ahead, scaled by rank | 40 | `passed_pawns`, `passed_advance`, `king_passer_race` |
| Pawn structure | isolated, doubled, backward (worse on a half-open file), connected and phalanx by rank, islands, holes in the own camp | 25 | `isolated_pawns`, `doubled_pawns` |
| Pieces | outposts (knight and bishop, supported or not); rooks on open and half-open files; rook on the 7th; rook behind a passed pawn; minor behind a pawn; bad bishop by pawn count; trapped rook or bishop | 20 | `knight_outpost`, `rook_*`, `bad_bishop` |
| Space | safe central squares behind our pawns, weighted by our piece count (middlegame) | 2 | (new) |
| Endgame scaling | opposite-coloured bishops; the stronger side without pawns; drawish material (rook against minor and similar); winnability: pawns on both wings, pawn count, king outflanking | 10 | `material_lead` |
| Tempo | side to move | 1 | `tempo` |

About 300 pairs. **Kept exactly as they are:** `promotion_next` (weight 700) and
`unstoppable_passers`, both exact facts, not tendencies. SEE keeps its own fixed piece
values: it orders and prunes captures, and doesn't evaluate.

### Training

- **Positions:**
  - Quiet positions from the Lichess evaluation database (`make evals` streams them; it
    has far more than the 200k used now). Target: 1–2M after the quiet filter.
  - Line ends from our own searches: these are the positions the evaluation actually
    judges, which the old fit never saw. Taken from fresh positions, never from sets
    A/B/C/D, which are test sets. (`data/cache/line_ends.jsonl` comes from set A, so it is
    out.)
  - Positions from our own games (`data/played/`), outside the test sets.
- **Quiet filter,** as now: side to move not in check, no capture that wins material by SEE,
  |eval| ≤ 1000, no mates.
- **Labels:** Stockfish 19 at a fixed node count (step 0 picks it), cached in
  `data/cache/stockfish.sqlite` like every other Stockfish result. Estimate: a few hours
  per million positions on 10 cores at about 200k nodes. Measure before relying on it.
- **Loss:** squared error in win%, using Lichess's curve, which the engine also uses. Error
  in win% space is what `fit_weights.py` learned to use (its docstring has the history).
  The pawn's endgame value stays anchored near 100 cp, so the search's hand-set margins
  keep their meaning.
- **Fit:** all parameters at once, by projected gradient descent in numpy with hand-written
  gradients. The linear families are trivial. King safety's curve and endgame scaling are
  one chain rule each. No new dependency unless this gets unwieldy.
- **Regularisation:** a small pull toward the starting values, so rarely seen parameters
  (a queen with 25 squares, a pawn storm on the a-file) stay plausible. Table entries with
  too few samples are pooled with their neighbours.
- **Hold-out:** split by game, not by position, so neighbouring positions of one game don't
  land on both sides.
- **Pipeline,** the same shape as today: the engine computes the raw feature values (the
  `"evaluate"` request, extended to every parameter's count, sparse), Python fits, and the
  engine reads the weights file. Every value in the file belongs to a named parameter.

### Engine changes

- `positional.rs` becomes a module with one file per family. It shares one attack map per
  position (mobility, threats, king safety and space all use it) and a pawn-structure cache
  keyed by the pawn hash (structure, the static part of passed pawns, shelter).
- A new weights file format, versioned. The old evaluation stays behind a switch
  (`--set EVAL=1|2`) for A/B runs and the golden fixtures until the new one is kept.
- `Breakdown` becomes per family, with components. The report prints the family totals and
  the largest components ("king safety −85: two attackers, a safe queen check"). The
  salience rules (`CLAUDE.md`) decide which components are shown.
- **Speed:** the evaluation is 26% of search time now. Its cost per node is measured at
  every step. Proposed limit, to be confirmed when the first families exist: play mode
  keeps at least 1.5M nodes per second (2.0M now).

## Tests

**Offline, at every step** (minutes, no games):
1. **Fit error** in win% on the held-out positions, against the current evaluation on the
   same positions.
2. **Line-end R²** against Stockfish's deep evaluation, on line ends from held-out positions
   (`loss_causes.py`): ours 0.21 today, Stockfish 11's static evaluation 0.31. Target:
   ≥ 0.31.
3. **Resolution:** the share of positions where two or more moves fall within 5 win% of the
   best by our own scores (79% today). This uses only our own scores.
4. **Stability:** the share of moves changed by a control perturbation (one minor parameter
   group x0.67; 22% today), on our own moves.

Tests 3 and 4 guard against a wrong kind of fit, but can be gamed: an evaluation with strong
and wrong opinions has few near-ties. They count only alongside 1 and 2.

**Play, once at a checkpoint and once at the end:**
- **Set D**, a fresh game-position set of 10,000+ positions from new sweeps run with
  `--jobs 4` or fewer (`docs/plateau.md` section 3.3; set C is spent).
- The keep rule (`CLAUDE.md`): set D z ≥ 2, then sets A + B pooled; puzzles 1–2,000, then
  the held-out puzzles; master games (a milestone, rule 3); a rating sweep.
- **Explanations stay 100% faithful** (`bench_explain.py`).

**Refuted if** (`docs/plateau.md` section 5):
- line-end R² doesn't rise clearly above 0.21; or
- it rises and play doesn't improve. That is the old fit's failure (better calibration, same
  play), and it would mean the static view of quiet positions is the wrong target.

## Steps

Each step is done when its offline tests are recorded in `docs/plateau.md` ("Log since
2026-12-10"). The order puts the plumbing first and the largest expected effect early.

0. **Data.**
   - Sweeps for set D (`--jobs 4`), and set D built from them.
   - The training corpus (Lichess positions, line ends and game positions from outside the
     test sets), labelled by Stockfish 19.
   - Choose the label node count: compare 200k against a much deeper search on a sample,
     and use the cheapest count that agrees.
1. **Plumbing, with no change in play.**
   - The family structure, the new weights file, the sparse feature export, and the fit
     script (`fit_eval.py`).
   - The current terms expressed in the new structure must give identical scores (golden
     fixtures, every benchmark move unchanged). This proves the plumbing before anything
     changes.
2. **The linear families:** material with imbalance, mobility tables, named placement.
   Fit, then tests 1–4.
3. **King safety with its curve.** The largest error source now: the strongest correlate of
   our line-end error (+0.27), and the cases where we score +900 to +1300 in positions that
   are mate or a perpetual. Tests 1–4.
   - **Checkpoint:** one set D run. Not a keep decision, a check that the direction is right
     before the remaining families.
4. **Threats, passed pawns, pawn structure, pieces.** Tests 1–4 after each.
5. **Space and endgame scaling.** Tests 1–4. Endgame scaling is checked on the endgame
   puzzle set too (dev half only), since endgames are weakness 1 in `CLAUDE.md`.
6. **Joint refit of everything, and speed work** (the caches, the shared attack map).
7. **Play tests and the keep decision** (above). If kept: explanations by family in the
   report, golden fixtures rewritten (`UPDATE_FIXTURES=1`, diff reviewed), `CLAUDE.md`
   updated, old evaluation and `fit_weights.py` retired.

After a kept rebuild, the search directions return (`docs/plateau.md` section 5): a plain
capture search in play mode, then search margins tuned against the new evaluation.

## Risks

- **The static target may be the wrong one.** Fitting Stockfish's view of quiet positions
  improved calibration before without improving play. Including line ends and measuring
  line-end R² (test 2) is the guard. The checkpoint after step 3 catches it early.
- **Speed:** a slower evaluation costs depth. Measured at every step, against the limit
  above.
- **Search margins** (reverse futility, late-move pruning, null move) were set by hand on
  the old evaluation's scale. The anchored pawn value keeps them meaningful. Tuning them is
  the later direction 3.
- **Explanation clutter:** 300 parameters can't all be shown. Family totals with the top
  components, chosen by the salience rules, keep the report readable.
- **Cost:** several days of work, plus labelling time (step 0).
