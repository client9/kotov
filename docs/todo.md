# To do

Open work only, in order. When an item is done: results go to `docs/experiments.md`, the
current state to `CLAUDE.md`, and the item leaves this list. Don't rebuild the engine
(`make rust`, or a make target that rebuilds it) while a benchmark runs: later steps of a
chained run would load the new binary.

How a change is judged (CLAUDE.md, "Rule for keeping a change"): game-position set C
(5,000, the dev set) z >= 2, then sets A + B pooled; puzzles 1-2,000 for engine changes;
held-out sets only after acceptance. Baselines: `data/cache/*_lmp.json`.

## Now

1. **Re-test futility pruning and safe escapes with late-move pruning on.** Alone, before
   late-move pruning: `AB_FUTILITY` z +1.6, `QS_SAFE_ESCAPES` z +1.8 on set C. All three
   prunings together scored below late-move pruning alone, so each needs testing on top
   of it, and both together.

## Next

2. **Trim the capture search.** About 79% of the decision search's nodes are at line ends
   (escape moves, quiet-mate probes, captures). Measure the node use again with late-move
   pruning on (`search_stats.py`), then cut what costs most; A/B on set C. Delta pruning
   (`QS_DELTA`) was neutral to slightly worse (z -0.7).
3. **Evaluation by move pairs.** Fitting the weights to Stockfish's static evaluations no
   longer changes play (three times: line-end refit, tuned weights, the 2026-12-07 mg/eg
   split refit). The weakness is the resolution between sibling moves: most big losses
   are moves called "several equal moves", where our cp gaps under ~50 carry almost no
   information. Fit or add terms by whether they order searched sibling moves as
   Stockfish does (the pairs from `gap_study.py` / `rank_data.py`), then the keep rule.
   Candidates: the SF11-style terms already built at weight 0 (`threat_by_pawn`,
   `threat_by_lesser`, `hanging`, `king_danger`, `restricted_pieces`), nonlinear mobility
   (not built).
4. **Endgame judgement.** Our weakest puzzle themes; near-ties in endgames are misjudged
   line ends. Concepts: opposition / key squares, zugzwang, outside passed pawn, rook
   behind a passer, wrong-coloured bishop, opposite-coloured bishops, knight vs passers.
   Test on the endgame puzzle sets and set C's endgame positions.
5. **Rating sweep with late-move pruning** (240 games vs Stockfish 1320 / 1600 / 2000,
   ~2.5 h), after the items above. Last: 97.5 / 88.1 / 60.6% (before late-move pruning).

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
  as diagnosed; see `docs/experiments.md` section 3 before reviving one.
