import chess
import pytest

import positional
from candidates import generate
from explain import explain, report_explanations, scored_total
from features import board_from_moves
from positional import (TERMS, TEXTBOOK_WEIGHTS, evaluate, evaluate_breakdown,
                        game_phase, side_counts, term_values)
from search import analyze_moves, win_probability


def counts(fen, color=chess.WHITE):
    return side_counts(chess.Board(fen), color)


# ---------------------------------------------------------------------------
# Individual features
# ---------------------------------------------------------------------------

def test_start_position_is_symmetric():
    b = chess.Board()
    v, ours, theirs = term_values(b, chess.WHITE)
    assert ours == theirs
    assert all(v[t] == 0 for t in TERMS if t != "tempo") and v["tempo"] == 1
    assert game_phase(b) == 24
    assert ours["undeveloped_minors"] == 4 and ours["king_shield"] == 3


def test_passed_isolated_doubled():
    # White pawns a2, c4, c5, e5; Black pawn d7.
    c = counts("4k3/3p4/8/2P1P3/2P5/8/P7/4K3 w - - 0 1")
    assert c["doubled_pawns"] == 1                  # the two c-pawns
    assert c["isolated_pawns"] == 4                 # no White pawns on b, d or f: all four
    # Only a2 is passed: d7 is ahead on a file next to c4/c5 and e5.
    assert c["passed_pawns"] == 1
    assert c["passed_advance"] == 0                 # a2 is on its starting rank


def test_passed_pawn_advancement():
    c = counts("4k3/8/1P6/8/8/8/8/4K3 w - - 0 1")
    assert c["passed_pawns"] == 1 and c["passed_advance"] == 4     # b6: rank 6 -> 4 squares
    c = counts("4k3/8/8/8/8/1p6/8/4K3 b - - 0 1", chess.BLACK)
    assert c["passed_advance"] == 4                                 # b3 for Black, mirrored


def test_rooks_files_and_seventh():
    # White rooks on d1 and e7: both files have no pawns (open); e7 is the 7th rank.
    c = counts("4k3/4R3/8/8/8/8/P7/3RK3 w - - 0 1")
    assert c["rook_open_file"] == 2 and c["rook_seventh"] == 1
    c = counts("4k3/4p3/8/8/8/8/8/4RK2 w - - 0 1")
    assert c["rook_half_open_file"] == 1 and c["rook_open_file"] == 0


def test_knight_outpost():
    # Nd5 defended by e4, no black c/e pawns that can attack it.
    c = counts("4k3/8/8/3N4/4P3/8/8/4K3 w - - 0 1")
    assert c["knight_outpost"] == 1
    # A black e7 pawn could play ...e6: not an outpost.
    c = counts("4k3/4p3/8/3N4/4P3/8/8/4K3 w - - 0 1")
    assert c["knight_outpost"] == 0


def test_mobility_excludes_squares_hit_by_enemy_pawns():
    free = counts("4k3/8/8/8/3N4/8/8/4K3 w - - 0 1")["mobility_knight"]
    hit = counts("4k3/3p4/8/8/3N4/8/8/4K3 w - - 0 1")["mobility_knight"]
    assert free == 8 and hit == 6                    # ...d7 covers c6 and e6, two knight squares


def test_bishop_pair():
    assert counts("4k3/8/8/8/8/8/8/2B1KB2 w - - 0 1")["bishop_pair"] == 1
    assert counts("4k3/8/8/8/8/8/8/2B1K3 w - - 0 1")["bishop_pair"] == 0


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def test_breakdown_adds_up_and_is_antisymmetric():
    b = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Nf6")
    w = evaluate_breakdown(b, chess.WHITE)
    k = evaluate_breakdown(b, chess.BLACK)
    assert w["total"] == w["material"] + sum(t["cp"] for t in w["terms"])
    # Every term flips sign with the point of view (tempo too), so the evaluation is antisymmetric.
    assert w["total"] == -k["total"]
    assert evaluate(b) == w["total"]                # White to move


def test_phase_blends_weights():
    # Bare kings + pawns: phase 0, so endgame weights (no king shelter term).
    b = chess.Board("4k3/pppppppp/8/8/8/8/PPPPPPPP/4K3 w - - 0 1")
    assert game_phase(b) == 0
    shield = next(t for t in evaluate_breakdown(b)["terms"] if t["term"] == "king_shield")
    assert shield["cp"] == 0


def test_weights_keep_principle_signs():
    for t, (label, mg, eg) in positional.active_weights().items():
        _, tmg, teg = TEXTBOOK_WEIGHTS[t]
        for fitted, textbook in ((mg, tmg), (eg, teg)):
            assert fitted * textbook >= 0, t       # never reversed


def test_win_probability_uses_scale():
    assert win_probability(200, 0.5) == pytest.approx(win_probability(100, 1.0))


# ---------------------------------------------------------------------------
# Candidates, search, explanations with the positional evaluation
# ---------------------------------------------------------------------------

def test_start_position_gets_positional_candidates():
    ranked = generate(chess.Board())
    assert 1 <= len(ranked) <= 3
    assert all(r["reasons"][0].startswith("positional: ") for r in ranked)
    assert {r["move"] for r in ranked} & {"e4", "d4", "Nf3", "Nc3"}
    assert generate(chess.Board(), positional=False) == []


def test_positional_suggestions_are_safe():
    # A quiet move that hangs a piece is never suggested on positional grounds.
    b = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Nf6")
    for c in generate(b):
        if c["reasons"][0].startswith("positional: "):
            assert c["gain"] - c["reply"]["loss"] >= 0


def test_search_positional_eval_and_faithful_explanation():
    b = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Nf6")
    e = explain(b, eval="positional")
    assert e["eval"] == "positional"
    for m, line in zip(e["analysis"]["ranked"], e["lines"]):
        if abs(m["score"]) < 90_000:
            assert scored_total(line["features"]) == m["score"], m["move"]
    text = report_explanations(e)
    assert "having the move" not in text            # bookkeeping, never cited


@pytest.mark.slow
def test_tactics_still_win_with_positional_eval():
    # 00LI0: Nxd5 (counter-capture) is still best.
    b = chess.Board("r2qk2r/pp1n1ppp/4pn2/3N2B1/1b1P4/4QN1P/PPb1BPP1/R4RK1 b kq - 0 12")
    assert analyze_moves(b)["ranked"][0]["move"] == "Nxd5"


def test_bad_bishop_counts_fixed_pawns_on_its_colour():
    # White Bc1 (dark squares); pawns d4 (dark) and e3 (dark). Black d5 fixes d4; e3 is free.
    c = counts("4k3/8/8/3p4/3P4/4P3/8/2B1K3 w - - 0 1")
    assert c["bad_bishop"] == 1
    # The same pawns with a light-squared bishop: none count.
    c = counts("4k3/8/8/3p4/3P4/4P3/8/4KB2 w - - 0 1")
    assert c["bad_bishop"] == 0


# ---------------------------------------------------------------------------
# Endgame perception
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fen, unstoppable", [
    ("7k/8/8/P7/8/8/8/K7 w - - 0 1", 1),     # king far outside the square
    ("8/8/8/P3k3/8/8/8/K7 w - - 0 1", 1),    # e5 is just outside the a5 square
    ("8/8/8/P3k3/8/8/8/K7 b - - 0 1", 0),    # ...but with Black to move it steps in
    ("8/8/8/P2k4/8/8/8/K7 w - - 0 1", 0),    # d5 is inside the square
    ("8/8/8/4k3/8/8/P7/K7 w - - 0 1", 0),    # a2: the double step counts (square of a3)
    ("7k/8/8/P7/8/8/8/K5n1 w - - 0 1", 0),   # an enemy knight may stop it: not counted
    ("k7/8/8/8/8/8/7P/K7 w - - 0 1", 1),     # h2 vs Ka8, White to move
])
def test_rule_of_the_square(fen, unstoppable):
    assert counts(fen)["unstoppable_passers"] == unstoppable


def test_king_passer_race_rewards_the_king_near_the_passer():
    # Same pawn on d6; Black's king near it (bad for White) vs far away (good).
    near = counts("8/3k4/3P4/8/8/8/8/K7 w - - 0 1")["king_passer_race"]
    far = counts("7k/8/3P4/3K4/8/8/8/8 w - - 0 1")["king_passer_race"]
    assert near < 0 < far


def test_material_lead_counts_only_the_leader():
    b = chess.Board("4k3/pp6/8/8/8/8/PPP5/4K3 w - - 0 1")
    assert side_counts(b, chess.WHITE)["material_lead"] == 1
    assert side_counts(b, chess.BLACK)["material_lead"] == 0


def test_uncatchable_passer_does_not_count_if_the_enemy_queens_first():
    # Black's g4 pawn can't be caught, but White's g7 pawn queens first.
    b = chess.Board("6k1/6P1/6KP/8/6p1/8/8/8 w - - 0 1")
    assert side_counts(b, chess.BLACK)["unstoppable_passers"] == 0


# ---------------------------------------------------------------------------
# King stuck in the centre (castling lost)
# ---------------------------------------------------------------------------

def test_king_stuck_centre_counts_castling_sides_lost():
    from positional import king_stuck_centre
    start = board_from_moves("e4 e5")
    assert king_stuck_centre(start, chess.WHITE) == 0          # both rights: not stuck yet
    walked = board_from_moves("e4 e5 Ke2")
    assert king_stuck_centre(walked, chess.WHITE) == 2         # king moved: both sides gone
    rook = board_from_moves("h4 e5 Rh3")
    assert king_stuck_centre(rook, chess.WHITE) == 1           # rook left h1: no O-O


def test_king_stuck_centre_ignores_castled_and_far_kings():
    from positional import king_stuck_centre
    castled = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Bc5 O-O")
    assert king_stuck_centre(castled, chess.WHITE) == 0        # g1 is not the centre
    long = board_from_moves("d4 d5 Nc3 Nc6 Bf4 Bf5 Qd2 Qd7 O-O-O")
    assert king_stuck_centre(long, chess.WHITE) == 0           # c1 is not the centre
    pulled = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Bc5 O-O Nf6 d3 Bxf2+ Kxf2")
    assert king_stuck_centre(pulled, chess.WHITE) == 0         # castled, then pulled to f2
    ending = chess.Board("8/8/4k3/8/8/4K3/8/8 w - - 0 1")
    assert king_stuck_centre(ending, chess.WHITE) == 0         # king off its first two ranks


def test_bf6_rg8_costs_black_kingside_castling():
    # The concession 10. Bf6! forces (tests/test_game_positions.py).
    from positional import king_stuck_centre
    b = board_from_moves("e4 Nc6 Nf3 d6 d4 Nf6 Nc3 g6 Be3 Bd7 h3 e6 e5 Nd5 Nxd5 exd5 Bg5 Qb8 Bf6 Rg8")
    assert king_stuck_centre(b, chess.BLACK) == 1
    assert king_stuck_centre(b, chess.WHITE) == 0




def test_promotion_next():
    # White's a7 pawn queens next move and nothing Black plays stops it.
    assert positional.promotion_next(chess.Board("8/P7/7k/8/8/8/8/K7 b - - 0 1"), chess.WHITE) == 1
    # A quiet reply stops it: ...Rb8 (or ...Ra2) guards the queening square.
    assert positional.promotion_next(chess.Board("8/P7/7k/8/8/8/1r6/7K b - - 0 1"), chess.WHITE) == 0
    # Only checks stop it (...Nb6+ or ...Nf6+ against Kd5): checks only delay it (00EUu).
    assert positional.promotion_next(chess.Board("8/P2n4/7k/3K4/8/8/8/8 b - - 0 1"), chess.WHITE) == 1
    # No pawn on the 7th, or the queening square is guarded now.
    assert positional.promotion_next(chess.Board("8/8/P6k/8/8/8/8/K7 b - - 0 1"), chess.WHITE) == 0
    assert positional.promotion_next(chess.Board("r7/P7/7k/8/8/8/8/K7 b - - 0 1"), chess.WHITE) == 0


def test_promotion_next_ignores_capturing_the_checked_king():
    # Found by the Rust port: after ...g2+ (Kf1) the probe flipped the turn and counted
    # gxf1=Q, taking the king, as a safe promotion. g1=Q itself is lost to Bxg1.
    b = chess.Board("6k1/5p2/4p3/P1B5/2P1P2P/5n2/Rb2r1p1/5K2 w - - 1 35")
    assert positional.promotion_next(b, chess.BLACK) == 0
