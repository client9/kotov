"""
Offline checks of an evaluation (docs/plan-eval-rebuild.md, "Tests"), run at every step of
the rebuild instead of games:

  lineends  test 2: how much of Stockfish's deep evaluation at our line ends the static
            evaluation explains (R²). Line ends: the 2026-12-08 study on set C
            (data/cache/loss_causes_c_play.json: 616 positions, our move's and the better
            move's line ends, Stockfish 19's deep win% and Stockfish 11's static score for
            each). R² is scale-free: each evaluation gets its best single scale s in
            win%(s * cp), so evaluations with different centipawns compare fairly.
  bands     test 3: the share of positions where two or more moves score within 5 win% of
            the best, by our own scores (explained mode: the chosen move and the re-searched
            alternatives); with --control TERM=FACTOR also test 4: the share of chosen moves
            a small change of one term (the control) changes. Positions: set C's even half
            (2,500), or --n of them. Uses only our own scores.

The weights: --weights FILE (any version; HUMAN_CHESS_WEIGHTS); --engine PATH runs another
build of the engine (e.g. a development clone).

Usage:
    python eval_checks.py lineends [--weights FILE] [--engine PATH]
    python eval_checks.py bands [--weights FILE] [--control TERM_knight_mobility=0.67] [--n 2500] [--jobs 8]
"""

import argparse
import json
import math
import os
from multiprocessing import Pool

import numpy as np

import rust_client

LINE_ENDS = os.path.join("data", "cache", "loss_causes_c_play.json")
SET_C = os.path.join("data", "positions", "game_positions_c.json")
WIN_K = 0.00368208
BAND = 5.0


def use_engine(weights, engine):
    """Point rust_client (this process and Pool workers forked later) at a build and weights."""
    if weights:
        os.environ["HUMAN_CHESS_WEIGHTS"] = os.path.abspath(weights)
    if engine:
        rust_client.use_engine(engine)


def win(cp, scale):
    return 100 / (1 + np.exp(-WIN_K * scale * np.asarray(cp, dtype=float)))


def r2_best_scale(cp, target):
    sst = np.sum((target - target.mean()) ** 2)
    best = (-np.inf, None)
    for s in np.exp(np.linspace(np.log(0.05), np.log(3.0), 300)):
        r2 = 1 - np.sum((win(cp, s) - target) ** 2) / sst
        best = max(best, (r2, s))
    return best


def lineends():
    rows = json.load(open(LINE_ENDS))
    ends = []
    for r in rows:
        white_root = " w " in r["fen"]
        for key in ("endA", "endB"):
            e = r[key]
            if e["sf11_total"] is None:
                continue
            ends.append((e["fen"], white_root, e["sf_deep"], e["sf11_total"], e["ours_total"]))
    ours = []
    for fen, white_root, *_ in ends:
        total = rust_client.evaluate(fen)["total"]          # White's view
        ours.append(total if white_root else -total)
    target = np.array([e[2] for e in ends])
    for name, cp in (("this evaluation", np.array(ours)), ("Stockfish 11 static", np.array([e[3] for e in ends])),
                     ("stored (2026-12-08 engine)", np.array([e[4] for e in ends]))):
        r2, s = r2_best_scale(cp, target)
        print(f"  {name:28} R² {r2:.3f} (scale {s:.2f})")
    print(f"  {len(ends)} line ends")


_RUN = {}


def _bands_init(control):
    _RUN["control"] = control


def _bands_one(fen):
    base = rust_client.analyze(fen=fen, fallback_all=True)
    ranked = [r for r in base["ranked"] if not rust_client.is_mate_score(r["score"])]
    band = sum(1 for r in ranked if ranked and ranked[0]["win"] - r["win"] <= BAND) if ranked else 0
    out = {"fen": fen, "move": base["ranked"][0]["uci"], "band": band, "n": len(base["ranked"])}
    if _RUN["control"]:
        other = rust_client.analyze(fen=fen, fallback_all=True, set=_RUN["control"])
        out["control_move"] = other["ranked"][0]["uci"]
    return out


def bands(n, control, jobs):
    positions = json.load(open(SET_C))["positions"][::2][:n]
    with Pool(jobs, initializer=_bands_init, initargs=(control,)) as pool:
        rows = pool.map(_bands_one, [p["fen"] for p in positions], chunksize=8)
    multi = [r for r in rows if r["n"] >= 2]
    share = np.mean([r["band"] >= 2 for r in multi])
    print(f"  test 3: {share:.1%} of {len(multi)} positions have 2+ moves within {BAND:.0f} win% of the best "
          f"(mean {np.mean([r['band'] for r in multi]):.2f} moves in the band)")
    if control:
        changed = np.mean([r["move"] != r["control_move"] for r in rows])
        print(f"  test 4: the control {control} changes {changed:.1%} of {len(rows)} moves")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("check", choices=["lineends", "bands"])
    ap.add_argument("--weights")
    ap.add_argument("--engine")
    ap.add_argument("--control", help="a switch for test 4, e.g. TERM_knight_mobility=0.67 (a term with weight: an unweighted term changes nothing)")
    ap.add_argument("--n", type=int, default=2500)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--save")
    args = ap.parse_args(argv)
    use_engine(args.weights, args.engine)
    print(f"weights: {args.weights or 'bundled'}; engine: {rust_client.BIN}")
    if args.check == "lineends":
        lineends()
        return
    control = None
    if args.control:
        name, value = args.control.split("=")
        control = {name: float(value)}
    rows = bands(args.n, control, args.jobs)
    if args.save:
        json.dump(rows, open(args.save, "w"))


if __name__ == "__main__":
    main()
