import chess

from candidates import generate
from explain import explain, report_explanations
from features import board_from_moves
from structures import (PLANS, STRUCTURES, centre_type, classify, describe, plan_moves,
                        plan_text, plans_for, report_structure)

QGD_EXCHANGE = "d4 d5 c4 e6 Nc3 Nf6 cxd5 exd5 Bg5 c6 e3 Be7 Bd3 O-O Qc2 Nbd7 Nf3 Re8"
CARO_EXCHANGE = "e4 c6 d4 d5 exd5 cxd5 Bd3 Nc6 c3 Nf6"
FRENCH_ADVANCE = "e4 e6 d4 d5 e5 c5 c3 Nc6 Nf3 Qb6"
KID_CLASSICAL = "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O Be2 e5 O-O Nc6 d5 Ne7"
NAJDORF_E5 = "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be2 e5 Nb3 Be7"
TARRASCH = "d4 d5 c4 e6 Nc3 c5 cxd5 exd5 Nf3 Nc6 g3 cxd4 Nxd4"


def primary(moves):
    found = classify(board_from_moves(moves))
    return found[0] if found else None


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def test_known_openings_classify():
    assert primary(QGD_EXCHANGE)["key"] == "carlsbad"
    assert primary(FRENCH_ADVANCE)["key"] == "french"
    assert primary(KID_CLASSICAL)["key"] == "kid"
    assert primary(NAJDORF_E5)["key"] == "boleslavsky"


def test_owner_and_mirroring():
    s = primary(QGD_EXCHANGE)
    assert s["owner"] == chess.WHITE and not s["mirrored"]
    assert s["evidence"][chess.WHITE] == "d4, e3, no c-pawn"
    assert s["evidence"][chess.BLACK] == "c6, d5, no e-pawn"
    # Caro-Kann Exchange: the same structure with colours reversed.
    s = primary(CARO_EXCHANGE)
    assert s["key"] == "carlsbad" and s["owner"] == chess.BLACK and s["mirrored"]
    assert s["evidence"][chess.BLACK] == "d5, e7, no c-pawn"
    assert s["evidence"][chess.WHITE] == "c3, d4, no e-pawn"


def test_iqp_for_black_in_the_tarrasch():
    s = primary(TARRASCH)
    assert s["key"] == "iqp" and s["owner"] == chess.BLACK


def test_no_structure_falls_back_to_centre_type():
    assert classify(chess.Board()) == []
    assert centre_type(chess.Board()) == "fluid centre"
    assert centre_type(chess.Board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")).startswith("open centre")
    assert centre_type(board_from_moves(FRENCH_ADVANCE)).startswith("closed centre")
    assert "no named structure" in report_structure(describe(chess.Board()))


def test_every_structure_has_plans_for_both_roles():
    for key, *_ in STRUCTURES:
        assert PLANS[key]["a"] and PLANS[key]["b"], key


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------

def test_plan_text_mirrors_squares_and_marks_black_moves():
    assert plan_text("minority attack b4-b5", False, chess.WHITE) == "minority attack b4-b5"
    assert plan_text("minority attack b4-b5", True, chess.BLACK) == "minority attack ...b5-b4"
    assert plan_text("knight to the e4 outpost", True, chess.WHITE) == "knight to the e5 outpost"
    assert plan_text("...c7-c5 break at the base", False, chess.BLACK) == "...c7-c5 break at the base"


def test_plans_depend_on_role():
    b = board_from_moves(CARO_EXCHANGE)          # Black holds the Carlsbad
    white = [p["plan"] for p in plans_for(b, chess.WHITE)]
    black = [p["plan"] for p in plans_for(b, chess.BLACK)]
    assert "knight to the e5 outpost" in white
    assert "minority attack ...b5-b4" in black


def test_plan_moves():
    b = board_from_moves(QGD_EXCHANGE)           # White to move
    pm = plan_moves(b)
    assert pm["b2b4"] == "plan (Carlsbad): minority attack b4-b5"
    assert "e3e4" in pm
    b = board_from_moves(KID_CLASSICAL)          # White to move
    assert {"c4c5", "b2b4"} <= set(plan_moves(b))
    b = board_from_moves(NAJDORF_E5)             # White to move: Nd5 into the hole
    assert plan_moves(b)["c3d5"].endswith("knight to the d5 hole")


def test_trade_generator_only_even_piece_trades():
    b = board_from_moves(TARRASCH)               # Black to move; White blockades / trades
    b.push_san("Nf6")
    pm = plan_moves(b)                           # White's plans against the IQP
    for uci, label in pm.items():
        if "trade pieces" in label:
            mv = chess.Move.from_uci(uci)
            assert b.is_capture(mv) and b.piece_type_at(mv.to_square) != chess.PAWN


# ---------------------------------------------------------------------------
# Integration
# ---------------------------------------------------------------------------

def test_candidates_include_safe_plan_moves():
    b = board_from_moves(QGD_EXCHANGE)
    ranked = generate(b, plans=True)
    planned = [c for c in ranked if any(r.startswith("plan (") for r in c["reasons"])]
    assert planned
    for c in planned:
        if len(c["reasons"]) == 1:               # quiet, plan-only suggestion
            assert c["gain"] - c["reply"]["loss"] >= 0
    assert not any(r.startswith("plan (") for c in generate(b) for r in c["reasons"])


def test_explanation_shows_structure_and_plans():
    text = report_explanations(explain(board_from_moves(QGD_EXCHANGE), depth=1, eval="plans"))
    assert "Structure: Carlsbad" in text
    assert "Plans for White: minority attack b4-b5" in text
