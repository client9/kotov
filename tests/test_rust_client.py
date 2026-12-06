import os
import random

import chess
import pytest

import rust_client
from search import analyze_moves

pytestmark = pytest.mark.skipif(not os.path.exists(rust_client.BIN), reason="Rust engine not built")


def test_rust_matches_python_on_a_puzzle():
    # Lichess 00Upm (Rh1+ needs 4 extensions): same ranking, scores and nodes.
    b = chess.Board("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30")
    r = rust_client.analyze(fen=b.fen())
    p = analyze_moves(b)
    assert [(m["uci"], m["score"]) for m in r["ranked"]] == [(m["uci"], m["score"]) for m in p["ranked"]]
    assert r["ranked"][0]["move"] == "Rh1+" and r["nodes"] == p["nodes"]


def test_analyze_board_sends_the_move_stack():
    # Repetition draws need the game's moves, not only the final FEN: analyze_board sends
    # the root FEN plus the move stack.
    b = chess.Board()
    for san in "Nf3 Nf6 Ng1 Ng8".split():
        b.push_san(san)
    with_history = rust_client.analyze_board(b, depth=2, book=False, threat=False)
    assert with_history["fen"].split()[:4] == b.fen().split()[:4]
    assert rust_client.analyze(fen=b.root().fen(), moves=["g1f3", "g8f6", "f3g1", "f6g8"],
                               depth=2, book=False, threat=False) == with_history


def test_errors_are_raised():
    with pytest.raises(ValueError):
        rust_client.analyze(moves=["e2e5"])


def test_switches_by_python_name():
    # 00Upm needs 4 extensions (search.EXTENSIONS); --set EXTENSIONS=2 brings back cxd4.
    fen = "5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30"
    assert rust_client.analyze(fen=fen)["ranked"][0]["move"] == "Rh1+"
    assert rust_client.analyze(fen=fen, set={"EXTENSIONS": 2})["ranked"][0]["move"] == "cxd4"
    with pytest.raises(ValueError, match="not a switch"):
        rust_client.analyze(fen=fen, set={"DEEPEN": True})


class _Draw(random.Random):
    """random() fixed at x: search.py's weighted book pick (rng.choices) for a given draw."""
    def __init__(self, x):
        super().__init__()
        self.x = x

    def random(self):
        return self.x


def test_weighted_book_pick_matches_python():
    # book_draw = Python's rng.random(): after 1. e4, c5 5,901 / e5 5,203 / ... master games.
    b = chess.Board()
    b.push_san("e4")
    for x, expected in ((0.0, "c5"), (0.5, "e5"), (0.9, "e6")):
        p = analyze_moves(b, book_choice="weighted", rng=_Draw(x), fallback_all=True)["book"]["chosen"]
        r = rust_client.analyze_board(b, book_draw=x, fallback_all=True)
        assert p == r["book"]["chosen"] == r["ranked"][0]["move"] == expected
    with pytest.raises(ValueError, match="book_draw"):
        rust_client.analyze_board(b, book_draw=1.0)


def test_evaluate_gives_fit_weights_the_same_term_values():
    # fit_weights.py --rust reads the terms from Rust: same phase, material, term values
    # (White's side), quiet and structure flags as positional.py.
    import fit_weights
    for fen in (chess.STARTING_FEN,
                "6k1/5p2/4p3/P1B5/2P1P2P/5n2/Rb2r1p1/5K2 w - - 1 35",    # promotion_next
                "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",   # not quiet
                "r3r1k1/pb3ppp/1pn5/3p1q2/4n3/PP1BQNP1/1B3P1P/R3R1K1 b - - 2 18"):  # IQP, quiet
        b = chess.Board(fen)
        assert fit_weights.rust_features(b) == fit_weights.features(b), fen


def test_features_report_is_the_same_from_rust():
    # The position summary (features.analyze) from Rust prints the same report.
    import features
    for moves in features.EXAMPLES.values():
        b = features.board_from_moves(moves)
        assert features.report(rust_client.features(fen=b.fen())) == features.report(features.analyze(b))


def test_engine_adapter_gives_the_same_answers_from_rust():
    # engine.py (the reports' engine): candidates, the evaluation breakdown, en prise and
    # trapped pieces, search settings: the same from Rust as from the Python reference.
    import engine
    boards = [chess.Board("6k1/5p2/4p3/P1B5/2P1P2P/5n2/Rb2r1p1/5K2 w - - 1 35"),
              chess.Board("r3r1k1/pb3ppp/1pn5/3p1q2/4n3/PP1BQNP1/1B3P1P/R3R1K1 b - - 2 18")]
    saved = os.environ.get(engine.ENV)
    try:
        for b in boards:
            answers = []
            for rust in (False, True):
                engine.use_rust(rust)
                answers.append([engine.generate(b), engine.generate(b, plans=True),
                                [engine.breakdown(b, c) for c in (chess.WHITE, chess.BLACK)],
                                [engine.hanging(b, c) for c in (chess.WHITE, chess.BLACK)],
                                [engine.trapped(b, c) for c in (chess.WHITE, chess.BLACK)],
                                engine.switch("REPLY_WIDTH"), engine.switch("DEFAULT_DEPTH")])
            py, rs = answers
            for i in (0, 1):     # gencache keeps move, uci and reasons; Rust sends the full rows
                py[i], rs[i] = ([{k: c[k] for k in ("move", "uci", "reasons")} for c in x]
                                for x in (py[i], rs[i]))
            py[2] = [{k: d[k] for k in ("phase", "material", "positional", "total")}
                     | {"terms": [{k: t[k] for k in ("term", "label", "cp")} for t in d["terms"]]}
                     for d in py[2]]
            assert py == rs, b.fen()
    finally:
        if saved is None:
            os.environ.pop(engine.ENV, None)
        else:
            os.environ[engine.ENV] = saved


def test_history_after_a_pass_starts_after_it():
    # A main line with a pass ("0000") isn't a game history: the request starts after it.
    b = chess.Board("r7/3R4/P1n1P3/2k5/8/1P5P/7P/7K w - - 9 52")
    for u in ("b3b4", "c5b4", "0000", "a8a6"):
        b.push(chess.Move.from_uci(u))
    assert rust_client._history(b) == ("r7/3R4/P1n1P3/8/1k6/7P/7P/7K b - - 1 53", ["a8a6"])
    assert rust_client.analyze_board(b, depth=1)["fen"] == b.fen()
