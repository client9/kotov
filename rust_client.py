"""
Client for the Rust engine (rust-engine/): analyses through the `human-chess-analyze`
binary, which reads one JSON request per line and writes one JSON response.

The response has the same shape as search.analyze_moves() ("ranked" rows with move, uci,
score, win, cand_index, reasons, pv; "stable", "verdict", "classification", "nodes"), so
the Python tools can use either engine (engine.py; --python for the reference).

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
# Data compiled into the binary (include_str!): a change needs a rebuild.
BUNDLED = [os.path.join(ROOT, p) for p in (
    "fitted_weights.json", "data/book/book.json",
    *(f"data/openings/{x}.tsv" for x in "abcde"))]
BIN = os.path.join(ROOT, "rust-engine", "target", "release", "human-chess-analyze")
BUILD = "cargo build --release --locked --manifest-path rust-engine/Cargo.toml"


def check_binary():
    """Raise if the binary is missing or older than a source or bundled data file (a stale
    build). `make rust` (or the make targets that use the engine) rebuilds it."""
    if not os.path.exists(BIN):
        raise RuntimeError(f"Rust engine not built: {BUILD}")
    built = os.path.getmtime(BIN)
    sources = [os.path.join(d, f) for d, _, files in os.walk(SRC) for f in files] + BUNDLED
    for path in sources:
        if os.path.exists(path) and os.path.getmtime(path) > built:
            raise RuntimeError(f"Rust engine older than {path}: {BUILD}")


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


def _history(board):
    """(FEN, UCI moves) for a board: its root plus its move stack. A null move (a pass in a
    main line) isn't a game move: the history then starts after the last one."""
    stack = board.move_stack
    last_pass = max((i for i, m in enumerate(stack) if not m), default=None)
    if last_pass is None:
        return board.root().fen(), [m.uci() for m in stack]
    b = board.copy()
    for _ in range(len(stack) - last_pass - 1):
        b.pop()
    return b.fen(), [m.uci() for m in stack[last_pass + 1:]]


def analyze_board(board, **kw):
    """analyze() for a python-chess board, with its move stack as the game history."""
    fen, moves = _history(board)
    return analyze(fen=fen, moves=moves, **kw)


def evaluate(fen=None, moves=()):
    """The position's raw evaluation inputs, no search (for fit_weights.py), from White's
    side: phase, material, terms {name: White's count minus Black's}, quiet, structured."""
    req = {"moves": list(moves), "evaluate": True}
    if fen is not None:
        req["fen"] = fen
    return _get().request(req)


def features(fen=None, moves=()):
    """The position summary from Rust, shaped like features.analyze() (colours as
    chess.WHITE / chess.BLACK keys), so features.report() prints it."""
    req = {"moves": list(moves), "features": True}
    if fen is not None:
        req["fen"] = fen
    r = _get().request(req)
    by_colour = lambda d: {True: d["white"], False: d["black"]}
    return {"fen": r["fen"], "to_move": r["to_move"], "material": by_colour(r["material"]),
            "sides": by_colour(r["sides"])}


def candidates(board, positional=True, plans=False):
    """The candidate generator's list for `board`, best first (candidates.generate's rows)."""
    fen, moves = _history(board)
    return _get().request({"fen": fen, "moves": moves,
                           "candidates": {"positional": positional, "plans": plans}})


_switches = None


def switches():
    """The engine's search settings by their search.py names (its defaults)."""
    global _switches
    if _switches is None:
        _switches = _get().request({"switches": True})
    return _switches
