"""
Where the alpha-beta search's nodes go: the decision search's efficiency counters
(`"stats": true` in an analyze request; `search::SearchStats`) on game positions.

Reports the share of interior and quiescence nodes, escape moves and quiet-mate probes per
line end, cutoff quality (first-move cutoffs), table, futility, null-move and reduction
rates, the nodes each iteration takes (effective branching factor) and the median nodes to
complete each depth. The decision search only: no threat search, no explanation pass.

Usage:
    python search_stats.py [--positions FILE] [--n 300] [--set NAME=VALUE ...] [--save out.json]
"""

import argparse
import json
from multiprocessing import Pool

import numpy as np

import rust_client
from bench_positions import DEFAULT_SET

_SET = {}


def _init(switches):
    _SET.update(switches)


def one(p):
    a = rust_client.analyze(fen=p["fen"], fallback_all=True, explain=False, threat=False, stats=True,
                            set={**_SET, "AB_EXPLAIN": 0})
    return {"fen": p["fen"], "phase": p["phase"], "depth": a["depth"], "stats": a["stats"]}


def report(rows):
    rows = [r for r in rows if r["stats"]["decision_nodes"]]
    T = {k: float(sum(r["stats"][k] for r in rows)) for k in rows[0]["stats"] if k != "iteration_nodes"}
    tot, interior = T["decision_nodes"], T["interior"]
    print(f"{len(rows)} positions; depth median {np.median([r['depth'] for r in rows]):.0f}, mean "
          f"{np.mean([r['depth'] for r in rows]):.2f}; decision nodes median "
          f"{np.median([r['stats']['decision_nodes'] for r in rows]):.0f}")
    print(f"  interior {interior / tot:.1%}, quiescence {T['quiescence'] / tot:.1%} "
          f"({T['quiescence'] / T['quiescence_entries']:.2f} nodes per line end)")
    print(f"  per line end: escape moves {T['escape_moves'] / T['quiescence_entries']:.2f}, "
          f"quiet-mate probes {T['mate_probes'] / T['quiescence_entries']:.1f}; evaluations per node "
          f"{T['evaluations'] / tot:.2f}")
    print(f"  cutoffs on the first move {T['cutoffs_first'] / T['cutoffs']:.1%} (mean index "
          f"{T['cutoff_index_sum'] / T['cutoffs']:.2f}); all-nodes {T['all_nodes'] / interior:.1%} of interior")
    print(f"  per interior node: table hits {T['table_hits'] / T['table_probes']:.1%}, table cutoffs "
          f"{T['table_cutoffs'] / interior:.1%}, reverse futility {T['futility_cutoffs'] / interior:.1%}, "
          f"null tries {T['null_tries'] / interior:.1%} (succeed {T['null_cutoffs'] / max(1, T['null_tries']):.0%}), "
          f"reduced moves {T['reduced'] / interior:.2f}")
    print(f"  moves pruned per interior node: futility {T['futility_pruned'] / interior:.2f}, move count "
          f"{T['move_count_pruned'] / interior:.2f}, losing captures {T['see_pruned'] / interior:.2f}")
    cum = {}
    for r in rows:
        for d, n in enumerate(r["stats"]["iteration_nodes"], 1):
            cum.setdefault(d, []).append(n)
    print("  median nodes to complete depth d: " +
          ", ".join(f"d{d} {np.median(v):.0f}" for d, v in sorted(cum.items()) if len(v) >= len(rows) // 10))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--positions", default=DEFAULT_SET)
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--save")
    ap.add_argument("--jobs", type=int, default=10)
    args = ap.parse_args(argv)
    rust_client.check_binary()
    switches = {}
    for item in args.set:
        name, value = item.split("=", 1)
        switches[name] = (value == "True") if value in ("True", "False") else json.loads(value)
    positions = json.load(open(args.positions))["positions"][:args.n]
    with Pool(args.jobs, initializer=_init, initargs=(switches,)) as pool:
        rows = list(pool.imap(one, positions, chunksize=4))
    if args.save:
        json.dump(rows, open(args.save, "w"))
    report(rows)


if __name__ == "__main__":
    main()
