import chess

import search
import pytest

from candidates import MATE
from features import board_from_moves
from search import (EQUAL_GAP, Searcher, analyze_moves, classify, evaluate,  # evaluate = material
                    forcing_moves, report_search, win_probability)


def by_move(r):
    return {m["move"]: m for m in r["ranked"]}


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

def test_win_probability():
    assert win_probability(0) == 50.0
    assert 50 < win_probability(100) < 60
    assert win_probability(-100) == pytest.approx(100 - win_probability(100))
    assert win_probability(MATE - 3) == 100.0
    assert win_probability(-(MATE - 3)) == 0.0


def test_evaluate_is_from_side_to_move():
    b = board_from_moves("e4 d5 exd5")          # White up a pawn, Black to move
    assert evaluate(b) == -100
    b.push_san("Qxd5")
    assert evaluate(b) == 0


def test_forcing_moves_skip_losing_captures():
    # Qxd5 is defended by c6 (SEE -800) and isn't a check: not forcing.
    # Qh5+ is a check. (Losing captures that *check* are kept: sacrifices.)
    b = chess.Board("7k/8/2p5/3p4/8/8/8/3Q2K1 w - - 0 1")
    sans = [b.san(m) for m in forcing_moves(b)]
    assert "Qxd5" not in sans and "Qh5+" in sans


def test_qsearch_resolves_exchanges():
    # After 1.e4 e5 2.Nf3 d5 3.Nxe5, Black to move: ...dxe4 wins the pawn back.
    b = board_from_moves("e4 e5 Nf3 d5 Nxe5")
    s = Searcher(eval="material")
    score, line = s.qsearch(b, -10 * MATE, 10 * MATE, 0)
    assert score == 0
    assert [m.uci() for m in line][:1] == ["d5e4"]


def test_qsearch_sees_quiet_mate_at_line_end(monkeypatch):
    # Ra8# is not a capture: without LEAF_MATE quiescence stood pat on the static score.
    b = chess.Board("7k/8/6K1/8/8/8/8/R7 w - - 0 1")
    s = Searcher(eval="material")
    score, line = s.qsearch(b, -10 * MATE, 10 * MATE, 0)
    assert score == MATE - 1
    assert [m.uci() for m in line] == ["a1a8"]
    monkeypatch.setattr(search, "LEAF_MATE", False)
    score, _ = s.qsearch(b, -10 * MATE, 10 * MATE, 0)
    assert score < MATE - 1000


def test_qsearch_sees_mate_after_stand_pat_escape(monkeypatch):
    # Puzzle 00dRh line: the attacked Bb7 escapes to c8, but then White mates with Qe8#.
    # Without LEAF_MATE_ESCAPES the escape stood on the static score.
    b = chess.Board("7k/1b2Q1pp/pb3p2/1p6/1P2P2K/PB6/6q1/3RR3 b - - 3 28")
    s = Searcher()
    _, line = s.qsearch(b, -10 * MATE, 10 * MATE, 0)
    assert [m.uci() for m in line][:1] != ["b7c8"]
    monkeypatch.setattr(search, "LEAF_MATE_ESCAPES", False)
    _, line = s.qsearch(b, -10 * MATE, 10 * MATE, 0)
    assert [m.uci() for m in line][:1] == ["b7c8"]


def test_search_finds_mate_in_one_and_scores_it():
    b = board_from_moves("f3 e5 g4")
    r = analyze_moves(b, depth=1, eval="material")
    assert r["ranked"][0]["move"] == "Qh4#"
    assert r["ranked"][0]["score"] >= MATE - 2
    assert r["ranked"][0]["win"] == 100.0


# ---------------------------------------------------------------------------
# Search fixes what the one-reply candidate score gets wrong
# ---------------------------------------------------------------------------

def test_counter_capture_is_seen():
    # 00LI0: Black's Nxd5 looks like -250 by one-reply safety (...Bxd8 follows),
    # but after Nxd5 Bxd8 Nxe3 Black is up a knight.
    b = chess.Board("r2qk2r/pp1n1ppp/4pn2/3N2B1/1b1P4/4QN1P/PPb1BPP1/R4RK1 b kq - 0 12")
    r = analyze_moves(b, depth=3, eval="material")
    assert r["ranked"][0]["move"] == "Nxd5"
    assert r["ranked"][0]["score"] > 0


def test_mate_threat_answers_hold_and_bad_moves_lose():
    # Scholar position: g6 / Nh6 / Qe7 hold; ...Nf6?? allows Qxf7#.
    r = analyze_moves(board_from_moves("e4 e5 Bc4 Nc6 Qh5"), depth=3, eval="material")
    m = by_move(r)
    for good in ("g6", "Nh6", "Qe7"):
        assert m[good]["score"] == 0
    assert m["Nf6"]["score"] <= -(MATE - 10)
    assert m["Nf6"]["pv"] == ["Nf6", "Qxf7#"]
    assert r["stable"]


# Lichess 001w5 after the setup move ...Rf7: 1.Qh7+! Kxh7 2.g8=Q# (queen sacrifice).
MATE_IN_2 = "1rb3k1/q4rP1/4p2p/3p3p/3P1P2/2P5/2QK3P/3R2R1 w - - 1 30"


def test_mate_in_two_found():
    r = analyze_moves(chess.Board(MATE_IN_2), depth=3, eval="material")
    top = r["ranked"][0]
    assert top["move"] == "Qh7+"
    assert top["score"] == MATE - 3          # mate on ply 3
    assert top["pv"] == ["Qh7+", "Kxh7", "g8=Q#"]
    assert "#2" in report_search(r)


# ---------------------------------------------------------------------------
# Stability and classification
# ---------------------------------------------------------------------------

def _rows(*wins):
    return [{"move": str(i), "win": w} for i, w in enumerate(wins)]


def test_classify():
    assert classify([])["kind"] == "no candidates"
    assert classify(_rows(60))["kind"] == "only candidate"
    assert classify(_rows(52, 50))["kind"] == "several equal moves"
    c = classify(_rows(65, 50))
    assert c["kind"] == "best of several good moves" and c["second_label"] == "inaccurate"
    c = classify(_rows(100, 40))
    assert c["kind"] == "only move" and c["second_label"] == "losing"
    assert classify(_rows(58, 50))["second_label"] == "fine"


def test_only_move_when_alternatives_get_mated():
    r = analyze_moves(chess.Board(MATE_IN_2), depth=3, eval="material")
    assert r["classification"]["kind"] == "only move"
    assert r["verdict"] == "prefer Qh7+"


def test_roughly_equal_when_gap_small():
    r = analyze_moves(board_from_moves("e4 e5 Nf3 d5"), depth=3, eval="material")
    assert r["classification"]["gap"] < EQUAL_GAP
    assert r["verdict"] == "roughly equal"


def test_best_by_depth_recorded():
    # Iterative search over depths of the same parity: stability compares d with d - 2.
    r = analyze_moves(board_from_moves("e4 e5 Nf3 d5"), depth=4, eval="material")
    assert r["depths"] == [2, 4] and len(r["best_by_depth"]) == 2
    r = analyze_moves(board_from_moves("e4 e5 Nf3 d5"), depth=3, eval="material")
    assert r["depths"] == [1, 3] and len(r["best_by_depth"]) == 2
    r = analyze_moves(board_from_moves("e4 e5 Nf3 d5"), depth=2, iterative=False, eval="material")
    assert len(r["best_by_depth"]) == 1 and r["stable"]


def test_no_candidates(monkeypatch):
    # The generator has no reasons in the start position; the book would supply moves.
    monkeypatch.setattr(search, "BOOK", False)
    r = analyze_moves(chess.Board(), depth=2, eval="material")
    assert r["ranked"] == [] and r["verdict"] == "no candidates"
    assert "positional moves not implemented" in report_search(r)


# ---------------------------------------------------------------------------
# Fixes from the puzzle-miss diagnosis (positional/plans eval, the default)
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_sacrificial_check_reaches_the_root():
    # Lichess 00HEh: Qe8+ gives up the queen on one-reply safety, so it ranked
    # outside the top 10 candidates. The search finds Qe8+ Rxe8 Rxe8#.
    import search
    b = chess.Board("3r2k1/pp3ppp/2p3b1/2n3P1/2B2q1P/5N2/PPP1QP2/4R1K1 w - - 0 24")
    assert search.analyze_moves(b)["ranked"][0]["move"] == "Qe8+"
    old = search.ROOT_ALL_CHECKS
    try:
        search.ROOT_ALL_CHECKS = False
        assert "Qe8+" not in [m["move"] for m in search.analyze_moves(b)["ranked"]]
    finally:
        search.ROOT_ALL_CHECKS = old


@pytest.mark.slow
def test_check_extension_sees_past_a_spite_check():
    # Lichess 007gO: ...Qg5 threatens mate on g2 and the rook on c1. Without the
    # extension, Qd4+ e5 used up the plies and the line ended before the threats.
    # Depth 2: at the default depth 4 the symmetric tree finds Qg5 even without extensions.
    import search
    b = chess.Board("2r3rk/5p2/4p2p/4q3/1Q6/8/1P3PPP/2R2RK1 b - - 1 31")
    assert search.analyze_moves(b, depth=2)["ranked"][0]["move"] == "Qg5"
    old = search.EXTENSIONS
    try:
        search.EXTENSIONS = 0
        assert search.analyze_moves(b, depth=2)["ranked"][0]["move"] != "Qg5"
    finally:
        search.EXTENSIONS = old


@pytest.mark.slow
def test_follow_up_check_is_searched_after_the_root():
    # Lichess 001Fg: Ne2+ Kh2 Qf4+ wins; Qf4+ gives up material on one-reply safety,
    # so it was outside the top REPLY_WIDTH at ply 2 and the line was never seen.
    import search
    b = chess.Board("5r1k/pQR3pp/5rp1/3B4/q2n4/7P/P4PP1/5RK1 b - - 4 30")
    best = search.analyze_moves(b)["ranked"][0]
    assert best["move"] == "Ne2+" and best["pv"][2] == "Qf4+"
    old = search.ALL_CHECKS_FULL
    try:
        search.ALL_CHECKS_FULL = False
        assert search.analyze_moves(b)["ranked"][0]["move"] != "Ne2+"
    finally:
        search.ALL_CHECKS_FULL = old


# ---------------------------------------------------------------------------
# Repetition: a position seen before (game history or this line) is a draw
# ---------------------------------------------------------------------------

def test_repeated_position_scores_as_draw():
    b = board_from_moves("Nf3 Nf6 Ng1 Ng8 Nf3 Nf6")
    s = Searcher()
    s.set_history(b)
    b.push_san("Ng1")                     # back to a position played before (Black to move)
    v, pv = s.search(b, 2, -search.INF, search.INF, 1)
    assert v == 0 and pv == []


def test_repetition_only_within_the_line_is_not_a_draw():
    b = board_from_moves("e4 e5")
    s = Searcher()
    s.set_history(b)
    for san in ("Nf3", "Nf6", "Ng1", "Ng8", "Nf3"):   # repeats a line position, not a game one
        b.push_san(san)
    assert not s._repeated(b)


def test_no_false_repetition_through_a_pass():
    s = Searcher()
    b = board_from_moves("e4 e5")
    s.set_history(b)
    s._passes = 1                         # inside a null-move ("pass") subtree
    b.push_san("Nf3"); b.push_san("Nf6"); b.push_san("Ng1"); b.push_san("Ng8")
    assert not s._repeated(b)


# Sweep game vs Stockfish 1600: winning (Stockfish 93% for Qxf5+), we gave checks that
# repeated and the game was drawn by threefold repetition.
REPEAT_GAME = ("c4 e5 Nc3 Nf6 Nf3 Nc6 g3 d5 cxd5 Nb4 Nxe5 Nfxd5 Qa4+ c6 d4 f6 Nc4 Nxc3 bxc3 Qd5 "
               "Nb6 axb6 Qxa8 Qf5 cxb4 Bd6 Bd2 O-O Bg2 Be6 Qxb7 Bd5 g4 Qe6 Bxd5 cxd5 Qxb6 f5 Bf4 Qe4 "
               "f3 Qxf4 h3 Rc8 Qb7 Rc2 Qa8+ Bb8 Qxd5+ Kf8 Qd8+ Kf7 Qd7+ Kf8")


@pytest.mark.slow
def test_winning_side_avoids_repetition():
    b = board_from_moves(REPEAT_GAME)
    r = analyze_moves(b)
    assert r["ranked"][0]["move"] != "Qd8+"          # Qd8+ Kf7 Qd7+ repeats
    rows = {x["move"]: x for x in r["ranked"]}
    if "Qd8+" in rows:
        assert rows["Qd8+"]["win"] < r["ranked"][0]["win"]


def test_trap_reason_on_root_candidate():
    b = chess.Board("r1bqkb1r/ppp2ppp/2np1n2/8/2P1p2N/P1N1P3/1P1P1PPP/R1BQKB1R b KQkq - 1 6")
    r = analyze_moves(b, depth=1)
    g5 = next(x for x in r["ranked"] if x["move"] == "g5")
    assert "traps Knight h4" in g5["reasons"]


# ---------------------------------------------------------------------------
# The opponent's threat (game 006 of the phase 2 sweep, 17...Bh7?? 18.Nh5)
# ---------------------------------------------------------------------------

NH5 = "1r1qk1br/p4pb1/2p1p1np/p2pP3/1P1P1NP1/P4N1R/2P2P2/R1BQ1K2 b k - 1 17"


def test_find_threat_quiet_knight_move():
    from search import find_threat
    t = find_threat(chess.Board(NH5))
    assert t["uci"] == "f4h5"                  # ranked 8th on one-move gain, yet the threat


def test_no_threat_when_in_check():
    from search import find_threat
    assert find_threat(board_from_moves("e4 e5 Qh5 Nc6 Qxf7+")) is None


@pytest.mark.slow
def test_threat_is_searched_and_named():
    r = analyze_moves(chess.Board(NH5))
    assert r["ranked"][0]["move"] == "Nxf4"     # the only move that stops it (Stockfish too)
    assert r["threat"]["real"] and "Nxf4" in r["threat"]["stopped_by"]
    bh7 = next(x for x in r["ranked"] if x["move"] == "Bh7")
    assert "allows Nh5" in bh7["reasons"] and bh7["pv"][1] == "Nh5"



@pytest.mark.slow
def test_four_extensions_see_the_rook_check(monkeypatch):
    # Lichess 00Upm: Rh1+ is solved with 4 extensions per line; with 2 the forcing
    # line ran out and cxd4 ranked first.
    import search
    b = chess.Board("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30")
    monkeypatch.setattr(search, "EXTENSIONS", 4)
    assert search.analyze_moves(b)["ranked"][0]["move"] == "Rh1+"
    monkeypatch.setattr(search, "EXTENSIONS", 2)
    assert search.analyze_moves(b)["ranked"][0]["move"] == "cxd4"


def test_qsearch_scores_stalemate_and_bare_kings_as_draws():
    # Found by the Rust port. After ...Bxc4+ Ka1 White has only Ka1 (no squares) and g4:
    # ...hxg4 stalemates, not a pawn won.
    b = chess.Board("7k/7p/8/7p/1pb3P1/p7/3n4/K7 b - - 1 58")
    score, line = Searcher().qsearch(b, -10 * MATE, 10 * MATE, 0)
    assert [m.uci() for m in line][:1] != ["h5g4"]
    b.push_san("hxg4")
    assert b.is_stalemate()
    assert Searcher().qsearch(b, -10 * MATE, 10 * MATE, 0) == (0, [])
    # ...Nf5 Nxf5 leaves K+N vs K: a draw, not a knight up.
    b = chess.Board("6k1/8/8/5N2/8/7K/8/8 b - - 0 99")
    assert Searcher().qsearch(b, -10 * MATE, 10 * MATE, 0) == (0, [])
