# Named chess concepts: what the engine knows

Which human chess concepts (terms of art) the engine computes and names, and which it
doesn't. **Have** = a feature, evaluation term or candidate reason; **partly** = the
underlying fact is computed but the idea isn't named, or only a special case is;
**missing** = neither.

Two different uses, judged differently:
- **Label** (explanation only: a candidate reason or feature report, no score change). Kept
  when it makes explanations clearer (CLAUDE.md keep rule, point 4).
- **Evaluation** (changes scores or move order). Must pass the keep rule: paired puzzle test
  z >= 2, held-out puzzles, masters January / February, and now games.

"Puzzles" = our top-1 on the first 2,000 puzzles by Lichess theme (run `tord_2000`,
overall 86.1%). Themes are tagged by Lichess; a puzzle can have several. Lower-rated
themes are easier, so compare with the theme's mean rating in mind.

## Tactics (alarm features)

| concept | status | puzzles (n, mean rating) |
|---|---|---|
| Check, mate, capture, promotion, stalemate | have | |
| Mate-in-1 threat (the waiting side's) | have | |
| Hanging / loose / en prise piece | have | hangingPiece 100% (70, 1407) |
| Trapped piece | have (label: `features.trapped`) | trappedPiece 92.3% (13, 1642) |
| Threat (opponent's best move if we passed) | have (`search.find_threat`) | |
| Fork / double attack | partly: evaluation term under test (`double_attack`); a move that *creates* a fork isn't named | fork 91.5% (260, 1404) |
| Pin (absolute: to the king; relative: to a bigger piece) | partly: pinned pieces marked in the attack map, not a reason or term | pin 82.8% (116, 1767) |
| Skewer | missing | skewer 92.0% (50, 1394) |
| Discovered attack | missing | discoveredAttack 94.0% (84, 1564) |
| Discovered check | have (label: "discovered check by Rook h3") | discoveredCheck 86.7% (30, 1825) |
| Double check | have (label: "double check (Knight f6 and Rook e1)") | doubleCheck 90.9% (11, 1885) |
| Overloaded defender | missing | |
| Removing / capturing the defender, undermining | missing | capturingDefender 100% (4) |
| Deflection | missing | deflection 84.8% (79, 1668) |
| Decoy (attraction) | missing | attraction 83.6% (61, 1764) |
| Interference | missing | interference 85.7% (7, 1921) |
| Clearance | missing | clearance 75.0% (32, 1708) |
| Intermezzo (zwischenzug) | missing (found by search, not named) | intermezzo 72.7% (22, 1900) |
| Desperado | missing | |
| X-ray, battery (queen + bishop, doubled rooks) | missing | xRayAttack 100% (3) |
| Back-rank weakness (before it is a mate-in-1) | missing | backRankMate 100% (67, 819) |
| Exposed king, pawn storm | partly: king shelter, open files, king-zone attacks | exposedKing 80.3% (66, 1825); kingsideAttack 93.5% (169) |
| Perpetual check | partly: repetition scored as a draw, not named | |
| Sacrifice | missing (found by search, not named) | sacrifice 75.8% (153, 1734) |
| Mating patterns (smothered, Arabian, Boden, Anastasia, ...) | missing as names | all 100% (mate puzzles 100%) |
| Greek gift (Bxh7+), windmill | missing | |

## Strategy (lasting features)

| concept | status | puzzles |
|---|---|---|
| Passed, isolated, doubled pawns; central pawns | have | |
| Bishop pair, bad bishop | have | |
| Open / half-open files, rook on the 7th | have | |
| Knight outposts | have | |
| Development, king stuck in the centre | have | |
| King shelter (pawn shield, open files, king-zone attacks) | have | |
| 15 named pawn structures with plans (IQP, Carlsbad, Maroczy, hanging pawns, ...) | have (`rust-engine/src/structures.rs`) | |
| Backward pawn | missing | |
| Pawn islands; protected and connected passers | missing | advancedPawn 65.0% (117, 1682) |
| Weak squares / holes, colour complexes | partly: knight outposts only | |
| Pawn majority; minority attack | partly: minority attack as a Carlsbad plan | |
| Space advantage | missing | |
| Pawn storm (opposite-side castling), weakened fianchetto | missing | |
| Opposite-coloured bishops | missing | |
| Connected / doubled rooks; rook behind a passed pawn (Tarrasch) | missing | |
| Blockade (a piece in front of a passer); good knight vs bad bishop | partly: bad bishop only | |
| Prophylaxis | missing (hard to define exactly) | defensiveMove 70.2% (94, 1951); quietMove 45.7% (81, 2059) |
| Initiative, exchange sacrifice | missing (hard to define exactly) | |

## Endgames

| concept | status | puzzles |
|---|---|---|
| Rule of the square, king race to passers, king activity | have | |
| Material lead counts more as pieces come off | have | |
| Opposition, key squares, triangulation | missing | pawnEndgame 54.1% (61, 1801) |
| Zugzwang | missing | zugzwang 40.0% (15, 1861) |
| Outside passed pawn | missing | |
| Wrong-coloured bishop with a rook pawn | missing | bishopEndgame 34.6% (26, 1887) |
| Knight endings (knight vs passers, a knight's distance) | missing | knightEndgame 42.9% (21, 1877) |
| Lucena / Philidor rook endings, fortress | missing | rookEndgame 83.5% (115, 1439) |

## What the puzzle themes say

- The search already **finds** most tactics when they are there: fork, skewer,
  discovered attack, pin, deflection all score near the 86% average. Naming them is
  mainly for explanations, unless it helps *perceive the opponent's* tactic (the game
  blunders: the refutation was searched but the position after it misjudged).
- The weak themes are **quiet and endgame judgement**: zugzwang 40%, bishop and knight
  endings 35-43%, quiet moves 46%, pawn endings 54%, defensive moves 70%, intermezzo 73%
  (all above-average ratings). These match CLAUDE.md's weaknesses 1 and 2.

## How to judge whether a concept is worth evaluating

Cheap evidence before building anything (in this order):
1. **Frequency where we fail.** Detect the concept in the positions after the refutation of
   our game blunders (`make blunder-report`; the 62 "searched but misjudged" cases) and in
   the failed puzzles of the weak themes. A concept absent from our failures can't fix them.
2. **Does it explain our evaluation's error?** Add it as a candidate term and fit only it
   (`fit_weights.py --only TERM`): does the held-out fit to Stockfish improve, and is the
   fitted weight sensible? (Quiet positions only; tactical terms need the search.)
3. Only then the keep rule (puzzles z >= 2, held-out, masters, games).
