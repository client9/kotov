"""
Named features of a candidate move, for fitting which ones predict Stockfish's choice
(rank_fit.py). All from the mover's point of view (`us`), all readable chess facts.

Three groups:
  m_*  the move itself and the position right after it: what the moved piece attacks,
       defends (pinned pieces too), how many squares round the enemy king it covers,
       how many safe squares it has, whether it hangs, checks, threatens mate, and what
       the opponent can now win. These are relations between pieces that the evaluation
       (a weighted sum of counts) can't express.
  a_*  the evaluation's terms right after the move (count differences, us - them).
  e_*  the end of our main line for the move: material, terms, the evaluation, what is
       en prise for the side that can't move first, trapped pieces, the king attack.

Usage: python move_features.py "<FEN>" <uci>    (prints the features of one move)
"""

import sys

import chess

from features import (VALUES, _as_side_to_move, _king_capturable, _see_square, gives_mate,
                      hanging, king_attack, king_zone, see, trapped)
from positional import TERMS, evaluate_breakdown, game_phase, term_values

PIECES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
          chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}


def _max_en_prise(board, victim):
    """Largest material the opponent of `victim` could win now, and the second largest
    (a double attack: only one can be saved). (0, 0) if not computable."""
    if board.turn == victim and _king_capturable(_as_side_to_move(board, not victim)):
        return 0, 0
    losses = sorted((e["loses"] for e in hanging(board, victim)["en_prise"]), reverse=True)
    return (losses[0] if losses else 0), (losses[1] if len(losses) > 1 else 0)


def _attacked_squares(board, color):
    bb = 0
    for sq in chess.scan_forward(board.occupied_co[color]):
        bb |= board.attacks_mask(sq)
    return bb


def _mates_now(board, color):
    """True if `color` could mate in one if it were its move."""
    b = _as_side_to_move(board, color) if board.turn != color else board
    if b is not board and _king_capturable(b):
        return False
    return any(gives_mate(b, m) for m in b.legal_moves)


def move_part(board, mv):
    us, them = board.turn, not board.turn
    f = {}
    pt = board.piece_type_at(mv.from_square)
    for p, name in PIECES.items():
        f[f"m_{name}_move"] = int(pt == p)
    f["m_castle"] = int(board.is_castling(mv))
    gain = see(board, mv) if board.is_capture(mv) else 0
    f["m_capture_gain"] = gain
    f["m_promotion"] = VALUES[mv.promotion] - VALUES[chess.PAWN] if mv.promotion else 0
    fr, tr = chess.square_rank(mv.from_square), chess.square_rank(mv.to_square)
    f["m_forward"] = (tr - fr) if us == chess.WHITE else (fr - tr)

    hang_before, _ = _max_en_prise(board, us)            # what we had en prise before moving
    b = board.copy(stack=False)
    b.push(mv)
    to = mv.to_square
    f["m_check"] = int(b.is_check())
    f["m_moved_piece_lost"] = _see_square(b, to)         # they can win the moved piece
    hang_us, hang_us2 = _max_en_prise(b, us)
    f["m_hang_us"] = hang_us                             # most they can win now
    f["m_saved"] = max(0, hang_before - hang_us)         # what the move rescued
    th, th2 = _max_en_prise(b, them)                     # what we threaten (if we moved again)
    f["m_threat"] = th
    f["m_double_threat"] = th2
    f["m_mate_threat"] = int(_mates_now(b, us))
    f["m_allows_mate"] = int(_mates_now(b, them))
    f["m_enemy_checks"] = sum(1 for m in b.legal_moves if b.gives_check(m)) if not b.is_check() else 0

    att = b.attacks_mask(to)
    enemy = b.occupied_co[them] & ~b.kings
    own = b.occupied_co[us] & ~b.kings
    hit = att & enemy & ~b.pieces_mask(chess.PAWN, them)
    f["m_attacks_pieces"] = chess.popcount(hit)
    f["m_attacks_value"] = sum(VALUES[b.piece_type_at(s)] for s in chess.scan_forward(hit)) / 100
    defended = att & own
    f["m_defends"] = chess.popcount(defended)
    f["m_defends_pinned"] = sum(1 for s in chess.scan_forward(defended) if b.is_pinned(us, s))
    f["m_king_squares"] = chess.popcount(att & king_zone(b, them))
    enemy_att = _attacked_squares(b, them)
    f["m_safe_squares"] = chess.popcount(att & ~b.occupied_co[us] & ~enemy_att)
    f["m_on_attacked_square"] = int(bool(enemy_att & chess.BB_SQUARES[to]))
    ka_them, ka_us = king_attack(b, them), king_attack(b, us)
    f["m_king_attack"] = ka_them["units"] - ka_us["units"]
    f["m_king_danger"] = ka_them["danger"] - ka_us["danger"]
    vals, _, _ = term_values(b, us)
    for t in TERMS:
        if t != "tempo":
            f[f"a_{t}"] = vals[t]
    return f


def end_part(board, pv):
    us, them = board.turn, not board.turn
    b = board.copy(stack=False)
    for u in pv:
        b.push(chess.Move.from_uci(u) if u != "0000" else chess.Move.null())
    f = {"e_plies": len(pv)}
    mate = 1 if b.is_checkmate() and b.turn == them else -1 if b.is_checkmate() else 0
    f["e_mate"] = mate
    br = evaluate_breakdown(b, us)
    f["e_material"] = br["material"] / 100
    f["e_eval"] = br["total"] / 100
    f["e_phase"] = game_phase(b)
    if mate:
        return f
    f["e_us_to_move"] = int(b.turn == us)
    hu, hu2 = _max_en_prise(b, us)
    ht, ht2 = _max_en_prise(b, them)
    # Only the side not to move really loses what is en prise (the mover can save one).
    f["e_hang_us"] = hu if b.turn == them else hu2
    f["e_hang_them"] = ht if b.turn == us else ht2
    f["e_trapped_us"] = sum(t["loses"] for t in trapped(b, us))
    f["e_trapped_them"] = sum(t["loses"] for t in trapped(b, them))
    f["e_mate_threat_us"] = int(_mates_now(b, them))
    f["e_mate_threat_them"] = int(_mates_now(b, us))
    ka_them, ka_us = king_attack(b, them), king_attack(b, us)
    f["e_king_attack"] = ka_them["units"] - ka_us["units"]
    f["e_king_danger"] = ka_them["danger"] - ka_us["danger"]
    for t in br["terms"]:
        if t["term"] != "tempo":
            f[f"e_{t['term']}"] = t["value"]
    return f


def candidate_features(board, uci, pv):
    """All features of one candidate (board = position before the move)."""
    f = move_part(board, chess.Move.from_uci(uci))
    f.update(end_part(board, pv))
    return f


if __name__ == "__main__":
    board = chess.Board(sys.argv[1])
    for k, v in candidate_features(board, sys.argv[2], [sys.argv[2]]).items():
        if v:
            print(f"{k:24s} {v}")
