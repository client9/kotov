"""
Pair two bench_play runs game by game: the same level, opening and colour in both (runs on
the same --seed and --openings). With fixed nodes on both sides (`--our-nodes`, an engine at
`nodes:N:PATH`) the games are deterministic, so a game differs only where our settings made
it differ, and the paired difference resolves far smaller changes than the two scores alone.

Reports, per level and overall: games paired, better / worse / same for B, the mean score
difference B - A per game with its standard error, its t, and the Elo difference that the
change in score means around B's and A's mean score.

Usage:
    python pair_games.py data/played/<run A> data/played/<run B>
"""

import argparse
import json
import math
import os
import sys


def load(run):
    with open(os.path.join(run, "results.json")) as f:
        return {(g["level"], g["opening"], g["us_white"]): g["score"] for g in json.load(f)["games"]}


def elo(score):
    score = min(max(score, 1e-6), 1 - 1e-6)
    return -400 * math.log10(1 / score - 1)


def compare(a, b):
    """Paired statistics of B against A over the games both have (a, b: key -> our score)."""
    keys = sorted(set(a) & set(b))
    diffs = [b[k] - a[k] for k in keys]
    n = len(diffs)
    if n == 0:
        return None
    mean = sum(diffs) / n
    var = sum((d - mean) ** 2 for d in diffs) / (n - 1) if n > 1 else 0.0
    se = math.sqrt(var / n)
    score_a = sum(a[k] for k in keys) / n
    score_b = sum(b[k] for k in keys) / n
    return {"games": n, "better": sum(d > 0 for d in diffs), "worse": sum(d < 0 for d in diffs),
            "same": sum(d == 0 for d in diffs), "score_a": score_a, "score_b": score_b,
            "mean": mean, "se": se, "t": mean / se if se > 0 else 0.0,
            "elo": elo(score_b) - elo(score_a),
            "elo_low": elo(score_a + mean - 1.96 * se) - elo(score_a),
            "elo_high": elo(score_a + mean + 1.96 * se) - elo(score_a)}


def line(name, r):
    return (f"{name:28s} {r['games']:5d}  {r['better']:4d} / {r['worse']:4d} / {r['same']:4d}  "
            f"{100 * r['score_a']:5.1f}% -> {100 * r['score_b']:5.1f}%  "
            f"{r['mean']:+.4f} ({r['se']:.4f})  t {r['t']:+.2f}  "
            f"Elo {r['elo']:+.1f} ({r['elo_low']:+.1f} .. {r['elo_high']:+.1f})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_a")
    ap.add_argument("run_b")
    args = ap.parse_args()
    a, b = load(args.run_a), load(args.run_b)
    if not set(a) & set(b):
        sys.exit("no game in common: run both on the same --seed, --openings and --levels")
    print(f"{'level':28s} games  better / worse / same  A -> B score  "
          f"mean B - A (se)  t  Elo (95%)")
    for level in sorted({k[0] for k in a} & {k[0] for k in b}):
        r = compare({k: v for k, v in a.items() if k[0] == level}, {k: v for k, v in b.items() if k[0] == level})
        print(line(str(level), r))
    if len({k[0] for k in a}) > 1:
        print(line("all", compare(a, b)))
    missing = len(set(a) ^ set(b))
    if missing:
        print(f"({missing} games in only one run, left out)")


if __name__ == "__main__":
    main()
