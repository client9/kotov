"""Positions from played games where the engine went wrong (docs/experiments.md, "Full games").

Each test names what a strong human sees. Tests marked xfail document a known weakness:
they start passing (and then fail as XPASS, strict) when a change fixes it, so the
marker must be removed then.
"""
import chess
import pytest

import gencache
import search
from features import board_from_moves

# First game vs Stockfish 1320, before White's 10th move. Stockfish: 10. Bf6! +4.0
# (attacks Rh8 from a square no black piece covers; after the forced ...Rg8 Black can't
# castle kingside and ...Bg7 always drops the exchange). We played 10. Bb5 (+1.1).
BF6_GAME = "e4 Nc6 Nf3 d6 d4 Nf6 Nc3 g6 Be3 Bd7 h3 e6 e5 Nd5 Nxd5 exd5 Bg5 Qb8"


def bf6_board():
    return board_from_moves(BF6_GAME)


def test_bf6_position_setup():
    b = bf6_board()
    assert b.fen() == "rq2kb1r/pppb1p1p/2np2p1/3pP1B1/3P4/5N1P/PPP2PP1/R2QKB1R w KQkq - 2 10"


def test_bf6_is_generated_as_a_threat():
    b = bf6_board()
    gen = {c["uci"]: c for c in gencache.generate(b, positional=True, plans=True)}
    assert "g5f6" in gen
    assert any("threatens" in r for r in gen["g5f6"]["reasons"])


def test_bf6_square_is_safe():
    b = bf6_board()
    b.push_uci("g5f6")
    assert not b.attackers(chess.BLACK, chess.F6)


def test_bb5_is_not_losing_material():
    # The kick ...a6 costs White nothing: Bxc6 is an even trade (Stockfish: +2.7 after it).
    b = bf6_board()
    b.push_uci("f1b5")
    b.push_uci("a7a6")
    b.push_uci("b5c6")
    assert b.is_capture(chess.Move.from_uci("d7c6")) and b.is_legal(chess.Move.from_uci("d7c6"))


def test_bf6_forces_rg8():
    # Our search should find that Black's only decent answer to Bf6 is ...Rg8.
    b = bf6_board()
    r = search.analyze_moves(b)
    bf6 = next(x for x in r["ranked"] if x["uci"] == "g5f6")
    assert bf6["pv_uci"][1] == "h8g8"


def test_bf6_is_best():
    # Needs positional "king_stuck_centre" (...Rg8 gives up kingside castling). The margin
    # is small (about 1 win%; Stockfish: 3 pawns), so this guards the direction only.
    r = search.analyze_moves(bf6_board())
    assert r["ranked"][0]["uci"] == "g5f6"
