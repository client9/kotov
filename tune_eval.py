"""
Tune the evaluation's term weights by the moves the search chooses (not by a static fit).

Static fits of the weights to Stockfish's evaluations (whole positions, or the ends of our
lines) improved the fit but never the play: changed weights change the search's lines, so
a static fit can't foresee which moves the search will choose. Here a weight vector is
judged by running the search and looking up how much the chosen move loses:

1. `table`: Stockfish judges every legal move of the tuning positions once (each move
   searched alone, `--nodes` per move; cached in data/cache/stockfish.sqlite). Tuning
   positions: game-position set C, even indices (the odd half is held out).
2. `score`: the decision search (no threat search, no explanation pass) with term
   multipliers (`TERM_<key>=factor`, on the bundled fitted weights) on the tuning
   positions; loss = Stockfish's best move minus the chosen move (win%).
3. `tune`: coordinate descent over the terms: each multiplier tried at x`--down` and
   x`--up`; a step is kept when the mean loss falls and the paired sign test on the
   tuning positions (moves better / worse by > 2 win%) reaches z >= `--min-z`. Passes
   repeat until none is kept. Log: `--log` (JSON lines).

The result is a set of multipliers to A/B on the held-out half and sets A and B with
`bench_positions.py run --set TERM_<key>=factor ...` (the keep rule, CLAUDE.md).

Usage:
    python tune_eval.py table [--nodes 200000] [--jobs 10]
    python tune_eval.py score [TERM_key=factor ...]
    python tune_eval.py tune [--log data/cache/tune_eval.jsonl] [--start TERM_key=f ...]
"""

import argparse
import json
import math
import os
import shutil
from multiprocessing import Pool

import chess

import bench_stockfish as bs
import rust_client

SET_C = "data/positions/game_positions_c.json"
TABLE = "data/cache/move_table_c.json"
DECISION = {"fallback_all": True, "explain": False, "threat": False}
# --explained: the whole move as the benchmark searches it (threat search, explanations).
EXPLAINED = {"fallback_all": True}


def tuning_positions(path=SET_C):
    """Set C's even-indexed positions (the odd half is held out)."""
    return json.load(open(path))["positions"][::2]


# --- 1. Stockfish's value of every legal move ----------------------------------------

def _table_init(stockfish, nodes):
    bs._init(stockfish, nodes, True)


def _table_one(fen):
    board = chess.Board(fen)
    return fen, {mv.uci(): bs._score_move(board, mv) for mv in board.legal_moves}


def build_table(nodes, jobs, stockfish):
    fens = [p["fen"] for p in tuning_positions()]
    table = {}
    if os.path.exists(TABLE):
        table = json.load(open(TABLE))
        if table.get("nodes") != nodes:
            raise SystemExit(f"{TABLE} was built with {table.get('nodes')} nodes")
    moves = table.setdefault("moves", {})
    todo = [fen for fen in fens if fen not in moves]
    with Pool(jobs, initializer=_table_init, initargs=(stockfish, nodes)) as pool:
        for i, (fen, wins) in enumerate(pool.imap_unordered(_table_one, todo, chunksize=4), 1):
            moves[fen] = wins
            if i % 250 == 0 or i == len(todo):
                print(f"  {i} / {len(todo)} positions", flush=True)
                table["nodes"] = nodes
                json.dump(table, open(TABLE, "w"))
    table["nodes"] = nodes
    json.dump(table, open(TABLE, "w"))
    print(f"{len(moves)} positions, {sum(len(w) for w in moves.values())} moves -> {TABLE}")


# --- 2. Loss of the chosen moves -----------------------------------------------------

def _choose(args):
    fen, switches, explained = args
    if explained:
        a = rust_client.analyze(fen=fen, set=switches, **EXPLAINED)
    else:
        a = rust_client.analyze(fen=fen, set={**switches, "AB_EXPLAIN": 0}, **DECISION)
    return a["ranked"][0]["uci"] if a["ranked"] else None


class Scorer:
    def __init__(self, jobs, explained=False):
        self.explained = explained
        table = json.load(open(TABLE))["moves"]
        self.fens = [p["fen"] for p in tuning_positions() if p["fen"] in table]
        self.table = table
        self.pool = Pool(jobs)

    def losses(self, switches):
        chosen = self.pool.map(_choose, [(fen, switches, self.explained) for fen in self.fens],
                               chunksize=8)
        out = []
        for fen, mv in zip(self.fens, chosen):
            wins = self.table[fen]
            out.append(max(wins.values()) - wins.get(mv, min(wins.values())))
        return out


def paired(old, new, margin=2.0):
    better = sum(n < o - margin for o, n in zip(old, new))
    worse = sum(n > o + margin for o, n in zip(old, new))
    z = (better - worse) / math.sqrt(better + worse) if better + worse else 0.0
    return better, worse, z


def mean(xs):
    return sum(xs) / len(xs)


# --- 3. Coordinate descent -----------------------------------------------------------

def switches_of(multipliers):
    return {f"TERM_{term}": round(f, 4) for term, f in multipliers.items() if f != 1.0}


def tune(scorer, terms, start, down, up, min_z, log_path, max_passes):
    current = dict(start)
    base = scorer.losses(switches_of(current))
    print(f"start {switches_of(current)}: mean loss {mean(base):.3f} on {len(base)} positions", flush=True)
    log = open(log_path, "a")
    log.write(json.dumps({"start": current, "loss": mean(base)}) + "\n")
    for n in range(1, max_passes + 1):
        kept = 0
        for term in terms:
            tried = []
            for factor in (down, up):
                trial = {**current, term: round(current.get(term, 1.0) * factor, 4)}
                losses = scorer.losses(switches_of(trial))
                better, worse, z = paired(base, losses)
                tried.append((mean(losses), z, better, worse, trial, losses, factor))
                log.write(json.dumps({"pass": n, "term": term, "factor": factor,
                                      "multiplier": trial[term], "loss": mean(losses),
                                      "better": better, "worse": worse, "z": z}) + "\n")
                log.flush()
            loss, z, better, worse, trial, losses, factor = min(tried, key=lambda t: t[0])
            if loss < mean(base) and z >= min_z:
                current, base = trial, losses
                kept += 1
                print(f"  pass {n} {term} x{factor}: -> {trial[term]}, loss {loss:.3f}, "
                      f"{better} / {worse} (z {z:+.1f})  kept", flush=True)
            else:
                print(f"  pass {n} {term}: best x{factor} loss {loss:.3f} (z {z:+.1f})", flush=True)
        log.write(json.dumps({"pass_end": n, "multipliers": current, "loss": mean(base)}) + "\n")
        log.flush()
        print(f"pass {n}: {kept} kept; loss {mean(base):.3f}; {switches_of(current)}", flush=True)
        if not kept:
            break
    return current


def parse_switches(items):
    out = {}
    for item in items:
        name, value = item.split("=")
        out[name.removeprefix("TERM_")] = float(value)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("table")
    t.add_argument("--nodes", type=int, default=200_000)
    t.add_argument("--jobs", type=int, default=10)
    t.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    s = sub.add_parser("score")
    s.add_argument("switches", nargs="*", metavar="TERM_key=factor")
    s.add_argument("--jobs", type=int, default=10)
    s.add_argument("--explained", action="store_true",
                    help="search the whole move as the benchmark does (threat, explanations; ~4x slower)")
    u = sub.add_parser("tune")
    u.add_argument("--terms", nargs="*", help="default: every tunable term with a weight")
    u.add_argument("--start", nargs="*", default=[], metavar="TERM_key=factor")
    u.add_argument("--down", type=float, default=0.67)
    u.add_argument("--up", type=float, default=1.5)
    u.add_argument("--min-z", type=float, default=1.0)
    u.add_argument("--passes", type=int, default=3)
    u.add_argument("--log", default="data/cache/tune_eval.jsonl")
    u.add_argument("--jobs", type=int, default=10)
    u.add_argument("--explained", action="store_true",
                    help="search the whole move as the benchmark does (threat, explanations; ~4x slower)")
    args = ap.parse_args(argv)
    rust_client.check_binary()
    if args.cmd == "table":
        build_table(args.nodes, args.jobs, args.stockfish)
        return
    scorer = Scorer(args.jobs, args.explained)
    if args.cmd == "score":
        losses = scorer.losses(switches_of(parse_switches(args.switches)))
        print(f"mean loss {mean(losses):.3f} on {len(losses)} positions; "
              f">= 10: {sum(x >= 10 for x in losses)}, >= 30: {sum(x >= 30 for x in losses)}")
        if args.switches:
            base = scorer.losses({})
            better, worse, z = paired(base, losses)
            print(f"vs the bundled weights ({mean(base):.3f}): better / worse by > 2 win% "
                  f"{better} / {worse} (z {z:+.1f})")
        return
    # Terms with a fitted weight (a multiplier on a zero weight changes nothing).
    fitted = json.load(open("fitted_weights.json"))["multipliers"]
    terms = args.terms or [term["term"] for term in rust_client.terms()
                           if not term["fixed"] and fitted.get(term["term"], 0) > 0]
    start = parse_switches(args.start)
    final = tune(scorer, terms, start, args.down, args.up, args.min_z, args.log, args.passes)
    print("final:", " ".join(f"--set {k}={v}" for k, v in switches_of(final).items()))


if __name__ == "__main__":
    main()
