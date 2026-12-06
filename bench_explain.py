"""
Explanation benchmark on Lichess puzzles.

Explanations have no ground truth, so we test three checkable properties:

1. Faithfulness: each candidate's main line ends in a position whose scored
   features (mate, material) equal the search score. If this fails, the
   explanation describes something other than what the search decided on.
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
import time
from collections import Counter, defaultdict
from multiprocessing import Pool

from bench_puzzles import iter_puzzles, open_puzzles, puzzle_position
from candidates import MATE
import engine
from explain import DRAWS, SPECS, compare, explain, scored_total, select
from features import gives_mate
from search import DEFAULT_DEPTH, DEFAULT_EVAL, is_mate_score

MATE_THEMES = {"mate", "mateIn1", "mateIn2", "mateIn3", "mateIn4", "mateIn5", "smotheredMate",
               "backRankMate", "anastasiaMate", "arabianMate", "bodenMate", "doubleBishopMate",
               "dovetailMate", "hookMate", "killBoxMate", "vukovicMate"}
MATERIAL_THEMES = {"hangingPiece", "fork", "pin", "skewer", "discoveredAttack", "trappedPiece",
                   "capturingDefender", "xRayAttack", "doubleCheck"}


def context_score(features, eval=DEFAULT_EVAL):
    """Weighted sum of the unscored context features (higher = better for the side to move)."""
    return sum(sign * weight * features[name]
               for name, kind, weight, sign, _ in SPECS[eval] if kind == "context")


def theme_family(themes):
    t = set(themes)
    if t & MATE_THEMES:
        return "mate"
    if t & MATERIAL_THEMES:
        return "material"
    return "other"


_DRAW_KEY = {text: key for key, text in DRAWS.items()}


def _flat(features, eval):
    """A Rust line's features ({"scored": [{term, cp}], "context": [{key, value}]}) as
    explain.end_features() names them, so compare / select / scored_total apply."""
    f = {name: 0 for name, *_ in SPECS[eval]}
    for t in features["scored"]:
        if t["term"] == "mate":
            f["mate"] = 1 if t["cp"] > 0 else -1
        elif t["term"] == "draw":
            f["draw"] = _DRAW_KEY[t["label"]]
        elif t["term"] in ("material", "en_prise_end"):
            f[t["term"]] = t["cp"]
        else:
            f[f"term:{t['term']}"] = t["cp"]
    for c in features["context"]:
        f[c["key"]] = c["value"]
    return f


def rust_explain(board, depth, eval):
    """explain()'s dict (analysis, lines with features, achieves) from the Rust engine."""
    import rust_client
    a = rust_client.analyze_board(board, depth=depth, eval=eval, explain=True)
    x = a.pop("explanation")
    start = _flat(x["start"], eval)
    lines = [{"move": m["move"], "score": m["score"], "win": m["win"], "pv": m["pv"],
              "features": _flat(line["features"], eval)} for m, line in zip(a["ranked"], x["lines"])]
    achieves = compare(lines[0]["features"], start, board.turn, eval) if lines else None
    return {"analysis": a, "start": start, "lines": lines, "achieves": achieves}


def score_puzzle(row, depth=DEFAULT_DEPTH, eval=DEFAULT_EVAL):
    board, solution = puzzle_position(row)
    first = solution[0]
    m1 = gives_mate(board, first)
    e = rust_explain(board, depth, eval) if engine.rust() else explain(board, depth=depth, eval=eval)
    ranked = e["analysis"]["ranked"]
    lines = e["lines"]

    # 1. Faithfulness, per line.
    faithful = unfaithful = 0
    examples = []
    for m, l in zip(ranked, lines):
        f = l["features"]
        if is_mate_score(m["score"]):
            ok = f["mate"] == (1 if m["score"] > 0 else -1)
        else:
            ok = f["mate"] == 0 and scored_total(f) == m["score"]
        if ok:
            faithful += 1
        else:
            unfaithful += 1
            examples.append((m["move"], m["score"], f["mate"], scored_total(f), " ".join(m["pv"])))

    # Where is the solution?
    if m1:
        sol_idx = next((i for i, m in enumerate(ranked) if m["score"] >= MATE - 1), None)
    else:
        sol_idx = next((i for i, m in enumerate(ranked) if m["uci"] == first.uci()), None)

    # 2. Theme agreement (only when search's top move is the solution).
    family = theme_family(row["Themes"].split())
    reason = None
    if sol_idx == 0 and e["achieves"] is not None:
        scored, context = select(e["achieves"])
        names = {d["feature"]: d for d in scored}
        if "mate" in names and names["mate"]["a"] == 1:
            reason = "checkmate"
        elif "material" in names and names["material"]["delta"] > 0:
            reason = "material gain"
        elif any(n.startswith("term:") and d["impact"] > 0 for n, d in names.items()):
            reason = "positional"
        elif context:
            reason = "context only"
        else:
            reason = "nothing"

    # 3. Tie-breaking among moves tied with the solution on search score.
    tie = None
    if sol_idx is not None and not is_mate_score(ranked[sol_idx]["score"]):
        group = [i for i, m in enumerate(ranked) if m["score"] == ranked[sol_idx]["score"]]
        if len(group) > 1:
            ctx = {i: context_score(lines[i]["features"], eval) for i in group}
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
    row, depth, eval = args
    return score_puzzle(row, depth, eval)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--theme", default=None)
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--depth", type=int, default=DEFAULT_DEPTH)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--eval", choices=list(SPECS), default=DEFAULT_EVAL)
    ap.add_argument("--no-cache", action="store_true",
                    help="don't cache generate() results on disk (gencache.py)")
    ap.add_argument("--rust", action="store_true", help="the Rust engine's explanations (engine.py)")
    ap.add_argument("--save", help="write the per-puzzle results as JSON")
    args = ap.parse_args(argv)
    if args.rust:
        engine.use_rust()
    if not args.no_cache:
        import gencache
        gencache.enable()
    t0 = time.time()
    with open_puzzles(args.path) as f:
        rows = list(iter_puzzles(f, args.theme, args.limit))
    work = [(row, args.depth, args.eval) for row in rows]
    if args.jobs > 1:
        with Pool(args.jobs) as pool:
            results = pool.map(_score, work, chunksize=8)
    else:
        results = [_score(w) for w in work]
    print(f"({time.time() - t0:.0f}s wall, depth {args.depth}, eval {args.eval}, {engine.name()})")
    if args.save:
        import json
        with open(args.save, "w") as f:
            json.dump(results, f)
    print(format_summary(summarize(results)))


if __name__ == "__main__":
    main()
