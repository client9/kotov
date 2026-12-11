"""
Client for the engine (rust-engine/): the Python tools (benchmarks, games, reports, the
weight fit) analyse through the `human-chess-analyze` binary, which reads one JSON request
per line and writes one JSON response. An analysis has "ranked" rows (move, uci, score, win,
cand_index, reasons, pv, pv_uci), "stable", "verdict", "classification", "nodes", "threat"
and "book".

Send the game's moves, not only the final FEN: repetition draws need the history. A puzzle
is its FEN plus the setup move; a board is its root FEN plus its move stack (analyze_board).

One engine process per Python process, started on first use (safe with multiprocessing:
each worker starts its own).
"""

import atexit
import json
import os
import subprocess

import chess

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "rust-engine", "src")
# Data compiled into the binary (include_str!): a change needs a rebuild.
BUNDLED = [os.path.join(ROOT, p) for p in (
    "fitted_weights.json", "data/book/book.json",
    *(f"data/openings/{x}.tsv" for x in "abcde"))]
BIN = os.path.join(ROOT, "rust-engine", "target", "release", "human-chess-analyze")
# HUMAN_CHESS_ENGINE: run another build (a development clone); not checked for staleness.
# An environment variable, so worker processes (started fresh on macOS) see it too.
ENGINE_OVERRIDE = os.environ.get("HUMAN_CHESS_ENGINE")
if ENGINE_OVERRIDE:
    BIN = os.path.abspath(ENGINE_OVERRIDE)


def use_engine(path):
    """Run the build at `path` in this process and in workers started after this call."""
    global BIN, ENGINE_OVERRIDE
    BIN = ENGINE_OVERRIDE = os.environ["HUMAN_CHESS_ENGINE"] = os.path.abspath(path)
BUILD = "make rust"

# The engine's constants, for the tools (rust-engine/src: tactics::MATE, search.rs).
MATE = 100_000
DEFAULT_DEPTH = 4
EVALS = ("material", "positional", "plans")
DEFAULT_EVAL = "plans"


def is_mate_score(score):
    return abs(score) >= MATE - 1000


def check_binary():
    """Raise if the binary is missing or older than a source or bundled data file (a stale
    build). `make rust` (or the make targets that use the engine) rebuilds it."""
    if not os.path.exists(BIN):
        raise RuntimeError(f"Rust engine not built: {BUILD}")
    if ENGINE_OVERRIDE:
        return
    built = os.path.getmtime(BIN)
    sources = [os.path.join(d, f) for d, _, files in os.walk(SRC) for f in files] + BUNDLED
    for path in sources:
        if os.path.exists(path) and os.path.getmtime(path) > built:
            raise RuntimeError(f"Rust engine older than {path}: {BUILD}")


class Engine:
    def __init__(self, path=None):
        # BIN read at start, not at import: tools may point it at another build.
        self.proc = subprocess.Popen([path or BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
            fallback_all=None, explain=False, set=None, book_draw=None, stats=None, root_moves=None):
    """Analyse the position after `moves` from `fen` (None: the initial position).
    Arguments left None take the engine's defaults.
    `set`: search switches by name (search::Options::set), e.g. {"LEAF_MATE": False}.
    `book_draw`: a number in [0, 1) choosing a book move in proportion to its games;
    None: the most popular. `stats`: include the alpha-beta search's efficiency counters.
    `root_moves`: search only these root moves (UCI strings, as `go searchmoves`)."""
    req = {"moves": list(moves), "explain": explain}
    if set:
        req["set"] = dict(set)
    for k, v in (("fen", fen), ("depth", depth), ("eval", eval), ("book", book),
                 ("threat", threat), ("fallback_all", fallback_all), ("book_draw", book_draw),
                 ("stats", stats), ("root_moves", list(root_moves) if root_moves else None)):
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
    """The position summary (rust-engine/src/features.rs), colours as chess.WHITE /
    chess.BLACK keys: material, and per side attacked, hanging {loose, en_prise}, trapped,
    captures, king, mates."""
    req = {"moves": list(moves), "features": True}
    if fen is not None:
        req["fen"] = fen
    r = _get().request(req)
    by_colour = lambda d: {True: d["white"], False: d["black"]}
    return {"fen": r["fen"], "to_move": r["to_move"], "material": by_colour(r["material"]),
            "sides": by_colour(r["sides"])}


def candidates(board, positional=True, plans=False):
    """The candidate generator's list for `board`, best first: rows with move, uci, score,
    gain, reply, reasons, positional, threat_gain."""
    fen, moves = _history(board)
    return _get().request({"fen": fen, "moves": moves,
                           "candidates": {"positional": positional, "plans": plans}})


_switches = None


def switches():
    """The engine's search settings by name, e.g. switches()["EQUAL_GAP"] (its defaults)."""
    global _switches
    if _switches is None:
        _switches = _get().request({"switches": True})
    return _switches


def terms():
    """Evaluation terms in order, with textbook weights (mg, eg) and a fixed-weight flag."""
    return _get().request({"terms": True})["terms"]


def breakdown(board, us):
    """Material and the scored terms from `us`'s side: {"phase", "material", "positional",
    "total", "terms": [{"term", "label", "cp"}]}."""
    e = evaluate(board.fen())
    sign = 1 if us == chess.WHITE else -1
    return {"phase": e["phase"], "material": sign * e["material"],
            "positional": sign * e["positional"], "total": sign * e["total"],
            "terms": [{"term": t["term"], "label": t["label"], "cp": sign * t["cp"]}
                      for t in e["scored"]]}


def hanging(board, colour):
    """{"loose": [...], "en_prise": [...]} for `colour`'s pieces."""
    return features(fen=board.fen())["sides"][colour]["hanging"]


def trapped(board, colour):
    """`colour`'s trapped pieces (en prise, no safe square)."""
    return features(fen=board.fen())["sides"][colour]["trapped"]


# Chess helpers for the tools.

def board_from_moves(san_moves):
    b = chess.Board()
    for san in san_moves.split():
        b.push_san(san)
    return b


def gives_mate(board, move):
    board.push(move)
    try:
        return board.is_checkmate()
    finally:
        board.pop()


def game_phase(board):
    """0 (bare kings and pawns) to 24 (all pieces): knights and bishops 1, rooks 2, queens 4
    (positional::game_phase)."""
    units = {chess.KNIGHT: 1, chess.BISHOP: 1, chess.ROOK: 2, chess.QUEEN: 4}
    return min(sum(units.get(p.piece_type, 0) for p in board.piece_map().values()), 24)


def reason_text(reasons):
    """Reasons for display: a discovered or double check replaces the plain "check"."""
    named = any(r.startswith(("discovered check", "double check")) for r in reasons)
    return ", ".join(r for r in reasons if not (named and r == "check"))
