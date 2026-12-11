# To do

Since 2026-12-10 the work is the evaluation rebuild, `docs/plan-eval-rebuild.md` (decided by
the user; why: `docs/plateau.md`). The items below come from before that decision. Read the
plan before starting any of them.

Open work only, in order. When an item is done: results go to `docs/plateau.md` ("Log since 2026-12-10"), the
current state to `CLAUDE.md`, and the item leaves this list. Don't rebuild the engine
(`make rust`, or a make target that rebuilds it) while a benchmark runs: later steps of a
chained run would load the new binary.

How a change is judged (CLAUDE.md, "Rule for keeping a change"): game-position set C
(5,000, the dev set) z >= 2, then sets A + B pooled; puzzles 1-2,000 for engine changes;
held-out sets only after acceptance. Baselines: `data/cache/*_lmp.json`.

## Now

1. **Trim the capture search further.** Done 2026-12-07: exact speed-ups (decision
   1.41 -> 2.01M nodes/s, play mode 1,900 nodes per ms); captures before escapes
   (`QS_ORDER`) neutral. Left (each a few %): `gives_check` from per-position check
   squares (7%), the evaluation's `side_counts` (20%), position copies (9%); the
   capture search is still ~74% of nodes. `QS_DELTA` z -0.7, `QS_SAFE_ESCAPES` z +0.8.
2. **New evaluation knowledge, not weights.** Reweighting the existing terms is done: four
   ways (static fit, line-end fit, search-tuned on the old tree, search-tuned with a
   Stockfish table of every move, `tune_eval.py`, 2026-12-08) found nothing; the weights
   are on a flat optimum for the search's choices, and per-position effects of a weight
   change are chaotic (sign flips between search modes). Next: new terms for what the
   evaluation lacks, each tested with `tune_eval.py score` in both modes (`--explained`),
   trials fixed in advance, then the benchmark: the SF11-style terms built at weight 0
   (`threat_by_pawn`, `threat_by_lesser`, `hanging`, `king_danger`, `restricted_pieces`),
   nonlinear mobility, and the line-end misjudgments found before (passer with the enemy
   king in front, fork threats, loose pieces).
3. **Endgame judgement.** Our weakest puzzle themes; near-ties in endgames are misjudged
   line ends. Concepts: opposition / key squares, zugzwang, outside passed pawn, rook
   behind a passer, wrong-coloured bishop, opposite-coloured bishops, knight vs passers.
   Test on the endgame puzzle sets and set C's endgame positions.
4. **Rating sweep**: done 2026-12-08 in play mode (`bench_play.py --play-mode --levels 1600
   2000 2400 --openings 40 --seed 7`, ~50 min): 93.8 / 76.9 / 50.6%, about Stockfish's 2400
   setting. Repeat at milestones.

## Later

- **Explained play at less cost.** The explanation pass takes 61% of a move's time and
  doesn't improve the move; play mode (`Explain=false`) gives the decision 3x the nodes.
  An explanation pass at a fraction of the decision's cost would let explained play lose
  less.
- **Tactics we don't name** (`docs/chess-concepts.md`): pins and skewers, overloaded
  defender / removing the defender, back-rank weakness, batteries aimed at the king. First
  measure how often they appear after the refutation in our big losses.
- **Quiet-move concepts:** backward pawn, weak squares, pawn majority, space, blockade.
- **Leaving the book** (moves 9-12 are as weak as before the book).
- **Salience rules for the feature report** (imbalance, urgency, actionability,
  sensitivity), and the waiting side's threats when in check.
- **Play games** (`docs/plan-games.md`): export to Lichess / a web page, optional Lichess
  bot.

## Parked

- Win% scale is compressed (EVAL_SCALE 0.5), so "roughly equal" covers bigger real gaps.
  Decided: leave it (`gap_study.py`, 2026-12-07: Stockfish calls 79% of set A equal too;
  rescaling lowers agreement).
- Ideas from the old candidate tree (double attack, quiet moves never generated, reply
  ordering oddities): the alpha-beta search searches every move, so they no longer apply
  as diagnosed; see `docs/plateau.md` section 8 (and `git show cc9485d:docs/experiments.md`, section 3) before reviving one.
