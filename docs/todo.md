# To do

Open work only, in order. When an item is done: results go to `docs/experiments.md`, the
current state to `CLAUDE.md`, and the item leaves this list. Don't rebuild the engine
(`make rust`, or a make target that rebuilds it) while a benchmark runs: later steps of a
chained run would load the new binary.

## Now

- **Symmetric search tree as the new baseline: `docs/plan-symmetric-search.md`.** Depth 4,
  full generation at every ply, then captures; even depths only; re-run all baselines;
  depth 6 as the check. Earlier evaluation experiments were judged through a lopsided
  tree (us two quiet moves, the opponent one) and need re-testing after it.

## Next

1. **Double attack: promising, not proven.** On the game-position benchmark: 22 better /
   14 worse (z = +1.3), mean loss 3.61 -> 3.46, but 2x search time. Options: a larger
   position set for more power (the pool has 11,475 positions; adding positions doesn't
   bias the test), and a cheaper `double_attack_cost` (try only moves of the attacked
   pieces, captures, checks, defending moves), then re-test.
2. **Decide on more speed.** Done: SEE and the other exact fixes, 1.9x with identical
   results (`docs/experiments.md`). Left: `best_reply` ~55% of time (a mate test and SEE
   per reply, for every candidate; next exact step: per-position check squares and
   discovered-check blockers, as real engines do), evaluation terms ~30%. Or the Rust
   perception kernel (PyO3 + shakmaty), per `docs/plan-games.md`.

## Then: engine strength (from the sweep blunder diagnosis)

- Pawn moves that set up a mating attack as a candidate reason (012 ...f6, not generated).
- Discovered attacks without check as a feature / reason (changes order: keep rule).
- Counter-threats at the end of lines (008: 13...Bxh3 14.Rxh3 Qf6, White's quiet 15.Bb2
  is beyond depth 3).

## Then: which named concepts are worth evaluating

From `docs/chess-concepts.md` (concept table, puzzle accuracy by theme). Not built yet;
first measure, using the cheap tests in that document (frequency in our failures, then
`fit_weights.py --only TERM`, then the keep rule):
- Tactics against us: pins and skewers (`board.pin`), overloaded defender / removing the
  defender, back-rank weakness, batteries aimed at the king. Test: how often are they
  present after the refutation in the 62 "searched but misjudged" blunders?
- Endgame judgement (our weakest puzzle themes): opposition / key squares, zugzwang,
  outside passed pawn, wrong-coloured bishop, opposite-coloured bishops, knight vs passers.
- Quiet-move concepts: backward pawn, weak squares, pawn majority, space, rook behind a
  passer, blockade. Test with the fit first (they are quiet-position terms).

## Parked: to diagnose

- 043 22.Qxh7 and 060 10...Bf5: the refutation is searched but not chosen as best reply.
- 027 18.Bd2: the refutation ...Qxd2 ranks 12th among replies (ordering oddity).
- "Best move not generated": quiet moves such as Bb6, Qg6, a6, Kb7.
- Win% scale is compressed (EVAL_SCALE 0.5), so "roughly equal" covers bigger real gaps.
  Decided: leave it; more evaluation knowledge should widen the gaps. Confirmed 2026-12-07
  (`gap_study.py`): Stockfish calls 79% of set A equal too, rescaling lowers agreement; the
  gap is the evaluation's resolution between sibling moves (try fitting weights on move pairs).
