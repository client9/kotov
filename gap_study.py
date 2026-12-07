"""
Gap study: does "several equal moves" mean what it says? Stockfish judges our classification.

For each game position: our ranked moves (cp, win%) and our classification; Stockfish's win%
(bench_stockfish's node limit and cache) for each ranked move; Stockfish's own second-best
move (a search with its best move excluded, cached under the key "not:<best>"). The report
compares our classification with Stockfish's top-2 gap, asks whether our cp gap between our
move and each re-searched alternative predicts Stockfish's win% gap, and reclassifies at
other win% scales.

Usage:
    python gap_study.py run [--positions data/positions/game_positions.json] --save out.json
    python gap_study.py report out.json
"""

import argparse
import json
import math
import shutil
from multiprocessing import Pool

import chess
import chess.engine
import numpy as np

import bench_stockfish as bs
import rust_client
from bench_positions import DEFAULT_SET

MATE = 90_000
KINDS = ["equal", "good", "only"]
OUR_KIND = {"several equal moves": "equal", "best of several good moves": "good", "only move": "only"}


def second_best(board, best):
    """Stockfish's best move other than `best`: (win% for the side to move, move); cached."""
    key = json.dumps([bs._engine_id, bs._nodes, board.chess960, board.root().fen(en_passant="fen"),
                      [m.uci() for m in board.move_stack], "not:" + best], separators=(",", ":"))
    row = bs._db.execute("SELECT win, best FROM sf WHERE k = ?", (key,)).fetchone()
    if row:
        return row[0], row[1]
    others = [m for m in board.legal_moves if m.uci() != best]
    if not others:
        return None, None
    bs._engine.configure({"Clear Hash": None})
    info = bs._engine.analyse(board, chess.engine.Limit(nodes=bs._nodes), root_moves=others)
    w, mv = bs._win_of(info, board.turn), info["pv"][0].uci()
    bs._db.execute("INSERT OR IGNORE INTO sf VALUES (?, ?, ?)", (key, w, mv))
    return w, mv


def one(p):
    board = chess.Board(p["fen"])
    best_win, best = bs._analyse(board)
    a = rust_client.analyze(fen=p["fen"], fallback_all=True)   # as bench_positions.py
    rows = []
    for r in a["ranked"]:
        sf = best_win if r["uci"] == best else bs._score_move(board, chess.Move.from_uci(r["uci"]))
        rows.append({"uci": r["uci"], "score": r["score"], "win": r["win"], "sf": sf})
    sf2, second = second_best(board, best)
    return {"fen": p["fen"], "phase": p["phase"], "kind": a["classification"]["kind"],
            "gap": a["classification"]["gap"], "verdict": a["verdict"], "stable": a["stable"],
            "sf_best": best, "sf_best_win": best_win, "sf_second": second, "sf_second_win": sf2,
            "ranked": rows}


def win(cp, scale):
    if abs(cp) >= MATE:
        return 100.0 if cp > 0 else 0.0
    return 50 + 50 * (2 / (1 + math.exp(-bs.WIN_K * scale * cp)) - 1)


def kind_of(gap, equal=5.0, only=20.0):
    return "equal" if gap < equal else "good" if gap < only else "only"


def spearman(x, y):
    rx, ry = np.argsort(np.argsort(x)), np.argsort(np.argsort(y))
    return float(np.corrcoef(rx, ry)[0, 1])


def report(rows):
    rows = [r for r in rows if len(r["ranked"]) >= 2]
    print(f"{len(rows)} positions with >= 2 ranked moves")
    # Stockfish's own gap; separate searches can score the second above the best (noise): 0.
    sfgap = np.array([max(0.0, r["sf_best_win"] - r["sf_second_win"]) if r["sf_second_win"] is not None
                      else 100.0 for r in rows])
    print("\nStockfish's own gap, best vs second best of all legal moves:")
    for lo, hi in [(0, 2), (2, 5), (5, 10), (10, 20), (20, 101)]:
        print(f"  [{lo:>3},{hi:>3}) {np.mean((sfgap >= lo) & (sfgap < hi)):6.1%}")
    sfk = np.array([kind_of(g) for g in sfgap])
    ours = np.array([OUR_KIND.get(r["kind"], "?") for r in rows])
    print("\nRows: our classification; columns: Stockfish's top-2 gap (< 5 / 5-20 / >= 20)")
    print(f"  {'':8}" + "".join(f"{b:>8}" for b in KINDS))
    for a in KINDS:
        print(f"  {a:8}" + "".join(f"{np.sum((ours == a) & (sfk == b)):>8}" for b in KINDS))

    loss = np.array([max(0.0, r["sf_best_win"] - r["ranked"][0]["sf"]) for r in rows])
    eq = ours == "equal"
    print(f"\nOur move's loss: 'several equal moves' {loss[eq].mean():.2f} (n={eq.sum()}), "
          f"others {loss[~eq].mean():.2f}")
    print(f"  of all {np.sum(loss >= 10)} moves losing 10+, {np.sum(eq & (loss >= 10))} were called equal")
    d12 = np.array([r["ranked"][0]["sf"] - r["ranked"][1]["sf"] for r in rows])
    print(f"  Stockfish on our #1 vs #2 when we call them equal: within 5 {np.mean(np.abs(d12[eq]) < 5):.1%}, "
          f"#1 better by 5+ {np.mean(d12[eq] >= 5):.1%}, #2 better by 5+ {np.mean(d12[eq] <= -5):.1%}")
    bad = [r for r, e, l in zip(rows, eq, loss) if e and l >= 10]
    listed = [r for r in bad if r["sf_best"] in [x["uci"] for x in r["ranked"]]]
    both = sum(r["sf_best_win"] - r["ranked"][1]["sf"] >= 10 for r in bad)
    print(f"  in those {len(bad)}: Stockfish's best among our ranked moves {len(listed)}, "
          f"our #2 also loses 10+ {both}, middlegame (phase >= 16) {sum(r['phase'] >= 16 for r in bad)}")

    pairs = [(r["ranked"][0], b) for r in rows for b in r["ranked"][1:]
             if max(abs(r["ranked"][0]["score"]), abs(b["score"])) < MATE]
    cpd = np.array([a["score"] - b["score"] for a, b in pairs], dtype=float)
    sfd = np.array([a["sf"] - b["sf"] for a, b in pairs])
    print(f"\n{len(pairs)} pairs (our move vs a re-searched alternative, no mate scores): "
          f"Spearman(our cp gap, Stockfish's win% gap) {spearman(cpd, sfd):.3f}")
    for lo, hi in [(0, 10), (10, 25), (25, 50), (50, 100), (100, 200), (200, 10**6)]:
        m = (cpd >= lo) & (cpd < hi)
        if m.sum():
            print(f"  our gap {lo:>3}-{hi if hi < 10**6 else '':<4} cp: n {m.sum():5}, Stockfish's gap mean "
                  f"{sfd[m].mean():5.1f} median {np.median(sfd[m]):5.1f}; ours better by 5+ "
                  f"{np.mean(sfd[m] >= 5):5.1%}, by 10+ {np.mean(sfd[m] >= 10):5.1%}")
    print("  win% scale for gaps (RMSE of our win% gap vs Stockfish's):")
    for s in [0.25, 0.5, 0.75, 1.0, 1.5]:
        g = np.array([win(a["score"], s) - win(b["score"], s) for a, b in pairs])
        print(f"    {s:4}: RMSE {np.sqrt(np.mean((g - sfd) ** 2)):5.2f}, mean gap {g.mean():5.2f} "
              f"(Stockfish {sfd.mean():5.2f})")

    print("\nOur classification at other win% scales vs Stockfish's:")
    for s in [0.5, 0.75, 1.0, 1.5, 2.0]:
        k = np.array([kind_of(win(r["ranked"][0]["score"], s) - win(r["ranked"][1]["score"], s))
                      for r in rows])
        print(f"  scale {s:4}: equal {np.mean(k == 'equal'):5.1%}, good {np.mean(k == 'good'):5.1%}, "
              f"only {np.mean(k == 'only'):5.1%}; same as Stockfish {np.mean(k == sfk):5.1%}")
    print(f"  Stockfish:  equal {np.mean(sfk == 'equal'):5.1%}, good {np.mean(sfk == 'good'):5.1%}, "
          f"only {np.mean(sfk == 'only'):5.1%}")
    for name, lo, hi in [("middlegame", 16, 99), ("late middlegame", 7, 16), ("endgame", 0, 7)]:
        m = np.array([lo <= r["phase"] < hi for r in rows])
        print(f"  {name:16} n {m.sum():4}: ours equal {np.mean(eq[m]):5.1%}, Stockfish equal "
              f"{np.mean(sfk[m] == 'equal'):5.1%}, our loss {loss[m].mean():5.2f}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--positions", default=DEFAULT_SET)
    r.add_argument("--save", required=True)
    r.add_argument("--nodes", type=int, default=1_000_000)
    r.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    r.add_argument("--jobs", type=int, default=10)
    p = sub.add_parser("report")
    p.add_argument("rows")
    args = ap.parse_args(argv)
    if args.cmd == "report":
        report(json.load(open(args.rows)))
        return
    rust_client.check_binary()
    positions = json.load(open(args.positions))["positions"]
    with Pool(args.jobs, initializer=bs._init, initargs=(args.stockfish, args.nodes)) as pool:
        rows = list(pool.imap(one, positions, chunksize=4))
    json.dump(rows, open(args.save, "w"))
    report(rows)


if __name__ == "__main__":
    main()
