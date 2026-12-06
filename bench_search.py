"""
Search benchmark on Lichess puzzles: does searching the candidates rank the
solution higher than the candidate generator alone?

For each puzzle, records the solution's rank before search (candidates.py order)
and after search (search.py), plus the stability check and classification, so
we can see whether "stable" / "only move" verdicts are actually more reliable.

Usage:
    python bench_search.py data/puzzles_sample.csv --limit 2000 --jobs 8
"""

import argparse
import json
import time
from collections import defaultdict
import ast
from multiprocessing import Pool

import chess

import gencache
import rust_client
from bench_puzzles import iter_puzzles, open_puzzles, puzzle_position, rating_band
from candidates import MATE
from features import gives_mate
from search import DEFAULT_DEPTH, DEFAULT_EVAL, EVALS, analyze_moves

KS = (1, 3, 5)


def _rank(rows, first, mates_in_one):
    if mates_in_one:   # Lichess accepts any mate-in-1
        return next((i for i, r in enumerate(rows) if r["score"] >= MATE - 1), None)
    return next((i for i, r in enumerate(rows) if r["uci"] == first.uci()), None)


def score_puzzle(row, depth=DEFAULT_DEPTH, eval=DEFAULT_EVAL, rust=False, consts=()):
    board, solution = puzzle_position(row)
    first = solution[0]
    m1 = gives_mate(board, first)
    t0 = time.time()
    if rust:      # the Rust engine (rust_client.py), with the setup move as history
        r = rust_client.analyze_board(board, depth=depth, eval=eval, set=dict(consts))
    else:
        r = analyze_moves(board, depth=depth, eval=eval)
    elapsed = time.time() - t0
    # Candidate order = root order before search (depth-independent).
    cand_rows = sorted(r["ranked"], key=lambda x: x["cand_index"])
    if m1:
        cand_rank = next((i for i, x in enumerate(cand_rows) if "mates" in x["reasons"]), None)
    else:
        cand_rank = _rank(cand_rows, first, False)
    return {
        "id": row["PuzzleId"],
        "rating": int(row["Rating"]),
        "themes": row["Themes"].split(),
        "fen": board.fen(),
        "solution": board.san(first),
        "cand_rank": cand_rank,
        "search_rank": _rank(r["ranked"], first, m1),
        "stable": r["stable"],
        "kind": r["classification"]["kind"],
        "verdict": r["verdict"],
        "top": [(x["move"], x["win"]) for x in r["ranked"][:5]],
        "nodes": r["nodes"],
        "seconds": elapsed,
    }


def _hit(rank, k):
    return rank is not None and rank < k


def _rates(rs):
    n = len(rs)
    out = {"n": n}
    for key in ("cand_rank", "search_rank"):
        for k in KS:
            out[f"{key}@{k}"] = sum(_hit(r[key], k) for r in rs) / n if n else 0.0
    return out


def summarize(results, n_themes=12):
    bands, themes, groups = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in results:
        bands[rating_band(r["rating"])].append(r)
        for t in r["themes"]:
            themes[t].append(r)
        groups[("stable", r["stable"])].append(r)
        groups[("kind", r["kind"])].append(r)
        groups[("verdict", "roughly equal" if r["verdict"] == "roughly equal" else "prefers a move")].append(r)
    top_themes = sorted(themes, key=lambda t: -len(themes[t]))[:n_themes]
    changed = [r for r in results if r["cand_rank"] != r["search_rank"]]
    return {
        "overall": _rates(results),
        "by_rating": {b: _rates(rs) for b, rs in sorted(bands.items(), key=lambda kv: int(kv[0].split("-")[0]))},
        "by_theme": {t: _rates(themes[t]) for t in top_themes},
        "groups": {f"{k}={v}": _rates(rs) for (k, v), rs in sorted(groups.items(), key=lambda kv: str(kv[0]))},
        "improved": sum(1 for r in changed if (r["search_rank"] if r["search_rank"] is not None else 99)
                        < (r["cand_rank"] if r["cand_rank"] is not None else 99)),
        "worsened": sum(1 for r in changed if (r["search_rank"] if r["search_rank"] is not None else 99)
                        > (r["cand_rank"] if r["cand_rank"] is not None else 99)),
        "mean_seconds": sum(r["seconds"] for r in results) / len(results) if results else 0.0,
        "mean_nodes": sum(r["nodes"] for r in results) / len(results) if results else 0.0,
    }


def _row(label, r):
    return (f"  {label:<30} {r['n']:>5}   "
            + " ".join(f"{r[f'cand_rank@{k}']:6.1%}" for k in KS) + "   |  "
            + " ".join(f"{r[f'search_rank@{k}']:6.1%}" for k in KS))


def format_summary(s):
    head = f"  {'':<30} {'n':>5}   {'cand@1':>6} {'@3':>6} {'@5':>6}   |  {'srch@1':>6} {'@3':>6} {'@5':>6}"
    lines = [head, _row("all", s["overall"]),
             f"\n  Search moved the solution up in {s['improved']} puzzles, down in {s['worsened']}.",
             f"  {s['mean_seconds']:.2f}s and {s['mean_nodes']:.0f} nodes per puzzle.",
             "", "By rating:"]
    lines += [_row(b, r) for b, r in s["by_rating"].items()]
    lines += ["", "By theme (most common):"]
    lines += [_row(t, r) for t, r in s["by_theme"].items()]
    lines += ["", "Is the engine's own confidence informative? (accuracy within each group)"]
    lines += [_row(g, r) for g, r in s["groups"].items()]
    return "\n".join(lines)


def format_miss(r):
    return (f"  {r['id']} (rating {r['rating']}; {' '.join(r['themes'])}): solution {r['solution']}, "
            f"rank {r['cand_rank']} -> {r['search_rank']} (0-based; None = not generated)\n"
            f"    top: {', '.join(f'{m} {w:.0f}%' for m, w in r['top'])}; {r['kind']}, "
            f"{'stable' if r['stable'] else 'unstable'}\n"
            f"    https://lichess.org/training/{r['id']}\n    {r['fen']}")


def _score(args):
    row, depth, eval, rust, consts = args
    return score_puzzle(row, depth, eval, rust, consts)


def sign_test(won, lost):
    """(won - lost) / sqrt(won + lost): how many standard deviations the net change is
    from zero if each changed puzzle were a coin flip. Below ~2 is noise."""
    return (won - lost) / (won + lost) ** 0.5 if won + lost else 0.0


def format_comparison(old, new):
    """Paired comparison on the same puzzles: which ones changed at top-1 / top-5."""
    before = {r["id"]: r for r in old}
    both = [(before[r["id"]], r) for r in new if r["id"] in before]
    top = lambda r, k: r["search_rank"] is not None and r["search_rank"] < k
    lines = [f"Paired comparison on {len(both)} puzzles (old -> new):"]
    for k in (1, 5):
        won = [n["id"] for o, n in both if top(n, k) and not top(o, k)]
        lost = [n["id"] for o, n in both if top(o, k) and not top(n, k)]
        lines.append(f"  top-{k}: {sum(top(o, k) for o, _ in both)} -> {sum(top(n, k) for _, n in both)}   "
                     f"newly solved {len(won)}, newly lost {len(lost)}   (net {len(won) - len(lost):+d}, "
                     f"z = {sign_test(len(won), len(lost)):+.1f}"
                     f"{'' if abs(sign_test(len(won), len(lost))) >= 2 else ': noise'})")
        if k == 1:
            lines.append(f"    solved: {' '.join(won[:20])}{' ...' if len(won) > 20 else ''}")
            lines.append(f"    lost:   {' '.join(lost[:20])}{' ...' if len(lost) > 20 else ''}")
    return "\n".join(lines)


def _set_consts(consts):
    import search
    for k, v in consts:            # --set NAME=VALUE: a search.py switch, for A/B runs
        setattr(search, k, v)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--theme", default=None)
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--offset", type=int, default=0,
                    help="skip this many puzzles first (held-out set: --offset 2000)")
    ap.add_argument("--depth", type=int, default=DEFAULT_DEPTH)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--eval", choices=list(EVALS), default=DEFAULT_EVAL)
    ap.add_argument("--show-misses", type=int, default=0, metavar="N",
                    help="print N puzzles where search made the rank worse")
    ap.add_argument("--save", help="write per-puzzle results (JSON) for a later --compare")
    ap.add_argument("--compare", help="results JSON from an earlier --save: list puzzles solved/lost at top-1")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="switch a search.py constant, for A/B runs (as bench_positions.py); with --rust, "
                         "the Rust engine's switch of the same name (search::Options::set)")
    ap.add_argument("--rust", action="store_true",
                    help="search with the Rust engine (rust-engine/, via rust_client.py)")
    ap.add_argument("--no-cache", action="store_true",
                    help="don't cache generate() results on disk (gencache.py)")
    args = ap.parse_args(argv)
    if args.rust:
        rust_client.check_binary()
    elif not args.no_cache:
        gencache.enable()

    t0 = time.time()
    with open_puzzles(args.path) as f:
        rows = list(iter_puzzles(f, args.theme, args.offset + args.limit))[args.offset:]
    consts = [(k, ast.literal_eval(v)) for k, v in (x.split("=", 1) for x in args.set)]
    work = [(row, args.depth, args.eval, args.rust, consts if args.rust else ()) for row in rows]
    _set_consts(consts)
    if args.jobs > 1:
        with Pool(args.jobs, initializer=_set_consts, initargs=(consts,)) as pool:
            results = pool.map(_score, work, chunksize=8)
    else:
        results = [_score(w) for w in work]
    print(f"Puzzles: {len(results)}  depth {args.depth}  eval {args.eval}{'  (Rust)' if args.rust else ''}  "
          f"({time.time() - t0:.0f}s wall)\n")
    print(format_summary(summarize(results)))
    if args.save:
        with open(args.save, "w") as f:
            json.dump(results, f)
    if args.compare:
        print("\n" + format_comparison(json.load(open(args.compare)), results))

    worse = [r for r in results if (r["search_rank"] if r["search_rank"] is not None else 99)
             > (r["cand_rank"] if r["cand_rank"] is not None else 99)]
    if args.show_misses and worse:
        print(f"\nFirst {min(args.show_misses, len(worse))} puzzles where search ranked the solution lower:")
        for r in worse[:args.show_misses]:
            print(format_miss(r))


if __name__ == "__main__":
    main()
