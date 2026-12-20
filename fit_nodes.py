"""The node count at which an opponent limited by nodes per move scores 50% against us.

Reads a `bench_play.py` run played at two node counts of one engine (levels
`nodes:N:PATH` or `sfnodes:N`), takes Elo as linear in log nodes between them, and gives a
95% interval by resampling whole openings (both colours, both counts) 4,000 times. Used
for the comparisons with Stockfish 19, Stockfish 11 and Clockwork (`docs/status.md`, log
of 2026-12-17 and 2026-12-18): scout first at 4x steps, then play 160 games at each of two
counts a factor 2 apart around the scouting's 50% point.

    .venv/bin/python fit_nodes.py data/played/cwnodes-20261218-120+1
"""
import argparse
import json
import math
import random


def level_nodes(level):
    """The node count in a `nodes:N:PATH` or `sfnodes:N` level."""
    return int(str(level).split(":")[1])


def elo(p):
    p = min(max(p, 1e-3), 1 - 1e-3)
    return -400 * math.log10(1 / p - 1)


def by_opening(games):
    """{opening: {nodes: [our scores]}}, and the two node counts."""
    counts = sorted({level_nodes(g["level"]) for g in games})
    if len(counts) != 2:
        raise ValueError(f"need exactly two node counts, got {counts}")
    out = {}
    for g in games:
        out.setdefault(g["opening"], {n: [] for n in counts})[level_nodes(g["level"])].append(g["score"])
    return out, counts


def fit(table, counts, openings=None):
    """(score at the low count, score at the high count, 50% node count, Elo per doubling)."""
    n1, n2 = counts
    keys = list(table) if openings is None else openings
    p1, p2 = (sum(v for k in keys for v in table[k][n]) / sum(len(table[k][n]) for k in keys)
              for n in counts)
    per_doubling = (elo(p1) - elo(p2)) / math.log2(n2 / n1)
    x = n1 * 2 ** (elo(p1) / per_doubling) if per_doubling > 0 else float("nan")
    return p1, p2, x, per_doubling


def bootstrap(table, counts, rounds=4000, seed=1):
    """95% intervals of the 50% node count and of the Elo per doubling."""
    rng = random.Random(seed)
    keys = list(table)
    xs, pds = [], []
    for _ in range(rounds):
        _, _, x, pd = fit(table, counts, [rng.choice(keys) for _ in keys])
        if x == x:
            xs.append(x)
            pds.append(pd)
    xs.sort()
    pds.sort()
    q = lambda v, f: v[int(f * (len(v) - 1))]
    return (q(xs, .025), q(xs, .975)), (q(pds, .025), q(pds, .975))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("run", help="a bench_play.py output directory (results.json)")
    args = ap.parse_args()
    res = json.load(open(f"{args.run}/results.json"))
    games = res["games"] if isinstance(res, dict) else res
    table, counts = by_opening(games)
    p1, p2, x, pd = fit(table, counts)
    for n, p in zip(counts, (p1, p2)):
        s = [v for k in table for v in table[k][n]]
        w, d = sum(v == 1 for v in s), sum(v == 0.5 for v in s)
        print(f"{n:>9,} nodes: {len(s)} games, W-D-L {w}-{d}-{len(s) - w - d}, {100 * p:.1f}%, Elo {elo(p):+.0f}")
    (xlo, xhi), (plo, phi) = bootstrap(table, counts)
    print(f"50% at {x:,.0f} nodes (95% {xlo:,.0f} .. {xhi:,.0f}); {pd:.0f} Elo per doubling "
          f"(95% {plo:.0f} .. {phi:.0f}); {len(table)} openings")


if __name__ == "__main__":
    main()
