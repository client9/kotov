"""
Opening book: what strong players play in the first moves, from real games.

Built from Lichess broadcast games (`make book`): classical games with both players
rated >= BOOK_MIN_ELO (same filter as the master benchmark, bench_games._classical_master),
from months that are NOT test months (January 2024 = master benchmark, February 2024 =
confirmation). For every position in the first BOOK_PLIES plies it counts each move and
its score. Kept, so every book move has a readable reason:
  - positions reached in at least MIN_POSITION_GAMES games;
  - moves played at least MIN_MOVE_GAMES times and in at least MIN_SHARE of those games.

The book suggests, the search checks (rust-engine/src/book.rs): book moves join the root candidates,
and a book move is played only if the search doesn't find it more than BOOK_MAX_LOSS win%
worse than its own best move (a human leaves theory when they see a tactic).

Run: python book.py build             (writes data/book/book.json)
     python book.py "e4 e6 d4"         (show the book moves in a position)
"""

import glob
import io
import json
import os
import subprocess
import sys
from collections import defaultdict
from multiprocessing import Pool

import chess
import chess.pgn

HERE = os.path.dirname(os.path.abspath(__file__))
BOOK_PATH = os.path.join(HERE, "data", "book", "book.json")
SOURCE_GLOB = os.path.join(HERE, "data", "broadcast", "broadcast_*.pgn.zst")
TEST_MONTHS = ("2024-01", "2024-02")     # master benchmark + confirmation: never in the book

BOOK_PLIES = 24             # moves 1-12
BOOK_MIN_ELO = 2300
MIN_POSITION_GAMES = 10
MIN_MOVE_GAMES = 3
MIN_SHARE = 0.05

_book = None


def key(board):
    return board.epd()


def _month(path):
    return os.path.basename(path).split("_")[-1].split(".")[0]


class _OpeningMoves(chess.pgn.BaseVisitor):
    """Reads a game's headers and its first BOOK_PLIES mainline moves; skips the rest
    (and whole games that fail the filter) without building the game tree."""

    def begin_game(self):
        self.headers = chess.pgn.Headers()
        self.moves = []
        self.kept = False

    def visit_header(self, tagname, tagvalue):
        self.headers[tagname] = tagvalue

    def end_headers(self):
        from bench_games import _classical_master
        h = self.headers
        self.kept = (_classical_master(h, BOOK_MIN_ELO) and h.get("Result") in RESULTS
                     and h.get("Variant", "Standard") == "Standard" and "FEN" not in h)
        return None if self.kept else chess.pgn.SKIP

    def begin_variation(self):
        return chess.pgn.SKIP

    def visit_move(self, board, move):
        if len(self.moves) < BOOK_PLIES:
            self.moves.append(move)

    def result(self):
        return (self.headers, self.moves) if self.kept else SKIPPED


RESULTS = {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}
SKIPPED = "skipped"      # a game that failed the filter; read_game's None means end of file


def _count_file(path):
    """(games, {position: {uci: [games, score for the side to move]}}) for one month."""
    counts = defaultdict(lambda: defaultdict(lambda: [0, 0.0]))
    games = 0
    proc = subprocess.Popen(["zstd", "-dc", path], stdout=subprocess.PIPE)
    f = io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace")
    while True:
        try:
            r = chess.pgn.read_game(f, Visitor=_OpeningMoves)
        except (ValueError, AssertionError):
            continue
        if r is None:
            break
        if r is SKIPPED:
            continue
        headers, moves = r
        white = RESULTS[headers["Result"]]
        b = chess.Board()
        for mv in moves:
            c = counts[key(b)][mv.uci()]
            c[0] += 1
            c[1] += white if b.turn == chess.WHITE else 1 - white
            b.push(mv)
        games += 1
    proc.wait()
    return games, {k: dict(v) for k, v in counts.items()}


def build(paths=None, jobs=10):
    paths = paths or [p for p in sorted(glob.glob(SOURCE_GLOB)) if _month(p) not in TEST_MONTHS]
    with Pool(min(jobs, len(paths))) as pool:
        parts = pool.map(_count_file, paths)
    total = defaultdict(lambda: defaultdict(lambda: [0, 0.0]))
    games = 0
    for g, counts in parts:
        games += g
        for pos, moves in counts.items():
            for uci, (n, score) in moves.items():
                t = total[pos][uci]
                t[0] += n
                t[1] += score
    positions = {}
    for pos, moves in total.items():
        n_pos = sum(n for n, _ in moves.values())
        if n_pos < MIN_POSITION_GAMES:
            continue
        kept = {uci: [n, round(score / n, 3)] for uci, (n, score) in moves.items()
                if n >= MIN_MOVE_GAMES and n / n_pos >= MIN_SHARE}
        if kept:
            positions[pos] = {"games": n_pos, "moves": kept}
    out = {"source": [_month(p) for p in paths], "games": games, "min_elo": BOOK_MIN_ELO,
           "plies": BOOK_PLIES, "min_position_games": MIN_POSITION_GAMES,
           "min_move_games": MIN_MOVE_GAMES, "min_share": MIN_SHARE, "positions": positions}
    os.makedirs(os.path.dirname(BOOK_PATH), exist_ok=True)
    with open(BOOK_PATH, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    return out


def load():
    global _book
    if _book is None:
        try:
            with open(BOOK_PATH) as f:
                _book = json.load(f)
        except OSError:
            _book = {}
    return _book


def lookup(board):
    """Book moves in `board`, most played first: [{"uci", "san", "games", "share", "score"}].

    score = average result for the side to move after this move (1 win, 0.5 draw, 0 loss).
    Empty if the position isn't in the book (or the book isn't built).
    """
    entry = load().get("positions", {}).get(key(board))
    if not entry:
        return []
    out = []
    for uci, (n, score) in entry["moves"].items():
        mv = chess.Move.from_uci(uci)
        if mv in board.legal_moves:
            out.append({"uci": uci, "san": board.san(mv), "games": n,
                        "share": round(n / entry["games"], 3), "score": score})
    out.sort(key=lambda m: (-m["games"], m["uci"]))
    return out


def position_games(board):
    entry = load().get("positions", {}).get(key(board))
    return entry["games"] if entry else 0


def describe(moves, total):
    return ", ".join(f"{m['san']} {m['share']:.0%}" for m in moves) + f" (of {total} master games)"


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        b = build()
        print(f"Book: {b['games']} games from {', '.join(b['source'])}; {len(b['positions'])} positions.")
        sys.exit()
    if not load():
        sys.exit("No book: run `python book.py build` (make book) first.")
    b = chess.Board()
    for san in (sys.argv[1].split() if len(sys.argv) > 1 else []):
        b.push_san(san)
    moves = lookup(b)
    print(describe(moves, position_games(b)) if moves else "Out of book.")
