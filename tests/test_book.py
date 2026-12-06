import chess
import pytest

import book

# How the search uses the book (most popular / weighted pick, rejecting a losing book move,
# turning it off) is tested in rust-engine/tests/book.rs.
pytestmark = pytest.mark.skipif(not book.load(), reason="book not built (make book)")


def board(moves):
    b = chess.Board()
    for san in moves.split():
        b.push_san(san)
    return b


def test_lookup_lists_book_moves_most_played_first():
    moves = book.lookup(chess.Board())
    assert {"e2e4", "d2d4"} <= {m["uci"] for m in moves}
    assert [m["games"] for m in moves] == sorted((m["games"] for m in moves), reverse=True)
    assert all(m["share"] >= book.MIN_SHARE and m["games"] >= book.MIN_MOVE_GAMES for m in moves)


def test_out_of_book_is_empty():
    assert book.lookup(board("a3 h6 h3")) == []
