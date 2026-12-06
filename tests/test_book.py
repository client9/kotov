import shutil
import subprocess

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


@pytest.mark.skipif(not shutil.which("zstd"), reason="requires zstd")
def test_failed_decompression_preserves_the_existing_book(tmp_path, monkeypatch):
    pgn = b'[Event "Classical"]\n[WhiteElo "2500"]\n[BlackElo "2500"]\n[Result "1-0"]\n\n1. e4 e5 1-0\n'
    frame = subprocess.check_output(["zstd", "-qc"], input=pgn)
    source = tmp_path / "broadcast_2024-03.pgn.zst"
    source.write_bytes(frame + frame[:len(frame) // 2])
    output = tmp_path / "book.json"
    output.write_text("original")
    monkeypatch.setattr(book, "BOOK_PATH", output)
    with pytest.raises(subprocess.CalledProcessError):
        book.build([source], jobs=1)
    assert output.read_text() == "original"
