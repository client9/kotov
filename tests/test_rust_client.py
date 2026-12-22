import os

import chess
import pytest

import rust_client

pytestmark = pytest.mark.skipif(not os.path.exists(rust_client.BIN), reason="engine not built")

# Lichess 00Upm: Rh1+ needs 4 extensions; with 2, cxd4.
UPM = "5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30"


def test_analyze_board_sends_the_move_stack():
    # Repetition draws need the game's moves, not only the final FEN: analyze_board sends
    # the root FEN plus the move stack.
    b = rust_client.board_from_moves("Nf3 Nf6 Ng1 Ng8")
    with_history = rust_client.analyze_board(b, depth=2, book=False, threat=False)
    assert with_history["fen"].split()[:4] == b.fen().split()[:4]
    assert rust_client.analyze(fen=b.root().fen(), moves=["g1f3", "g8f6", "f3g1", "f6g8"],
                               depth=2, book=False, threat=False) == with_history


def test_errors_are_raised():
    with pytest.raises(ValueError):
        rust_client.analyze(moves=["e2e5"])


def test_switches_by_name():
    assert rust_client.analyze(fen=UPM)["ranked"][0]["move"] == "Rh1+"
    # The candidate tree's extensions (alpha-beta, the default, has its own check extension).
    tree = {"ALPHABETA": False, "RELATIVE_SAFETY": False}
    assert rust_client.analyze(fen=UPM, set=tree)["ranked"][0]["move"] == "Rh1+"
    # A switch set by name takes effect: a smaller node budget searches fewer nodes.
    assert (rust_client.analyze(fen=UPM, set={"AB_NODES": 5000})["nodes"]
            < rust_client.analyze(fen=UPM)["nodes"])
    with pytest.raises(ValueError, match="not a switch"):
        rust_client.analyze(fen=UPM, set={"DEEPEN": True})
    s = rust_client.switches()
    assert s["DEFAULT_DEPTH"] == rust_client.DEFAULT_DEPTH and s["DEFAULT_EVAL"] == rust_client.DEFAULT_EVAL


def test_weighted_book_pick():
    # After 1. e4: c5 5,901 / e5 5,203 / ... master games; book_draw picks in proportion.
    b = rust_client.board_from_moves("e4")
    for x, expected in ((0.0, "c5"), (0.5, "e5"), (0.9, "e6")):
        r = rust_client.analyze_board(b, book_draw=x, fallback_all=True)
        assert r["book"]["chosen"] == r["ranked"][0]["move"] == expected
    with pytest.raises(ValueError, match="book_draw"):
        rust_client.analyze_board(b, book_draw=1.0)


def test_evaluate_and_terms_for_the_weight_fit():
    import fit_weights
    terms = rust_client.terms()
    assert terms[0] == {"term": "passed_pawns", "label": "passed pawns", "family": "passed",
                        "mg": 10.0, "eg": 20.0, "fixed": False}
    assert list(fit_weights.textbook())[:2] == ["passed_pawns", "passed_advance"]
    phase, material, values, quiet, structured = fit_weights.features(chess.Board())
    assert (phase, material, quiet, structured) == (24, 0, True, False)
    assert set(values) == {t["term"] for t in terms} and values["tempo"] == 1
    # Not quiet: Qxf7 wins material.
    b = chess.Board("r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4")
    assert not fit_weights.features(b)[3]
    # An isolated queen's pawn: a named structure.
    b = chess.Board("r3r1k1/pb3ppp/1pn5/3p1q2/4n3/PP1BQNP1/1B3P1P/R3R1K1 b - - 2 18")
    assert fit_weights.features(b)[4]


def test_fit_keeps_the_engines_fixed_promotion_weight():
    import fit_weights
    import numpy as np

    promotion = list(fit_weights.textbook()).index("promotion_next")
    assert fit_weights.term_specs()["promotion_next"]["fixed"]
    for only in (None, ["passed_pawns"]):
        initial, free = fit_weights.fit_parameters({"promotion_next": 0.0}, only)
        samples = np.zeros((2, 1 + len(initial)))
        samples[:, 1 + promotion] = [700.0, -700.0]
        fitted, _ = fit_weights.fit(samples, np.zeros(2), steps=3, k0=initial, free=free)
        assert not free[promotion]
        assert fitted[promotion] == 1.0


def test_breakdown_is_from_the_given_side():
    b = rust_client.board_from_moves("e4 d5 exd5")
    white, black = (rust_client.breakdown(b, c) for c in (chess.WHITE, chess.BLACK))
    # Material is fitted (a pawn's value depends on the phase): White's pawn up, both views.
    assert white["material"] > 0 and black["material"] == -white["material"]
    assert white["total"] == -black["total"]
    assert white["total"] == white["material"] + sum(t["cp"] for t in white["terms"])


def test_features_hanging_and_trapped():
    b = rust_client.board_from_moves("e4 e5 Nf3 Nc6 Bb5 d5")      # Nc6 pinned: e5 en prise
    assert [e["square"] for e in rust_client.hanging(b, chess.BLACK)["en_prise"]] == ["e5"]
    q = chess.Board("r3k1nr/pp1n1ppp/2p1p3/3pP3/3P4/R2P1N2/q2B1PPP/2Q1K2R b Kkq - 3 13")
    assert [t["square"] for t in rust_client.trapped(q, chess.BLACK)] == ["a2"]
    f = rust_client.features(fen=b.fen())
    assert f["to_move"] is True and set(f["sides"]) == {chess.WHITE, chess.BLACK}


def test_candidates():
    rows = rust_client.candidates(rust_client.board_from_moves("e4 e5 Bc4 Nc6 Qh5"), positional=False)
    assert rows[0]["move"] == "g6" and "stops mate threat Qxf7#" in rows[0]["reasons"]


def test_helpers():
    b = rust_client.board_from_moves("f3 e5 g4")
    assert rust_client.gives_mate(b, chess.Move.from_uci("d8h4"))
    assert not rust_client.gives_mate(b, chess.Move.from_uci("f8c5"))
    assert b.fen() == rust_client.board_from_moves("f3 e5 g4").fen()   # board restored
    assert rust_client.game_phase(chess.Board()) == 24
    assert rust_client.is_mate_score(rust_client.MATE - 3) and not rust_client.is_mate_score(500)
    assert rust_client.reason_text(["check", "discovered check by Rook h3", "stops threat Rd3+"]) == \
        "discovered check by Rook h3, stops threat Rd3+"
    assert rust_client.reason_text(["check", "captures Pawn e5"]) == "check, captures Pawn e5"


def test_history_after_a_pass_starts_after_it():
    # A main line with a pass ("0000") isn't a game history: the request starts after it.
    b = chess.Board("r7/3R4/P1n1P3/2k5/8/1P5P/7P/7K w - - 9 52")
    for u in ("b3b4", "c5b4", "0000", "a8a6"):
        b.push(chess.Move.from_uci(u))
    assert rust_client._history(b) == ("r7/3R4/P1n1P3/8/1k6/7P/7P/7K b - - 1 53", ["a8a6"])
    assert rust_client.analyze_board(b, depth=1)["fen"] == b.fen()
