"""
Explanation benchmark on Lichess puzzles.

Explanations have no ground truth, so we test three checkable properties:

1. Faithfulness: each candidate's main line ends in a position whose scored
   features (mate, material) equal the search score, term by term and by
   family. If this fails, the explanation describes something other than
   what the search decided on.
2. Theme agreement: when search finds the solution, does the explanation's
   main reason ("achieves") match the puzzle's Lichess theme? Mate themes
   should give "checkmate"; material-winning themes should give material gain.
3. Tie-breaking: among candidates tied on search score, does the (unscored)
   context score pick the solution more often than chance? If so, those
   features belong in the evaluation.

Usage:
    python bench_explain.py data/puzzles_sample.csv --limit 1000 --jobs 10
"""

import argparse
import ast
import time
from collections import Counter, defaultdict
from multiprocessing import Pool

import rust_client
from bench_puzzles import iter_puzzles, open_puzzles, puzzle_position
from rust_client import DEFAULT_DEPTH, DEFAULT_EVAL, EVALS, MATE, gives_mate, is_mate_score

MATE_THEMES = {"mate", "mateIn1", "mateIn2", "mateIn3", "mateIn4", "mateIn5", "smotheredMate",
               "backRankMate", "anastasiaMate", "arabianMate", "bodenMate", "doubleBishopMate",
               "dovetailMate", "hookMate", "killBoxMate", "vukovicMate"}
MATERIAL_THEMES = {"hangingPiece", "fork", "pin", "skewer", "discoveredAttack", "trappedPiece",
                   "capturingDefender", "xRayAttack", "doubleCheck"}
MAX_REASONS = 3                 # families of scored differences cited, as the engine's explanations
NOT_POSITIONAL = {"material", None}     # None: a mate, a draw, a piece given up


def context_score(features):
    """Weighted sum of the unscored context features (higher = better for the side to move):
    each context entry's value times its impact per unit, as the engine weighs them."""
    return sum(c["impact"] * c["value"] for c in features["context"])


def theme_family(themes):
    t = set(themes)
    if t & MATE_THEMES:
        return "mate"
    if t & MATERIAL_THEMES:
        return "material"
    return "other"


def _scored(features):
    """{term: cp} of a line's scored features, without tempo (never cited)."""
    return {t["term"]: t["cp"] for t in features["scored"] if t["term"] != "tempo"}


def _families(features):
    """{family: cp} of a line's scored features, without tempo."""
    return {f["family"]: f["cp"] for f in features["families"] if f["family"] != "tempo"}


def is_faithful(row, features):
    """Do the named terms at a ranked move's line end (its features) add up to its score?"""
    if is_mate_score(row["score"]):
        mate = _scored(features).get("mate")
        return mate is not None and (mate > 0) == (row["score"] > 0)
    # An unproven mate (the line ends in mate, not every defense checked) is scored below
    # the mate range and named as a mate feature with that score.
    return features["total"] == row["score"] == sum(g["cp"] for g in features["families"])


def achievement(best, start):
    """What the best line's end achieves over the start position, in one word: checkmate,
    draw, material gain, positional, context only, or nothing. As the explanations' salience:
    a mate or draw alone; else the MAX_REASONS largest differences by family; context only on
    a scored tie."""
    named = _scored(best)
    if named.get("mate", 0) > 0:
        return "checkmate"
    if "draw" in named:
        return "draw"
    b, s = _families(best), _families(start)
    diffs = sorted(((k, b.get(k, 0) - s.get(k, 0)) for k in set(b) | set(s)), key=lambda kd: -abs(kd[1]))
    top = [(k, d) for k, d in diffs if d][:MAX_REASONS]
    if any(k == "material" and d > 0 for k, d in top):
        return "material gain"
    if any(k not in NOT_POSITIONAL and d > 0 for k, d in top):
        return "positional"
    if not top and any(a["value"] != c["value"] for a, c in zip(best["context"], start["context"])):
        return "context only"
    return "nothing"


def score_puzzle(row, depth=DEFAULT_DEPTH, eval=DEFAULT_EVAL, switches=None):
    board, solution = puzzle_position(row)
    first = solution[0]
    m1 = gives_mate(board, first)
    a = rust_client.analyze_board(board, depth=depth, eval=eval, explain=True, set=switches or {})
    x = a["explanation"]
    ranked, lines = a["ranked"], [line["features"] for line in x["lines"]]

    # 1. Faithfulness, per line.
    faithful = unfaithful = 0
    examples = []
    for m, f in zip(ranked, lines):
        ok = is_faithful(m, f)
        if ok:
            faithful += 1
        else:
            unfaithful += 1
            examples.append((m["move"], m["score"], _scored(f).get("mate"), f["total"], " ".join(m["pv"])))

    # Where is the solution?
    if m1:
        sol_idx = next((i for i, m in enumerate(ranked) if m["score"] >= MATE - 1), None)
    else:
        sol_idx = next((i for i, m in enumerate(ranked) if m["uci"] == first.uci()), None)

    # 2. Theme agreement (only when search's top move is the solution).
    family = theme_family(row["Themes"].split())
    reason = achievement(lines[0], x["start"]) if sol_idx == 0 else None

    # 3. Tie-breaking among moves tied with the solution on search score.
    tie = None
    if sol_idx is not None and not is_mate_score(ranked[sol_idx]["score"]):
        group = [i for i, m in enumerate(ranked) if m["score"] == ranked[sol_idx]["score"]]
        if len(group) > 1:
            ctx = {i: context_score(lines[i]) for i in group}
            best_ctx = max(ctx.values())
            winners = [i for i in group if ctx[i] == best_ctx]
            tie = {
                "size": len(group),
                "solution_wins": sol_idx in winners and len(winners) == 1,
                "solution_shares": sol_idx in winners and len(winners) > 1,
                "n_winners": len(winners),
            }

    return {
        "id": row["PuzzleId"], "family": family, "sol_idx": sol_idx, "reason": reason,
        "faithful": faithful, "unfaithful": unfaithful, "unfaithful_examples": examples[:2],
        "tie": tie, "fen": board.fen(), "solution": board.san(first),
    }


def summarize(results):
    lines_total = sum(r["faithful"] + r["unfaithful"] for r in results)
    agree = defaultdict(Counter)
    for r in results:
        if r["reason"]:
            agree[r["family"]][r["reason"]] += 1
    ties = [r["tie"] for r in results if r["tie"]]
    chance = sum(1 / t["size"] for t in ties) / len(ties) if ties else 0.0
    return {
        "puzzles": len(results),
        "lines": lines_total,
        "faithful": sum(r["faithful"] for r in results),
        "agree": {fam: dict(c) for fam, c in agree.items()},
        "ties": len(ties),
        "tie_solution_wins": sum(t["solution_wins"] for t in ties),
        "tie_solution_shares": sum(t["solution_shares"] for t in ties),
        "tie_chance": chance,
        "unfaithful_examples": [(r["id"], ex) for r in results for ex in r["unfaithful_examples"]][:5],
    }


def format_summary(s):
    lines = [f"Puzzles: {s['puzzles']}",
             "",
             f"1. Faithfulness: {s['faithful']}/{s['lines']} main lines "
             f"({s['faithful'] / s['lines']:.1%}) end in a position whose scored features add up to the search score."]
    for pid, (mv, score, mate, mat, pv) in s["unfaithful_examples"]:
        lines.append(f"     {pid}: {mv} score {score}, end mate={mate} scored total={mat}; line {pv}")
    lines += ["", "2. Theme agreement (puzzles where search's top move is the solution):"]
    for fam in ("mate", "material", "other"):
        c = s["agree"].get(fam, {})
        n = sum(c.values())
        if not n:
            continue
        parts = ", ".join(f"{k} {v} ({v / n:.0%})" for k, v in sorted(c.items(), key=lambda kv: -kv[1]))
        lines.append(f"   {fam:<9} themes (n={n}): {parts}")
    t = s["ties"]
    if t:
        lines += ["", f"3. Tie-breaking: {t} puzzles where the solution ties with other candidates on score.",
                  f"   Context score picks the solution alone: {s['tie_solution_wins']} ({s['tie_solution_wins'] / t:.1%}); "
                  f"shares the top: {s['tie_solution_shares']}; chance level {s['tie_chance']:.1%}."]
    return "\n".join(lines)


def _score(args):
    row, depth, eval, switches = args
    return score_puzzle(row, depth, eval, switches)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--theme", default=None)
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--depth", type=int, default=DEFAULT_DEPTH)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--eval", choices=EVALS, default=DEFAULT_EVAL)
    ap.add_argument("--save", help="write the per-puzzle results as JSON")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="switch a search setting by name (a Python literal), e.g. ALPHABETA=True")
    args = ap.parse_args(argv)
    rust_client.check_binary()
    t0 = time.time()
    with open_puzzles(args.path) as f:
        rows = list(iter_puzzles(f, args.theme, args.limit))
    switches = {k: ast.literal_eval(v) for k, v in (x.split("=", 1) for x in args.set)}
    work = [(row, args.depth, args.eval, switches) for row in rows]
    if args.jobs > 1:
        with Pool(args.jobs) as pool:
            results = pool.map(_score, work, chunksize=8)
    else:
        results = [_score(w) for w in work]
    print(f"({time.time() - t0:.0f}s wall, depth {args.depth}, eval {args.eval})")
    if args.save:
        import json
        with open(args.save, "w") as f:
            json.dump(results, f)
    print(format_summary(summarize(results)))


if __name__ == "__main__":
    main()
