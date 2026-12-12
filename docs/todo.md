# To do

The ordered backlog, open items only. Why each item matters is in `docs/status.md`
(section 4: what limits the engine; section 8: what was tried). When an item is done:
- its results go to `docs/status.md` ("Log since 2026-12-11");
- if kept, the baseline goes to `docs/status.md` section 2 and to `CLAUDE.md`;
- the item leaves this list.

How a change is judged: `CLAUDE.md`, "Rule for keeping a change". Set D z ≥ 2 in play mode
at 144k nodes (`make bench-positions`), then sets A + B pooled; puzzles for engine changes;
held-out sets only after acceptance. Baselines: `data/cache/*_ev2.json`.

## Now

1. **Retest the search's pruning on the new evaluation.**
   - With the previous evaluation, every pruning beyond late-move pruning gained 0.1–0.8
     ply and no play. The untested reason: pruning trusts the static score, and that score
     couldn't separate moves. It can now (line-end R² 0.227 → 0.480).
   - The switches exist; fix the list before running, one set D run each, play mode at
     144k:
     - `STAND_PAT_ESCAPES=False`: a plain capture search, +0.8 ply. Play mode only: the
       explanations need the escapes;
     - `AB_FUTILITY`;
     - `AB_SEE`;
     - `AB_LMR_SF`;
     - `AB_NULL_SF`;
     - `AB_RFP_DEPTH=6`.
   - Six variants on one set: a single z just above 2 may be chance, so confirm on A + B
     before keeping. If two help, test them together.
2. **Measure what the middlegame losses are now.** `loss_causes.py --play` on set D's
   losses of 5+: misjudged line ends against search errors (before the rebuild: about half
   each). This decides between the search (items 1 and 6)
   and the evaluation (item 7) for the next round.
3. **Recalibrate the UCI time-to-nodes rates** (`NODES_PER_MS_PLAY` 1,900 and
   `NODES_PER_MS` 450 in `rust-engine/src/bin/human-chess-uci.rs`). They were measured on
   the previous evaluation. With a game clock the engine plans about 1.4x its intended
   time, up to the hard limit (`go movetime` is unaffected: its deadline stops the
   search). Measure nodes per ms in both modes; update the constants and the unit test.
4. **Pawn-structure cache.** The evaluation is 1.45x slower than before (815 ns against
   562). Cache the pawn-only terms (passed-pawn shape, isolated, doubled, backward,
   connected, islands, holes) by pawn hash. Shelter and storm also depend on the king's
   square, so their key needs it. The scores must be
   identical (golden fixtures unchanged). Then set D at equal time.
5. **Explanations grouped by family.** The report lists terms one by one; with 52 fitted
   terms it should say "king safety −1.8 (attack curve, shelter)". Give each term a
   family in the data layer (the comments in `positional.rs`'s term list already group
   them: material, imbalance, mobility, placement, king safety, threats, passed pawns,
   structure, pieces) and present the families in `report.rs`. Faithfulness stays 100%
   (`bench_explain.py`).
6. **Search constants tuned against our evaluation.** About 10 margins and reduction
   constants are set by hand, some after Stockfish 11, never tuned. Tune them on set D
   positions or by SPSA on games; confirm on A + B. After item 1.

## Next

7. **Evaluation, second round:**
   - `promotion_next` (hand-set 700) into the fit and under the promotion cap. With the
     pawn on a7 in K+P v K, the candidate generator lists king moves before a8=Q.
   - Scaling for drawish endings only (opposite bishops, rook endings with all pawns on
     one wing, wrong-coloured bishop). The general endgame scaling scaled won pawnless
     endings down (`docs/status.md`, section 6).
   - Fresh training positions from the new engine's games (`sweep-20261211-ev2`, 17,973
     of our moves) and its search, then refit. Choose between fits by tests 1–2 only.
     Don't train on games that a benchmark set comes from (item 9).
   - Look at the fitted middlegame pawn (22): the pawn's value is spread over the pawn
     terms, while the capture code uses 100.
8. **Remove the replaced terms' code.** 13 old linear terms carry no weight: `mobility_*`,
   `king_shield`, `king_zone_attacks`, `king_open_files`, `passed_pawns`,
   `passed_advance`, `threat_by_*`, `king_danger`, `restricted_pieces`. (Six more are
   unweighted but not replaced: `endgame_scaling`, and five the fit set to zero.)
   - Some are still read: the old candidate tree's mechanics test runs with
     `tests/fixtures/weights_v1.json`, and the material-mode explanation reads the king
     terms. Retire or adapt those first.
   - Also retire `fit_weights.py`, which reads only version-1 files.
9. **A new dev set when set D is spent.** Build set E from the new engine's sweep
   (`bench_positions.py build`) after about ten variants have been chosen on set D. Item 7
   wants the same games for training: split the sweep by opening first, or play a new one.

## Later

- **Explained play at less cost.** The explanation pass takes about 60% of a move's time
  and doesn't improve the move. An explanation pass at a fraction of the decision's cost
  would let explained play lose less.
- **Refresh `docs/chess-concepts.md`:** its puzzle accuracy per theme and the concepts'
  statuses predate alpha-beta and the rebuilt evaluation (threats, passed pawns, king
  safety and structure are now fitted terms). Re-run the per-theme accuracy on the current
  engine.
- **Tactics we don't name** (`docs/chess-concepts.md`): pins and skewers, overloaded
  defender / removing the defender, back-rank weakness, batteries aimed at the king. First
  measure how often they appear after the refutation in our big losses.
- **Leaving the book** (moves 9–12 were as weak as before the book; re-measure with
  `bench_stockfish.py --plies 0-23`).
- **Salience rules for the feature report** (imbalance, urgency, actionability,
  sensitivity), and the waiting side's threats when in check.
- **Play games** (`docs/plan-games.md`): export to Lichess / a web page, optional Lichess
  bot.

## Parked

- Ideas from the old candidate tree (double attack, quiet moves never generated, reply
  ordering oddities): the alpha-beta search searches every move, so they no longer apply
  as diagnosed (`git show cc9485d:docs/experiments.md`, section 3).
