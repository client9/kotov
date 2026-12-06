"""
Client for the Rust engine (rust-engine/): analyses through the `human-chess-analyze`
binary, which reads one JSON request per line and writes one JSON response.

The response has the same shape as search.analyze_moves() ("ranked" rows with move, uci,
score, win, cand_index, reasons, pv; "stable", "verdict", "classification", "nodes"), so
benchmarks can switch engines with --rust.

Send the game's moves, not only the final FEN: repetition draws need the history. A puzzle
is its FEN plus the setup move; a board is its root FEN plus its move stack (analyze_board).

One engine process per Python process, started on first use (safe with multiprocessing:
each worker starts its own).
"""

import atexit
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "rust-engine", "src")
BIN = os.path.join(ROOT, "rust-engine", "target", "release", "human-chess-analyze")
BUILD = "cargo build --release --locked --manifest-path rust-engine/Cargo.toml"


def check_binary():
    """Raise if the binary is missing or older than a source file (a stale build)."""
    if not os.path.exists(BIN):
        raise RuntimeError(f"Rust engine not built: {BUILD}")
    built = os.path.getmtime(BIN)
    for d, _, files in os.walk(SRC):
        for f in files:
            if os.path.getmtime(os.path.join(d, f)) > built:
                raise RuntimeError(f"Rust engine older than {os.path.join(d, f)}: {BUILD}")


class Engine:
    def __init__(self, path=BIN):
        self.proc = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, bufsize=1)

    def request(self, req):
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f"Rust engine exited (code {self.proc.poll()})")
        r = json.loads(line)
        if "error" in r:
            raise ValueError(f"Rust engine: {r['error']} (request {req})")
        return r

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait()


_engine = None


def _get():
    global _engine
    if _engine is None:
        check_binary()
        _engine = Engine()
        atexit.register(_engine.close)
    return _engine


def analyze(fen=None, moves=(), depth=None, eval=None, book=None, threat=None,
            fallback_all=None, explain=False, set=None, book_draw=None):
    """Analyse the position after `moves` from `fen` (None: the initial position).
    Arguments left None take the engine's defaults (search.py's, by parity).
    `set`: search switches by their search.py names, e.g. {"LEAF_MATE": False}.
    `book_draw`: a number in [0, 1) choosing a book move in proportion to its games
    (search.py's book_choice="weighted" with rng.random() = book_draw); None: the most popular."""
    req = {"moves": list(moves), "explain": explain}
    if set:
        req["set"] = dict(set)
    for k, v in (("fen", fen), ("depth", depth), ("eval", eval), ("book", book),
                 ("threat", threat), ("fallback_all", fallback_all), ("book_draw", book_draw)):
        if v is not None:
            req[k] = v
    return _get().request(req)


def analyze_board(board, **kw):
    """analyze() for a python-chess board, with its move stack as the game history."""
    return analyze(fen=board.root().fen(), moves=[m.uci() for m in board.move_stack], **kw)


def evaluate(fen=None, moves=()):
    """The position's raw evaluation inputs, no search (for fit_weights.py), from White's
    side: phase, material, terms {name: White's count minus Black's}, quiet, structured."""
    req = {"moves": list(moves), "evaluate": True}
    if fen is not None:
        req["fen"] = fen
    return _get().request(req)
