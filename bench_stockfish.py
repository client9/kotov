"""
Judge moves with Stockfish instead of treating the strong player's move as the answer.

bench_games.py asks "did we find the move the strong player chose?". But strong
players also err, and a position often has several good moves. Here Stockfish
scores, for the same positions:
  - Stockfish's own best move,
  - the move played,
  - our search's top move,
  - a random legal move (baseline),
and reports each move's *loss*: the win% Stockfish gives its best move minus the
win% it gives the move (side to move's view, Lichess's win% curve, as in the engine).

Each move is scored with `root_moves=[move]` at a fixed node budget, so all moves
get the same effort. Results are cached on disk (data/cache/stockfish.sqlite, keyed
by engine version, nodes, FEN and move): the best and played moves never change,
so a rerun only analyses our engine's new moves. The cache also removes the
run-to-run noise of hash tables carried between positions (~2 points before).

Usage:
    python bench_stockfish.py data/broadcast/broadcast_2024-01.pgn --source broadcast [--positions 600] [--nodes 1000000] [--jobs 10]
    python bench_stockfish.py data/games/games_2024-01_head.pgn   (Lichess blitz sample)
"""

import argparse
import ast
import hashlib
import json
import math
import random
import os
import shutil
import sqlite3
from multiprocessing import Pool

import chess
import chess.engine

from bench_games import DEFAULT_MIN_ELO, PLY_MAX, PLY_MIN, SOURCES, parse_plies, positions_from_pgn
import rust_client

WIN_K = 0.00368208
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cache", "stockfish.sqlite")
_engine = None
_nodes = None
_db = None
_engine_id = None
_use_book = True
_CONSTS = {}      # --set switches, sent to the Rust engine with each request


def win(cp):
    return 50 + 50 * (2 / (1 + math.exp(-WIN_K * cp)) - 1)


def _win_of(info, turn):
    return win(info["score"].pov(turn).score(mate_score=100_000))


def _init(path, nodes, use_book=True, consts=()):
    global _engine, _nodes, _db, _engine_id, _use_book
    _CONSTS.update(consts)
    _use_book = use_book
    _engine = chess.engine.SimpleEngine.popen_uci(path)
    _engine.configure({"Threads": 1, "Hash": 64})
    _engine_id = _engine.id.get("name", "stockfish")
    _nodes = nodes
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    _db = sqlite3.connect(CACHE, timeout=60, isolation_level=None)
    _db.execute("PRAGMA journal_mode=WAL")
    _db.execute("CREATE TABLE IF NOT EXISTS sf (k TEXT PRIMARY KEY, win REAL, best TEXT)")


def _analyse(board, mv=None):
    """(win% for the side to move, Stockfish's first move); cached. mv=None: free search."""
    # The same final FEN can carry different repetition rights.
    key = json.dumps([
        _engine_id, _nodes, board.chess960, board.root().fen(en_passant="fen"),
        [move.uci() for move in board.move_stack], mv.uci() if mv else None,
    ], separators=(",", ":"))
    row = _db.execute("SELECT win, best FROM sf WHERE k = ?", (key,)).fetchone()
    if row:
        return row[0], row[1]
    _engine.configure({"Clear Hash": None})      # independent of earlier positions
    info = _engine.analyse(board, chess.engine.Limit(nodes=_nodes), root_moves=[mv] if mv else None)
    w, best = _win_of(info, board.turn), info["pv"][0].uci()
    _db.execute("INSERT OR IGNORE INTO sf VALUES (?, ?, ?)", (key, w, best))
    return w, best


def _score_move(board, mv):
    return _analyse(board, mv)[0]


def one(p):
    board = chess.Board(p["fen"])
    best_win, best_uci = _analyse(board)
    best = chess.Move.from_uci(best_uci)
    # The FEN alone, no game history.
    a = rust_client.analyze(fen=p["fen"], book=_use_book, set=_CONSTS)
    ranked = [m["uci"] for m in a["ranked"]]
    ours = chess.Move.from_uci(ranked[0]) if ranked else None
    rnd = random.Random(hashlib.sha1(p["fen"].encode()).hexdigest())
    rand = rnd.choice(sorted(board.legal_moves, key=lambda m: m.uci()))
    played = chess.Move.from_uci(p["played"])
    wins = {}
    for name, mv in (("played", played), ("ours", ours), ("random", rand)):
        if mv is None:
            wins[name] = None
        elif mv == best:
            wins[name] = best_win
        else:
            wins[name] = _score_move(board, mv)
    # A move can't be better than Stockfish's best by more than search noise; clip at 0.
    loss = {k: (max(0.0, best_win - v) if v is not None else None) for k, v in wins.items()}
    return {"fen": p["fen"], "best": best.uci(), "best_win": best_win,
            "played": played.uci(), "ours": ours.uci() if ours else None, "random": rand.uci(),
            "loss": loss, "ours_rank_of_best": ranked.index(best.uci()) if best.uci() in ranked else None,
            "ours_rank_of_played": ranked.index(played.uci()) if played.uci() in ranked else None,
            "classification": a["classification"], "phase": p.get("phase")}


def summarize(rows):
    n = len(rows)
    out = {"n": n}
    for who in ("played", "ours", "random"):
        ls = [r["loss"][who] for r in rows if r["loss"][who] is not None]
        out[who] = {
            "is_best": sum(r[who] == r["best"] for r in rows) / n,
            "mean_loss": sum(ls) / len(ls),
            "le2": sum(l <= 2 for l in ls) / len(ls),
            "ge10": sum(l >= 10 for l in ls) / len(ls),
            "ge20": sum(l >= 20 for l in ls) / len(ls),
        }
    diff = [r for r in rows if r["ours"] and r["ours"] != r["played"]]
    out["disagree"] = {
        "n": len(diff),
        "ours_better": sum(r["loss"]["ours"] + 2 < r["loss"]["played"] for r in diff),
        "equal": sum(abs(r["loss"]["ours"] - r["loss"]["played"]) <= 2 for r in diff),
        "played_better": sum(r["loss"]["played"] + 2 < r["loss"]["ours"] for r in diff),
    }
    out["best_in_ours"] = {k: sum(r["ours_rank_of_best"] is not None and r["ours_rank_of_best"] < k
                                  for r in rows) / n for k in (1, 3, 5)}
    out["played_in_ours"] = {k: sum(r["ours_rank_of_played"] is not None and r["ours_rank_of_played"] < k
                                    for r in rows) / n for k in (1, 3, 5)}
    # Our top move vs the played move, judged as "good enough" (within 5 win% of best)
    out["good5"] = {who: sum(r["loss"][who] is not None and r["loss"][who] <= 5 for r in rows) / n
                    for who in ("played", "ours", "random")}
    by_class = {}
    for r in rows:
        c = r["classification"]["kind"]
        by_class.setdefault(c, []).append(r)
    out["by_class"] = {c: {"n": len(rs), "ours_loss": sum(r["loss"]["ours"] for r in rs) / len(rs),
                           "played_loss": sum(r["loss"]["played"] for r in rs) / len(rs)}
                       for c, rs in by_class.items()}
    return out


def format_summary(s, nodes):
    L = [f"Positions: {s['n']}, Stockfish {nodes:,} nodes per move. "
         f"Loss = Stockfish's win% for its best move minus win% for the move.\n",
         f"  {'move':<14} {'= SF best':>9} {'mean loss':>10} {'loss<=2':>8} {'loss<=5':>8} {'>=10':>6} {'>=20':>6}"]
    names = {"played": "strong player", "ours": "our top move", "random": "random move"}
    for who in ("played", "ours", "random"):
        x = s[who]
        L.append(f"  {names[who]:<14} {x['is_best']:>9.1%} {x['mean_loss']:>10.1f} {x['le2']:>8.1%} "
                 f"{s['good5'][who]:>8.1%} {x['ge10']:>6.1%} {x['ge20']:>6.1%}")
    d = s["disagree"]
    L.append(f"\nWhen our top move differs from the played move ({d['n']} positions), Stockfish says:")
    L.append(f"  ours better by > 2 win%: {d['ours_better']}   within 2: {d['equal']}   "
             f"played better by > 2: {d['played_better']}")
    L.append("\nStockfish's best move in our search ranking:  " +
             "  ".join(f"top-{k} {v:.1%}" for k, v in s["best_in_ours"].items()))
    L.append("Played move in our search ranking (same as bench_games):  " +
             "  ".join(f"top-{k} {v:.1%}" for k, v in s["played_in_ours"].items()))
    L.append("\nBy our classification:")
    for c, x in sorted(s["by_class"].items(), key=lambda kv: -kv[1]["n"]):
        L.append(f"  {c:<28} n={x['n']:>4}  our loss {x['ours_loss']:5.1f}  played loss {x['played_loss']:5.1f}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--positions", type=int, default=600)
    ap.add_argument("--plies", default=None, metavar="LO-HI",
                    help=f"plies to sample from (default {PLY_MIN}-{PLY_MAX}; opening slice: 0-23)")
    ap.add_argument("--source", choices=SOURCES, default="lichess", help="see bench_games.py")
    ap.add_argument("--min-elo", type=int, default=None, help="default: 2200 lichess, 2400 broadcast")
    ap.add_argument("--nodes", type=int, default=1_000_000)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    ap.add_argument("--save", help="write per-position rows as JSON")
    ap.add_argument("--no-book", action="store_true", help="search without the opening book")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="switch a search setting by name (a Python literal), for A/B runs")
    args = ap.parse_args(argv)
    rust_client.check_binary()
    pos = positions_from_pgn(args.path, args.positions, args.min_elo or DEFAULT_MIN_ELO[args.source],
                             source=args.source, plies=parse_plies(args.plies))
    print(f"{len(pos)} positions from {len({p['game'] for p in pos})} games ({args.source}, "
          f"mean Elo {sum(p['elo'] for p in pos) / len(pos):.0f})")
    with Pool(args.jobs, initializer=_init, initargs=(args.stockfish, args.nodes, not args.no_book,
                                                                  [(k, ast.literal_eval(v)) for k, v in (x.split("=", 1) for x in args.set)])) as pool:
        rows = pool.map(one, pos, chunksize=2)
    if args.save:
        with open(args.save, "w") as f:
            json.dump(rows, f)
    print(format_summary(summarize(rows), args.nodes))


if __name__ == "__main__":
    main()
