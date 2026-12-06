"""
Candidate-ranking dataset: for each game position, every root candidate our engine
searches, with our score, our main line and Stockfish's win% for that candidate.

Why: the move-choice benchmarks only see the positions where a change flips our top
move (20-150 of 1,000), mostly near-ties that go both ways. Here every pair of
candidates is a data point (~10 candidates per position, so tens of thousands of
pairs), and the question is direct: do our scores / features order the candidates
the way Stockfish does? Features are computed later from the stored FEN, move and
line (move_features.py, rank_fit.py), so they can change without re-running
the search or Stockfish.

Usage:
    python rank_data.py [--positions data/positions/game_positions.json] --out data/cache/rank_a.json
"""

import argparse
import json
import shutil
from multiprocessing import Pool

import chess

import bench_stockfish as bs
import engine
import gencache


def one(p):
    board = chess.Board(p["fen"])
    best_win, best_uci = bs._analyse(board)
    a = engine.analyze(board, fallback_all=True)
    cands = []
    for r in a["ranked"]:
        mv = chess.Move.from_uci(r["uci"])
        sf = best_win if r["uci"] == best_uci else bs._score_move(board, mv)
        cands.append({"uci": r["uci"], "san": r["move"], "score": r["score"], "win": r["win"],
                      "pv": r["pv_uci"], "reasons": r["reasons"], "cand_index": r["cand_index"],
                      "sf_win": sf})
    return {"fen": p["fen"], "phase": p["phase"], "sf_best": best_uci, "sf_best_win": best_win,
            "kind": a["classification"]["kind"], "cands": cands}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--positions", default="data/positions/game_positions.json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--nodes", type=int, default=1_000_000)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    ap.add_argument("--rust", action="store_true", help="the Rust engine (engine.py) instead of the Python reference")
    args = ap.parse_args(argv)
    if args.rust:
        engine.use_rust()
    gencache.enable()
    pos = json.load(open(args.positions))["positions"][:args.limit]
    with Pool(args.jobs, initializer=bs._init, initargs=(args.stockfish, args.nodes, True)) as pool:
        rows = pool.map(one, pos, chunksize=2)
    with open(args.out, "w") as f:
        json.dump(rows, f)
    n = sum(len(r["cands"]) for r in rows)
    print(f"{len(rows)} positions, {n} candidates -> {args.out}")


if __name__ == "__main__":
    main()
