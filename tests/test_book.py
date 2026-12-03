import random

import chess
import pytest

import book
import search
from search import analyze_moves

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


def test_search_plays_the_most_popular_book_move():
    r = analyze_moves(chess.Board())
    assert r["book"] and r["ranked"][0]["uci"] == book.lookup(chess.Board())[0]["uci"]
    assert r["verdict"].startswith("book move")
    assert any(x.startswith("book:") for x in r["ranked"][0]["reasons"])


def test_weighted_choice_varies_but_stays_in_book():
    ucis = {analyze_moves(chess.Board(), depth=1, book_choice="weighted",
                          rng=random.Random(i))["ranked"][0]["uci"] for i in range(10)}
    assert len(ucis) > 1 and ucis <= {m["uci"] for m in book.lookup(chess.Board())}


def test_search_rejects_a_book_move_that_loses(monkeypatch):
    # Pretend the book recommends a blunder: the search must not play it.
    b = board("e4 e5 Nf3")
    monkeypatch.setattr(book, "lookup", lambda bd: [{"uci": "d8g5", "san": "Qg5", "games": 50,
                                                      "share": 1.0, "score": 0.5}])
    monkeypatch.setattr(book, "position_games", lambda bd: 50)
    r = analyze_moves(b)
    assert r["ranked"][0]["uci"] != "d8g5"
    assert r["book"]["chosen"] is None and r["book"]["rejected"][0]["move"] == "Qg5"


def test_book_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(search, "BOOK", False)
    assert analyze_moves(chess.Board(), depth=1)["book"] is None
