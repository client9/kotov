"""
Benchmark features against the Lichess puzzle database.

First benchmark (theme `hangingPiece`): does the en prise list contain the
piece the solution wins?

Lichess puzzle format: FEN is the position *before* the opponent's last move.
Moves[0] is that setup move; Moves[1] is the solver's first move. For
hangingPiece puzzles the solver's first move is almost always the capture of
the hanging piece, so the target is the piece on Moves[1]'s capture square.

Usage:
    python bench_puzzles.py data/puzzles_sample.csv
    python bench_puzzles.py lichess_db_puzzle.csv.zst --limit 2000 --show-misses 10

Get data:  make puzzles   (streams the first 300k rows into data/)
"""

import argparse
import csv
import io
import subprocess
import sys
from collections import Counter, defaultdict

import chess

import rust_client


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def open_puzzles(path):
    """Open a puzzle CSV, decompressing .zst on the fly with the `zstd` binary."""
    if path.endswith(".zst"):
        proc = subprocess.Popen(["zstd", "-dc", path], stdout=subprocess.PIPE)
        return io.TextIOWrapper(proc.stdout, encoding="utf-8", newline="")
    return open(path, newline="", encoding="utf-8")


def iter_puzzles(f, theme=None, limit=None):
    """Yield puzzle rows (dicts), optionally filtered by theme, up to `limit`."""
    n = 0
    for row in csv.DictReader(f):
        if theme and theme not in row["Themes"].split():
            continue
        yield row
        n += 1
        if limit and n >= limit:
            return


def puzzle_position(row):
    """(board after the setup move, solver's move list)."""
    board = chess.Board(row["FEN"])
    moves = [chess.Move.from_uci(m) for m in row["Moves"].split()]
    board.push(moves[0])
    return board, moves[1:]


def captured_square(board, move):
    """Square of the piece `move` captures (differs from to_square for en passant), or None."""
    if board.is_en_passant(move):
        return chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square))
    if board.is_capture(move):
        return move.to_square
    return None


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def score_hanging_piece(row):
    """Score one hangingPiece puzzle. Returns a plain dict of results."""
    board, solution = puzzle_position(row)
    solver, victim = board.turn, not board.turn
    first = solution[0]
    target = captured_square(board, first)
    result = {
        "id": row["PuzzleId"],
        "rating": int(row["Rating"]),
        "fen": board.fen(),
        "solution": board.san(first),
        "target": chess.square_name(target) if target is not None else None,
    }
    if target is None:
        result["status"] = "skipped"   # solution doesn't start with a capture
        return result

    name = chess.square_name(target)
    summary = rust_client.features(fen=board.fen())["sides"]
    h = summary[victim]["hanging"]
    en_prise = h["en_prise"]
    entry = next((e for e in en_prise if e["square"] == name), None)

    caps = summary[solver]["captures"]
    sol_cap = next((c for c in caps if c["uci"] == first.uci()), None)

    # Ranking keys match the features' sort order: mates first, then material.
    def ep_key(e):
        return (e["mates"], e["loses"])

    def cap_key(c):
        return (c["mates"], c["see"])

    result.update({
        "status": "scored",
        "en_prise": entry is not None,
        # Top = target ties for the biggest loss on the list.
        "en_prise_top": entry is not None and ep_key(entry) == ep_key(en_prise[0]),
        "loose": any(l["square"] == name and l["attacked"] for l in h["loose"]),
        "solution_see": sol_cap["see"] if sol_cap else None,
        "solution_mates": bool(sol_cap and sol_cap["mates"]),
        # Solution ties for the best capture (mate, then SEE) and actually gains.
        "best_capture": (sol_cap is not None and cap_key(sol_cap) == cap_key(caps[0])
                         and (sol_cap["mates"] or sol_cap["see"] > 0)),
        "en_prise_list": [(e["square"], e["loses"]) for e in en_prise],
    })
    return result


def rating_band(rating, width=500):
    lo = (rating // width) * width
    return f"{lo}-{lo + width - 1}"


def summarize(results):
    """Aggregate scored results into counts and rates (plain dict)."""
    scored = [r for r in results if r["status"] == "scored"]
    metrics = ("en_prise", "en_prise_top", "loose", "best_capture")

    def rates(rs):
        n = len(rs)
        out = {"n": n, **{m: (sum(r[m] for r in rs) / n if n else 0.0) for m in metrics}}
        out["list_len"] = sum(len(r["en_prise_list"]) for r in rs) / n if n else 0.0
        return out

    bands = defaultdict(list)
    for r in scored:
        bands[rating_band(r["rating"])].append(r)

    return {
        "total": len(results),
        "skipped": len(results) - len(scored),
        "overall": rates(scored),
        "by_rating": {b: rates(rs) for b, rs in sorted(bands.items(), key=lambda kv: int(kv[0].split("-")[0]))},
        "miss_see": Counter(r["solution_see"] for r in scored if not r["en_prise"]),
    }


METRIC_LABELS = {
    "en_prise": "target in en prise list",
    "en_prise_top": "target is top of en prise list",
    "loose": "target loose and attacked",
    "best_capture": "solution is best capture",
}


def format_summary(s):
    o = s["overall"]
    lines = [f"Puzzles: {s['total']}  scored: {o['n']}  skipped (no capture first): {s['skipped']}", ""]
    for m, label in METRIC_LABELS.items():
        lines.append(f"  {label:<32} {o[m]:6.1%}")
    lines.append(f"  {'mean en prise list length':<32} {o['list_len']:6.2f}")
    lines += ["", "By rating:      n   en_prise    top  loose  best_cap"]
    for band, r in s["by_rating"].items():
        lines.append(f"  {band:<10} {r['n']:>5}   {r['en_prise']:6.1%} {r['en_prise_top']:6.1%} "
                     f"{r['loose']:6.1%}  {r['best_capture']:6.1%}")
    if s["miss_see"]:
        lines += ["", "Misses by SEE of the solution capture (None = not a legal SEE capture):"]
        for see_val, n in sorted(s["miss_see"].items(), key=lambda kv: -kv[1]):
            lines.append(f"  SEE {see_val!s:>6}: {n}")
    return "\n".join(lines)


def format_miss(r):
    return (f"  {r['id']} (rating {r['rating']}): {r['solution']} takes {r['target']}, "
            f"SEE {r['solution_see']}; en prise list {r['en_prise_list'] or 'empty'}\n"
            f"    https://lichess.org/training/{r['id']}\n    {r['fen']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="Lichess puzzle CSV (.csv or .csv.zst)")
    ap.add_argument("--theme", default="hangingPiece")
    ap.add_argument("--limit", type=int, default=None, help="max puzzles to score")
    ap.add_argument("--show-misses", type=int, default=0, metavar="N", help="print N missed puzzles")
    ap.add_argument("--miss-metric", default="en_prise", choices=list(METRIC_LABELS),
                    help="which metric counts as a miss for --show-misses")
    args = ap.parse_args(argv)

    if args.theme != "hangingPiece":
        sys.exit("Only the hangingPiece benchmark exists so far.")

    with open_puzzles(args.path) as f:
        results = [score_hanging_piece(row) for row in iter_puzzles(f, args.theme, args.limit)]

    print(format_summary(summarize(results)))
    misses = [r for r in results if r["status"] == "scored" and not r[args.miss_metric]]
    if args.show_misses and misses:
        print(f"\nFirst {min(args.show_misses, len(misses))} misses:")
        for r in misses[:args.show_misses]:
            print(format_miss(r))


if __name__ == "__main__":
    main()
