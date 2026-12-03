"""
Opening names, from the Lichess opening table (github.com/lichess-org/chess-openings,
public domain; `make openings` downloads it to data/openings/).

Each named line is played out once and stored by its final position (piece placement,
side to move, castling, en passant), so a transposition gets the right name whatever the
move order. For a board with move history, a position that isn't named itself gets the
name of the last named position the game passed through, with how many plies ago the
game left the named lines.

Run: python openings.py "e4 e6 d4 d5 e5"      (moves from the start)
     python openings.py "<FEN>"               (position only: named only if it's in the table)
"""

import csv
import glob
import os
import sys

import chess

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data", "openings")

_table = None


def _key(board):
    return board.epd()      # en passant only when a capture is legal, as in the table


def _moves(pgn):
    return [t for t in pgn.split() if not t[0].isdigit()]


def load(data_dir=DATA_DIR):
    """{position key: {"eco", "name", "line"}}; empty if the table isn't downloaded."""
    global _table
    if _table is not None and data_dir == DATA_DIR:
        return _table
    table = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "*.tsv"))):
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                b = chess.Board()
                for san in _moves(row["pgn"]):
                    b.push_san(san)
                # The table has one row per position; keep the first if it ever repeats.
                table.setdefault(_key(b), {"eco": row["eco"], "name": row["name"], "line": row["pgn"]})
    if data_dir == DATA_DIR:
        _table = table
    return table


def opening(board):
    """The opening's name for `board`, or None.

    {"eco", "name", "line", "named": True if this exact position is in the table,
     "plies_out": plies since the last named position (0 if named)}
    """
    table = load()
    if not table:
        return None
    hit = table.get(_key(board))
    if hit:
        return dict(hit, named=True, plies_out=0)
    b = board.copy()
    plies = 0
    while b.move_stack:
        b.pop()
        plies += 1
        hit = table.get(_key(b))
        if hit:
            return dict(hit, named=False, plies_out=plies)
    return None


def report_opening(d):
    if d is None:
        return "Opening: (no named line)"
    s = f"Opening: {d['name']} ({d['eco']})"
    if not d["named"]:
        s += f", left the named lines {d['plies_out']} plies ago"
    return s


def _board_from_arg(arg):
    try:
        return chess.Board(arg)
    except ValueError:
        b = chess.Board()
        for san in arg.split():
            b.push_san(san)
        return b


if __name__ == "__main__":
    if not load():
        sys.exit("No opening table: run `make openings` first.")
    print(report_opening(opening(_board_from_arg(sys.argv[1] if len(sys.argv) > 1 else ""))))
