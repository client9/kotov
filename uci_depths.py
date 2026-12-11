"""
Nodes another UCI engine (Stockfish 11, Clockwork) needs to complete each search depth on game
positions: the reference row for `search_stats.py`, which measures ours.

For each position: ucinewgame, one thread, `go nodes LIMIT`. The nodes to complete depth d are
those of the first `info depth d ... pv` line that isn't an aspiration bound. The last info line
before bestmove is ignored: Stockfish 11 reports the iteration it was stopped in there, Clockwork
repeats its last one. Reports, per depth, the median over the positions that completed it (and
their share), and the median depth completed within fixed node budgets (free of that selection).
Positions run in parallel, one engine each; node counts don't depend on CPU load.

Usage:
    python uci_depths.py ENGINE [--positions FILE] [--n 300] [--nodes 2000000] [--save out.json]
"""

import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from bench_positions import DEFAULT_SET

BUDGETS = (1_000, 5_000, 13_000, 50_000, 200_000, 1_000_000)


def parse_depths(lines):
    """Nodes at the completion of each depth, from one search's `info` lines."""
    lines = [l for l in lines if l.startswith("info") and " pv " in l][:-1]
    first = {}
    for line in lines:
        if "lowerbound" in line or "upperbound" in line:
            continue
        t = line.split()
        first.setdefault(int(t[t.index("depth") + 1]), int(t[t.index("nodes") + 1]))
    return first


def run(engine, fens, limit):
    p = subprocess.Popen([engine], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def send(s):
        p.stdin.write(s + "\n")
        p.stdin.flush()

    def until(word):
        lines = []
        for line in p.stdout:
            lines.append(line.strip())
            if line.startswith(word):
                return lines
        raise RuntimeError(f"{engine} exited")

    send("uci")
    until("uciok")
    send("setoption name Threads value 1")
    send("setoption name Hash value 64")
    out = []
    for fen in fens:
        send("ucinewgame")
        send(f"position fen {fen}")
        send("isready")
        until("readyok")
        send(f"go nodes {limit}")
        out.append({"fen": fen, "nodes_at_depth": parse_depths(until("bestmove"))})
    send("quit")
    p.wait()
    return out


def report(rows):
    rows = [{int(d): n for d, n in r["nodes_at_depth"].items()} for r in rows]
    cum = {}
    for r in rows:
        for d, n in r.items():
            cum.setdefault(d, []).append(n)
    print("  median nodes to complete depth d (share of positions completing it): " + ", ".join(
        f"d{d} {np.median(v):.0f} ({len(v) / len(rows):.0%})" for d, v in sorted(cum.items())
        if len(v) >= len(rows) // 10))
    print("  median depth completed within a node budget: " + ", ".join(
        f"{b:,} {np.median([max([d for d, n in r.items() if n <= b], default=0) for r in rows]):.0f}"
        for b in BUDGETS))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("engine")
    ap.add_argument("--positions", default=DEFAULT_SET)
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--nodes", type=int, default=2_000_000)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--save")
    args = ap.parse_args(argv)
    fens = [p["fen"] for p in json.load(open(args.positions))["positions"][:args.n]]
    chunks = [fens[i::args.jobs] for i in range(args.jobs)]
    with ThreadPoolExecutor(args.jobs) as ex:
        rows = [r for part in ex.map(lambda c: run(args.engine, c, args.nodes), chunks) for r in part]
    print(f"{args.engine}: {len(rows)} positions, go nodes {args.nodes}")
    report(rows)
    if args.save:
        json.dump(rows, open(args.save, "w"))


if __name__ == "__main__":
    main()
