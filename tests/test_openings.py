import chess
import pytest

import openings

pytestmark = pytest.mark.skipif(not openings.load(), reason="opening table not downloaded (make openings)")


def board(moves):
    b = chess.Board()
    for san in moves.split():
        b.push_san(san)
    return b


def test_names_a_named_position():
    d = openings.opening(board("e4 e6 d4 d5 e5"))
    assert d["name"] == "French Defense: Advance Variation" and d["eco"] == "C02"
    assert d["named"] and d["plies_out"] == 0


def test_transposition_gets_the_same_name():
    a = openings.opening(board("d4 Nf6 c4 e6 Nc3 Bb4"))
    b = openings.opening(board("c4 e6 Nc3 Nf6 d4 Bb4"))
    assert a["name"] == b["name"] == "Nimzo-Indian Defense"


def test_after_leaving_the_named_lines_keeps_the_last_name():
    d = openings.opening(board("e4 e6 d4 d5 e5 c5 c3 Nc6 Nf3 Qb6 a3 Nh6 b4 cxd4 cxd4 Nf5"))
    assert d["name"].startswith("French Defense: Advance Variation")
    assert not d["named"] and d["plies_out"] == 4
    assert "left the named lines 4 plies ago" in openings.report_opening(d)


def test_position_without_history_is_named_only_if_in_the_table():
    fen = board("e4 e6 d4 d5 e5").fen()
    assert openings.opening(chess.Board(fen))["named"]
    assert openings.opening(chess.Board("8/8/8/4k3/8/8/8/4K3 w - - 0 1")) is None
