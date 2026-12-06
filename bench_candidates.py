"""
Candidate-generator benchmark on Lichess puzzles.

Is the solver's first move among the top-k candidates? A miss is either
"not generated" (no reason fired for that move) or "ranked out" (generated but
below k), which point to different fixes: new reasons vs. better ranking/search.

If the solution mates in one, any mating candidate counts (Lichess accepts any
mate-in-1 as correct).

Usage:
    python bench_candidates.py data/puzzles_sample.csv --limit 5000
    python bench_candidates.py data/puzzles_sample.csv --theme fork --show-misses 10
"""

import argparse
import time
from collections import Counter, defaultdict

import rust_client
from bench_puzzles import iter_puzzles, open_puzzles, puzzle_position, rating_band
from rust_client import MATE, gives_mate

KS = (1, 3, 5)
DEFAULT_K = 5


def score_puzzle(row, positional=True):
    board, solution = puzzle_position(row)
    first = solution[0]
    ranked = rust_client.candidates(board, positional=positional)
    if gives_mate(board, first):
        rank = next((i for i, c in enumerate(ranked) if c["score"] >= MATE), None)
    else:
        rank = next((i for i, c in enumerate(ranked) if c["uci"] == first.uci()), None)
    return {
        "id": row["PuzzleId"],
        "rating": int(row["Rating"]),
        "themes": row["Themes"].split(),
        "fen": board.fen(),
        "solution": board.san(first),
        "rank": rank,                      # 0-based, None = not generated
        "generated": len(ranked),
        "legal": board.legal_moves.count(),
        "top": [(c["move"], c["score"]) for c in ranked[:DEFAULT_K]],
        "solution_reasons": ranked[rank]["reasons"] if rank is not None else [],
    }


def _rates(rs):
    n = len(rs)
    if not n:
        return {"n": 0, "generated": 0.0, **{f"top{k}": 0.0 for k in KS}, "mean_generated": 0.0}
    return {
        "n": n,
        **{f"top{k}": sum(r["rank"] is not None and r["rank"] < k for r in rs) / n for k in KS},
        "generated": sum(r["rank"] is not None for r in rs) / n,
        "mean_generated": sum(r["generated"] for r in rs) / n,
    }


def summarize(results, n_themes=15):
    bands, themes = defaultdict(list), defaultdict(list)
    for r in results:
        bands[rating_band(r["rating"])].append(r)
        for t in r["themes"]:
            themes[t].append(r)
    top_themes = sorted(themes, key=lambda t: -len(themes[t]))[:n_themes]
    # Which reason got the solution generated (first reason listed).
    reason_kinds = Counter()
    for r in results:
        if r["solution_reasons"]:
            reason_kinds[r["solution_reasons"][0].split()[0]] += 1
    return {
        "overall": _rates(results),
        "not_generated": sum(r["rank"] is None for r in results),
        "ranked_out": sum(r["rank"] is not None and r["rank"] >= DEFAULT_K for r in results),
        "by_rating": {b: _rates(rs) for b, rs in sorted(bands.items(), key=lambda kv: int(kv[0].split("-")[0]))},
        "by_theme": {t: _rates(themes[t]) for t in top_themes},
        "solution_reason": reason_kinds,
    }


def _row(label, r):
    return (f"  {label:<18} {r['n']:>6}  {r['top1']:6.1%} {r['top3']:6.1%} {r['top5']:6.1%}"
            f"   {r['generated']:6.1%}   {r['mean_generated']:5.1f}")


def format_summary(s):
    o = s["overall"]
    head = f"  {'':<18} {'n':>6}  {'top1':>6} {'top3':>6} {'top5':>6}   {'gen':>6}   {'#cand':>5}"
    lines = [f"Puzzles: {o['n']}",
             f"Misses at top-{DEFAULT_K}: {s['not_generated']} not generated, {s['ranked_out']} ranked out",
             "", head, _row("all", o), "", "By rating:"]
    lines += [_row(b, r) for b, r in s["by_rating"].items()]
    lines += ["", "By theme (most common):"]
    lines += [_row(t, r) for t, r in s["by_theme"].items()]
    if s["solution_reason"]:
        lines += ["", "First reason the solution was generated:"]
        lines += [f"  {k:<10} {v}" for k, v in s["solution_reason"].most_common()]
    return "\n".join(lines)


def format_miss(r):
    where = "not generated" if r["rank"] is None else f"rank {r['rank'] + 1}"
    return (f"  {r['id']} (rating {r['rating']}; {' '.join(r['themes'])}): solution {r['solution']} {where}\n"
            f"    top: {', '.join(f'{m} ({s:+d})' for m, s in r['top'])}\n"
            f"    https://lichess.org/training/{r['id']}\n    {r['fen']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="Lichess puzzle CSV (.csv or .csv.zst)")
    ap.add_argument("--theme", default=None, help="only puzzles with this theme (default: all)")
    ap.add_argument("--limit", type=int, default=5000)
    ap.add_argument("--show-misses", type=int, default=0, metavar="N")
    ap.add_argument("--miss-kind", choices=("any", "not-generated", "ranked-out"), default="any")
    args = ap.parse_args(argv)

    t0 = time.time()
    with open_puzzles(args.path) as f:
        results = [score_puzzle(row) for row in iter_puzzles(f, args.theme, args.limit)]
    print(format_summary(summarize(results)))
    print(f"\n({time.time() - t0:.1f}s)")

    def is_miss(r):
        if args.miss_kind == "not-generated":
            return r["rank"] is None
        if args.miss_kind == "ranked-out":
            return r["rank"] is not None and r["rank"] >= DEFAULT_K
        return r["rank"] is None or r["rank"] >= DEFAULT_K

    misses = [r for r in results if is_miss(r)]
    if args.show_misses and misses:
        print(f"\nFirst {min(args.show_misses, len(misses))} misses ({args.miss_kind}):")
        for r in misses[:args.show_misses]:
            print(format_miss(r))


if __name__ == "__main__":
    main()
