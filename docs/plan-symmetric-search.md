# Plan: a symmetric search tree as the new baseline

Status (2026-12-03): steps 1-5 done (results in `git show cc9485d:docs/experiments.md` section 2); step 6 changed
(width 8 instead of depth 6, see below); step 7 started (big-loss report). Results that led here: `git show cc9485d:docs/experiments.md`
section 2 (the error split and the symmetric-tree result); details of the earlier
experiments in `git show cc9485d:docs/experiments-archive.md` ("Candidate ranking fitted to Stockfish",
"Deepening the critical candidates", "Where a wrong score comes from", "Symmetric tree").

Principle (from the user): make it right, then make it fast. CPU time is not a reason to
reject a correct design; speed is a later optimization (Rust port, pruning).

## Why

The search was recursive, but not the same at every ply. With depth 3 and FULL_PLIES = 2:

| ply | side | moves |
|---|---|---|
| 0 (root) | us | top 10 candidates + all checks |
| 1 | them | top 5 + checks + their threat move + pass |
| 2 | us | top 5 + checks + pass |
| 3 | them | captures only (quiescence), then static evaluation |

So every line gave us two quiet moves and the opponent one. A refutation whose point is
a second quiet move (a quiet check, a follow-up threat, closing a trap) was cut off.
Measured: in the 294 of 2,000 game positions where our pick is >= 5 win% worse than the
best move on our own list, we over-prefer our pick by 16.6 win%; 10.0 of that is the line
(our expected line is not best play), 6.6 the end-of-line evaluation; in the worst 74
cases 25.2 vs 6.2. In 40 of 89 badly optimistic lines Stockfish's refutation *was
searched* and scored too low.

Depth 4 with full generation at plies 1-3 (each side two quiet moves, then captures until
quiet) was neutral on move choice: 2,000 positions, 143 better / 127 worse, z +1.0, mean
loss -0.15 (both sets lower). It is kept anyway for explanations: the lines are the
explanation, and a line that stops the opponent after one quiet move is misleading
(keep rule 4).

Consequence: every evaluation experiment so far was judged through the lopsided tree
(hunted queen, king attack, double attack, stand-pat escapes, deepening, depth 4 with
FULL_PLIES = 2, the Stockfish-fitted ranking's end-of-line features). Their conclusions
are confounded and should be re-tested on the new baseline before being relied on. Still
valid: the raw numbers for the old engine, the static evaluation's error on quiet Lichess
positions (no search involved: mean |error| 179 cp, correlation 0.43), the move-only
features of the fitted ranking.

## Parity

With full generation at every ply, the side to move at the root gets the extra quiet move
at every odd depth:

| depth | our quiet moves | theirs | balanced |
|---|---|---|---|
| 3 (old) | 2 | 1 | no |
| 4 | 2 | 2 | yes |
| 5 | 3 | 2 | no (the old tilt, deeper) |
| 6 | 3 | 3 | yes |

So use even depths only. Depth 5 is not a useful check.

Cost (10 positions, warm caches, 10 workers): depth 4 6 s, depth 5 112 s, depth 6 404 s.
Estimates per 1,000-position set: depth 4 ~12 min (measured), depth 6 ~5-10 h.

## Steps

1. **Same algorithm at every ply.** Replace the separate FULL_PLIES limit by "full
   generation at every ply of the main search, then quiescence" (FULL_PLIES = depth - 1;
   keep the forcing-only stage only for extension plies past the nominal depth, or drop it,
   and say which in the docs). `search.Searcher.full_plies` already exists.
2. **Stability check by parity.** `analyze_moves` compares the best move at the last two
   depths (now 2 and 3, different parity). Compare depth d with d - 2 (4 with 2), and run
   the iterative loop over even depths only (or all depths, but judge stability on even ones).
3. **Default depth 4** (`DEFAULT_DEPTH`). Check the UCI clock logic (`uci.py`) and
   `play.py` still choose a sensible depth (it may fall back to 3 at short time controls:
   make it fall back to 2, never to an odd depth). Not a blocker: correctness first.
4. **Fix the tests** whose expected lines or near-tie choices change; note each change.
5. **Re-run all baselines** on the new default (save each, update `CLAUDE.md` "Current
   results" and the baselines named in it):
   - game positions set A and B (`bench_positions.py run --save data/cache/pos_d4.json`,
     `--positions data/positions/game_positions_b.json --save data/cache/posb_d4.json`);
   - puzzles 1-2,000 (`make bench-search`) and held-out 2,001-4,000 (`make bench-heldout`:
     allowed here, this is a baseline change, not a choice between variants);
   - master games (`make bench-stockfish`, `make bench-masters`; February confirmation);
   - `bench_explain.py` (explanations stay faithful: lines end in positions whose terms
     add up to the score).
6. **Depth 6 check, overnight.** `--depth 6` against the depth-4 baseline on set A; if
   z >= 2, set B; if both pass, depth 6 becomes the baseline and step 5 is repeated.
   Changed by the user (2026-12-03): run set B regardless of set A's z (z >= 2 is a high
   bar; a sub-threshold gain may still matter). Fixed before either set was run: report
   per set and the combined A + B paired test (2,000 positions) vs depth 4; combined
   z >= 2 passes; below that the user decides from z, mean loss, >= 20 losses and phase.
   **Inserted before depth 6 (user, 2026-12-03): reply width 5 -> 8 at depth 4**
   (`--set REPLY_WIDTH=8`), because the depth-4 big-loss report moved the first missed
   opponent reply from "searched, scored too low" to "generated, outside the 5 replies"
   (17 of 29). Same rules, fixed before it ran: sets A and B vs `pos_d4` / `posb_d4`, B
   regardless of A, combined A + B z >= 2 passes, otherwise the user decides. Width and
   depth 6 are each tested against the width-5 depth-4 baseline, not combined. (Needed a
   behaviour-neutral fix: `Searcher` read REPLY_WIDTH at import, so `--set` didn't reach it;
   installed by the queue after step 5, per the rule below.)
   **Depth 6 dropped (user, 2026-12-03)** after reading the depth-4 big-loss report: of the
   44 losses >= 20, 29 are "end of line misjudged", and in 26 Stockfish's move (always
   quiet; 5 king tucks) is never generated. Depth or width would fix few of them, and the
   depth-6 run (~20 h) would block the CPU needed for evaluation work. Width 8 still runs
   (one night). Depth 6 can be run later, e.g. over a weekend.
7. **Rebuild the diagnostics on the new baseline:** `bigloss_report.py` on
   `pos_d4.json` (publish as before), the error split (line wrong vs end misjudged;
   scripts were in the session scratchpad, re-create from the description in
   `git show cc9485d:docs/experiments.md`), and `rank_data.py` / `rank_fit.py` (the candidate-ranking
   yardstick, 15,000 pairs; re-run the build, ~70 min per set).
8. Only then return to evaluation work (which named features matter), on fair lines.

## Rules that still apply

- Keep rule (`CLAUDE.md`): z >= 2 on the main test; set B confirms; neutral changes only
  when explanations need them (this one does).
- Don't edit `features.py`, `positional.py`, `candidates.py`, `structures.py` (generator
  cache key) or `search.py` while a chained benchmark runs.
- Record every result in `git show cc9485d:docs/experiments.md`; the user commits.
