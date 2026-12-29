# To do

The ordered backlog, open items only. Why each item matters is in `docs/status.md`
(section 4: what limits the engine; section 8: what was tried). When an item is done:
- its results go to `docs/status.md` ("Log since 2026-12-11");
- if kept, the baseline goes to `docs/status.md` section 2 and to `CLAUDE.md`;
- the item leaves this list.

How a change is judged: `CLAUDE.md`, "Rule for keeping a change". Set D paired t ≥ 2 in play
mode at 144k nodes (`make bench-positions`), then set F; puzzles for engine changes;
held-out sets only after acceptance. Baselines: `data/cache/pos{d,f}_play4.json` and
`pos{d,f}_play4_576k.json` (play mode; the other sets `*_play3.json`) and `*_ev2.json`
(explained mode; the puzzles `*_rank.json`).

## Now

2. **Follow-ups of the pruning and the rating** (2877 at 120 s + 1 s since the search round, `docs/status.md`).
   - Explained mode under a clock overruns its plan in book positions and loses the book's
     choice (fixed in play mode, `docs/status.md`, log of 2026-12-12).
   - Do `AB_LMR_SF`, `AB_SEE` and `AB_FUTILITY` help explained mode too? Judge it on the
     puzzles.
   - Optional: games against full-strength engines with published CCRL Blitz ratings near
     2800, an independent check of the scale. Full-strength Stockfish 11 and Clockwork are
     far stronger: 1 draw and 2 draws in 40 games each.
3. **Search.** Round 2, done on 2026-12-16: counter-move history, aspiration windows,
   delta pruning and SPSA-tuned constants (+61 Elo in self-play; `docs/status.md`, log of
   2026-12-13 to 2026-12-16). Tried and dropped: `AB_NULL_SF` (with either step), RFP to
   depth 6, IIR, history in the reductions. Left:
   - **Why this matters most (2026-12-17/18):** at 120 s + 1 s, Stockfish 11 is even with us
     at 44k nodes per move and Clockwork at 65k, against our 2.2M: 50x and 35x fewer. The
     two engines have different hand-written evaluations, and Clockwork is no faster per
     node than we are. The gap to Stockfish 11 grows with time (8.4x at 0.2 s per move):
     our doubling is worth about a third of its doubling. That points at selectivity,
     meaning what gets extended and what gets reduced (`docs/status.md`, log of 2026-12-17
     and 2026-12-18; section 5 lists what each engine has).
   - **Round 3 (2026-12-20/21): ProbCut kept, nothing else** (`docs/status.md`, logs of
     2026-12-20/21). New switches, off: `AB_SINGULAR`, `AB_IMPROVING`, `AB_RAZOR`,
     `AB_CUT_REDUCTION`, `AB_LMR_TT_CAPTURE`.
     - ProbCut margin 30, **kept in play mode on 2026-12-21** (decided by the user): +14 Elo in self-play at 50k nodes. Set D at
       equal time: t +0.93 at 144k nodes, +2.03 at 576k. Set F at 576k: +1.04, so not
       confirmed by the keep rule. Against Stockfish 11 at fixed nodes (us 576k, it 27k;
       1,000 games each, paired by game; 2026-12-21): **+29 Elo (95% +5 .. +54), t +2.42**,
       about +25 at equal time (1.018x per node). It reaches each depth with 8-25% fewer
       nodes. New play-mode baselines: `pos{d,f}_play4*.json`.
     - Singular extensions: no gain at any margin, at 50k or 150k nodes. Razoring: no gain.
     - Improving, cut-node and table-capture reductions each gained 9 to 25 Elo in self-play
       on top of ProbCut. But on set D at 576k each took away part of ProbCut's gain
       (1.40 → 1.43 with improving, 1.46 with cut nodes), and the bundle of all four
       lost (1.50 against play mode's 1.46). Set F is unused for all of these.
   - **Memory between moves: tested, not kept** (t 2 not reached; log of 2026-12-28): +13 Elo
     (-11 .. +38) against Stockfish 11. The switch `AB_KEEP` stays, off by default.
     `data/cache/keep_memory_20261228/replay.py` judges changes that need a game's history.
   - **Next: why our returns shrink** (4x the nodes from 576k gains 0.12 win% on set D): search
     or evaluation? A test: Stockfish 11's static evaluation in our search, for measuring only.
   - **Which measure to trust for search changes: partly settled (2026-12-21).** The fixed-node
     Stockfish 11 match (`bench_play.py --our-nodes 576000 --our-set ... --levels
     nodes:27000:data/cache/engines/stockfish11 --openings 500 --seed 31`, then
     `pair_games.py`; `docs/status.md`, log of 2026-12-21) agreed in sign with self-play,
     set D and set F for ProbCut; set F's t +1.04 was too little power, not a contradiction.
     The keep rule's two t ≥ 2 hurdles at 576k miss gains of about 25 Elo. Still open: the
     extra reductions, where self-play and set D disagree: a third arm, ProbCut +
     `AB_IMPROVING=true`, was neutral against ProbCut (+1 Elo, 95% −22 .. +25; about +4 at
     equal time), against self-play's +25 and set D's slight loss. Self-play gains of 15-25
     Elo at 50k aren't evidence; a 1,000-game arm resolves about ±24 Elo, so smaller effects
     need more games (2,000 per arm: about ±17, 7 hours).
   - **Proposed to the user, not decided:** make the paired Stockfish 11 match (1,000 games
     per arm at 576k against 27k, t ≥ 2) the keep test for search changes in play mode,
     with self-play at 50k as a cheap screen and set D as a diagnostic.
   - Then, depending on the answer: screen search changes at more nodes (200k or more) or
     against Stockfish 11 instead of at 50k in self-play. Multicut and double extensions are
     still untried; double extensions need working singular extensions. Study Stockfish 11
     and Clockwork for the ideas only: they are GPL and AGPL, so copy no code or tuned values.
   - Once a search change is kept, re-measure the gap the same way to see whether it shrinks: the
     Stockfish 11 match at 120 s + 1 s (`bench_play.py --levels nodes:N:data/cache/engines/stockfish11`,
     160 games at two counts around the 50% point, then `fit_nodes.py`; about 8 hours).
     Self-play exaggerates our gains (+160 Elo per doubling against ourselves, about 80
     against Stockfish 11), so this is the outside check.
   - Why aspiration gains more than its depth (+0.16 ply, about +22 Elo, against +46 .. +79).
   - A second SPSA pass after any new technique; matches have at most 1,658 pairs (one per
     opening), so more openings would let a match resolve smaller gains.

## Next

4. **Evaluation, second round.** Misjudged line ends are still half of our losses of 5+.
   - Training positions from the new sweep (`eval_corpus.py games` leaves set E's games out)
     and from the new engine's search, then refit. Choose between fits by tests 1–2 only.
   - **King attack terms, 2026-12-22: better statically (held-out middlegame error 12.95 →
     12.57), no gain on set D (t -0.09), not kept** (branch `king-attack-terms`;
     `docs/status.md`, log). The gain in line-end R² (0.480 → 0.487) is too small for set D to
     show. **Bundled with six threat terms (R² 0.502): t +0.68 on set D, not kept;** not
     kept for its explanations either (decided by the user, 2026-12-28). Refining these
     families further isn't worth it (about 1 win% per unit of R²).
     King safety as a whole is worth 0.47 win% on set D at 144k nodes and 0.37 at 576k
     (switched off, `docs/status.md`, log), so the search doesn't replace it.
   - Why these families: king safety and threats come first, because between the two line ends of
     our middlegame losses they vary half as much as Stockfish 11's (sd ratio 0.47 and
     0.51), while mobility, pawns and imbalance are at 0.86 to 1.06 (`docs/status.md`, log of
     2026-12-22). Middlegame passed pawns (0.51) and pieces (0.79) come next. The weights
     were fitted, so look for what the terms don't see, rather than scaling them up. The
     middlegame is 59% of set D's loss.
   - `promotion_next` (hand-set 700) into the fit and under the promotion cap. With the
     pawn on a7 in K+P v K, the candidate generator lists king moves before a8=Q.
   - Won endings: played out against full-strength Stockfish, 12 of 70 weren't won (queen
     against rook; mostly rook endings), by the old and the new search alike (`docs/status.md`,
     log of 2026-12-12).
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
6. **Remove the replaced terms' code.** 13 old linear terms carry no weight: `mobility_*`,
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
  down (`docs/status.md`, section 6). Endgames are 10% of set D's loss. But in the games
  against Stockfish 11 and Clockwork, endgames gave about a third of our moves losing 20+
  while making up a fifth of our moves (`docs/status.md`, log of 2026-12-17 and 2026-12-18).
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
