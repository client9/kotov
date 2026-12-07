"""
Static evaluation vs a deep Stockfish evaluation, on quiet positions: ours, and optionally a
classical engine's (Stockfish 11, the last hand-written Stockfish evaluation, through its
`eval` command). No search on either side. The question: how much of the gap to strong play
is in the evaluation itself?

Positions: every --step-th line of data/evals/evals_sample.jsonl (Lichess cloud evaluations,
the fit's data: our weights were fitted on these positions, so ours is measured in-sample),
kept if quiet by our definition (not in check, no capture that wins material by SEE) and the
reference is within +-1000 cp (as the fit). Reference: the deepest evaluation's first line.

Reported per evaluation: Pearson correlation of cp, Spearman rank correlation, mean |error|
in cp and in win% (Lichess curve), the win% error after the best single scale factor (how
well it orders positions, its scale aside), and the share of position pairs ordered as the
reference orders them, for pairs whose reference values differ by 30-100 cp (close calls,
the kind of difference that separates candidate moves).

Usage:
    python compare_eval.py [--step 20] [--uci path/to/stockfish11] [--save out.json]
"""

import argparse
import json
import math
import random
import subprocess

import numpy as np

import bench_stockfish as bs
import rust_client

PATH = "data/evals/evals_sample.jsonl"
MAX_CP = 1000


class ClassicalEval:
    """A UCI engine with Stockfish 11's `eval` command (prints "Total evaluation: x (white
    side)", x in pawns, i.e. its UCI cp / 100)."""

    def __init__(self, path):
        self.proc = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, bufsize=1)
        self._send("uci")
        self._until("uciok")

    def _send(self, line):
        self.proc.stdin.write(line + "\n")

    def _until(self, prefix):
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("engine exited")
            if line.startswith(prefix):
                return line

    def cp(self, fen):
        self._send(f"position fen {fen}")
        self._send("eval")
        line = self._until("Total evaluation")
        value = line.split(":", 1)[1].split()[0]
        return None if value == "none" else round(float(value) * 100)


def load(step):
    rows = []
    with open(PATH) as f:
        for i, line in enumerate(f):
            if i % step:
                continue
            d = json.loads(line)
            pv = max(d["evals"], key=lambda e: e.get("depth", 0))["pvs"][0]
            if "cp" not in pv or abs(pv["cp"]) > MAX_CP:
                continue
            fen = d["fen"] + " 0 1"
            try:
                e = rust_client.evaluate(fen)
            except ValueError:          # impossible positions in the database
                continue
            if e["quiet"]:
                rows.append({"fen": fen, "phase": e["phase"], "ref": pv["cp"], "ours": e["total"]})
    return rows


def spearman(x, y):
    rx, ry = (np.argsort(np.argsort(v)) for v in (x, y))
    return float(np.corrcoef(rx, ry)[0, 1])


def win(cp):
    return 50 + 50 * (2 / (1 + np.exp(-bs.WIN_K * cp)) - 1)


def pair_agreement(x, ref, rng, lo=30, hi=100, n=200_000):
    """Share of position pairs with a reference gap of lo-hi cp that x orders the same way."""
    agree = total = 0
    m = len(ref)
    for _ in range(n):
        i, j = rng.randrange(m), rng.randrange(m)
        gap = ref[i] - ref[j]
        if lo <= abs(gap) <= hi and x[i] != x[j]:
            total += 1
            agree += (x[i] - x[j] > 0) == (gap > 0)
    return agree / total if total else float("nan")


def metrics(x, ref):
    x, ref = np.asarray(x, float), np.asarray(ref, float)
    best = min(np.linspace(0.1, 2.0, 191), key=lambda a: float(np.mean(np.abs(win(a * x) - win(ref)))))
    return {
        "n": len(x),
        "pearson": float(np.corrcoef(np.clip(x, -MAX_CP, MAX_CP), ref)[0, 1]),
        "spearman": spearman(x, ref),
        "mae_cp": float(np.mean(np.abs(np.clip(x, -MAX_CP, MAX_CP) - ref))),
        "mae_win": float(np.mean(np.abs(win(x) - win(ref)))),
        "best_scale": float(best),
        "mae_win_scaled": float(np.mean(np.abs(win(best * x) - win(ref)))),
        "close_pairs": pair_agreement(list(x), list(ref), random.Random(1)),
    }


def table(results):
    names = list(results)
    keys = [("n", "{:.0f}"), ("pearson", "{:.2f}"), ("spearman", "{:.2f}"), ("mae_cp", "{:.0f}"),
            ("mae_win", "{:.1f}"), ("best_scale", "{:.2f}"), ("mae_win_scaled", "{:.1f}"),
            ("close_pairs", "{:.1%}")]
    lines = [f"{'':16}" + "".join(f"{n:>16}" for n in names)]
    for key, fmt in keys:
        lines.append(f"{key:16}" + "".join(f"{fmt.format(results[n][key]):>16}" for n in names))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--step", type=int, default=20, help="use every N-th line of the evals file")
    ap.add_argument("--uci", help="a classical engine with an `eval` command (Stockfish 11)")
    ap.add_argument("--save")
    args = ap.parse_args(argv)
    rows = load(args.step)
    if args.uci:
        classical = ClassicalEval(args.uci)
        for r in rows:
            r["classical"] = classical.cp(r["fen"])
        rows = [r for r in rows if r["classical"] is not None]
    groups = [("all", rows), ("middlegame", [r for r in rows if r["phase"] >= 16]),
              ("late middlegame", [r for r in rows if 7 <= r["phase"] < 16]),
              ("endgame", [r for r in rows if r["phase"] < 7])]
    out = {}
    for name, rs in groups:
        if not rs:
            continue
        ref = [r["ref"] for r in rs]
        res = {"ours": metrics([r["ours"] for r in rs], ref)}
        if args.uci:
            res["classical"] = metrics([r["classical"] for r in rs], ref)
        out[name] = res
        print(f"\n{name} ({len(rs)} quiet positions; reference: deepest Lichess cloud evaluation)")
        print(table(res))
    if args.save:
        with open(args.save, "w") as f:
            json.dump({"rows": rows, "metrics": out}, f)


if __name__ == "__main__":
    main()
