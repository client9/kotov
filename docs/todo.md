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

1. **Set E, from the new engine's sweep** (`sweep-20261211-ev2`, 480 games, 17,973 of our
   moves).
   - Split the games by opening first: half the openings for a confirmation set, the other
     half for training positions (item 4). Do it before any refit uses these games.
     `bench_positions.py build` can't select by opening yet.
   - Why a larger confirmation set: sets A + B have 2,000 positions, so a true effect that
     shows z 2 on set D shows about z 0.9 on them. Small real gains mostly fail there.
   - Once it exists, update the keep rule in `CLAUDE.md` and `docs/status.md` section 3.
2. **Explanations grouped by family.** The report lists terms one by one; with 52 fitted
   terms it should say "king safety −1.8 (attack curve, shelter)".
   - Give each term a family in the data layer (the comments in `positional.rs`'s term list
     already group them: material, imbalance, mobility, placement, king safety, threats,
     passed pawns, structure, pieces) and present the families in `report.rs`.
     Faithfulness stays 100% (`bench_explain.py`).
   - Use the same families in `loss_causes.py` instead of its own table (`OURS_CAT`), then
     rerun its report: which families misjudge the middlegame line ends.
3. **Search: pruning on the new evaluation.** Chosen over the evaluation on 2026-12-11: twice
   the nodes is worth 0.17 win% on set D (`docs/status.md`, log).
   - Three runs, fixed in advance, set D in play mode at 144k:
     - the bundle: `STAND_PAT_ESCAPES=False` (a plain capture search),
       `AB_MARGIN_SCALE=0.31`, `AB_LMR_SF`, `AB_SEE`, `AB_FUTILITY`;
     - `STAND_PAT_ESCAPES=False` alone (+0.74 ply);
     - `AB_MARGIN_SCALE=0.31` alone (+0.50 ply).

     The other three are worth 0.14–0.25 ply each, too little for set D to see alone.
     Confirm the best on set E.
   - `AB_MARGIN_SCALE`: the margins are centipawns set at win% scale 0.5. At 1.6 the same
     margin is 3.2x wider in win%, and 0.31 undoes that.
   - Left out: `AB_RFP_DEPTH=6` and `AB_NULL_SF`, worth under 0.1 ply. `AB_NULL_SF`'s 370 cp
     step is also from scale 0.5; it would be about 116 now.
   - A plain capture search suits play mode only: the explanations need the escapes. The two
     modes would then decide differently, which needs the user's agreement.
   - After that, tune the ~10 hand-set margins and reduction constants, by SPSA on games or
     on positions outside set D.

## Next

4. **Evaluation, second round.** Misjudged line ends are still half of our losses of 5+.
   - Training positions from the training half of the new games (item 1) and from the new
     engine's search, then refit. Choose between fits by tests 1–2 only.
   - New or refined terms for the families that item 2 shows misjudging middlegame line
     ends. The middlegame is 61% of set D's loss.
   - `promotion_next` (hand-set 700) into the fit and under the promotion cap. With the
     pawn on a7 in K+P v K, the candidate generator lists king moves before a8=Q.
   - Look at the fitted middlegame pawn (22): the pawn's value is spread over the pawn
     terms, while the capture code uses 100.
5. **Speed: profile, then decide on a pawn-structure cache.** The evaluation is 1.45x
   slower than before (815 ns against 562). The structure, threat, passed-pawn, piece and
   space terms together cost about 240 ns of that, and the pawn-only ones less, so the cache
   may gain little.
   - Profile the play-mode search first. Drop the cache if it can't save about 10% of the
     search's time.
   - If built: cache the pawn-only terms (passed-pawn shape, isolated, doubled, backward,
     connected, islands, holes) by pawn hash. Shelter and storm also depend on the king's
     square, so their key needs it.
   - An exact speed-up is judged by identical scores (golden fixtures unchanged) and
     measured time. 10% more speed is worth about 0.02 win%, which set D can't resolve.
6. **Recalibrate the UCI time-to-nodes rates** (`NODES_PER_MS_PLAY` 1,900 and
   `NODES_PER_MS` 450 in `rust-engine/src/bin/human-chess-uci.rs`). They were measured on
   the previous evaluation. With a game clock the engine plans about 1.4x its intended
   time, up to the hard limit (`go movetime` is unaffected: its deadline stops the
   search). Measure nodes per ms in both modes; update the constants and the unit test.
   After item 5, so it is done once; before it if games with a clock come first.
7. **Remove the replaced terms' code.** 13 old linear terms carry no weight: `mobility_*`,
   `king_shield`, `king_zone_attacks`, `king_open_files`, `passed_pawns`,
   `passed_advance`, `threat_by_*`, `king_danger`, `restricted_pieces`. (Six more are
   unweighted but not replaced: `endgame_scaling`, and five the fit set to zero.)
   - Some are still read: the old candidate tree's mechanics test runs with
     `tests/fixtures/weights_v1.json`, and the material-mode explanation reads the king
     terms. Retire or adapt those first.
   - Also retire `fit_weights.py`, which reads only version-1 files.
   - Correct the comment on `ab_margin_scale` in `search.rs` ("our centipawns are about
     twice Stockfish's: EVAL_SCALE 0.5"): the scale is 1.6 now.

## Later

- **Scaling for drawish endings only** (opposite bishops, rook endings with all pawns on
  one wing, wrong-coloured bishop). The general endgame scaling scaled won pawnless endings
  down (`docs/status.md`, section 6). Endgames are 10% of set D's loss.
- **A new dev set when set D is spent** (after about ten variants have been chosen on it):
  from a new sweep, since set E is for confirmation.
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
