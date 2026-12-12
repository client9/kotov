"""
Training positions for the evaluation fit, and their Stockfish labels
(docs/plan-eval-rebuild.md, step 0).

Sources (each written to data/cache/corpus/<name>.jsonl, one {"fen", "source", "group"} per
line; "group" keeps correlated positions on one side of the fit's hold-out split: a game's
positions, a root's leaves):
  lichess  quiet positions from the Lichess evaluation database (`make evals`; only the FENs
           are used: every source is labelled the same way, by `label`).
  games    quiet positions from our own games (sweep runs' PGNs), both sides, from ply 8.
  leaves   quiet positions the decision search evaluates (the engine's LEAF_SAMPLE switch),
           searched from the positions of a corpus file: the positions the evaluation
           actually judges, which a fit on game positions alone never sees.

Every source leaves out the positions of the benchmark sets (data/positions/*.json), and
callers must not pass the sweep runs those sets come from (set C: sweep-20261207-c; set D:
sweep-20261210-d): neighbouring positions of one game would leak into the test. A set built
from half of a run's openings (set E: sweep-20261211-ev2) records them; `games` leaves
those games out and uses the rest.

"Quiet": the engine's own test (not in check, no capture that wins material by SEE), as
fit_weights.py uses.

label: Stockfish (Threads 1, hash cleared per position) at a fixed node count; results in
data/cache/labels.sqlite keyed by engine name, nodes and FEN, so reruns label only new
positions. 50k nodes (2026-12-10, 300 quiet Lichess positions): correlation with Lichess's
deep evaluation 0.977 (200k: 0.984, 1M: 0.986), no bias; about 0.15 s per position.

Usage:
    python eval_corpus.py lichess data/evals/evals_sample.jsonl --out lichess
    python eval_corpus.py games data/played/sweep-20261208-play --out games
    python eval_corpus.py leaves games --out leaves [--per-root 10] [--nodes 50000]
    python eval_corpus.py label lichess games leaves [--nodes 50000] [--jobs 8]
    python eval_corpus.py stats lichess games leaves
"""

import argparse
import glob
import json
import math
import os
import random
import shutil
import sqlite3
import sys
import time
from multiprocessing import Pool

import chess
import chess.engine
import chess.pgn

import rust_client

CORPUS_DIR = os.path.join("data", "cache", "corpus")
LABELS = os.path.join("data", "cache", "labels.sqlite")
WIN_K = 0.00368208          # Lichess's win% curve, as the engine's win_probability
MIN_PLY = 8


def corpus_path(name):
    return name if name.endswith(".jsonl") else os.path.join(CORPUS_DIR, name + ".jsonl")


def read_corpus(name):
    with open(corpus_path(name)) as f:
        return [json.loads(line) for line in f]


def write_corpus(name, rows):
    os.makedirs(CORPUS_DIR, exist_ok=True)
    with open(corpus_path(name), "w") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    print(f"wrote {len(rows)} positions to {corpus_path(name)}")


def test_set_epds():
    """EPDs (no move counters) of every benchmark position: excluded from training."""
    epds = set()
    for path in glob.glob(os.path.join("data", "positions", "*.json")):
        for p in json.load(open(path))["positions"]:
            epds.add(chess.Board(p["fen"]).epd())
    return epds


def held_out_openings():
    """{run: openings whose games a benchmark set comes from}, for sets built from half of a
    run's openings (bench_positions.py build --half)."""
    held = {}
    for path in glob.glob(os.path.join("data", "positions", "*.json")):
        s = json.load(open(path))
        for run in s["runs"] if "openings" in s else ():
            held.setdefault(run, set()).update(s["openings"])
    return held


def _quiet(fen):
    """The FEN if the engine accepts the position and calls it quiet, else None."""
    try:
        return fen if rust_client.evaluate(fen)["quiet"] else None
    except ValueError:      # positions the engine refuses (Chess960 castling rights, ...)
        return None


def keep_quiet(items, jobs):
    with Pool(jobs) as pool:
        quiet = pool.map(_quiet, [fen for fen, _ in items], chunksize=200)
    return [item for item, q in zip(items, quiet) if q]


def dedupe(items, exclude):
    """(fen, group) pairs, first of each position (EPD), none of `exclude`."""
    seen, out = set(exclude), []
    for fen, group in items:
        epd = chess.Board(fen).epd()
        if epd not in seen:
            seen.add(epd)
            out.append((fen, group))
    return out


# --- sources ----------------------------------------------------------------------------

def from_lichess(path, limit):
    fens = []
    with open(path) as f:
        for line in f:
            fen = json.loads(line)["fen"] + " 0 1"
            fens.append((fen, fen))
            if limit and len(fens) >= limit:
                break
    return fens


def from_games(runs):
    fens, held = [], held_out_openings()
    for run in runs:
        test = held.get(os.path.basename(run.rstrip("/")), ())
        skip = set()
        if test:
            games = json.load(open(os.path.join(run, "results.json")))["games"]
            skip = {os.path.basename(g["pgn"]) for g in games if g["opening"] in test}
            print(f"{run}: {len(skip)} of {len(games)} games left out (a benchmark set's openings)")
        for pgn in sorted(glob.glob(os.path.join(run, "*.pgn"))):
            if os.path.basename(pgn) in skip:
                continue
            game = chess.pgn.read_game(open(pgn))
            board = game.board()
            for ply, move in enumerate(game.mainline_moves()):
                board.push(move)
                if ply + 1 >= MIN_PLY and not board.is_game_over():
                    fens.append((board.fen(), os.path.join(os.path.basename(run.rstrip("/")),
                                                           os.path.basename(pgn))))
    return fens


_LEAVES = {}


def _leaves_init(nodes, rate, per_root, seed):
    _LEAVES.update(nodes=nodes, rate=rate, per_root=per_root, seed=seed)


def _leaves_one(root):
    """A sample of the positions the decision search evaluates from a root (quiet ones),
    each with the root's group."""
    fen, group = root
    try:
        a = rust_client.analyze(fen=fen, explain=False, threat=False, stats=True, book=False,
                                set={"LEAF_SAMPLE": _LEAVES["rate"], "AB_NODES": _LEAVES["nodes"]})
    except ValueError:
        return []
    leaves = sorted(set(a["stats"].get("leaves", [])))
    random.Random(f"{_LEAVES['seed']}:{fen}").shuffle(leaves)
    out = []
    for leaf in leaves:
        if len(out) >= _LEAVES["per_root"]:
            break
        if _quiet(leaf):
            out.append((leaf, group))
    return out


def from_leaves(roots, nodes, rate, per_root, seed, jobs):
    with Pool(jobs, initializer=_leaves_init, initargs=(nodes, rate, per_root, seed)) as pool:
        out = []
        for i, leaves in enumerate(pool.imap(_leaves_one, roots, chunksize=8)):
            out += leaves
            if (i + 1) % 2000 == 0:
                print(f"  {i + 1}/{len(roots)} roots, {len(out)} leaves", flush=True)
    return out


# --- labels -----------------------------------------------------------------------------

def win(cp):
    return 50 + 50 * (2 / (1 + math.exp(-WIN_K * cp)) - 1)


def open_labels():
    os.makedirs(os.path.dirname(LABELS), exist_ok=True)
    db = sqlite3.connect(LABELS, timeout=60, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS labels (engine TEXT, nodes INTEGER, fen TEXT, "
               "cp INTEGER, mate INTEGER, win REAL, PRIMARY KEY (engine, nodes, fen))")
    return db


_SF = {}


def _label_init(path, nodes):
    engine = chess.engine.SimpleEngine.popen_uci(path)
    engine.configure({"Threads": 1, "Hash": 16})
    _SF.update(engine=engine, nodes=nodes)


def _label_one(fen):
    """(fen, cp, mate, win%), the side to move's view."""
    board = chess.Board(fen)
    engine = _SF["engine"]
    engine.configure({"Clear Hash": None})
    score = engine.analyse(board, chess.engine.Limit(nodes=_SF["nodes"]))["score"].pov(board.turn)
    if score.is_mate():
        mate = score.mate()
        return fen, None, mate, 100.0 if mate > 0 else 0.0
    cp = score.score()
    return fen, cp, None, win(cp)


def engine_name(path):
    engine = chess.engine.SimpleEngine.popen_uci(path)
    name = engine.id.get("name", "stockfish")
    engine.quit()
    return name


def label(names, path, nodes, jobs):
    db = open_labels()
    name = engine_name(path)
    done = {row[0] for row in db.execute("SELECT fen FROM labels WHERE engine = ? AND nodes = ?",
                                         (name, nodes))}
    todo = []
    for n in names:
        todo += [r["fen"] for r in read_corpus(n) if r["fen"] not in done]
    todo = list(dict.fromkeys(todo))
    print(f"{name}, {nodes} nodes: {len(todo)} positions to label ({len(done)} already)", flush=True)
    start = time.time()
    with Pool(jobs, initializer=_label_init, initargs=(path, nodes)) as pool:
        batch = []
        for i, row in enumerate(pool.imap_unordered(_label_one, todo, chunksize=16)):
            batch.append((name, nodes) + row)
            if len(batch) >= 500 or i + 1 == len(todo):
                db.executemany("INSERT OR IGNORE INTO labels VALUES (?, ?, ?, ?, ?, ?)", batch)
                batch = []
            if (i + 1) % 10000 == 0:
                rate = (i + 1) / (time.time() - start)
                print(f"  {i + 1}/{len(todo)} ({rate:.0f}/s, {(len(todo) - i - 1) / rate / 3600:.1f} h left)",
                      flush=True)


def load_labels(nodes=50_000, engine=None):
    """{fen: (cp, mate, win%)} for one engine and node count (default: the only engine)."""
    db = open_labels()
    if engine is None:
        engines = [r[0] for r in db.execute("SELECT DISTINCT engine FROM labels WHERE nodes = ?", (nodes,))]
        if len(engines) != 1:
            raise ValueError(f"labels from {engines}: pass engine=")
        engine = engines[0]
    return {fen: (cp, mate, w) for fen, cp, mate, w in
            db.execute("SELECT fen, cp, mate, win FROM labels WHERE engine = ? AND nodes = ?", (engine, nodes))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lichess")
    p.add_argument("evals")
    p.add_argument("--out", required=True)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--jobs", type=int, default=8)
    p = sub.add_parser("games")
    p.add_argument("runs", nargs="+")
    p.add_argument("--out", required=True)
    p.add_argument("--jobs", type=int, default=8)
    p = sub.add_parser("leaves")
    p.add_argument("roots", help="a corpus name whose positions are searched")
    p.add_argument("--out", required=True)
    p.add_argument("--nodes", type=int, default=50_000, help="decision-search budget per root")
    p.add_argument("--rate", type=int, default=100, help="LEAF_SAMPLE: about one in RATE evaluations")
    p.add_argument("--per-root", type=int, default=10)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--engine", help="another engine build (one with the LEAF_SAMPLE switch)")
    p = sub.add_parser("label")
    p.add_argument("names", nargs="+")
    p.add_argument("--nodes", type=int, default=50_000)
    p.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    p.add_argument("--jobs", type=int, default=8)
    p = sub.add_parser("stats")
    p.add_argument("names", nargs="+")
    p.add_argument("--nodes", type=int, default=50_000)
    args = ap.parse_args(argv)

    if args.cmd == "label":
        label(args.names, args.stockfish, args.nodes, args.jobs)
        return
    if args.cmd == "stats":
        db = open_labels()
        labelled = {r[0] for r in db.execute("SELECT fen FROM labels WHERE nodes = ?", (args.nodes,))}
        for n in args.names:
            rows = read_corpus(n)
            print(f"{n}: {len(rows)} positions, {sum(r['fen'] in labelled for r in rows)} labelled")
        return

    if getattr(args, "engine", None):
        rust_client.use_engine(args.engine)
    rust_client.check_binary()
    exclude = test_set_epds()
    if args.cmd == "lichess":
        fens = from_lichess(args.evals, args.limit)
    elif args.cmd == "games":
        bad = [r for r in args.runs if os.path.basename(r.rstrip("/")) in ("sweep-20261207-c", "sweep-20261210-d")]
        if bad:
            sys.exit(f"{bad}: the source of a benchmark set")
        fens = from_games(args.runs)
    else:
        roots = [(r["fen"], r.get("group", r["fen"])) for r in read_corpus(args.roots)]
        fens = from_leaves(roots, args.nodes, args.rate, args.per_root, args.seed, args.jobs)
    print(f"{len(fens)} positions", flush=True)
    fens = dedupe(fens, exclude)
    if args.cmd != "leaves":            # leaves are filtered while sampled
        fens = keep_quiet(fens, args.jobs)
    write_corpus(args.out, [{"fen": f, "source": args.cmd, "group": g} for f, g in fens])


if __name__ == "__main__":
    main()
