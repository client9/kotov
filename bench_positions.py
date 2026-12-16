"""
Game-position benchmark: a fixed set of positions from our own games against Stockfish,
re-searched by the current engine and judged by Stockfish. Deterministic and paired.

Why: a 60-game sweep (bench_play.py) can't judge a change. The unchanged engine replayed
a sweep 27.5 / 60 after 31.5, with mean loss 3.40 after 3.11, because Stockfish's
limited levels aren't deterministic and the games diverge (git show cc9485d:docs/experiments.md). Here
the positions are fixed and Stockfish only judges, so two engine versions differ only
where they choose different moves. The positions are the ones our engine reaches
against bots (unlike master games): mostly middlegames, out of book.

  build: sample positions where our engine moved, out of book, from the sweep runs'
         results.json + PGNs; written once and kept fixed (data/positions/). --half 1|2
         takes the games of half the openings only, so that the other half can be used for
         training: openings whose games share a position stay together (opening_halves),
         and the set records its openings, which eval_corpus.py leaves out.
  run:   our top move per position; loss = Stockfish's win% for its best move minus
         win% for ours (side to move, Lichess curve), as in bench_stockfish.py, with
         the same Stockfish cache (data/cache/stockfish.sqlite): reruns analyse only
         new moves. --compare: paired comparison with an earlier --save: the paired
         mean of the loss change with its t (the keep test since 2026-12-15, from
         MIN_CHANGED changed moves), and the sign test on positions where the loss changed
         by more than 2 win% (reported, not the test).

Usage:
    python bench_positions.py build data/played/sweep-* [--n 1000] [--seed 1]
    python bench_positions.py build data/played/sweep-20261211-ev2 --half 1 --n 10000 --exclude ... --out ...
    python bench_positions.py run [--save out.json] [--compare old.json] [--jobs 10]
    python bench_positions.py run --uci path/to/stockfish11 --go depth=4   (another engine moves)
"""

import argparse
import ast
import json
import math
import os
import random
import shutil
from multiprocessing import Pool

import chess
import chess.engine
import chess.pgn

import bench_stockfish as bs
import eval_corpus
import rust_client

DEFAULT_SET = os.path.join("data", "positions", "game_positions.json")
_SEARCH = {}      # extra analyze arguments (--depth, --eval), set in each worker
_CONSTS = {}      # --set switches, sent to the Rust engine with each request
_UCI = {}         # --uci: another engine picks the move instead of ours ("engine", "limit")
CHANGE = 2.0      # win%: a loss difference larger than this counts as better / worse
MIN_CHANGED = 200  # fewer changed moves: the paired t's standard error is unreliable


def read_games(run):
    """A sweep run's games: (record in results.json, python-chess game)."""
    path = os.path.join(run, "results.json")
    if not os.path.exists(path):
        return
    for g in json.load(open(path))["games"]:
        with open(g["pgn"]) as f:
            yield g, chess.pgn.read_game(f)


def our_positions(g, game):
    """(ply, board, move) where our engine searched: out of book, with a choice. The board is
    reused: copy it to keep it."""
    ours = {m["ply"] for m in g["our_moves"] if not m["book"]}
    b = game.board()
    for i, mv in enumerate(game.mainline_moves(), start=1):
        if i in ours and b.legal_moves.count() >= 2:
            yield i, b, mv
        b.push(mv)


def opening_groups(positions):
    """Openings in groups that share no position. `positions`: {opening: set of EPDs}."""
    parent = {o: o for o in positions}

    def root(o):
        while parent[o] != o:
            o = parent[o]
        return o

    first = {}
    for o in sorted(positions):
        for epd in positions[o]:
            if epd in first:
                parent[root(o)] = root(first[epd])
            else:
                first[epd] = o
    groups = {}
    for o in sorted(positions):
        groups.setdefault(root(o), []).append(o)
    return sorted(groups.values())


def opening_halves(runs, seed):
    """The runs' openings in two halves with about as many positions each, no position in
    both: whole groups, in random order, each to the smaller half."""
    positions, size = {}, {}
    for run in runs:
        for g, game in read_games(run):
            epds = positions.setdefault(g["opening"], set())
            plies = [i for i, _, _ in our_positions(g, game)]
            size[g["opening"]] = size.get(g["opening"], 0) + len(plies)
            # Every position either half can use: ours, and both sides' from ply 8, where
            # eval_corpus.py starts.
            start = min([eval_corpus.MIN_PLY, *(i - 1 for i in plies)])
            b = game.board()
            for done, mv in enumerate(game.mainline_moves(), start=1):
                b.push(mv)
                if done >= start:
                    epds.add(b.epd())
    groups = opening_groups(positions)
    random.Random(seed).shuffle(groups)
    halves, total = ([], []), [0, 0]
    for group in groups:
        k = int(total[1] < total[0])
        halves[k].extend(group)
        total[k] += sum(size[o] for o in group)
    return sorted(halves[0]), sorted(halves[1])


def build(runs, n, seed, out, exclude=(), half=None):
    seen, pool = set(), []
    for path in exclude:          # positions already in another set: a disjoint second set
        seen |= {chess.Board(p["fen"]).epd() for p in json.load(open(path))["positions"]}
    openings = opening_halves(runs, seed)[half - 1] if half else None
    for run in sorted(runs):
        for g, game in read_games(run):
            if openings is not None and g["opening"] not in openings:
                continue
            for i, b, mv in our_positions(g, game):
                key = b.epd()
                if key not in seen:
                    seen.add(key)
                    pool.append({"fen": b.fen(), "run": os.path.basename(run.rstrip("/")),
                                 "game": os.path.basename(g["pgn"]), "ply": i,
                                 "phase": rust_client.game_phase(b), "played": mv.uci()})
    rng = random.Random(seed)
    pos = rng.sample(pool, min(n, len(pool)))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump({"runs": sorted(os.path.basename(r.rstrip("/")) for r in runs), "seed": seed,
                   "pool": len(pool), **({"openings": openings} if half else {}),
                   "positions": pos}, f, indent=0)
    print(f"{len(pos)} positions (of {len(pool)} distinct out-of-book positions where our engine "
          f"moved) -> {out}")


def one(p):
    board = chess.Board(p["fen"])
    best_win, best_uci = bs._analyse(board)
    if _UCI:
        ours, kind = _uci_move(board), "uci"
    else:
        # As in games (play.py); positions are FENs, no history.
        a = rust_client.analyze(fen=p["fen"], fallback_all=True, set=_CONSTS, **_SEARCH)
        ours = a["ranked"][0]["uci"] if a["ranked"] else None
        kind = a["classification"]["kind"]
    w = best_win if ours == best_uci else bs._score_move(board, chess.Move.from_uci(ours))
    return {"fen": p["fen"], "phase": p["phase"], "best": best_uci, "ours": ours,
            "loss": max(0.0, best_win - w), "kind": kind}


def _uci_move(board):
    """The --uci engine's move: a fresh search (hash cleared), one thread. Engines without
    Stockfish's "Clear Hash" option (Clockwork) get a new game for each position instead
    (python-chess sends ucinewgame)."""
    engine = _UCI["engine"]
    if "Clear Hash" in engine.options:
        engine.configure({"Clear Hash": None})
        return engine.play(board, _UCI["limit"]).move.uci()
    return engine.play(board, _UCI["limit"], game=object()).move.uci()


def _init(stockfish, nodes, search_args, consts=(), uci=None):
    bs._init(stockfish, nodes, True)
    _SEARCH.update(search_args)
    _CONSTS.update(consts)
    if uci:
        path, go = uci
        _UCI["engine"] = chess.engine.SimpleEngine.popen_uci(path)
        _UCI["engine"].configure({"Threads": 1, "Hash": 16})
        _UCI["limit"] = chess.engine.Limit(**{k: int(v) for k, v in (x.split("=") for x in go.split(","))})


def phase_name(ph):
    return "middlegame (16-24)" if ph >= 16 else "late middlegame (7-15)" if ph >= 7 else "endgame (0-6)"


def summary(rows):
    L = [f"{'':24} {'n':>5} {'mean loss':>9} {'=SF best':>8} {'>=10':>6} {'>=20':>6} {'>=30':>6}"]
    groups = [("all", rows)] + [(name, [r for r in rows if phase_name(r["phase"]) == name])
                                for name in ("middlegame (16-24)", "late middlegame (7-15)", "endgame (0-6)")]
    for name, rs in groups:
        if not rs:
            continue
        ls = [r["loss"] for r in rs]
        L.append(f"{name:24} {len(rs):>5} {sum(ls) / len(ls):>9.2f} "
                 f"{sum(r['ours'] == r['best'] for r in rs) / len(rs):>8.1%} "
                 f"{sum(l >= 10 for l in ls):>6} {sum(l >= 20 for l in ls):>6} {sum(l >= 30 for l in ls):>6}")
    return "\n".join(L)


def paired_t(pairs):
    """(mean, standard error, t) of the loss change new - old over the pairs; t > 0 when the
    new moves lose less."""
    d = [b["loss"] - a["loss"] for a, b in pairs]
    mean = sum(d) / len(d)
    var = sum((x - mean) ** 2 for x in d) / (len(d) - 1) if len(d) > 1 else 0.0
    se = math.sqrt(var / len(d))
    return mean, se, (-mean / se if se else 0.0)


def compare(old_rows, rows):
    old = {r["fen"]: r for r in old_rows}
    pairs = [(old[r["fen"]], r) for r in rows if r["fen"] in old]
    changed = [(a, b) for a, b in pairs if a["ours"] != b["ours"]]
    better = [(a, b) for a, b in changed if b["loss"] + CHANGE < a["loss"]]
    worse = [(a, b) for a, b in changed if a["loss"] + CHANGE < b["loss"]]
    z = (len(better) - len(worse)) / math.sqrt(len(better) + len(worse)) if better or worse else 0.0
    d = sum(b["loss"] - a["loss"] for a, b in pairs) / len(pairs)
    L = [f"Paired comparison on {len(pairs)} positions (old -> new):",
         f"  move changed in {len(changed)}; better by > {CHANGE:g} win%: {len(better)}, worse: {len(worse)}"
         f"   (z = {z:+.1f}{': noise' if abs(z) < 2 else ''})",
         f"  mean loss {sum(a['loss'] for a, _ in pairs) / len(pairs):.2f} -> "
         f"{sum(b['loss'] for _, b in pairs) / len(pairs):.2f} ({d:+.2f})"]
    mean, se, t = paired_t(pairs)
    verdict = (f"too few changed moves (< {MIN_CHANGED}) for the t" if len(changed) < MIN_CHANGED
               else "better" if t >= 2 else "worse" if t <= -2 else "noise")
    L.append(f"  paired mean {mean:+.3f} (standard error {se:.3f}): t = {t:+.2f}: {verdict}"
             f"   [keep test: t >= 2]")
    for title, xs in (("biggest gains", sorted(better, key=lambda p: p[1]["loss"] - p[0]["loss"])),
                      ("biggest losses", sorted(worse, key=lambda p: p[0]["loss"] - p[1]["loss"]))):
        if xs:
            L.append(f"  {title}:")
            for a, b in xs[:5]:
                L.append(f"    {a['ours']} ({a['loss']:.0f}) -> {b['ours']} ({b['loss']:.0f})  {b['fen']}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("runs", nargs="+")
    b.add_argument("--n", type=int, default=1000)
    b.add_argument("--seed", type=int, default=1)
    b.add_argument("--out", default=DEFAULT_SET)
    b.add_argument("--exclude", nargs="*", default=[], help="position sets whose positions to leave out")
    b.add_argument("--half", type=int, choices=(1, 2),
                   help="only the games of half the openings (split by --seed)")
    r = sub.add_parser("run")
    r.add_argument("--positions", default=DEFAULT_SET)
    r.add_argument("--limit", type=int)
    r.add_argument("--nodes", type=int, default=1_000_000)
    r.add_argument("--jobs", type=int, default=10)
    r.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    r.add_argument("--depth", type=int, help="search depth (default: the engine's)")
    r.add_argument("--eval", choices=rust_client.EVALS, help="evaluation (default: the engine's)")
    r.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                   help="switch a search setting by name (search::Options::set; a Python literal), "
                        "for A/B runs, e.g. LEAF_MATE=False")
    r.add_argument("--uci", metavar="PATH",
                   help="another UCI engine picks the move instead of ours (e.g. Stockfish 11, to "
                        "compare a classical evaluation at the same depth)")
    r.add_argument("--go", default="depth=4", metavar="LIMIT",
                   help="the --uci engine's search limit: depth=N or nodes=N (default depth=4)")
    r.add_argument("--save")
    r.add_argument("--compare")
    args = ap.parse_args(argv)
    if args.cmd == "build":
        return build(args.runs, args.n, args.seed, args.out, args.exclude, args.half)
    if not args.uci:
        rust_client.check_binary()
    pos = json.load(open(args.positions))["positions"][:args.limit]
    search_args = {k: v for k, v in (("depth", args.depth), ("eval", args.eval)) if v is not None}
    with Pool(args.jobs, initializer=_init, initargs=(args.stockfish, args.nodes, search_args,
                                                                     [(k, ast.literal_eval(v)) for k, v in (x.split("=", 1) for x in args.set)],
                                                                     (args.uci, args.go) if args.uci else None)) as pool:
        rows = pool.map(one, pos, chunksize=2)
    if args.save:
        with open(args.save, "w") as f:
            json.dump(rows, f)
    mover = f"{args.uci} ({args.go})" if args.uci else "our top move"
    print(f"{len(rows)} game positions ({args.positions}), Stockfish {args.nodes:,} nodes per move. "
          f"Loss = Stockfish's win% for its best move minus win% for {mover}.\n")
    print(summary(rows))
    if args.compare:
        print("\n" + compare(json.load(open(args.compare)), rows))


if __name__ == "__main__":
    main()
