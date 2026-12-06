"""
Positional features and the evaluation built from them.

Every term is a named chess concept, counted for each side:
    value(term) = count(us) - count(them)
    cp(term)    = value * blend(mg_weight, eg_weight, phase)
    evaluation  = material + sum of cp(term)

Game phase (0 = bare kings and pawns, 24 = all pieces) blends middlegame and
endgame weights, the way strong programs and textbooks do: king shelter matters
with queens on, king activity and passed pawns matter more in endgames.
    phase = 1 per knight/bishop + 2 per rook + 4 per queen (both sides, max 24)

evaluate_breakdown() returns every term with its centipawns, so any score can
be read as a sum of named reasons. Contributions are rounded per term and the
total is their sum, so the breakdown adds up exactly.

Weights: TEXTBOOK_WEIGHTS are conventional starting values (Kaufman /
Chess Programming Wiki style). FITTED_WEIGHTS come from fit_weights.py
(least squares against Stockfish evaluations of quiet positions); see that
file for the rule that decides which set is used.

Usage:
    python positional.py "<FEN>"
"""

import functools
import json
import os
import sys

import chess

from features import VALUES, _see_square, king_shelter

MAX_PHASE = 24
PHASE_UNITS = {chess.KNIGHT: 1, chess.BISHOP: 1, chess.ROOK: 2, chess.QUEEN: 4}

# name: (label for explanations, middlegame cp per unit, endgame cp per unit)
TEXTBOOK_WEIGHTS = {
    "passed_pawns":         ("passed pawns",                     10,  20),
    "passed_advance":       ("passed-pawn advancement (squares)", 5,  15),
    "isolated_pawns":       ("isolated pawns",                  -10, -15),
    "doubled_pawns":        ("doubled pawns",                   -10, -20),
    "central_pawns":        ("pawns in the centre",              15,   0),
    "mobility_knight":      ("knight mobility",                   4,   4),
    "mobility_bishop":      ("bishop mobility",                   5,   5),
    "mobility_rook":        ("rook mobility",                     2,   4),
    "mobility_queen":       ("queen mobility",                    1,   2),
    "bishop_pair":          ("bishop pair",                      30,  50),
    "rook_open_file":       ("rooks on open files",              20,  10),
    "rook_half_open_file":  ("rooks on half-open files",         10,   5),
    "rook_seventh":         ("rooks on the 7th rank",            20,  30),
    "knight_outpost":       ("knight outposts",                  20,  10),
    "undeveloped_minors":   ("undeveloped minor pieces",        -15,   0),
    "king_shield":          ("king pawn shield",                 10,   0),
    "king_zone_attacks":    ("attacks on the king zone",         -8,   0),
    "king_open_files":      ("open files near the king",        -15,   0),
    "king_centre_distance": ("king distance from the centre",     0, -10),
    # King stuck in the centre: the king is on the d/e file within its first two ranks
    # and has lost the right to castle on one side (1) or both (2). Only d/e: a king that
    # castled and was later pulled to f1/f2 (...Bxf2+ Kxf2) has no rights either, but
    # it castled; FEN records rights, not whether a side castled. A forcing move that
    # makes the opponent give up castling (a rook moves, the king moves) is a lasting
    # concession; without this term it was invisible (10. Bf6! in tests/test_game_positions.py).
    "king_stuck_centre":    ("uncastled king stuck in the centre (castling lost)", -25, 0),
    "tempo":                ("having the move",                  10,   5),
    # Bad bishop: own pawns on the bishop's colour, fixed by an enemy pawn in front.
    # (Structure-specific terms - IQP, hanging pawns, knights/pawns on plan squares -
    # were tried and removed: they didn't change move choice on any benchmark and
    # added almost nothing to the fit; see CLAUDE.md.)
    "bad_bishop":           ("fixed pawns on own bishop's colour",  -4, -8),
    # Endgame perception (near-tie diagnosis, CLAUDE.md): what a human sees at a glance.
    # Rule of the square: a passed pawn the enemy king can't catch, with no enemy
    # pieces (only king and pawns) to stop it and nothing on its path.
    "unstoppable_passers":  ("unstoppable passed pawns (rule of the square)", 300, 500),
    # Per own passed pawn, when the enemy has only king and pawns (then kings decide the
    # race; with a rook behind the pawn they don't): enemy king's distance minus own
    # king's distance to the square in front of it, times its advancement (2nd rank 0
    # ... 7th rank 5).
    "king_passer_race":     ("kings' distance to passed pawns",     0,   3),
    # Pawns ahead in material; 0 in the middlegame, so a lead counts more as pieces
    # come off ("when ahead, trade pieces").
    "material_lead":        ("material lead as pieces come off",    0,  15),
    # A pawn that queens on its side's next move: on the 7th rank, its side not to move
    # (with the move, quiescence plays the promotion), the queening square free or a
    # capture, and the queen not won back there (SEE). At a line's end the side to move
    # stands pat, so the coming queen was counted as a pawn: puzzle 00EUu (2026-12-04),
    # Kxh6 c1=Q+ g5 Qc6+ g6 Qc1+ Kg7 ends with f7 / h7 about to queen and scored below Kg7,
    # whose line had White's queen inside it. A material fact, not fitted: FIXED_WEIGHTS.
    "promotion_next":       ("pawn about to queen",              700, 700),
}
# Terms whose weight is material, not fitted: used as is with the fitted weights too.
FIXED_WEIGHTS = ("promotion_next",)
# (A king-attack term - attackers on the king zone, weighted, squared, with the queen -
# was tried and removed: neutral on the game-position benchmark; see docs/experiments.md.
# features.king_attack remains as a perception feature.)
# (A double-attack term - the side to move loses the second of two en prise pieces - was
# tried and removed: worse in games; see docs/experiments.md. features.double_attack_cost
# remains as a perception feature.)
# (A hunted-queen term - a queen in the enemy half with <= 2 unattacked squares - was tried
# and dropped: see docs/experiments.md.)

# fit_weights.py writes fitted_weights.json; it is used only if it beat the
# textbook weights on held-out data ("use": true). EVAL_SCALE converts our
# centipawns to Stockfish's before the win% curve (1.0 if not fitted).
_FIT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fitted_weights.json")
FITTED_WEIGHTS, EVAL_SCALE = None, 1.0
if os.path.exists(_FIT_PATH):
    with open(_FIT_PATH) as _f:
        _fit = json.load(_f)
    if _fit.get("use"):
        FITTED_WEIGHTS = {t: tuple(w) for t, w in _fit["weights"].items()}
        # Terms added after this fit have no fitted weight yet: they count 0 until refit.
        for _t, (_label, _mg, _eg) in TEXTBOOK_WEIGHTS.items():
            FITTED_WEIGHTS.setdefault(_t, (_label, 0, 0))
        for _t in FIXED_WEIGHTS:
            FITTED_WEIGHTS[_t] = TEXTBOOK_WEIGHTS[_t]
        EVAL_SCALE = _fit["heldout"]["fitted"]["scale"]

TERMS = list(TEXTBOOK_WEIGHTS)
CENTRE = chess.BB_D4 | chess.BB_E4 | chess.BB_D5 | chess.BB_E5
HOME_MINORS = {
    chess.WHITE: chess.BB_B1 | chess.BB_G1 | chess.BB_C1 | chess.BB_F1,
    chess.BLACK: chess.BB_B8 | chess.BB_G8 | chess.BB_C8 | chess.BB_F8,
}
MOBILITY_TERM = {chess.KNIGHT: "mobility_knight", chess.BISHOP: "mobility_bishop",
                 chess.ROOK: "mobility_rook", chess.QUEEN: "mobility_queen"}


def active_weights():
    return FITTED_WEIGHTS or TEXTBOOK_WEIGHTS


def game_phase(board):
    p = sum(PHASE_UNITS.get(pc.piece_type, 0) for pc in board.piece_map().values())
    return min(p, MAX_PHASE)


def _rel_rank(sq, color):
    r = chess.square_rank(sq)
    return r if color == chess.WHITE else 7 - r


def _ahead_mask(sq, color, files):
    """Squares strictly ahead of `sq` (from `color`'s side) on the given files."""
    return _ahead_mask_cached(sq, color, tuple(files))


@functools.lru_cache(maxsize=None)
def _ahead_mask_cached(sq, color, files):
    r = chess.square_rank(sq)
    ranks = range(r + 1, 8) if color == chess.WHITE else range(0, r)
    bb = 0
    for f in files:
        for rr in ranks:
            bb |= chess.BB_SQUARES[chess.square(f, rr)]
    return bb


def _adjacent_files(f):
    return [x for x in (f - 1, f + 1) if 0 <= x <= 7]


def king_stuck_centre(board, color):
    """Castling sides lost (0-2) while the king is still in the centre (d/e file, first two ranks)."""
    ks = board.king(color)
    if ks is None or chess.square_file(ks) not in (3, 4) or _rel_rank(ks, color) > 1:
        return 0
    return (2 - int(board.has_kingside_castling_rights(color))
            - int(board.has_queenside_castling_rights(color)))


def _bad_bishop_pawns(board, color):
    """Own pawns on the colour of own bishops that are fixed by an enemy pawn in front."""
    n = 0
    step = 8 if color == chess.WHITE else -8
    pawns = board.pieces_mask(chess.PAWN, color)
    enemy_pawns = board.pieces_mask(chess.PAWN, not color)
    for bsq in board.pieces(chess.BISHOP, color):
        colour_mask = chess.BB_LIGHT_SQUARES if chess.BB_SQUARES[bsq] & chess.BB_LIGHT_SQUARES \
            else chess.BB_DARK_SQUARES
        for psq in chess.scan_forward(pawns & colour_mask):
            ahead = psq + step
            if 0 <= ahead < 64 and enemy_pawns & chess.BB_SQUARES[ahead]:
                n += 1
    return n


def side_counts(board, color):
    """Raw counts of every positional term for `color` (tempo excluded)."""
    them = not color
    own_pawns = board.pieces_mask(chess.PAWN, color)
    enemy_pawns = board.pieces_mask(chess.PAWN, them)
    own_occ = board.occupied_co[color]
    enemy_pawn_attacks = 0
    for sq in chess.scan_forward(enemy_pawns):
        enemy_pawn_attacks |= chess.BB_PAWN_ATTACKS[them][sq]

    c = dict.fromkeys(TERMS, 0)

    # Pawn structure
    files_count = [0] * 8
    for sq in chess.scan_forward(own_pawns):
        files_count[chess.square_file(sq)] += 1
    for sq in chess.scan_forward(own_pawns):
        f = chess.square_file(sq)
        if not (_ahead_mask(sq, color, [f] + _adjacent_files(f)) & enemy_pawns):
            c["passed_pawns"] += 1
            c["passed_advance"] += _rel_rank(sq, color) - 1      # 2nd rank = 0 ... 7th = 5
        if not any(files_count[x] for x in _adjacent_files(f)):
            c["isolated_pawns"] += 1
    c["doubled_pawns"] = sum(n - 1 for n in files_count if n > 1)
    c["central_pawns"] = chess.popcount(own_pawns & CENTRE)

    # Pieces
    for pt, term in MOBILITY_TERM.items():
        for sq in board.pieces(pt, color):
            c[term] += chess.popcount(board.attacks_mask(sq) & ~own_occ & ~enemy_pawn_attacks)
    c["bishop_pair"] = int(len(board.pieces(chess.BISHOP, color)) >= 2)
    for sq in board.pieces(chess.ROOK, color):
        file_bb = chess.BB_FILES[chess.square_file(sq)]
        if not (file_bb & (own_pawns | enemy_pawns)):
            c["rook_open_file"] += 1
        elif not (file_bb & own_pawns):
            c["rook_half_open_file"] += 1
        if _rel_rank(sq, color) == 6:
            c["rook_seventh"] += 1
    for sq in board.pieces(chess.KNIGHT, color):
        if 3 <= _rel_rank(sq, color) <= 5 and (board.attackers_mask(color, sq) & own_pawns):
            f = chess.square_file(sq)
            if not (_ahead_mask(sq, color, _adjacent_files(f)) & enemy_pawns):
                c["knight_outpost"] += 1
    home = HOME_MINORS[color]
    c["undeveloped_minors"] = chess.popcount(
        home & (board.pieces_mask(chess.KNIGHT, color) | board.pieces_mask(chess.BISHOP, color)))

    # King
    k = king_shelter(board, color)
    c["king_shield"] = k["shield"]
    c["king_zone_attacks"] = k["king_zone_attacks"]
    c["king_open_files"] = len(k["open_files"]) + len(k["half_open_files"])
    ks = k["king"]
    kf, kr = chess.square_file(ks), chess.square_rank(ks)
    c["king_centre_distance"] = max(abs(2 * kf - 7), abs(2 * kr - 7)) // 2
    c["king_stuck_centre"] = king_stuck_centre(board, color)

    c["bad_bishop"] = _bad_bishop_pawns(board, color)

    # Endgame perception
    enemy_king = board.king(them)
    own_king = board.king(color)
    enemy_has_pieces = any(board.pieces_mask(pt, them) for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN))
    step = 8 if color == chess.WHITE else -8
    # Rule of the square, plus who queens first: an uncatchable passer counts only if it
    # promotes strictly before every enemy pawn with a clear path (else the race decides).
    enemy_first = _first_promotion_ply(board, them)
    for sq in chess.scan_forward(own_pawns):
        f = chess.square_file(sq)
        if _ahead_mask(sq, color, [f] + _adjacent_files(f)) & enemy_pawns:
            continue                                              # not passed
        rr = _rel_rank(sq, color)
        block = sq + step
        if not enemy_has_pieces and enemy_king is not None and own_king is not None:
            c["king_passer_race"] += (chess.square_distance(enemy_king, block)
                                      - chess.square_distance(own_king, block)) * (rr - 1)
        if not enemy_has_pieces and enemy_king is not None \
                and not (_ahead_mask(sq, color, [f]) & board.occupied):
            promo = chess.square(f, 7 if color == chess.WHITE else 0)
            moves = 7 - rr - (1 if rr == 1 else 0)               # double step from the 2nd rank
            king = chess.square_distance(enemy_king, promo) - (1 if board.turn == them else 0)
            if king > moves and _promotion_ply(moves, board.turn == color) < enemy_first:
                c["unstoppable_passers"] += 1
    lead = _material(board, color) - _material(board, them)
    c["material_lead"] = max(0, lead) / 100
    if board.turn == them:
        c["promotion_next"] = promotion_next(board, color)
    return c


def promotion_next(board, color):
    """1 if a `color` pawn could queen safely on `color`'s next move (`color` not to move)
    and no quiet reply of the side to move stops it. Safely: queen minus pawn, plus any
    capture, minus what the side to move then wins back on the square (SEE), is positive.
    Stops: after the reply no promotion is safe (the pawn taken or blocked, the square
    guarded). Checks don't count as stopping it: they only delay it (00EUu). Else 0."""
    seventh = chess.BB_RANK_7 if color == chess.WHITE else chess.BB_RANK_2
    if not board.pieces_mask(chess.PAWN, color) & seventh:
        return 0
    b = board.copy(stack=False)
    b.turn = color
    b.ep_square = None
    if not _safe_promotion(b, color, seventh):
        return 0
    b = board.copy(stack=False)
    for mv in list(b.legal_moves):
        if b.gives_check(mv):
            continue
        b.push(mv)
        safe = _safe_promotion(b, color, seventh)
        b.pop()
        if not safe:
            return 0
    return 1


def _safe_promotion(b, color, seventh):
    """`color` (to move in b) can queen a pawn and keep a gain: see promotion_next."""
    pawns = b.pieces_mask(chess.PAWN, color) & seventh
    for mv in b.generate_pseudo_legal_moves(from_mask=pawns):
        if mv.promotion != chess.QUEEN or not b.is_legal(mv):
            continue
        captured = b.piece_type_at(mv.to_square)
        if captured == chess.KING:
            continue    # the probe (turn flipped) while the pawn gives check: not a promotion
        gain = VALUES[chess.QUEEN] - VALUES[chess.PAWN] + (VALUES[captured] if captured else 0)
        b.push(mv)
        gain -= _see_square(b, mv.to_square)
        b.pop()
        if gain > 0:
            return True
    return False


def _promotion_ply(moves, to_move):
    """Plies until a pawn `moves` moves from promotion queens (its side to move or not)."""
    return 2 * moves - 1 if to_move else 2 * moves


def _first_promotion_ply(board, color):
    """Earliest ply at which any `color` pawn with nothing on its path could queen."""
    best = 99
    for sq in board.pieces(chess.PAWN, color):
        f, rr = chess.square_file(sq), _rel_rank(sq, color)
        if _ahead_mask(sq, color, [f]) & board.occupied:
            continue
        moves = 7 - rr - (1 if rr == 1 else 0)
        best = min(best, _promotion_ply(moves, board.turn == color))
    return best


def _material(board, color):
    return sum(VALUES[pt] * len(board.pieces(pt, color))
               for pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN))


def term_values(board, us):
    """value(term) = count(us) - count(them); tempo = +1 if `us` is to move."""
    a, b = side_counts(board, us), side_counts(board, not us)
    v = {t: a[t] - b[t] for t in TERMS}
    v["tempo"] = 1 if board.turn == us else -1
    return v, a, b


def _blend(mg, eg, phase):
    return (mg * phase + eg * (MAX_PHASE - phase)) / MAX_PHASE


def evaluate_breakdown(board, us=None, weights=None):
    """Material + named positional terms, from `us` (default: side to move)."""
    us = board.turn if us is None else us
    weights = weights or active_weights()
    phase = game_phase(board)
    mat = sum((VALUES[p.piece_type] if p.color == us else -VALUES[p.piece_type])
              for p in board.piece_map().values() if p.piece_type != chess.KING)
    values, ours, theirs = term_values(board, us)
    terms = []
    for t in TERMS:
        label, mg, eg = weights[t]
        cp = round(values[t] * _blend(mg, eg, phase))
        terms.append({"term": t, "label": label, "us": ours[t] if t != "tempo" else int(board.turn == us),
                      "them": theirs[t] if t != "tempo" else int(board.turn != us),
                      "value": values[t], "cp": cp})
    positional = sum(t["cp"] for t in terms)
    return {"phase": phase, "material": mat, "positional": positional,
            "total": mat + positional, "terms": terms}


def evaluate(board):
    """Side-to-move score in centipawns: material + positional terms."""
    return evaluate_breakdown(board)["total"]


def positional_score(board, us):
    return evaluate_breakdown(board, us)["positional"]


def report_breakdown(b):
    lines = [f"Phase {b['phase']}/{MAX_PHASE}. Material {b['material']:+d}, "
             f"positional {b['positional']:+d}, total {b['total']:+d} (side to move)."]
    for t in sorted(b["terms"], key=lambda t: -abs(t["cp"])):
        if t["cp"]:
            lines.append(f"  {t['label']:<36} {t['us']:>3} vs {t['them']:<3} {t['cp']:+5d}")
    return "\n".join(lines)


if __name__ == "__main__":
    board = chess.Board(" ".join(sys.argv[1:])) if len(sys.argv) > 1 else chess.Board()
    print(report_breakdown(evaluate_breakdown(board)))
