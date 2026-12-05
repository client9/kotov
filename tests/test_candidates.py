from pathlib import Path

import chess

from bench_candidates import score_puzzle, summarize, format_summary
from bench_puzzles import iter_puzzles
from candidates import MATE, best_reply, report_candidates
from candidates import candidates as _candidates, generate as _generate
from features import board_from_moves

FIXTURE = Path(__file__).parent / "puzzles_fixture.csv"


# These tests pin the material-only generator (positional=False); positional
# suggestions are tested in test_positional.py.
def generate(board):
    return _generate(board, positional=False)


def candidates(board, k=5):
    return _candidates(board, k, positional=False)


def by_move(ranked):
    return {c["move"]: c for c in ranked}


def moves(ranked):
    return [c["move"] for c in ranked]


# ---------------------------------------------------------------------------
# best_reply
# ---------------------------------------------------------------------------

def test_best_reply_prefers_mate_then_material():
    b = board_from_moves("e4 e5 Bc4 Nc6 Qh5 a6")     # White to move: Qxf7#
    assert best_reply(b) == {"move": "Qxf7#", "loss": 0, "mates": True}
    b = board_from_moves("e4 e5 Nf3 d5")              # Nxe5 / dxe4 trade: +100
    assert best_reply(b) == {"move": "Nxe5", "loss": 100, "mates": False}
    assert best_reply(chess.Board())["move"] is None


# ---------------------------------------------------------------------------
# Generation: reasons
# ---------------------------------------------------------------------------

def test_only_moves_with_a_reason_are_generated():
    # Start position: nothing is forcing, nothing is threatened.
    assert generate(chess.Board()) == []
    c = candidates(chess.Board())
    assert c["candidates"] == [] and "not implemented" in report_candidates(c)


def test_in_check_every_candidate_escapes_check():
    b = board_from_moves("e4 d5 exd5 Qxd5 Nc3 Qe5+")
    ranked = generate(b)
    assert len(ranked) == b.legal_moves.count()
    assert all("escapes check" in c["reasons"] for c in ranked)
    # Blocking with the knight on e4 drops it to ...Qxe4+.
    assert by_move(ranked)["Ne4"]["score"] == -320


def test_mate_threat_is_answered_and_g6_ranks_first():
    # Scholar: Black must stop Qxf7#. g6 also attacks the queen.
    ranked = generate(board_from_moves("e4 e5 Bc4 Nc6 Qh5"))
    assert ranked[0]["move"] == "g6"
    assert "stops mate threat Qxf7#" in ranked[0]["reasons"]
    assert "threatens gxh5" in ranked[0]["reasons"]
    # Moves that don't stop the mate aren't candidates (unless forcing), and
    # anything that allows it scores -MATE.
    assert "a6" not in moves(ranked)
    assert all(c["score"] > -MATE for c in ranked[:3])


def test_threatened_piece_is_saved():
    # 4.d5 hits Nc6; moving the knight "saves" it.
    ranked = generate(board_from_moves("e4 e5 Nf3 Nf6 d4 Nc6 d5"))
    saves = [c for c in ranked if "saves Knight c6" in c["reasons"]]
    assert saves
    # Pure "saves X" moves are capped so one idea doesn't crowd the list.
    pure = [c for c in saves if len(c["reasons"]) == 1]
    assert len(pure) <= 2


def test_threat_reason_requires_a_new_threat():
    # Elephant Gambit: White can already win e5. A quiet move that keeps that
    # same option open isn't a "threat".
    ranked = generate(board_from_moves("e4 e5 Nf3 d5"))
    for c in ranked:
        for r in c["reasons"]:
            if r.startswith("threatens"):
                assert r != "threatens Nxe5"


def test_captures_and_promotions_are_reasons():
    b = chess.Board("1r4k1/P7/8/8/8/8/8/6K1 w - - 0 1")
    c = by_move(generate(b))
    assert "captures Rook b8" in c["axb8=Q+"]["reasons"]
    assert "promotes to queen" in c["axb8=Q+"]["reasons"]
    assert "promotes to queen" in c["a8=Q"]["reasons"]


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

def test_mate_ranks_first():
    b = board_from_moves("f3 e5 g4")
    top = generate(b)[0]
    assert top["move"] == "Qh4#" and top["score"] == MATE and "mates" in top["reasons"]


def test_capture_with_check_before_bigger_capture():
    # 03BAr: Rxc8+ (+500, and saves Rc2) beats Nxg5 (+900, but ...Rxc2).
    b = chess.Board("2r3k1/1p3p1p/p3p1pP/3pP1q1/1P1P4/5N2/2R2PP1/6K1 w - - 0 40")
    ranked = generate(b)
    assert moves(ranked)[:2] == ["Rxc8+", "Nxg5"]
    assert ranked[0]["score"] == 500 and ranked[1]["score"] == 400
    assert ranked[1]["reply"] == {"move": "Rxc2", "loss": 500, "mates": False}


def test_score_uses_captured_value_not_see():
    # Nxe5 wins a pawn but allows ...dxe4: net 0 (not +100 - 100 - recapture).
    c = by_move(generate(board_from_moves("e4 e5 Nf3 d5")))
    assert c["Nxe5"]["gain"] == 100 and c["Nxe5"]["reply"]["loss"] == 100
    assert c["Nxe5"]["score"] == 0


def test_candidates_caps_at_k():
    b = board_from_moves("e4 d5 exd5 Qxd5 Nc3 Qe5+")
    c = candidates(b, k=3)
    assert len(c["candidates"]) == 3 and c["considered"] > 3
    assert c["in_check"]
    assert "escapes check" in report_candidates(c)


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------

def _rows():
    with open(FIXTURE, newline="") as f:
        return {r["PuzzleId"]: r for r in iter_puzzles(f)}


def test_bench_scores_fixture():
    rows = _rows()
    r = score_puzzle(rows["00008"], positional=False)
    assert r["solution"] == "Rxe7" and r["rank"] == 0
    r = score_puzzle(rows["01zWA"], positional=False)            # mate in one
    assert r["rank"] == 0
    results = [score_puzzle(row, positional=False) for row in rows.values()]
    s = summarize(results)
    assert s["overall"]["n"] == 5
    assert "top5" in format_summary(s)


def test_bench_any_mate_in_one_counts():
    # 00l3p: the solution is Qxf4#, but Qg4# also mates and ranks first.
    # Lichess accepts any mate-in-1, so this counts as rank 0.
    row = {"PuzzleId": "00l3p", "FEN": "3q4/1p6/p4N2/5QPk/4Pn2/2P4r/1P3K2/8 b - - 4 40",
           "Moves": "h5h4 f5f4", "Rating": "976", "Themes": "endgame hangingPiece mate mateIn1 oneMove"}
    r = score_puzzle(row, positional=False)
    assert r["solution"] == "Qxf4#"
    assert [m for m, sc in r["top"] if sc >= MATE] == ["Qg4#", "Qxf4#"]
    assert r["rank"] == 0


def test_castling_is_always_a_candidate():
    from candidates import generate
    b = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Bc5")
    c = {x["move"]: x for x in generate(b)}
    assert "O-O" in c and "castles" in c["O-O"]["reasons"]


def test_threat_to_the_queen_ranks_among_the_first_replies():
    # Sweep game 043, 22.Qxh7?: ...Rh8 attacks the queen (and the Bh5 behind it). Ranked
    # 6th on one-move gain, outside the 5 replies the search takes; the threat's value
    # puts it first (THREAT_ORDER_WEIGHT).
    b = chess.Board("3r2r1/1p1k1pQp/pqn1b3/7B/4P3/B1P5/P4RPP/R5K1 w - - 9 22")
    b.push_san("Qxh7")
    assert moves(_generate(b))[0] == "Rh8"


def test_threat_parried_by_capturing_its_piece_gets_no_credit():
    # Nxg5 "threatens Rxc8#", but the best reply ...Rxc2 takes the rook that would mate.
    b = chess.Board("2r3k1/1p3p1p/p3p1pP/3pP1q1/1P1P4/5N2/2R2PP1/6K1 w - - 0 40")
    nxg5 = next(c for c in _generate(b) if c["move"] == "Nxg5")
    assert "threatens mate Rxc8#" in nxg5["reasons"] and nxg5["threat_gain"] == 0


def _reasons(board, san):
    return next(c["reasons"] for c in generate(board) if c["move"] == san)


def test_discovered_check_named():
    # Lichess puzzle CCtkt: 1...Ke4+! (the king unmasks Rh3) 2.Rd3 Rxd3#.
    b = chess.Board("2Q5/3RN3/8/p6p/2P5/1PK1k2r/r7/8 b - - 0 1")
    assert _reasons(b, "Ke4+") == ["check", "discovered check by Rook h3"]
    assert _reasons(b, "Rc2+") == ["check"]                     # an ordinary check


def test_double_check_named():
    b = chess.Board("4k3/8/8/8/4N3/8/8/4R1K1 w - - 0 1")
    assert "double check (Knight f6 and Rook e1)" in _reasons(b, "Nf6+")
    assert "discovered check by Rook e1" in _reasons(b, "Nc5+")


def test_castling_check_is_not_discovered():
    b = chess.Board("5k2/8/8/8/8/8/8/4K2R w K - 0 1")
    assert _reasons(b, "O-O+") == ["check", "castles"]


def test_reason_text_drops_plain_check_when_named():
    from candidates import reason_text
    assert reason_text(["check", "discovered check by Rook h3", "stops threat Rd3+"]) == \
        "discovered check by Rook h3, stops threat Rd3+"
    assert reason_text(["check", "captures Pawn e5"]) == "check, captures Pawn e5"


def test_best_reply_counts_queen_promotion():
    # A pawn on the 7th threatens to queen (00AuR: h7 threatens h8=Q); a guarded square doesn't.
    b = chess.Board("8/P7/7k/8/8/8/8/K7 w - - 0 1")
    assert best_reply(b) == {"move": "a8=Q", "loss": 800, "mates": False}
    assert best_reply(chess.Board("1r6/P7/7k/8/8/8/8/K7 w - - 0 1"))["move"] == "axb8=Q"
    assert best_reply(chess.Board("r7/P7/7k/8/8/8/8/K7 w - - 0 1"))["move"] is None
