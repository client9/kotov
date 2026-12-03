# Experiments archive (depth-3 tree, up to 2026-12-03)

**Read this first.** Everything below was measured with the old search tree: depth 3, full
move generation at plies 1-2 only, captures-only after that. In that tree every line gives
the side to move at the root two quiet moves and the opponent one, so a refutation whose
point is a second quiet move was cut off (see `docs/experiments.md`, "Where a wrong score
comes from"). Consequences:
- The numbers are true for that engine.
- Conclusions about the evaluation (terms neutral, "the evaluation is the bottleneck",
  weights not the bottleneck) and about search depth are confounded by the lopsided tree
  and need re-testing on the symmetric tree before being relied on.
- Facts that involve no search still hold (static evaluation vs Stockfish on quiet
  positions, generator coverage, structure classifier validation, book results).

The current record is `docs/experiments.md`; its "Tried before" table indexes this file.

---

The full record behind CLAUDE.md: how each module works in detail, every benchmark result,
negative results (what was tried and removed, and why), and diagnoses. CLAUDE.md keeps the
goals, the rules and the current headline numbers; look here before re-trying an idea.

Contents:
1. Module details (features, positional evaluation and weight fits, candidates, search,
   structures, openings, book, explanations)
2. Known limitations and analyses of what's missing
3. Benchmarks and results (puzzles, candidates, search, explanations, strong games,
   Stockfish-judged games, masters, puzzle-miss and near-tie diagnoses, structures)
4. Testing infrastructure details (caches, PyPy, held-out baseline)

## 1. Module details

`features.py` (Python, python-chess): tactical perception. Run `python features.py "<FEN>"`, or with no arguments to see the built-in examples (defined as move sequences in `EXAMPLES`).

Implemented features, for both sides:

1. **Attack map**: every attacked non-king piece, with its attackers and defenders; pinned pieces flagged.
2. **Hanging**:
   - *loose*: no unpinned defender (split into attacked and not yet attacked).
   - *en prise*: the opponent, if it were their move, wins material on that square (SEE > 0).
3. **Captures**: legal captures scored with static exchange evaluation (SEE), best first.
4. **King safety**: pawn shield (own pawns 1–2 ranks ahead on the king's file and adjacent files), open/half-open files near the king, count of enemy attacks on the king zone (king square + neighbors), and checks the opponent could give.
5. **Mate threats** (`mate_threats`): moves that checkmate at once; for the waiting side, via the null move (`None` if the side to move is in check). Captures and en prise entries carry a `mates` flag and sort mates first, then by SEE. The report leads with "Can mate now" / "THREATENS MATE".
6. **Material** totals.

`positional.py`: positional features and the evaluation. Run `python positional.py "<FEN>"` for a breakdown.
- **Terms** (each a count for each side; value = ours − theirs): passed pawns, passed-pawn advancement (squares past the 2nd rank), isolated pawns, doubled pawns, pawns in the centre (d4/e4/d5/e5), mobility per piece type (squares not occupied by own pieces and not covered by enemy pawns), bishop pair, rooks on open / half-open files, rooks on the 7th, knight outposts (4th–6th rank, pawn-defended, no enemy pawn can ever attack it), undeveloped minor pieces, king pawn shield, attacks on the king zone, open files near the king, king distance from the centre, having the move (tempo), bad bishop (own pawns on the bishop's colour fixed by an enemy pawn). **Endgame perception:** material lead (pawns ahead; endgame weight only, so a lead counts more as pieces come off), kings' race to passed pawns (enemy king's distance minus own king's distance to the square in front of each passer, times its advancement; only when the enemy has just king and pawns), unstoppable passers (rule of the square, same condition; fitted to 0).
- **Evaluation** = material + Σ value × weight, where each weight blends a middlegame and an endgame value by **game phase** (1 per minor, 2 per rook, 4 per queen; 24 = all pieces). `evaluate_breakdown()` returns every term in cp; terms are rounded individually and the total is their sum, so a score always decomposes exactly.
- **Weights** (`fit_weights.py`, explainable rules in its docstring): start from textbook values (`TEXTBOOK_WEIGHTS`); fit one size multiplier k ≥ 0 per term (the textbook middlegame/endgame shape is kept) on 110k quiet positions from the Lichess evaluation database, minimising error in **win %** (Texel tuning); use the fit only if it beats the textbook weights on held-out positions. Result: fitted wins (held-out win% RMSE 12.09 vs previous fit 12.16, textbook 12.55, material only 13.38), stored in `fitted_weights.json`. Rule 5 now also requires beating the weights already in `fitted_weights.json`, and the error is reported separately on positions with a named pawn structure.
  - **Endgame terms** (fitted with `fit_weights.py --only TERM...`: only the listed terms and the scale are fitted, the others keep their multipliers, so adding a term doesn't rescale the rest): material lead 0/63 cp per pawn ahead, king race 0/16 per unit, unstoppable passers dropped (k = 0: pure pawn endings are rare in the quiet evaluation positions, and passed-pawn advancement already covers most of it). Held-out win% RMSE 12.09 → 12.04.
    - **A full refit with the new terms is better on held-out data (11.91) but worse in play:** the scale fell 0.57 → 0.31, so every positional term roughly doubled against the fixed piece values. Puzzles 86.1% → 85.5% top-1 (28 solved / 38 lost), rook endgames 81.7% → 73.0%. Fitting only the new terms avoids this.
    - **The king race must be limited to pawn endings.** Applied everywhere, it punished pushing a passer the enemy king is near even when a rook supports it (00Ac7: Kc2 +12 vs the solution a7 −2, ≈ 165 cp): puzzles net −8, rook endgames 75.7%. Limited to "enemy has only king and pawns": net +1.
    - **Neutral in play (z = 0.2): kept for explanations and calibration only.** Puzzles (2,000, kept version): top-1 86.1% (15 solved / 14 lost), top-3 93.3%, top-5 95.8%; rook endgames 81.7% → 84.3%, pawn endgames 52.5% → 55.7%, advancedPawn 65.0% → 65.8%. Near-ties: 13 of the 127 now solved. Masters (Stockfish): our move changed in 29 of 600, 7 better / 13 worse (mean loss there 5.5 → 8.0); overall mean loss 4.4 → 4.5, ≥ 20: 5.5% → 5.7%.
    - **Fitting the endgame terms on endgame positions (tried, reverted):** `fit_weights.py --max-phase N` fits `--only` terms on positions with phase ≤ N (scale still from all cp-scored positions; rule 5 checked on the subset and overall); `--mates` adds mate-scored positions in that subset as win% 100/0 (most decided endgames are mate-scored, so without it the fit never sees an unstoppable passer: only 125 of 534 such pawn endings have a cp score); `--max-cp` sets the lopsidedness cutoff. The rule of the square now also requires queening before every enemy pawn with a clear path (22% of "unstoppable" pawn endings were losses for that side: the enemy queens or mates first). Phase ≤ 8 with mates: unstoppable passers 333/555 cp, race 14.5, lead 62.7; held-out endgame win% RMSE 18.56 vs 18.70. Puzzles: 4 solved / 2 lost (z = 0.8, noise); pawn endgames 55.7% → 57.4%. Reverted to the kept weights (unstoppable passers stays 0); the options and the queening rule remain.
  - **Bad bishop** came out at 8.5× textbook (−34/−68 cp per fixed pawn). It gives almost all of the 12.16 → 12.09 gain, but move choice is unchanged (strong games top-1/3/5 37.5% / 63.2% / 71.5% vs 37.0% / 64.3% / 71.7%; puzzles 80.7% / 93.0% top-1/top-5 vs 80.8% / 93.1%). Kept for explanations.
  - **Structure-specific terms tried and removed (negative result):** IQP (for its owner), hanging pawns, knights on the structure's plan squares, pawns on the structure's plan squares (squares taken from the `PLANS` table). Fit: 12.161 → 12.157 overall, 9.736 → 9.710 on structured positions; hanging pawns dropped (k = 0). Move choice unchanged on games and puzzles. Named structures occur in only 23% of positions, and the plan squares mostly duplicate outposts, central pawns and mobility.
  - Most terms come out 2–3× their textbook size (e.g. rooks on open files 57/28 cp mg/eg, bishop pair 59/98, knight outpost 54/27, isolated pawn −29/−44, passed-pawn advancement 18/55 per square).
  - **Dropped by the sign rule** (k = 0): the plain *passed pawn* count (its value is all in advancement) and *king distance from the centre*.
  - Two earlier fits were rejected and are recorded in the docstring: separate mg/eg least squares in cp (40 free numbers, implausible values, lost on held-out data) and per-term multipliers by least squares in cp (lost: squared cp error is dominated by lopsided positions).
  - `EVAL_SCALE` (0.58, from the fit) converts our cp to Stockfish's before the win% curve, so win% is calibrated.

`candidates.py`: candidate-move generator. Run `python candidates.py "<FEN>"` (or no arguments for `EXAMPLES`). `generate(board)` returns all candidates ranked; `candidates(board, k=5)` returns a dict with the top k; `report_candidates()` formats it.
- **Generated by reason only.** A move is a candidate if it mates, checks, captures, promotes, escapes check, *creates a new threat* (with a null move, we'd then win more than we can now), or *answers the opponent's threat* (saves the en prise piece, stops a mate threat, or otherwise lowers what the opponent wins). Each candidate lists its reasons. No positional reasons yet, so the start position gives an empty list.
- **Ranked by a one-reply safety check:** `score = captured value − opponent's best reply (SEE)`, mate = +MATE, allowing mate-in-1 = −MATE. The captured value is used instead of SEE so the recapture isn't counted twice. Ties go to mates > captures/promotions > checks/threats > quiet moves, then alphabetical. At most 2 pure "saves X" moves per threat, so one idea doesn't fill the list.

Implementation notes:
- Piece values: P 100, N 320, B 330, R 500, Q 900 (centipawns).
- **SEE uses real legal moves on a board copy**, so pins, x-rays and checks are handled automatically. Each side recaptures with its cheapest piece and may stop when continuing loses. Only queen promotions are considered in SEE; under-promotions count only when they mate.
- **The opponent's view uses a "null move"** (`_as_side_to_move`: flip the turn, clear en passant). It isn't valid when the side to move is in check, so threats and opponent checks are skipped then: `enemy_checks` is `None`, shown as "n/a".

`search.py`: shallow selective search over the candidates. Run `python search.py "<FEN>" [--depth 3]`. `analyze_moves(board, depth=3)` returns a plain dict; `report_search()` formats it.
- **Tree:** root = up to 10 candidates from `generate()` plus every other check (`ROOT_ALL_CHECKS`: sacrificial checks rank low on one-reply safety); plies 1–2 = the side to move's top 5 from `generate()` (so threat answers are available) plus every other check (`ALL_CHECKS_FULL`) + a *pass*; ply 3+ = forcing moves (non-losing captures, checks, queen promotions) + pass; leaves = captures-only quiescence. Negamax with alpha-beta; each root move gets an exact score and a main line.
- **Extensions** (`EXTENSIONS = 2` per line): a move that keeps the line forcing doesn't use up a ply, as a human calculates a forcing line to its end: it gives check (`EXTEND_CHECKS`), or threatens mate (`EXTEND_THREATS`, candidate reason "threatens mate"). So a spite check can't push a threat past the horizon. Extended plies also shift the full-generation window (a reply after an extended check may still retreat a threatened piece), and a forcing-only node with no pass left may decline all moves and keep the static evaluation (stand pat). Without these two rules the extension made unsound sacrifices look winning in games: the defender, limited to captures/checks, was forced into a losing one.
- **Pass (null move)** stands for "some quiet move that changes nothing". It lets threats count without generating quiet moves. Wrong in zugzwang. Main lines show it as `(quiet)`.
- **Evaluation** (`eval=`): `"plans"` (default: positional evaluation + pawn-structure plan candidates at the root; equal to `"positional"` on every benchmark at the same cost, and it adds structure and plans to the output), `"positional"` (`positional.evaluate`), or `"material"` (the earlier engine, kept for comparison and pinned by the older tests). Mate = ±(MATE − ply).
- **Why full generation at ply 2:** with forcing moves only there, a defender facing a threat renewed on ply 1 couldn't answer it and "passed" into mate (Scholar: ...g6 Qf3 scored as mated). Plies within the default depth all use `generate()`.
- **Win probability:** Lichess's curve `50 + 50·(2/(1+e^(−0.00368·scale·cp)) − 1)`; mate = 0/100; scale = `EVAL_SCALE` for the positional evaluation, 1.0 for material.
- **Stability:** iterative deepening 1..depth; `best_by_depth` and `stable` (same best move at the last two depths).
- **Classification** by the win% gap between the top two: < 5 = several equal moves; < 20 = best of several good moves; ≥ 20 = only move. Second-best label by its drop: fine < 10, inaccurate < 20, mistake < 30, else losing (Lichess's inaccuracy/mistake/blunder scale). Verdict "roughly equal" if the gap < 5, or < 10 and unstable.
- Speed: about 2–6 s per position (~2,500 nodes per puzzle: 1,214 before the puzzle-diagnosis fixes, 1,643 with root checks + check extension, 2,482 with all checks at full plies + mate-threat extension) (most time in `generate()`, which is cached per FEN within a search).
- Main lines include the captures-only tail (qsearch returns its line), so each line ends at the position whose material is the score. `pv` is SAN, `pv_uci` is UCI (null move = `0000`).

`structures.py`: pawn-structure classifier and plans (after Flores Rios, *Chess Structures*). Run `python structures.py "<FEN>"`.
- **Classifier = readable rule table** (`STRUCTURES`): each structure is pawn conditions for two roles written with side A = White (`has`, `has_any`, `no_file`, `not_on`); each rule is also tried on the mirrored board, so one rule covers both colours. Output: structure name, which side holds which role, and the matching pawns as evidence ("Carlsbad - White d4, e3, no c-pawn; Black c6, d5, no e-pawn"). No match: centre type (open / closed / fluid).
- 15 structures: Hedgehog, Maroczy bind, Scheveningen, Boleslavsky hole, Open Sicilian (d6 vs e4), IQP, hanging pawns, Carlsbad, Caro-Kann formation, French chain, King's Indian, Benoni, Stonewall, Spanish centre (e4 vs d6-e5), big centre. Open Sicilian and Spanish centre are broad families added for coverage (not Flores Rios chapters).
- **Plans table** (`PLANS`): 1–3 standard plans per structure and role, each with move generators from four primitives: pawn to square (breaks, minority attack), piece to square (outposts, blockades), rook to file, even piece trade. Plan text is mirrored to real squares, with "..." on Black's moves ("minority attack ...b5-b4").
- **Plans suggest, they don't score.** `candidates.generate(plans=True)` adds safe plan moves (one-reply safety ≥ 0, at most 2 plan-only moves) with reasons like "plan (Carlsbad): minority attack b4-b5"; the evaluation is unchanged, the search decides. Plans run at the root only (eval `"plans"`, now the default): at every node they gave identical results at 4× the time.
- Explanations start with the structure and both sides' plans; when a plan move loses, the feature differences say why (e.g. Carlsbad e3-e4 too early: "isolated pawns (Nf3: +0; e4: -32)").

`openings.py`: opening names from the Lichess opening table (github.com/lichess-org/chess-openings, public domain, 3,865 named lines; `make openings` downloads it to `data/openings/`). Run `python openings.py "e4 e6 d4 d5 e5"`. Each line's final position is the key (EPD), so transpositions get the right name (c4 e6 Nc3 Nf6 d4 Bb4 → Nimzo-Indian). With move history, an unnamed position gets the last named position's name and "left the named lines N plies ago". Explanations start with the opening, then the pawn structure and plans. Opening moves come from `book.py`.

`book.py`: opening book from real master games. `make book` downloads 12 months of Lichess broadcasts (2024-03 to 2025-02, ~150 MB .pgn.zst, read compressed) and builds `data/book/book.json`: classical games, both players ≥ 2300 (31,230 games), moves 1–12, positions reached in ≥ 10 games, moves played ≥ 3 times and in ≥ 5% of them (6,493 positions). 2024-01 (master benchmark) and 2024-02 (confirmation) are never in the book. `python book.py "e4 e6 d4 d5"` → "Nc3 46%, e5 23%, Nd2 20%, exd5 10% (of 1435 master games)".
- **The book suggests, the search checks** (`search.py`, `BOOK`, `BOOK_MAX_LOSS = 10`): book moves join the root candidates with a reason ("book: 48% of 31120 master games, scores 54%"); those within 10 win% of the search's best go first, most played first (`book_choice="weighted"` picks in proportion to how often masters played them, for variety). A book move the search finds worse is reported as rejected ("the search rejects Qg5 (-35 win%)"). The output dict gets a `book` entry and the verdict "book move e4"; the classification still comes from the search.
- **Results (opening slice, moves 1–12, Stockfish):**

    | month | ours = master | mean loss | loss ≥ 10 | changed moves better / worse |
    |---|---|---|---|---|
    | 2024-01 without → with book | 22.2% → 52.2% | 3.0 → 1.5 | 6.5% → 4.2% | 146 / 2 (z = 11.8) |
    | 2024-02 (confirmation) | 23.0% → 44.3% | 3.3 → 1.9 | 6.3% → 4.8% | 139 / 0 |

  Masters themselves: loss 0.3–0.5. By move (2024-01): moves 1–3 loss 2.8 → 0.2, moves 4–6 2.2 → 0.7, moves 7–9 3.7 → 2.2, moves 10–12 3.7 → 3.3 (the book covers 150/151 positions at moves 1–3 but 12/139 at moves 10–12). Without the book the engine opened 1.e3 and played early queen moves (Qf3, ...Qh4).
  Moves 9–40 slice: our move changed in 16 (8 better, 0 worse); master's move top-1 35.7% → 37.3%. Puzzles unchanged (0 solved / 0 lost).

`explain.py`: explanations by feature differences. Run `python explain.py "<FEN>"`. `explain(board)` returns a plain dict; `report_explanations()` formats it.
- Plays each candidate's main line, extracts named features at the end (`end_features`, from the root side's view), and compares best vs the start ("Achieves") and best vs each alternative.
- **Scored** features are what the search evaluates: mate, material and (positional eval) every positional term in cp, so their difference equals the score gap. **Context** features (mate threats, material threats; with the material eval also king shelter) aren't evaluated and are labelled "(not scored)".
- *Having the move* is in the score but never cited as a reason: at the end of a line it only reflects odd/even line length. Items that favour the other move are marked "favours X"; costs in "Achieves" are marked "(bad)".
- **Salience** (`select`): if mate differs, show only mate; else the scored differences; context only when scored features tie (then it's the only thing telling the moves apart). Each context item says which move it favours. Differences are ranked by rough centipawn weights in `FEATURES` (for ranking explanations only, not an evaluation).
- Example (`00LI0`): "Best: Nxd5, line Nxd5 Bxd8 Nxe3. Achieves: mainly material +0 → +320." Scholar's Mate: "vs Nf6: mainly checkmate (g6: no mate; Nf6: gets mated)".


## 2. Known limitations / analyses

1. **Only mate-in-1 is scored.** Qxf7# in the Scholar example is now flagged and outranks material, but mate-in-2+ and other non-material threats aren't. Checks without mate get no credit either.
2. **Salience is missing.** "Loose, not yet attacked" is noisy in openings (rooks on a1/h1 are always undefended). Apply the salience rules above.
3. **Threats in check.** The waiting side's threats aren't computed when the side to move is in check.
4. Remaining tactical motifs: forks, skewers, discovered attacks, overloaded defenders, trapped pieces.
5. **Candidate-move generator**: forcing moves, threats, threat answers and (with `positional=True`, the default) up to 3 positional suggestions: safe quiet moves that raise the positional score, each labelled with the term that improved most ("positional: rooks on open files +57"). Castling is always a candidate (reason "castles"); its value still comes only from the named terms. Candidate score = material safety + positional change. With `plans=True`, also up to 2 pawn-structure plan moves (see `structures.py`). About 24% of strong players' moves are not generated. **Diagnosis of those 147/600 misses** (each test also run on a random non-generated move as a control): 33% are safe moves that raise the positional score but were cut by the cap of 3 (random: 11%); 23% fail the one-reply safety check (sacrifices; random: 63%); 21% lower the opponent's best option by ≥ 20 cp (prophylaxis; random: 9%); "the same piece's next move gains ≥ 20 cp" fires 50% vs 52% random (uninformative).
   - **Raising the positional cap (negative result):** cap 6 / 10 lifts generated from 75.5% to 80.0% / 82.5%, but search top-5 stays 71.5% → 71.7% / 70.8% (top-1 37.5% → 36.5%). With cap 6 and root width 16: top-5 72.0%. Width isn't the limit (only 8 played moves land at candidate index ≥ 10). When the played move is a quiet positional suggestion (100 positions), search puts it top-5 in 85 but top-1 in only 25. **The bottleneck is choosing among quiet moves, not generating them.**
   - **Targeted piece routes (negative result, `routes.py`, not wired in):** 2–3-move quiet paths for N/B/R to named targets (knight outposts, plan squares, open/half-open files, 7th rank), avoiding enemy-pawn-covered squares. 0.6 routes per position; 2% of missed played moves are a route's first step, the same as random moves (2%); 19/600 played moves overall.
6. **Shallow search over candidates**: done (`search.py`), with win probability, stability check and classification. Limits: depth 3; null-move "quiet" assumption; ~2.5 s per position with the positional evaluation. Explanations by feature differences: done (`explain.py`). Positional features: done (`positional.py`). Root and ply-1–2 checks plus check / mate-threat extensions added (puzzles 80.6% → 86.1% top-1). Depth 4 tested and worse (see the puzzle-miss diagnosis). Earlier note on the 109 puzzles where positional search ranks the solution lower than the candidate order did (37 with the material eval). In the examples checked (`000mr`, `0017R`, `001Fg`, `002xh`, ...) these are mostly long or sacrifice puzzles the engine itself labels "several equal moves", with the solution 1–3 win% points behind: the payoff lies beyond depth 3, and small positional differences decide the order.
7. **Pawn-structure classifier and plans**: done (`structures.py`). Limits: only 23% of strong-game positions match a named structure (structures dissolve quickly in real games); plan moves rarely add candidates the generator didn't already have, so move prediction is unchanged. Piece routes were tried and don't match strong players' moves (see item 5). Structure-dependent evaluation terms were tried and gave nothing (see the weights section), so the gap is in candidate generation and search depth, not the evaluation.


## 3. Benchmarks and results

- **Unit tests** in `tests/` (pytest): SEE cases (x-ray, pins, en passant, promotion), hanging/captures, check handling, king safety, mate-in-1 (incl. knight under-promotion), plus benchmark scoring on `tests/puzzles_fixture.csv` (5 real Lichess rows). Assertions use the `square`/`uci` fields in feature dicts, not the display labels.
- **Lichess puzzle benchmark**: `bench_puzzles.py <csv or .csv.zst> [--limit N] [--show-misses N --miss-metric M]`. `make puzzles` streams the first 300k rows of the database into `data/puzzles_sample.csv` (~11k `hangingPiece`). Puzzle FEN is the position *before* the setup move; the script plays `Moves[0]` first, and the target is the piece captured by the solver's first move (skipped if that move isn't a capture, ~0.03%).
  - Results (`hangingPiece`, 10,999 scored). Recall is saturated (2 misses, both SEE 0), so track **top-of-list** and **list length** (precision/noise):

    | Version | in list | top of list | best capture | list length |
    |---|---|---|---|---|
    | SEE only | 100.0% | 95.5% | 95.4% | 1.45 |
    | + mate-in-1 ranking | 100.0% | 96.2% | 96.1% | 1.45 |

  - Mate-in-1 fixed all 76 mating-capture misses (e.g. `01zWA`, Rxf1#). The remaining 423 top-of-list misses are 272 captures with check and 151 quiet captures. Examples suggest both need one reply of lookahead, which static SEE can't provide. Either both sides have something hanging and the solution takes with tempo first (`03BAr`: Rxc8+ before Nxg5, or Black takes Rc2), or the bigger capture loses to a back-rank recapture (`00lL3`: Rxa8? Rxa8+). That points to the shallow search (next step 6), not more static features.
  - Add themes as features are added.
- **Candidate benchmark**: `bench_candidates.py <csv> [--theme T] [--limit N] [--show-misses N --miss-kind not-generated|ranked-out]`. Checks whether the solver's first move is in the top 1/3/5 candidates; any mate-in-1 counts when the solution mates in one (Lichess accepts any). Misses split into *not generated* (needs new reasons) and *ranked out* (needs better ranking/search).
  - Results (first 5,000 puzzles, all themes): top-1 51.1%, top-3 76.2%, **top-5 85.5%**, generated at all 94.6%, ~9 candidates per position. Of 727 top-5 misses, 269 are not generated and 458 ranked out.
  - Top-5 falls with rating: 95.8% (500–999) → 79.1% (1500–1999) → 64.7% (2500–2999). Weakest themes: `sacrifice` 51.2% (generated 97%, but the one-reply check scores sacrifices as losing material), `veryLong` 74.6%, `crushing` 80.6%. `mateIn1` is 100%, `mateIn2` 88.9%, `fork` 89.7%.
  - `hangingPiece` (11,002): top-1 93.0%, top-5 99.7%, nothing missing from the generated list.
  - These are puzzles (tactical by construction). The planned master-games benchmark will be much harder for this generator, since most master moves are quiet.
- **Search benchmark**: `bench_search.py <csv> [--limit N] [--depth D] [--jobs J] [--show-misses N]`. Compares the solution's rank before search (candidate order) and after search, and checks accuracy within each confidence group.
  - Results (first 2,000 puzzles, depth 3): top-1 51.4% → **78.2%**, top-3 77.8% → 88.9%, top-5 86.5% → **91.6%**. Search moved the solution up in 615 puzzles and down in 37. About 3 s per puzzle (10 processes in parallel).
  - By rating (top-1, before → after): 500–999 73.8% → 96.8%; 1000–1499 53.9% → 87.7%; 1500–1999 38.8% → 69.9%; 2000–2499 36.7% → 53.4%; 2500–2999 26.5% → 29.4% (depth-limited). `mateIn2` 41.2% → 95.8%; `fork` 39.6% → 88.1%.
  - **Classification is informative:** "only move" (1,148 puzzles) is right 98.5% at top-1; "several equal moves" (454) only 36.3%; verdict "prefers a move" 91.3% vs "roughly equal" 36.7%.
  - **Stability (material eval) was not informative:** unstable positions (192) were right *more* often at top-1 (83.3%) than stable ones (77.7%). With the positional evaluation it is: see below.
  - **Positional evaluation, same 2,000 puzzles:** top-1 78.2% → **80.8%**, top-3 88.9% → 90.1%, top-5 91.6% → **93.1%**. 2500–2999: 29.4% → 44.1% top-1. Search moved the solution up in 751, down in 109 (material eval: 37 down). Stability now predicts accuracy: stable 84.3% vs unstable 57.2% top-1. "Only move" 98.7%; "several equal moves" 44.9%.
  - Search lowered the solution's rank mostly in quiet or long lines where several moves tie at the same material score (e.g. `002xh`, `006of`). Material-only evaluation can't separate them.
- **Explanation benchmark**: `bench_explain.py <csv> [--limit N] [--jobs J]`. Results (first 1,000 puzzles, depth 3):
  - **Faithfulness:** 7,278/7,278 main lines (100%) end in a position whose mate/material equals the search score. Explanations describe what the search actually decided.
  - **Theme agreement** (search's top move = solution): mate themes → "checkmate" 319/323 (99%); material themes (hangingPiece, fork, pin, skewer, ...) → "material gain" 201/216 (93%); other themes → material gain 74%, context only 21%.
  - **Positional evaluation, same 1,000 puzzles:** faithfulness 7,880/7,880 (100%; material + positional terms = score). Theme agreement: mate 316/322 "checkmate" (98%); material themes 193/217 "material gain" (89%) + 21 "positional"; other themes 67% material, 28% positional. Ties on score drop from 172 to 22 puzzles, because positional terms separate moves the material eval scored equal. Among those 22, the threat context still doesn't help (picks the solution alone 2/22).
  - **Tie-breaking (material eval, negative result):** in 172 puzzles the solution ties with other candidates on score. The context score (sum of weighted context features at line end) picks the solution alone in 30.2%, *below* chance (36.7%). These features, with these weights, would make the evaluation worse. Don't add them to `evaluate()` as is; features measured at the end of lines of different lengths may need side-to-move normalization, and the weights need fitting.
- **Strong-games benchmark** (`bench_games.py <pgn> [--positions N] [--min-elo 2200] [--jobs J]`): positions from Lichess games with both players ≥ 2200 at 3+ minutes (stand-in for master games), two per game at moves 8–40, chosen by a hash of the game id. Is the move played in the top 1/3/5? Results (600 positions, 306 games, ~34 legal moves each, so random top-5 ≈ 15%):

    | Eval | generated | cand top-5 | search top-1 | top-3 | top-5 |
    |---|---|---|---|---|---|
    | material | 62.5% | 59.3% | 33.8% | 55.7% | 60.7% |
    | positional | **75.3%** | 69.7% | **37.0%** | **64.2%** | **71.7%** |

  - Gains are largest in the opening (search top-5 56.3% → 70.9%) and endgame (56.8% → 70.5%); middlegame 68.6% → 73.3%. The 85% target from earlier is still far off; a quarter of played moves aren't generated at all (plans, prophylaxis).
  - **With pawn-structure plans** (eval `plans`, root only): generated 75.3% → 75.7%, search top-3 64.2% → 64.3%, top-5 unchanged (71.7%). In the 66 positions where plans suggested moves (82 moves), the strong player chose one of them 12 times (18%; random moves of the same count would match ~2). So plan suggestions are informative, but they are mostly moves the generator already had for other reasons. Puzzles (2,000): identical to positional (80.8% top-1, 93.1% top-5).
- **Stockfish-judged games benchmark** (`bench_stockfish.py <pgn> [--positions N] [--nodes 1000000] [--jobs J] [--save rows.json]`, needs `stockfish` on PATH; `make bench-stockfish`, ~20 min): the same 600 positions, but Stockfish 19 (1M nodes per move, `root_moves`) scores the played move, our top move and a random move. Loss = Stockfish's win% for its best move minus the move's win%.

    | move | = SF best | mean loss | median | loss ≤ 5 | ≥ 10 | ≥ 20 |
    |---|---|---|---|---|---|---|
    | strong player | 41.3% | 4.5 | 0.3 | 75.7% | 15.3% | 6.0% |
    | our top move | 38.5% | 5.4 | 0.8 | 72.0% | 18.3% | 7.8% |
    | random move | 4.3% | 27.7 | | 23.8% | 67.3% | 54.5% |

  - **Matching the human understates the engine.** In the 375 positions where our top move differs from the played move, Stockfish rates ours better (by > 2 win%) in 104, equal in 138, worse in 133. Played moves we never rank are worse than average (median loss 2.5 vs 0.0; 19% lose ≥ 10), so part of the "not generated" gap is human error, not missing ideas.
  - **Our real weakness is big errors:** 47 positions where our top move loses ≥ 20 win% (player: 36). In 28 of them Stockfish's best move was in our ranking but misranked (search depth / evaluation); in 15 the player also lost ≥ 20.
  - Our "several equal moves" label is too generous in games: 472/600 positions, with our top move losing 6.1 win% on average there.
  - **The Lichess sample is a weak reference:** 92.5% of positions are blitz (63% are 3+0). Players in its 43 rapid positions lose 1.9 win% on average with none ≥ 20, vs 4.7 and 6.5% in blitz.
  - **Classical masters (Lichess broadcast database, `data/broadcast/`, January 2024; both players ≥ 2400 FIDE, mean 2550; events named blitz/rapid or with a base under 30 min excluded; 600 positions from 308 games):** player = SF best 59.3%, mean loss 1.1, within 5 win% 94.8%, ≥ 20 0.7%. Ours: 32.3%, 4.8, 75.3%, 7.3%. When ours differs from the played move (397), ours is better in 30, within 2 in 175, worse in 192. Played move in our top-1/3/5: 33.8% / 55.5% / 64.0%. Against masters the engine is clearly weaker; the blitz sample hid this.
  - **The 47 big errors (blitz sample, our loss ≥ 20):** no single bug. Rate by our top move's reason: defends a threat 11.2% (13/116), capture 8.6% (14/163, often pawn grabs: Qxb2, Qxb7, Nxb7), makes a threat 8.0% (11/137, often empty threats), quiet 6.4%, checks 0/22, escapes check 1/36. In 28 Stockfish's move was in our list but ranked lower (depth/evaluation); in 19 it wasn't generated, all quiet (castling 3, king moves, pawn moves). Stockfish's lines after our move are often only 2 moves long, so separating "tactics" from "positional" by material along the line was unreliable.
  - **Castling is under-generated:** legal in 51 positions, generated in 15, Stockfish's best in 13. Fixed: castling is now always a candidate (see below).
- **Master-games benchmark (the reference since this point):** `bench_games.py` / `bench_stockfish.py --source broadcast` on `data/broadcast/broadcast_2024-01.pgn`, filter in `bench_games._classical_master`. 600 positions, 307 games, mean Elo 2558.

    | version | generated | search top-1 | top-3 | top-5 | SF: ours = best | mean loss | loss ≥ 20 |
    |---|---|---|---|---|---|---|---|
    | before castling fix | 67.8% | 33.7% | 54.8% | 63.8% | 33.0% | 4.7 | 6.5% |
    | castling always a candidate | **69.3%** | 33.7% | **55.7%** | **65.3%** | 33.0% | **4.6** | **6.2%** |

  - Masters in the same positions: = SF best 57–59%, mean loss 1.2, ≥ 20 0.7–0.8%.
  - **Stockfish numbers vary by ~2 points between runs** (the masters' "= SF best" went 59.2% → 57.0% with identical moves: each worker's hash carries over between positions). Compare versions on the positions whose move changed: with castling, our top move changed in 6 positions, mean loss 8.7 → 2.8 (e.g. ...Kf8 → ...O-O, 37.3 → 0.0; one got worse, 0.0 → 12.9).
  - Castling still under-chosen: legal in 53 positions, masters castle in 13, Stockfish's best in 10, ours in 5 (was 3). The evaluation undervalues it (king_centre_distance was dropped by the fit).
  - Puzzles (2,000) with the castling fix: 80.6% top-1, 93.0% top-5 (unchanged).
- **Puzzle-miss diagnosis and search fixes.** The 388 top-1 misses (of 2,000) are real: Stockfish rates our move as good as the solution in only 1. Causes: 287 searched but misranked (101 with a solution of ≤ 3 plies, i.e. inside our depth), 53 not generated (all quiet, mostly passed-pawn pushes), 40 generated but cut from the root (30 of them checks at candidate index 10–13), 7 no candidates. Short misranked lines typically end just after a spite check, with the mover's threat (mate, promotion, a piece) unseen (`007gO`: ...Qg5 threatens Qxg2# and Rxc1; Qd4+ e5 used up the plies).

    | config (2,000 puzzles) | top-1 | top-3 | top-5 | nodes |
    |---|---|---|---|---|
    | baseline | 80.6% | 89.8% | 93.0% | 1214 |
    | all checks at root | 81.9% | 91.1% | 94.3% | 1247 |
    | passed-pawn pushes always generated | 80.6% | 90.1% | 93.1% | 1233 |
    | check extension (2) | 81.8% | 91.0% | 93.7% | 1602 |
    | mating captures kept in quiescence | 80.6% | 89.8% | 93.0% | 1214 |
    | depth 4, no fixes | 79.3% | 91.0% | 93.5% | 3706 |
    | root checks + check extension + window/stand-pat rules | 83.9% | 92.4% | 95.2% | 1643 |
    | + all checks at full plies (ply 1–2) | 85.4% | 93.0% | 95.5% | 2076 |
    | + extend mate threats (instead) | 84.3% | 92.5% | 95.3% | 1915 |
    | + extend forced replies, ≤ 2 legal (instead) | 83.9% | 92.4% | 95.2% | 1643 |
    | **kept: + all checks at full plies + mate-threat extension** | **86.1%** | **93.2%** | **95.7%** | 2482 |
    | same with 3 extensions | 86.2% | 93.3% | 95.8% | 2842 |

  - **Why the second round:** of the 227 misses with the solution in our top 2–5, 151 were within 5 win% of our top move (only 11 exact ties). In examples (`001Fg`, `003Ec`, `0017R`) our line for the solution wasn't the solution's line: the follow-up check (Ne2+ Kh2 **Qf4+**; Qe3+ Qf4 **h4+**) gives up material on one-reply safety, so it was outside the top 5 at ply 2. Of 206 long (5+ ply) misses, 55 are all checks/captures and 74 more add threats (63% forcing in the human sense; only 9 end in mate); 77 contain a truly quiet move (mostly endgame king walks / pawn races), which extensions can't reach.
  - Forced-reply extension dropped (no change: such replies almost always answer a check, already extended); budget kept at 2 (3 adds 0.1 point for +15% nodes).
  - **Near-tie diagnosis (after the second round):** 193 puzzles have the solution at rank 2–5; 127 are within 5 win% of our top move (9 exact ties). Our search's line for the solution: departs on the opponent's reply 50, departs on our next move 44, follows the puzzle line 26, stops early 7. Missing candidates explain little: where the line departs, the right next move was among the searched candidates in 68 of 94 (cut 14, not generated 8). After the opponent's alternative reply, Stockfish still gives us ≥ 90% in 30 of 50: the payoff lies past the end of the line and the end position is misjudged.
    - **111 of the 127 are endgames (74) or solutions that trade ≥ 2 pieces (67); 23 end in a pure pawn ending.** Examples: `003UW` Qe4+ Qxe4 fxe4 into a won pawn ending (SF 92%) scored −285 because Black's advanced passed pawns earn passed_advance points while our king catching them counts nothing; `004d8`, `0018P` rook trades into won pawn endings; `00B7G`, `00BnG` trading when ahead (mobility terms reward keeping pieces); `002Ds`, `002xh`, `004Lu` pawn races. So near-ties are mainly an **endgame-evaluation gap**: no rule of the square / unstoppable passer, no king activity (king_centre_distance was dropped by the fit), no "trade pieces when ahead".
    - Tried and removed (paired comparison, 2,000 puzzles): **double-threat stand pat** (at a line's end, a side facing winning captures on two pieces loses the second-largest): 14 solved / 18 lost, net −4; **deeper search of close calls** (top ≤ 3 within 5 win% re-searched 2 plies deeper): 42 solved / 39 lost, net +3 at +27% nodes. Both reshuffle near-ties in both directions: the evaluation, not the search, doesn't separate them.
  - Masters (Stockfish) with the second round: our move changed in 6 positions, 2 better, 1 worse; = SF best 36.2%, mean loss 4.5, ≥ 20 6.2%; master's move top-1/3/5 35.0% / 55.7% / 65.3%.

  - **Depth 4 is worse at top-1 than depth 3** (79.3% vs 80.6%; with the fixes 80.8% vs 83.0%) at 2–3× the nodes: in this selective search the extra ply mostly gives the opponent a last move. More depth isn't the lever until the tree is less lopsided.
  - Passed-pawn pushes and mating captures in quiescence were dropped (no gain; `see()` uses legal moves, so a mating capture never has negative SEE).
  - Masters (600, Stockfish): with the fixes, our top move changed in 22 positions vs the castling version: 9 better, 3 worse, mean loss there 12.0 → 7.4. Overall mean loss 4.5, ≥ 20 6.2%, master's move top-1/3/5 34.7% / 55.7% / 65.3%. (Before the window/stand-pat rules, the extension made 30 master moves worse and 8 better.)
- **Structure-classifier validation** (`bench_structures.py <pgn>`): games of all ratings whose opening name implies a structure (`EXPECTED` table, e.g. "Queen's Gambit Declined: Exchange Variation" → Carlsbad held by White; "Caro-Kann Defense: Exchange Variation" → Carlsbad held by Black), up to 300 per opening. Expected structure found at move 10 / 15 / 20: **50% / 33% / 18%** overall (best: Scheveningen 81% and Najdorf 81% at move 10; Caro-Kann Classical 72%; worst: Benoni 28%, Tarrasch 29%).
  - Low numbers measure how fast real games leave their opening structure, not rule errors: 20 misses inspected by hand all had the structure genuinely gone (d-pawn traded in the French Advance, ...c5 breaking the Carlsbad, d6 traded in the Najdorf, ...). When the expected structure is missing the classifier mostly says "no named structure"; wrong-name cases are rare (largest: IQP in QGD Exchange games, 34/300 at move 15, which is a real transition after ...c5 and exchanges).
  - Coverage on strong-game positions: 137/600 (23%) have a named structure; most common IQP (4%), King's Indian (3%), French chain (3%).
- Keep new examples as move sequences in `EXAMPLES`. They're easier to verify than hand-written FENs.

- **Full games (phase 1 of `docs/plan-games.md`, 2026-12-01).** `play.py` plays and writes
  annotated PGN; `uci.py` is the UCI front end. First game, depth 3, book "popular", vs
  Stockfish 19 at `UCI_Elo` 1320 (0.2 s/move), referee Stockfish at 200k nodes: **won by
  adjudication after 27 moves** (`data/played/20261201-103737_*.pgn`). One game says
  nothing about the rating; observations only:
  - Speed: 0.4-0.9 s per book move, 2-4.6 s per move out of book (as estimated).
  - Book for 5 moves, then 13 of the 21 moves out of book were "roughly equal" (often with
    the best move changing by depth): the quiet-move weakness, seen move by move.
  - The engine's mistakes were small (13. Qb3 dropped a pawn, referee +52 → -97); the
    game was decided by Stockfish 1320's blunders (9...Qb8 +368, 19...Be6 +256), and the
    engine then converted cleanly (exchanges into a won position, 99% by move 26).
  - **Diagnosis, 10. Bb5 (played) vs 10. Bf6! (Stockfish +4.0, ours 2nd at 56.4% vs 57.2%).**
    Bf6 attacks Rh8 from a square no black piece covers; after the forced ...Rg8 Black can't
    castle kingside and ...Bg7 always drops the exchange. Bf6 was generated ("threatens
    Bxh8"), judged safe, and its main line Bf6 Rg8 was found; the end of the line scored only
    +140 (Stockfish +213 for our continuation c3, +415 for Ng5) because no term values lost
    castling rights / a king stuck in the centre (`king_centre_distance` has middlegame
    weight 0). The same gap makes ...dxe5 look fine against Bb5 (ours +157, Stockfish +362).
    Bb5 itself is not unsafe: ...a6 Bxc6 is an even trade and leaves White better (+2.7);
    its cost is timing: after 10...Bg7 the Bf6 idea is gone. Regression tests:
    `tests/test_game_positions.py` (Bf6 best is xfail until the evaluation is fixed).
  - **Tried and not kept: `king_stuck_centre`** (castling sides lost, 0-2, while the king
    is on the d-f file within its first two ranks; middlegame only). Fit (`--only`):
    -37.5 cp per side, held-out win% RMSE 12.040 -> 12.029. In the Bf6 position it makes
    Bf6 first, but barely (57.9% vs Bb5 57.2%). Puzzles (2,000, paired vs the book run):
    top-1 4 solved / 7 lost (z = -0.9, noise), top-5 0 / 5 (z = -2.2; endgame near-ties
    where the term is mostly 0). Masters January (moves 9-40): our move changed in 19
    positions, 8 better / 2 worse by > 2 win%, mean loss there 5.7 -> 3.3; overall 4.4 ->
    4.4. **February did not confirm**: 35 changed, 13 better / 9 worse (z = 0.9), mean loss
    there 5.9 -> 7.0, overall 5.0 -> 5.1, >= 20 7.2% -> 7.5%. Cause of the worst cases:
    ...Bxf2+ chosen twice (loss 30.9 and 16.5) because after Kxf2 a king that had
    already castled counts as "stuck, both sides lost". The position doesn't record
    whether a side castled. Code kept with weight 0 (the old fitted weights restored);
    a revised definition must not count kings that castled (e.g. d/e files only, or use
    the game history in play), tested on both months.
  - **Kept as neutral, for explanations: `king_stuck_centre`, d/e files only** (the
    revision chosen in advance after the f-file bug above; FEN records castling rights, not
    whether a side castled, and a king on d/e never castled). Fit: -35.8 cp per lost side
    (middlegame), held-out win% RMSE 12.040 -> 12.033. Puzzles (2,000): top-1 2 solved / 3
    lost (z = -0.4), top-5 0 / 1, 86.1% unchanged. Masters January: 10 changed, 3 better / 2
    worse, overall loss 4.4 -> 4.5; February: 18 changed, 6 better / 3 worse, mean loss there
    5.3 -> 3.9, overall 5.0 -> 5.0, >= 20 7.2% -> 7.0%. Neutral by the keep rule; kept
    because explanations need it: it names the concession behind 10. Bf6! ("uncastled king
    stuck in the centre") and ranks Bf6 first (57.9% vs Bb5 57.2%; still "roughly equal",
    Stockfish's gap is ~3 pawns). Side effect seen once: 15...Kd8 -> ...Kf8 (walks the king
    off the d/e files; loss 8.8 -> 19.3). The value of a lost castle depends on context
    (queens on, open centre, development), which a flat weight doesn't capture.
  - The candidate generator can return nothing in quiet endings (symmetric K+P);
    `analyze_moves(fallback_all=True)` now searches all legal moves there (play only).
- **Phase 2 sweep vs Stockfish (2026-12-01, `make bench-play`, engine ace7d18 + draw rule).**
  Depth 3, book "popular"; Stockfish 19 with `UCI_LimitStrength` at 0.2 s/move; 10 book
  openings (6-8 plies, referee within ±60 cp), each with both colours; referee 200k nodes
  adjudicates (±1000 cp for 5 plies; draw within ±20 cp for 10 plies after ply 80). PGNs and
  viewer pages: `data/played/sweep-20261201-1448/`.

  | level | W-D-L | score | Elo vs level (95%) |
  |---|---|---|---|
  | SF 1320 | 19-1-0 | 97.5% | +636 (+442 .. ) |
  | SF 1600 | 9-3-8 | 52.5% | +17 (-128 .. +170) |
  | SF 2000 | 0-1-19 | 2.5% | -636 ( .. -442) |

  So our engine plays about at Stockfish's 1600 setting (0.2 s/move; engine-list Elo, not a
  human rating). Games: 52 adjudicated, 5 threefold, 3 mate; 68 plies after the opening.
  Our moves (2,053; referee loss in win%): book 0.2; middlegame (phase 16-24) 4.1 with 21
  blunders (>= 30) in 1,119 moves; late middlegame 2.3; endgame 2.6. The middlegame figure
  matches the master benchmark (4.4). 24 of the 30 blunders were moves we had classified
  "several equal moves": the near-tie verdict hides real differences. 6 of the 8 losses to
  1600 contain a mistake of ours (>= 20), 4 of them first in the middlegame (phase >= 17),
  two as early as ply 12 (...Qa5+, ...Na5). Speed with 10 games in parallel: 8.9 s per
  middlegame move, 4.7 late middlegame, 1.6 endgame, 5.5 book (the search runs in book too).
- **Diagnosis of the 30 sweep blunders (loss >= 30; 24 classified "several equal moves").**
  Each position re-searched (same moves chosen) and every candidate scored by Stockfish
  (1M nodes; `data/cache/blunders/diag.json`). In nearly every case **we overrate the
  blunder**; Stockfish's best move is usually in our list, scored close to the blunder,
  so the "several equal" label is faithful to our scores; the scores are wrong. Causes:
  1. *Opponent's refutation never searched* (10): a quiet reply ranked 6th-16th by the
     generator, beyond REPLY_WIDTH 5 (e.g. ...Qxb2? Rb1, trapping the queen; Nh5, Nc5, Qd3).
  2. *Sacrifice "paid for" by positional terms* (8): our line ends 1-4 pawns down and king
     attack / mobility terms cover it (Bxh6 gxh6 Qxh6: -230 material, +413 positional;
     Nxf7+, Nxd6+, Nxd4, Qxh8). The terms are uncapped and the attack isn't calculated.
  3. *Refutation searched but beyond the horizon* (8): the reply was considered, its cost
     comes 2+ plies later (quiet middlegame and endgame lines).
  4. *Repetition ignored* (2): the search has no repetition detection; at 94-95% we chose
     checks that repeat (Qd8+, Rc3+) and both games ended in threefold repetition.
  5. *Promotion into a capture in pawn endings* (2): h8=Q / h1=Q get taken while another
     pawn move wins (c2: Stockfish 93% vs 5%; c2 wasn't even a candidate).
- **Repetition = draw (kept; a game-play bug fix, neutral on benchmarks).** The search had
  no repetition detection; two won sweep games were drawn by threefold repetition. Three
  variants, in order:
  1. Any repeat of a game *or line* position (`is_repetition(2)`): puzzles 0 solved / 7 lost
     (z = -2.6). The selective tree "forces" repetitions the opponent could avoid with a
     reply outside its 5 candidates (Qh5+ Kg8 Qe8+ Kh7 Qh5+), and a 50% draw then beats
     a misjudged winning solution (< 50%).
  2. Only positions of the game up to and including the root: a line returning to the
     root still counted (Rd5 Rg8+ Rd8 Rg7).
  3. **Kept:** only positions played *before* the root (since the last irreversible move),
     not through a null move. Puzzles 0 / 2 (z = -1.4, noise; both lines return to the
     puzzle's real starting position); masters January and February unchanged (positions
     have little history). In the sweep games it avoids all four repeating moves (e.g.
     Qxf5+ instead of Qd8+, Stockfish's best). Tests in `tests/test_search.py`.
  Variants 2-3 were chosen after seeing variant 1's puzzles, on the principle that only
  repetitions that happened are facts; the benchmarks barely exercise them either way.
- **Reply width 5 -> 8 (decided in advance; not kept yet, pending a decision).** Target: the
  10 sweep blunders whose refutation ranked 6th-16th. Nodes +31% (2,479 -> 3,244 per puzzle).
  Puzzles 13 solved / 7 lost (net +6, z = 1.3, noise); masters January 41 changed, 15 better
  / 12 worse (z = 0.6), loss 4.5 -> 4.5; February 50 changed, 26 / 13 (z = 2.1), loss 5.0 ->
  4.6, >= 20 7.0% -> 6.3%. Jan + Feb: 41 / 25, z = 2.0. Avoids 6 of the 10 target blunders
  (e.g. Kc3 -> Qxd4, Stockfish 21% -> 78%). Fails rule 1 (puzzles), whose refutations are
  mostly checks and captures that width 5 already searches.
- **Trapped pieces (description only, kept).** `features.trapped`: a piece (not a pawn) en
  prise by at least a pawn's value with no safe square (a capture escapes only if it
  doesn't lose material; pinned pieces count, flagged). In the sweep games it fires in 3% of
  positions (136 / 4,515), 0.8 ms each: knights on the rim (Nh4 after ...g5), a queen on
  a2, a rook on a1 after ...Qxb2. Shown in the features report ("!! Trapped"), as an alarm
  context feature in explanations (cited even when scored features differ, marked "not
  scored"), and as a root-candidate reason ("g5: threatens gxh4, traps Knight h4"). Not in
  the evaluation: puzzle rankings on the first 500 are identical. Limit: static only.
  After ...Qxb2? Rb1 the queen is lost, but ...Qxa3 is a safe square for the queen itself;
  it loses to Bxf6+/Rxb7+, a combination, not a trap.
- **The opponent's threat at the root (kept; neutral on benchmarks, needed for explanations).**
  `search.find_threat`: give the opponent a free move (null move) and search their best move
  at depth 2; it is then tried first among the replies to every root candidate (beyond
  REPLY_WIDTH), and candidates are marked "stops threat X" / "allows X". Motivated by sweep
  game 006 (17...Bh7?? 18.Nh5): Nh5 ranked 9th on one-move gain, so no candidate was tested
  against it and four moves that all lose to it looked equal; with the threat the engine
  plays Nxf4, Stockfish's only move. Puzzles: 5 solved / 1 lost (z = 1.6, noise). Masters
  January 7 better / 2 worse, loss 4.5 -> 4.4; February 3 / 4, 5.0 -> 4.9. Nodes +4%.
  Limits: (1) only threats already in the position; refutations our move creates (Rb1
  after ...Qxb2) need better reply ordering. (2) The threat's size is measured with our
  evaluation: in game 012 (20...Qxb2?, only move 20...Qd6) the threat Nf3 is found, as
  Stockfish's, but we give White 41% after it (Stockfish 91%): our king-safety terms don't
  grow with the attacker's queen, so trading queens (Qd6) earns nothing.
- **Reply order counts threats (kept; neutral on benchmarks, fixes game blunders).** The
  generator ranked moves by one-move gain (captured value - best reply's capture +
  positional change), so a quiet move attacking our queen or a rook got no credit for the
  attack. All 10 "refutation never searched" game blunders were such moves (ranks 6-16).
  Now ordered by score + 0.5 x the threat's gain (weight fixed before testing; capped at
  1000), and a threat gets no credit when the opponent's best reply captures the piece
  that makes it (found by `test_capture_with_check_before_bigger_capture`: Nxg5 "threatens
  Rxc8#" but ...Rxc2). Refutations then rank 1-5 in 9 of 10 (039's Nc5: 6). Puzzles 13 /
  14 (z = -0.2); masters January 17 better / 17 worse (loss 4.4 -> 4.2), February 19 / 18
  (4.9 -> 4.8). Nodes +16%. Candidate order alone (no search) 51.2% -> 47.0% top-1:
  attacking moves now rank above the puzzle solutions more often; the search sorts it out.
  **On the 30 sweep blunders (re-run from the position, with the threat search too):** 8
  now avoided (Stockfish +10 win% or more; mean +10.5), 7 of them among the 10 unsearched
  refutations (reply width 8 avoided 6 at +31% nodes). Still played: 012 ...Qxb2 (now
  ...Rxc1, still losing: king danger with queens on), 043 22.Qxh7 and 060 10...Bf5 (the
  refutations ...Rh8 and 11.Qd3 are now searched but not chosen as best reply; not yet
  diagnosed).
- **Second sweep (2026-12-02; threat at the root, threat-ordered replies, repetition, trapped
  pieces).** Same 10 openings and settings as the first (`data/played/sweep-20261202-threats`).
  | level | first sweep | second sweep |
  |---|---|---|
  | SF 1320 | 19-1-0 (97.5%) | 18-0-2 (90.0%) |
  | SF 1600 | 9-3-8 (52.5%) | 10-1-9 (52.5%) |
  | SF 2000 | 0-1-19 (2.5%) | 2-2-16 (15.0%) |
  | total | 30.5 / 60 | 31.5 / 60 |
  Paired by opening and colour: 11 games better, 8 worse, 41 same. Our moves: mean loss
  3.2 -> 3.0; inaccuracies 120 -> 108, mistakes 45 -> 36, blunders 30 -> 32 (27 of them
  "several equal moves"). No threefold repetitions (5 before). Within noise as a rating
  (Stockfish's limited levels are not deterministic and 20 games per level give +-150 Elo);
  the move-quality counts are the more reliable signal.
- **Why the candidates look "about equal" when Stockfish separates them (2026-12-02).** On
  the 30 sweep-2 blunder positions (top 6 candidates each): rank agreement with Stockfish
  near zero (Kendall tau mean 0.10, median 0.00, negative in 13); spread of our win% median
  11 vs Stockfish's 42; our top move is Stockfish's worst or second worst in 17 of 30; our
  scores average +19 too optimistic. Of the 71 candidates we overrate by 25+: the
  refutation was never searched in 7, depth explains 2, and in **62 the refutation was
  searched and the position after it is still misjudged** (our search started there agrees
  with the root). In those 62, after the refutation the side to move has 2+ pieces en prise
  in 9, exactly one in 30, none in 23 (17 lines lose no material within 12 plies: king
  attacks and judgement). Separately the win% scale is compressed (EVAL_SCALE 0.5 from the
  Texel fit: Stockfish 0-10% -> ours 31% on average), so "roughly equal" (5 win%) covers
  bigger real gaps; that changes labels, not the ranking.
- **Double attack term (kept, neutral; 2026-12-02).** `features.double_attack`: two or more
  pieces of the side to move en prise (cheap pre-filter, exact SEE on the rest); the
  evaluation charges the second-largest loss (it can save one), term `double_attack`,
  fixed weight -1 (not fitted: material, and quiet fitting positions rarely have one). A
  static evaluation otherwise treats every attacked piece as savable (13...Bxh3 14.Rxh3:
  queen h4 and bishop a5 hit, static +205 for Black, Stockfish 9%). Puzzles 2,000: 1722 ->
  1727 (23 solved / 18 lost, z = +0.8, noise); fork puzzles 91.5% -> 93.8% top-1; masters
  January loss 4.2 -> 4.5 (>= 20: 5.7% -> 5.8%), February 4.8 -> 4.4 (6.8% -> 5.7%); time
  +5%, nodes +16%. **Sweep-2 blunders:** 8 of 32 now avoided (Stockfish +10 or more; the
  engine that played them avoids 0), 12 moves changed; rank agreement on the 30 positions
  tau 0.13 -> 0.22. Kept: it names forks in explanations ("second piece attacked (only one
  can be saved)") and fixes game blunders; neutral on the keep rule. Not fixed: 008
  ...Bxh3 itself: after 14.Rxh3 Qf6 (hitting a1) the line ends with White to move, and
  White's quiet 15.Bb2 (defend, then take a5) is beyond depth 3.
  **Third sweep with it (`data/played/sweep-20261202-double`): worse.** 1320 18-0-2, 1600
  8-2-10, 2000 3-0-17 (30 / 60 vs 31.5); paired 9 better / 11 worse; our mean loss 3.1 ->
  3.5, inaccuracies 108 -> 132, mistakes 36 -> 46, blunders 32 -> 38. The term is cited
  in 13% of our move explanations, but in **16 of 38 blunders (42%)** vs 14% of good moves:
  mostly lines ending with the opponent to move and two of their pieces "en prise", scored
  as a won piece for us (009 Nxe5: +320 "second piece attacked"), when one move saves both
  (counter-capture, defending move, moving a piece that guards the other). The term's
  assumption "only one can be saved" is not checked.
  **Checked version** (`features.double_attack_cost`: try every move of the side to move,
  charge what is still lost after the best one, at most the second piece; a check saves
  only the checking piece). Removes the false forks above (009 Nxe5 and 032 Nxe5: +320 ->
  0; the 008 fork keeps 230). Puzzles 1722 -> 1726 (14 / 10, z = +0.8); masters January
  4.2 -> 4.3, February 4.8 -> 4.7; sweep-2 blunders 7 / 32 avoided, tau 0.13 -> 0.16.
  But search time doubled (puzzles 8.6 s -> 16.1 s; games 6.6 -> 13.8 s per move) and the
  sweep (`data/played/sweep-20261202-double2`) was worse again: 1320 17-0-3, 1600 6-2-12,
  2000 2-1-17 (26.5 / 60; paired with sweep 2: 8 better / 13 worse); mean loss 3.1 -> 3.8,
  inaccuracies 108 -> 133, mistakes 36 -> 46, blunders 32 -> 39. Our depth is fixed, so the
  slowdown didn't cost quality; the games got worse on their own. **Removed from the
  evaluation** (both versions: two sweeps worse, nothing better elsewhere).
  `features.double_attack` / `double_attack_cost` stay as perception functions (tested,
  unused by the evaluation) for a future "forks X and Y" label. Not diagnosed why the
  games got worse; a guess is that a material charge at the leaves of a 3-ply tree
  rewards lines that end just as a double attack appears, where the real outcome depends
  on moves we don't search.

- **Discovered and double check named (label only; 2026-12-02).** `candidates.discovered_check`:
  the move gives check and a piece other than the moved one is a checker: "discovered
  check by Rook h3"; moved piece checks too (or two others): "double check (...)". Castling
  excluded. The plain "check" reason stays (search code tests for it); `reason_text` drops
  it from displayed text when the named label is there. No search logic reads the label, so
  results are unchanged by construction (confirmed with the SEE parity run). Example:
  Lichess puzzle CCtkt, 1...Ke4+ "discovered check by Rook h3" 2.Rd3 Rxd3#.

- **Speed: same results, 1.9x faster (2026-12-02).** Profile of a middlegame search: SEE
  ~60% of time (finding the cheapest capture generated every legal move at each exchange
  step), then `best_reply`'s mate test on every reply, then the evaluation terms.
  Changes, each exact: SEE asks which pieces attack the square, cheapest first (ties to the
  higher square, python-chess's move order); `hanging` / `trapped` generate moves only to /
  from the one square; `features.gives_check_fast` reads direct checks from bitboards and
  falls back to python-chess for possible discovered checks, castling, en passant and
  promotions (81% of calls answered without playing the move; agrees with python-chess on
  91,910 moves); the pawn-file masks in `positional.py` are memoized; `king_shelter` uses
  bitboards. 2,000 puzzles: identical (every puzzle's top 5, scores and node count), 8.57 s
  -> 4.55 s per puzzle, cold run 29 -> 15.5 min. Tests 43 s -> 25 s. Tried and dropped: a
  cache of `evaluate_breakdown` by position (only 14% of evaluations repeat; 2.5% faster).
  Now ~55% of time is `best_reply` (one mate test and SEE per reply, for every candidate),
  ~30% the evaluation terms.

- **Sweep noise measured (2026-12-02): a 60-game sweep can't judge a change.** The
  committed engine (same moves as sweep 2 in every position) replayed the sweep
  (`data/played/sweep-20261202-replicate`): 27.5 / 60 (1320 17-1-2, 1600 6-2-12, 2000
  2-2-16) vs 31.5; 26 of 60 game results differ; mean loss 3.11 -> 3.40, inaccuracies
  108 -> 131, mistakes 36 -> 43, blunders 32 -> 34. Stockfish's limited levels are not
  deterministic, so games diverge from the first different Stockfish move. The
  double-attack verdict ("two sweeps worse": 30.0 / 3.45 and 26.5 / 3.76) and the king
  attack sweep (below) are within or near this noise; "worse in games" was not established.
- **King attack term (2026-12-02; under test).** `features.king_attack`: enemy pieces whose
  moves reach the king zone (king, neighbours, three squares two ranks ahead), weighted P 1,
  N/B 2, R 3, Q 5; danger = units squared, only with the attacker's queen and 2+ attackers;
  term `king_attack`. Evidence first: on 32,865 quiet fitting positions our error vs
  Stockfish grows with the danger difference (+6.6 win% for White when White's danger
  exceeds Black's by 100+, -7.5 the other way; baseline +1.4). In the misjudged blunders it
  is higher against us after the refutation in 18 of 60 (2 of 15 with no material loss).
  Fitted alone (`--only king_attack`): k = 0.98 (~1 cp per unit squared), held-out RMSE
  12.033 -> 12.003, accepted by rule 5. Puzzles 1722 -> 1722 (9 / 9); masters January
  4.2 -> 4.3, February 4.8 -> 5.1 (>= 20: 6.8% -> 8.2%). Sweep
  (`sweep-20261202-kattack`): 31.0 / 60 (1320 15-1-4, 1600 13-1-6, 2000 2-0-18), mean loss
  3.79, 130 / 38 / 40: not distinguishable from the replicate's noise.

- **Game-position benchmark (2026-12-02).** `bench_positions.py`: 1,000 positions sampled
  (seed 1) from the 11,475 distinct out-of-book positions where our engine moved in six
  sweeps (565 middlegame, 288 late middlegame, 147 endgame); our top move judged by
  Stockfish (1M nodes, shared cache), paired comparison by sign test. Deterministic: two
  engine versions differ only where their moves differ. Baseline, commit 06a944a: mean loss
  3.61 (middlegame 4.78, late 2.13, endgame 2.05), Stockfish's best 38.1%, 98 moves lose 10+,
  43 lose 20+, 26 lose 30+. **King attack on it: neutral.** Move changed in 92; better 26,
  worse 33 (z = -0.9); mean loss 3.61 -> 3.65.
  Removed from the evaluation; `features.king_attack` stays as a perception feature.
  **Double attack (checked version) re-judged on it:** move changed in 76; better 22, worse
  14 (z = +1.3, below the keep bar); mean loss 3.61 -> 3.46, middlegame 4.78 -> 4.49; moves
  losing 10+ / 20+ / 30+: 98 / 43 / 26 -> 92 / 41 / 23. Every measure points the same way,
  but not significant, and it doubles search time. Not in the evaluation (pending: a larger
  position set and a cheaper version; `docs/todo.md`).

- **Weights are not the bottleneck; the benchmark is sound (2026-12-02).** On the game
  positions, halving every positional weight (129 moves changed, 43 better / 36 worse, z =
  +0.8) and the textbook weights at scale 0.68 (254 changed, 74 / 75, z = -0.1) were neutral.
  Checks: a fresh process with the textbook weights reproduces the saved moves; Stockfish
  losses recomputed without the cache at 2M nodes agree within ~1 win%; the benchmark
  detects known-worse engines (depth 2: 58 / 107, z = -3.8, loss 3.61 -> 4.65;
  material-only evaluation: 114 / 188, z = -4.3, loss 5.35). Why neutral: half the changed
  moves swap two fine moves (both lose < 5), and the big losses don't depend on the weights
  (29 of 43 positions with loss >= 20 stay >= 20 with textbook weights; 14 fixed, 17 new).
  The fit's method is still questionable (it predicts Stockfish's score on quiet positions
  without decisive ones, not move choice), but changing it is not where the losses are.
- **Diagnosis of the 43 big losses (>= 20) on the game positions.** Stockfish's best move
  not generated in 26, but in 30 of 43 some searched root candidate loses < 10 (25: < 5):
  **a good move was searched and ranked below a losing one.** In 23 of those 30 our scores
  for the two moves differ by <= 5 win% (median 2.3) while Stockfish separates them by a
  median 32: the candidates come out nearly tied and the choice is close to arbitrary.
  Root scores are exact (each root move gets a full-window search), so this is not a bound
  artefact. Stockfish at the end of our expected line: agrees with our score in 12 (the
  line is wrong: the opponent's best reply is missing or misjudged in our tree), disagrees
  in 18 (the line's end position is misjudged). Lines are short (median 4 plies); no mate
  in 1 at any line end; the side to move has a check at 22 of 30. Depth 4 / 5 would fix 10
  / 11 of the 43. 13 of 43 had no good candidate (generation).

- **Big-loss report (`bigloss_report.py`) on the committed engine.** 43 positions: good
  move searched 30 (line wrong 13, end misjudged 17), no good candidate 13. A missed
  opponent reply (10+ win% better for them than our line's) in 26: 19 at the opponent's
  first reply (full generation), 7 at their second (forcing moves only). **16 of the 26
  were searched** (rank 1 in 7) but scored worse for the opponent than our line's reply:
  the misjudgement is deeper in those lines. 10 not searched: 6 never generated (quiet
  rook / queen moves: Rh1, Rg8, Qb3, Bc4, Ra7, Rb1), 4 beyond the reply width (ranks 7-10).

- **Over-scoring in the big losses: threats seen, then discounted.** In the 43 big losses
  our win% for the chosen move exceeds Stockfish's by a median 31; for the other candidates
  in the same positions, by 21. Of the 25 quiet refutations, after the refutation our
  engine names the same threat as Stockfish in 18 and marks it real in 23, finds a one-move
  answer, and the line ends there; the follow-up (a second attack on the queen, a rook
  joining, promotion) is beyond the horizon, and the leaf has no term for it. 10 of the 43
  chosen moves are queen moves, 6 of them pawn grabs (Qxh7, Qxh2, Qxb2, Qxe6...): the
  queen is trapped or hunted two or three quiet moves later. One leaf (exd3 Rb1) scores
  +470 cp from passed pawns (+242) with our king facing queen and rook (Stockfish 8%).
  Calibration on 300 random benchmark positions: our scores are compressed toward 50
  (positions Stockfish rates < 20%: ours median 40 vs 7; > 80%: 79 vs 93); ours minus
  Stockfish's for our move is +9.5 when the move is fine (loss < 5) and +26 when it loses
  10+. The engine picks the move it over-rates most.

- **Queen-raid extension (rejected, neutral).** Extend a line (shared EXTENSIONS budget)
  when either side's queen is in the enemy half with at most 2 squares (its own included)
  that no enemy piece attacks, so the hunter gets its next quiet move. Set A (the original
  1,000): 21 moves changed, 10 better / 4 worse, z = +1.6, mean loss 3.61 -> 3.44, losses
  >= 30 26 -> 21 (fixed Qxh7, Qxh2, Qxf6 / Qxb2 raids). Set B (a second, disjoint 1,000,
  `data/positions/game_positions_b.json`, seed 2): 18 changed, 3 better / 4 worse, z =
  -0.4, mean 3.55 -> 3.58; its worst change was a new queen-raid loss (...Rb7, 37).
  Pooled 13 / 8, z = +1.1. Removed. The extended line still ends with the queen one
  move from escape or capture, and the leaf has no term for a hunted queen.
  New tooling kept: `bench_positions.py build --exclude` (disjoint sets) and
  `run --set NAME=VALUE` (switch a search.py constant for an A/B run without editing).

- **Hunted-queen term (dropped by decision: a patch for one symptom).** `positional.hunted_queen`: per queen in the enemy half,
  3 - (squares, its own included, that no enemy piece attacks) when that is positive.
  Fitted alone (`fit_weights.py --only hunted_queen`): -94.5 cp mg / -47.2 eg per unit;
  held-out win% RMSE 12.033 -> 12.015, so the fit was adopted. Game positions, set A:
  27 changed, 13 better / 6 worse, z = +1.6, mean loss 3.61 -> 3.39 (fixed Qxh7, Qxh2,
  Qxf6, ...Qxf2 raids); set B: 24 changed, 12 / 2, z = +2.7, 3.55 -> 3.46. Pooled over
  2,000 positions 25 / 8, z = +3.0. Guards: puzzles 1,722 -> 1,723 (3 solved, 2 lost);
  master games (January, Stockfish) our loss 4.2 (was 4.4), >= 20 in 5.7% (unchanged).
  Not kept: it patches one symptom (queen raids). Set A alone is below 2, as was the search extension, but the
  evaluation term also holds on set B, where the extension didn't. Remaining set A
  regression: ...c4 in a near-tie (36), the same position the extension flipped.

- **Where our scores go wrong (300 random game positions, set A; Stockfish 1M nodes as
  truth, its win% converted back to cp).**
  - The win% squeeze is the conversion: EVAL_SCALE 0.5 halves our cp before the win%
    curve. At +5 pawns our cp matches Stockfish's (1112 vs 1082) but reads 89% vs 98%.
    It doesn't change move choice; it does halve every win% threshold (EQUAL_GAP 5 is ~10
    on Stockfish's scale, so more "several equal moves").
  - Line vs leaf: Stockfish at the end of our chosen line minus Stockfish at the root:
    median 0. Our static eval at the end of the line minus Stockfish's there: median
    +218 cp. The lines are fine; the evaluation of where they end is not.
  - Not selection: our eval minus Stockfish is about the same for the root position
    itself, quiet, no search (+285, n = 41), our chosen line's end (+228) and the other
    candidates' line ends (+234).
  - Not the weights: Stockfish fitted on material + all 22 term contributions at 1,990
    line ends leaves an intercept of -193 cp; the positional terms average -24 there.
  - Specific to our games: on 863 quiet Lichess positions (data/evals) the bias is 0
    (median), but mean |error| is 179 cp and the correlation with Stockfish 0.43.
  - Reading: the evaluation's error is large (about 2 pawns typical), and over a game
    the engine steers into the positions where that error is in its favour: our engine's
    positions are ~2 pawns worse than it thinks, at every phase (+221 / +203 / +138).
    Patching one symptom (queen raids: extension, hunted-queen term) can't fix that.

- **Stand-pat escapes (neutral; switched off, `search.STAND_PAT_ESCAPES`).** At the end of a
  line (quiescence depth 0), a side to move with a piece (N/B/R/Q) en prise may not stand
  pat at the static score: it gets the better of static - largest loss and the best quiet
  move of an en prise piece followed by quiescence. Motivated by 22.Qxh7? Rh8 23.Rd1+ Kc8,
  which stood pat with the queen skewered to Bh5 (68% -> 55% with escapes; our move became
  Qh6, still losing 38; Stockfish's Qf6 unchanged at 66%). Set A: 142 moves changed,
  49 better / 37 worse, z = +1.3, mean loss 3.61 -> 3.55; set B: 158 changed, 51 / 41,
  z = +1.0, 3.55 -> 3.58. ~1.4x slower. The worst regressions are near-ties where a line
  now ends pessimistically for the side to move: only moves of the attacked piece count
  as answers, so defending it, interposing or a counter-threat score as giving it up.

- **Candidate ranking fitted to Stockfish (no gain over our search).** A new yardstick:
  `rank_data.py` stores every root candidate of the game positions (sets A and B: 7,897 /
  7,909 candidates) with our score, our main line and Stockfish's win% (1M nodes);
  `rank_fit.py` fits a pairwise logistic model of named feature differences
  (`move_features.py`, 91 features: m_ = the move's relations (pieces attacked and their
  value, own pieces and pinned pieces defended, king-zone squares covered, safe squares,
  hangs / saves / threatens, allows mate, opponent's checks), a_ = evaluation terms right
  after the move, e_ = end of our line (material, terms, eval, what is en prise for the
  side not to move, trapped, king attack)) and tests on the other set. The features
  reproduce the Qf6 / Qxh7 analysis (Qf6: attacks 2 pieces worth 8.3, defends the pinned
  rook, 4 king squares, 4 safe squares; Qxh7: 1 piece, 0, 1).
  Results (test set; loss = Stockfish loss of the model's pick; z = sign test vs the
  search's pick, positions changed by > 2):

  | train -> test | search loss | search + features | features only | best candidate | near-pair agreement (search / +features) |
  |---|---|---|---|---|---|
  | A -> B | 3.59 | 3.75 (85 / 84, z +0.1) | 3.78 (z +0.1) | 1.30 | 86.8% / 87.7% |
  | B -> A | 3.65 | 3.39 (88 / 79, z +0.7) | 3.38 (z +0.8) | 1.02 | 86.8% / 86.8% |

  Near pairs: both moves within 15 win% of the best candidate, differing by >= 5 (3,300-3,600
  per set). Choosing only among the search's top 3: the same. Fitting on near pairs only:
  worse (z -3 on half of A). Groups alone: move features 78% near agreement, after-move
  terms 60%, end-of-line 86%. The largest fitted weights are material and eval at the end
  of the line, then hangs / allows mate / passed pawns. Reading: a linear model of these
  features orders candidates no better than our search already does; the search's errors
  are not a linear function of them. Where the loss is: positions where our pick loses
  20+ (4% of positions) give 37-40% of the total loss, 10-20 another 22-25%, 2-10 a third.
  Nonlinear ceiling check (gradient-boosted trees, scikit-learn, same 91 features plus
  our search win%; script not kept): pairwise trees (depth 6, candidates scored by summed
  win probability against the others) lift near-pair agreement 86.8% -> 88.4% on both
  sets, but the picks barely move: A -> B loss 3.59 -> 3.69 (76 better / 64 worse,
  z +1.0), B -> A 3.65 -> 3.30 (79 / 55, z +2.1). Depth 3: z +0.9 / +1.0. Pointwise trees
  (Stockfish win% relative to the position's mean): worse (z -2.1 to -0.5). Reading:
  combinations of these features hold a little more than the search uses (~1.5 points of
  near-pair agreement), not enough to change move choice reliably. The gap to the best
  candidate (3.6 vs 1.0-1.3) is mostly not in static features of the move or of the line's
  end: it is in what the line itself gets wrong (calculation).

- **Deepening the critical candidates (neutral; switched off, `search.DEEPEN`).** After a
  comparison with a coaching account of candidate moves (list, prune, calculate the critical
  candidate deeply, blunder-check): after the normal depth-3 search, the top 3 candidates
  within 10 win% of the best are searched again and ranked among themselves, ahead of the
  rest. Set A (vs the current engine, 3.61):
  - V1, depth +2 (5): 349 moves changed, 96 better / 96 worse, z 0.0, loss 3.69. ~3x slower.
  - V2, same depth, full generation one ply further (plies 1-3) and 8 replies instead of 5
    (a wider blunder-check): 35 changed, 13 / 9, z +0.9, loss 3.56.
  - V3, both: 367 changed, 99 / 92, z +0.5, loss 3.63.
  Not run on set B (noise on A). Reading: deeper or wider calculation of the close
  candidates changes a third of the moves and fixes as many as it breaks; the deeper
  lines end in positions the evaluation misjudges as much as the shallow ones. With the
  fitting result above, neither the features (as a fitted ranking) nor more calculation
  closes the gap.

- **Where a wrong score comes from (diagnosis).** 294 of the 2,000 game positions (sets A + B)
  have our pick >= 5 win% worse than the best candidate on our own list (Stockfish). There
  we over-prefer our pick by 16.6 win% on average. Split with Stockfish at the end of each
  line: end of line misjudged (ours - Stockfish at the line's end) 6.6; line not best play
  (Stockfish at line end - Stockfish for the move) 10.0; in the 74 worst (>= 20) 6.2 vs
  25.2. Of 89 picks whose line is >= 10 too optimistic: Stockfish's best reply was searched
  but scored lower than the reply we expected in 40; same first reply, error later in 19;
  generated but outside the 5 replies searched (rank 6-12) in 16; not generated in 14.
  Reading: the tree is asymmetric. A depth-3 line gives us two quiet moves (candidate,
  answer at ply 2) and the opponent one (ply 1); ply 3 is captures only. A refutation whose
  point is a second quiet move (a quiet check, a follow-up threat) is cut off.
  Data: data/cache/split_error.json, split_error2.json.

- **Symmetric tree: depth 4, full generation at plies 1-3 (neutral).** `--depth 4 --set
  FULL_PLIES=3`: each side gets two quiet moves, then captures until quiet. ~4x the time
  (12 min for set A, warm caches). Set A: 258 moves changed, 71 better / 62 worse,
  z +0.8, loss 3.61 -> 3.48 (middlegame 4.78 -> 4.55, 47 / 46; late middlegame 2.13 ->
  1.99, 17 / 11; endgame 2.05 -> 2.31, 7 / 5). On the 151 set-A positions from the
  diagnosis above it gains 51 / 5 (loss 15.5 -> 11.5), but those were selected because the
  old pick was bad, so any change gains there; the fair test is the whole set. Worst new
  loss: a king move in a pawn race (e7f8, 71), a line ending with us to move and standing
  pat. Set B: 254 changed, 72 / 65, z +0.6, loss 3.55 -> 3.38 (-0.18). Combined
  2,000 positions (test fixed before B was run): 143 / 127, z +1.0, mean loss -0.15.
  Neutral; candidate for keeping for explanations (lines then give both sides two quiet
  moves), pending a decision.

## 4. Testing infrastructure details

- **Fast testing loop:**
  - `make test` skips tests marked `slow` (full puzzle searches): ~22 s; `make test-all` runs all (~1 min).
  - **Rule for keeping a change** (avoid overfitting the 2,000 puzzles by choosing among variants on them): the paired comparison on the 2,000 must pass the sign test, z = (solved − lost) / √(solved + lost) ≥ 2 (`--compare` prints it and marks smaller values "noise"), and then hold on the **held-out puzzles** 2,001–4,000 (`make bench-heldout`, `bench_search.py --offset 2000`). Look at the held-out set only after a change is accepted, never to choose between variants. Neutral changes are kept only when explanations need them, and CLAUDE.md says so. Masters (Stockfish) are a regression guard before commits.
  - **Held-out baseline** (current engine): puzzles 2,001–4,000 top-1/3/5 85.8% / 92.7% / 94.5% vs 86.1% / 93.3% / 95.8% on the first 2,000 (endgame 83.0% vs 82.3%, other 88.7% vs 89.9%). Within noise at top-1: no sign the decisions so far overfit the first 2,000.
  - **Opening slice** of the master benchmark: `bench_games.py` / `bench_stockfish.py --plies 0-23` (moves 1–12; default 16–80, moves 9–40). Positions record their opening name and whether the position itself is named.
  - `make bench-dev` runs the first 500 puzzles and saves per-puzzle results; `make bench-dev COMPARE=1` compares with the previous run and lists puzzles newly solved / lost (paired comparison: small changes are visible without the noise of two independent samples). `bench_search.py --save/--compare` does the same for any set. Run the full 2,000 before keeping a change.
  - **Caches** (`data/cache/`, git-ignored): `gencache.py` caches `generate()` per position on disk (90% of search time), keyed by a hash of every file it depends on (`candidates.py`, `features.py`, `positional.py`, `structures.py`, `fitted_weights.json`) and the generator's tuning constants, so editing those starts a fresh cache. On by default in the benchmarks (`--no-cache` to disable); off in normal use. 2,000 puzzles: 1,050 s cold → 104 s warm, identical results. Don't monkeypatch generator internals with the cache on (runtime overrides aren't in the key). `bench_stockfish.py` caches Stockfish results per (engine, nodes, FEN, move), clearing the hash before each analysis: reruns only analyse our changed moves (30 positions: 53 s → 2.5 s) and are reproducible (the earlier ~2-point run-to-run noise came from hash carried between positions).
  - **PyPy** (`brew install pypy3`, `make env-pypy`, then `PY=.venv-pypy/bin/python` on any target): same results; 2.1× faster in one process, but only 1.2× with 10 workers (2,000 uncached puzzles: 879 s vs 1,050 s; 4 of the 10 cores are performance cores, and each worker warms its own JIT). Optional.
- `make test` runs the tests; `make puzzles` downloads a puzzle sample; `make bench` runs the hanging-piece benchmark; `make bench-candidates` runs the candidate benchmark (5,000 puzzles, ~2.5 min); `make bench-search` runs the search benchmark (2,000 puzzles on 10 processes, ~10 min); `make bench-explain` runs the explanation benchmark (1,000 puzzles, ~5 min). `make evals` / `make games` download the Stockfish-evaluation sample and the game sample; `make fit` refits the positional weights; `make bench-games` runs the strong-games benchmark (600 positions, ~10 min); `make bench-structures` validates the pawn-structure classifier (~10 s). **Reference game benchmarks:** `make broadcast` downloads classical master games (8 MB); `make bench-masters` (move match, ~4 min) and `make bench-stockfish` (Stockfish loss, ~20 min, needs `stockfish` on PATH) run on them. `make bench-games` / `make bench-stockfish-blitz` use the older Lichess blitz sample.
