"""
Basic, human-readable chess features for both sides.

  1. What's attacked      - attackers and defenders of every piece (pins flagged)
  2. Hanging pieces       - "loose" (undefended) and "en prise" (losable)
  3. What can be taken    - captures scored with static exchange evaluation (SEE)
  4. King safety          - pawn shield, open files, king-zone attacks, checks
  5. Mate threats         - moves that checkmate at once (for the waiting side:
                            if it were their move)

Usage:
    python features.py "<FEN>"
    python features.py                # runs a few built-in example positions

analyze(board) returns a plain dict, so later layers (summaries, candidate
moves, explanations) can build on it. report(features) turns it into text.
"""

import sys
import chess

VALUES = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 20000,
}

COLOR_NAME = {chess.WHITE: "White", chess.BLACK: "Black"}


def piece_label(board, sq):
    p = board.piece_at(sq)
    return f"{chess.piece_name(p.piece_type).capitalize()} {chess.square_name(sq)}"


# ---------------------------------------------------------------------------
# Static exchange evaluation
# ---------------------------------------------------------------------------
# Done with real legal moves on a board copy, so pins, x-rays (a rook behind a
# rook) and check are handled automatically. Each side recaptures with its
# cheapest piece and may stop whenever continuing would lose material.

def _least_valuable_capture(board, sq):
    """The side to move's cheapest legal capture on sq (pawns promote to a queen). Ties
    between equal pieces go to the higher square, as in python-chess's move order, so the
    result matches scanning every legal move (the old, ~10x slower way)."""
    attackers = board.attackers_mask(board.turn, sq)
    if not attackers:
        return None
    last_rank = chess.BB_RANK_8 if board.turn == chess.WHITE else chess.BB_RANK_1
    order = sorted(chess.scan_reversed(attackers), key=lambda a: VALUES[board.piece_type_at(a)])
    for a in order:
        promo = chess.QUEEN if (board.piece_type_at(a) == chess.PAWN
                                and chess.BB_SQUARES[sq] & last_rank) else None
        mv = chess.Move(a, sq, promotion=promo)
        if board.is_legal(mv):
            return mv
    return None


def _see_square(board, sq):
    """Best material the side to move can gain by starting/continuing captures on sq."""
    mv = _least_valuable_capture(board, sq)
    if mv is None:
        return 0
    gain = VALUES[board.piece_type_at(sq)]
    if mv.promotion:
        gain += VALUES[mv.promotion] - VALUES[chess.PAWN]
    board.push(mv)
    result = max(0, gain - _see_square(board, sq))   # 0 = "stop here"
    board.pop()
    return result


def see(board, move):
    """Net material won by `move` (a capture or a promotion) after the full exchange on
    that square."""
    b = board.copy(stack=False)
    if b.is_en_passant(move):
        gain = VALUES[chess.PAWN]
    else:
        captured = b.piece_type_at(move.to_square)
        gain = VALUES[captured] if captured else 0
    if move.promotion:
        gain += VALUES[move.promotion] - VALUES[chess.PAWN]
    b.push(move)
    return gain - _see_square(b, move.to_square)


def _as_side_to_move(board, color):
    """Copy of the board with `color` to move (a 'null move' if needed)."""
    b = board.copy(stack=False)
    b.turn = color
    b.ep_square = None
    return b


def gives_check_fast(board, move):
    """Same answer as board.gives_check(move), mostly without playing the move: a direct
    check is read from bitboards (occupancy as after the move); a move off a line to the
    enemy king (possible discovered check), castling, en passant and promotions fall back
    to python-chess."""
    king = board.king(not board.turn)
    if king is None:
        return False
    if move.promotion or board.is_castling(move) or board.is_en_passant(move):
        return board.gives_check(move)
    frm, to = move.from_square, move.to_square
    ray = chess.BB_RAYS[king][frm]
    if ray and not (ray & chess.BB_SQUARES[to]):
        return board.gives_check(move)         # leaves a line to the king: maybe discovered
    pt = board.piece_type_at(frm)
    if pt == chess.KNIGHT:
        return bool(chess.BB_KNIGHT_ATTACKS[to] & chess.BB_SQUARES[king])
    if pt == chess.PAWN:
        return bool(chess.BB_PAWN_ATTACKS[board.turn][to] & chess.BB_SQUARES[king])
    if pt == chess.KING:
        return False
    line = chess.BB_RAYS[to][king]
    if not line:
        return False
    straight = chess.square_file(to) == chess.square_file(king) or chess.square_rank(to) == chess.square_rank(king)
    if (pt == chess.ROOK and not straight) or (pt == chess.BISHOP and straight):
        return False
    occ = (board.occupied & ~chess.BB_SQUARES[frm]) | chess.BB_SQUARES[to]
    return not (chess.between(to, king) & occ)


def gives_mate(board, move):
    """True if `move` (legal for the side to move) delivers checkmate."""
    if not gives_check_fast(board, move):
        return False
    board.push(move)
    mate = board.is_checkmate()
    board.pop()
    return mate


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------

def attack_map(board, color):
    """Feature 1: every piece of `color` that is attacked, with attackers/defenders."""
    out = []
    for sq, piece in board.piece_map().items():
        if piece.color != color or piece.piece_type == chess.KING:
            continue
        attackers = list(board.attackers(not color, sq))
        if not attackers:
            continue
        defenders = list(board.attackers(color, sq))
        out.append({
            "piece": piece_label(board, sq),
            "square": chess.square_name(sq),
            "attackers": [piece_label(board, a) + (" (pinned)" if board.is_pinned(not color, a) else "")
                          for a in attackers],
            "defenders": [piece_label(board, d) + (" (pinned)" if board.is_pinned(color, d) else "")
                          for d in defenders],
        })
    return out


def hanging(board, color):
    """Feature 2: loose pieces (undefended) and en prise pieces (losable) of `color`."""
    loose = []
    for sq, piece in board.piece_map().items():
        if piece.color == color and piece.piece_type != chess.KING:
            real_defenders = [d for d in board.attackers(color, sq) if not board.is_pinned(color, d)]
            if not real_defenders:
                attacked = bool(board.attackers(not color, sq))
                loose.append({"piece": piece_label(board, sq), "square": chess.square_name(sq),
                              "attacked": attacked})

    # En prise: the opponent, if it were their move, could win material on that square.
    enemy = _as_side_to_move(board, not color)
    en_prise = []
    if not _king_capturable(enemy):
        for sq, piece in board.piece_map().items():
            if piece.color != color or piece.piece_type == chess.KING:
                continue
            best, mates = None, False
            for mv in enemy.generate_legal_moves(to_mask=chess.BB_SQUARES[sq]):
                # Underpromotions only matter if they mate.
                if not mv.promotion or mv.promotion == chess.QUEEN:
                    v = see(enemy, mv)
                    best = v if best is None else max(best, v)
                mates = mates or gives_mate(enemy, mv)
            # A capture that mates loses the game, whatever the exchange says.
            if mates or (best is not None and best > 0):
                en_prise.append({"piece": piece_label(board, sq), "square": chess.square_name(sq),
                                 "loses": best or 0, "mates": mates})
    en_prise.sort(key=lambda x: (not x["mates"], -x["loses"]))
    return {"loose": loose, "en_prise": en_prise}


def double_attack(board, color):
    """Two or more pieces of `color` en prise at once: [(loss, square), ...] largest first,
    or [] if fewer than two. Moving one piece saves only that one, so with `color` to
    move the second loss is what a double attack (fork, skewer-like hit) still costs.
    Cheap pre-filter (attacked and undefended, attacked by something cheaper, or more
    attackers than defenders); exact SEE on real legal captures only for those."""
    them = not color
    cands = []
    for sq in chess.scan_forward(board.occupied_co[color] & ~board.kings):
        attackers = board.attackers_mask(them, sq)
        if not attackers:
            continue
        defenders = board.attackers_mask(color, sq)
        v = VALUES[board.piece_type_at(sq)]
        if (not defenders or chess.popcount(attackers) > chess.popcount(defenders)
                or min(VALUES[board.piece_type_at(a)] for a in chess.scan_forward(attackers)) < v):
            cands.append(sq)
    if len(cands) < 2:
        return []
    enemy = _as_side_to_move(board, them)
    if _king_capturable(enemy):
        return []
    losses = []
    for sq in cands:
        best = 0
        for mv in enemy.generate_legal_captures(to_mask=chess.BB_SQUARES[sq]):
            if mv.promotion and mv.promotion != chess.QUEEN:
                continue
            best = max(best, see(enemy, mv))
        if best > 0:
            losses.append((best, sq))
    if len(losses) < 2:
        return []
    losses.sort(reverse=True)
    return losses


def _best_capture_gain(board):
    """Most material the side to move wins with one capture (SEE), 0 if none wins."""
    best = 0
    for mv in board.generate_legal_captures():
        if mv.promotion and mv.promotion != chess.QUEEN:
            continue
        best = max(best, see(board, mv))
    return best


def double_attack_cost(board):
    """What a double attack on the side to move really costs: the second-largest loss
    (it can save one piece), unless one move saves more. Tries every legal move: after it,
    the opponent's best winning capture minus what the move itself won (SEE). A
    counter-capture, a defending move or a piece that guards the other then shows the
    double attack isn't one. Returns (cost, hit) with hit = double_attack(); cost 0 if the
    side to move is in check or no double attack."""
    color = board.turn
    if board.is_check():
        return 0, []
    hit = double_attack(board, color)
    if not hit:
        return 0, []
    cost = hit[1][0]
    attacked = {sq for _, sq in hit}
    moves = sorted(board.legal_moves,
                   key=lambda m: (m.from_square not in attacked, not board.is_capture(m)))
    for mv in moves:
        won = see(board, mv) if board.is_capture(mv) else 0
        if won < 0:
            continue
        check = board.gives_check(mv)
        board.push(mv)
        lost = 0 if board.is_checkmate() else _best_capture_gain(board)
        board.pop()
        if check:
            # Captures are mostly illegal while in check, but the check only buys one tempo:
            # the moved piece is safe, the largest other one can be saved next move, a
            # third is still lost.
            rest = [loss for loss, sq in hit if sq != mv.from_square]
            board.push(mv)
            them = board.turn
            if board.attackers_mask(them, mv.to_square):    # the checking piece still hit?
                v = VALUES[board.piece_type_at(mv.to_square)]
                if not board.attackers_mask(not them, mv.to_square):
                    rest.append(v)
                else:
                    cheapest = min(VALUES[board.piece_type_at(a)]
                                   for a in chess.scan_forward(board.attackers_mask(them, mv.to_square)))
                    rest.append(max(0, v - cheapest))
            board.pop()
            rest.sort(reverse=True)
            lost = max(lost, rest[1] if len(rest) >= 2 else 0)
        cost = min(cost, max(0, lost - won))
        if cost == 0:
            break
    return cost, hit


TRAPPED_MIN_LOSS = 100     # at least a pawn: a bishop-for-knight trade isn't a trap


def trapped(board, color):
    """Trapped pieces of `color`: en prise (the opponent can win material on the square) and
    no move of the piece reaches a safe square (a capture counts as an escape only if it
    doesn't lose material). Pinned pieces with no legal move count too ("pinned": True).
    A perception feature, not part of the evaluation."""
    en_prise = [e for e in hanging(board, color)["en_prise"]
                if board.piece_type_at(chess.parse_square(e["square"])) != chess.PAWN
                and (e["loses"] >= TRAPPED_MIN_LOSS or e["mates"])]
    if not en_prise:
        return []
    b = _as_side_to_move(board, color)
    if _king_capturable(b):
        return []
    out = []
    for e in en_prise:
        sq = chess.parse_square(e["square"])
        safe = False
        for mv in b.generate_legal_moves(from_mask=chess.BB_SQUARES[sq]):
            gain = VALUES[b.piece_type_at(mv.to_square)] if b.piece_type_at(mv.to_square) else 0
            if b.is_en_passant(mv):
                gain = VALUES[chess.PAWN]
            b.push(mv)
            lost = _see_square(b, mv.to_square)
            b.pop()
            if gain - lost >= 0:
                safe = True
                break
        if not safe:
            out.append({"piece": e["piece"], "square": e["square"], "loses": e["loses"],
                        "pinned": board.is_pinned(color, sq)})
    return out


def _king_capturable(board):
    """True if the side NOT to move is in check (position only valid after a null move)."""
    king = board.king(not board.turn)
    return king is not None and bool(board.attackers(board.turn, king))


def captures(board, color):
    """Feature 3: captures available to `color`, scored by SEE (best first)."""
    b = _as_side_to_move(board, color)
    if _king_capturable(b):
        return []   # flipping the turn would leave the other king in check; not meaningful
    out = []
    for mv in b.legal_moves:
        if not b.is_capture(mv):
            continue
        mates = gives_mate(b, mv)
        if mv.promotion and mv.promotion != chess.QUEEN and not mates:
            continue
        out.append({"move": b.san(mv), "uci": mv.uci(), "see": see(b, mv), "mates": mates})
    out.sort(key=lambda x: (not x["mates"], -x["see"]))
    return out


def king_shelter(board, color):
    """Cheap king-safety numbers (no move generation): shield, open files, zone attacks."""
    k = board.king(color)
    kf, kr = chess.square_file(k), chess.square_rank(k)
    forward = 1 if color == chess.WHITE else -1
    files = [f for f in (kf - 1, kf, kf + 1) if 0 <= f <= 7]

    # Pawn shield: own pawns one or two ranks in front of the king on adjacent files.
    own_pawns = board.pieces_mask(chess.PAWN, color)
    their_pawns = board.pieces_mask(chess.PAWN, not color)
    shield = 0
    for f in files:
        for dr in (1, 2):
            r = kr + forward * dr
            if 0 <= r <= 7 and own_pawns & chess.BB_SQUARES[chess.square(f, r)]:
                shield += 1
                break

    # Open / half-open files around the king.
    open_files, half_open = [], []
    for f in files:
        own = bool(own_pawns & chess.BB_FILES[f])
        theirs = bool(their_pawns & chess.BB_FILES[f])
        name = chess.FILE_NAMES[f]
        if not own and not theirs:
            open_files.append(name)
        elif not own:
            half_open.append(name)

    # Enemy attacks on the king zone (king square + neighbours).
    zone = chess.BB_KING_ATTACKS[k] | chess.BB_SQUARES[k]
    zone_attacks = sum(chess.popcount(board.attackers_mask(not color, s)) for s in chess.scan_forward(zone))

    return {
        "king": k,
        "shield": shield,
        "shield_files": len(files),
        "open_files": open_files,
        "half_open_files": half_open,
        "king_zone_attacks": zone_attacks,
    }


# King attack: attacking pieces whose moves reach the king zone, weighted by piece. An
# attack is dangerous when several pieces join it and the queen is on the board; the
# danger then grows faster than the number of pieces (units squared), the way strong
# players describe a mating attack ("the queen and two pieces are near the king").
KING_ATTACK_WEIGHT = {chess.PAWN: 1, chess.KNIGHT: 2, chess.BISHOP: 2, chess.ROOK: 3, chess.QUEEN: 5}


def king_zone(board, color):
    """`color`'s king square, its neighbours, and the three squares two ranks in front."""
    k = board.king(color)
    z = chess.BB_KING_ATTACKS[k] | chess.BB_SQUARES[k]
    f, r = chess.square_file(k), chess.square_rank(k)
    r2 = r + (2 if color == chess.WHITE else -2)
    if 0 <= r2 <= 7:
        for ff in (f - 1, f, f + 1):
            if 0 <= ff <= 7:
                z |= chess.BB_SQUARES[chess.square(ff, r2)]
    return z


def king_attack(board, defender):
    """The attack on `defender`'s king: {"attackers": [labels], "units": weighted count,
    "danger": units squared if the attacker has its queen and 2+ pieces join, else 0}."""
    if board.king(defender) is None:
        return {"attackers": [], "units": 0, "danger": 0}
    att = not defender
    z = king_zone(board, defender)
    units, attackers = 0, []
    for sq in chess.scan_forward(board.occupied_co[att] & ~board.kings):
        if board.attacks_mask(sq) & z:
            units += KING_ATTACK_WEIGHT[board.piece_type_at(sq)]
            attackers.append(piece_label(board, sq))
    on = len(attackers) >= 2 and bool(board.pieces_mask(chess.QUEEN, att))
    return {"attackers": attackers, "units": units, "danger": units * units if on else 0}


def king_safety(board, color):
    """Feature 4: simple king-safety indicators for `color`'s king."""
    s = king_shelter(board, color)
    # Checks the opponent could give if it were their move.
    enemy = _as_side_to_move(board, not color)
    # None = not computable (the other side is in check, so a "null move" isn't legal).
    checks = None if _king_capturable(enemy) else [enemy.san(m) for m in enemy.legal_moves if enemy.gives_check(m)]

    return {
        "king": chess.square_name(s["king"]),
        "in_check": board.turn == color and board.is_check(),
        "pawn_shield": f"{s['shield']}/{s['shield_files']}",
        "open_files": s["open_files"],
        "half_open_files": s["half_open_files"],
        "king_zone_attacks": s["king_zone_attacks"],
        "enemy_checks": checks,
    }


def mate_threats(board, color):
    """Feature 5: moves by which `color` mates at once (as if it were `color`'s move).

    None when not computable: `color` is waiting and the side to move is in check.
    """
    b = _as_side_to_move(board, color)
    if _king_capturable(b):
        return None
    return [{"move": b.san(mv), "uci": mv.uci()} for mv in b.legal_moves if gives_mate(b, mv)]


def material(board):
    totals = {}
    for color in (chess.WHITE, chess.BLACK):
        totals[color] = sum(VALUES[p.piece_type] for p in board.piece_map().values()
                            if p.color == color and p.piece_type != chess.KING)
    return totals


def analyze(board):
    return {
        "fen": board.fen(),
        "to_move": board.turn,
        "material": material(board),
        "sides": {
            color: {
                "attacked": attack_map(board, color),
                "hanging": hanging(board, color),
                "trapped": trapped(board, color),
                "captures": captures(board, color),
                "king": king_safety(board, color),
                "mates": mate_threats(board, color),
            }
            for color in (chess.WHITE, chess.BLACK)
        },
    }


# ---------------------------------------------------------------------------
# Text report, framed from the side to move
# ---------------------------------------------------------------------------

def _side_block(f, color, to_move):
    s = f["sides"][color]
    lines = []
    role = "to move" if color == to_move else "waiting"
    lines.append(f"== {COLOR_NAME[color]} ({role}) ==")

    if s["king"]["in_check"]:
        lines.append("  !! IN CHECK - everything else is secondary")
    if s["mates"]:
        label = "Can mate now" if color == to_move else "THREATENS MATE (if it were their move)"
        lines.append(f"  !! {label}: " + ", ".join(m["move"] for m in s["mates"]))

    good = [c for c in s["captures"] if c["see"] > 0]
    even = [c for c in s["captures"] if c["see"] == 0]
    label = "Can win now" if color == to_move else "Threatens to win (if it were their move)"
    good = [c for c in s["captures"] if c["see"] > 0 or c["mates"]]
    even = [c for c in even if not c["mates"]]
    if good:
        lines.append(f"  {label}: " + ", ".join(
            f"{c['move']} (mate)" if c["mates"] else f"{c['move']} (+{c['see']})" for c in good))
    if even:
        lines.append("  Even trades available: " + ", ".join(c["move"] for c in even))

    ep = s["hanging"]["en_prise"]
    if ep:
        lines.append("  En prise (can be lost): " + ", ".join(
            f"{e['piece']} (capture mates)" if e["mates"] else f"{e['piece']} (-{e['loses']})" for e in ep))
    if s["trapped"]:
        lines.append("  !! Trapped (en prise, no safe square): " + ", ".join(
            f"{t['piece']} (-{t['loses']}{', pinned' if t['pinned'] else ''})" for t in s["trapped"]))
    loose_hit = [l["piece"] for l in s["hanging"]["loose"] if l["attacked"]]
    loose_quiet = [l["piece"] for l in s["hanging"]["loose"] if not l["attacked"]]
    if loose_hit:
        lines.append("  Loose AND attacked: " + ", ".join(loose_hit))
    if loose_quiet:
        lines.append("  Loose, not yet attacked: " + ", ".join(loose_quiet))

    for a in s["attacked"]:
        d = ", ".join(a["defenders"]) or "none"
        lines.append(f"  {a['piece']} attacked by {', '.join(a['attackers'])}; defended by {d}")

    k = s["king"]
    ks = [f"pawn shield {k['pawn_shield']}", f"{k['king_zone_attacks']} enemy attacks on king zone"]
    if k["open_files"]:
        ks.append("open files " + ",".join(k["open_files"]))
    if k["half_open_files"]:
        ks.append("half-open files " + ",".join(k["half_open_files"]))
    if k["enemy_checks"] is None:
        ks.append("opponent checks: n/a (side to move is in check)")
    else:
        ks.append(f"opponent checks available: {', '.join(k['enemy_checks']) or 'none'}")
    lines.append(f"  King {k['king']}: " + "; ".join(ks))
    return lines


def report(f):
    to_move = f["to_move"]
    m = f["material"]
    diff = m[chess.WHITE] - m[chess.BLACK]
    lines = [f"FEN: {f['fen']}",
             f"Material: White {m[chess.WHITE]}, Black {m[chess.BLACK]} "
             f"({'+' if diff >= 0 else ''}{diff} for White)", ""]
    for color in (to_move, not to_move):
        lines += _side_block(f, color, to_move)
        lines.append("")
    return "\n".join(lines)


# Example positions, given as move sequences so they are easy to check.
EXAMPLES = {
    "Elephant Gambit: 1.e4 e5 2.Nf3 d5 (both e-pawns attacked)":
        "e4 e5 Nf3 d5",
    "Pinned defender: 1.e4 e5 2.Nf3 Nc6 3.Bb5 d5? (Nc6 can't really defend e5)":
        "e4 e5 Nf3 Nc6 Bb5 d5",
    "Defended piece attacked by a cheaper one: 1.e4 e5 2.Nf3 Nf6 3.d4 Nc6 4.d5":
        "e4 e5 Nf3 Nf6 d4 Nc6 d5",
    "Mate threat: 1.e4 e5 2.Bc4 Nc6 3.Qh5 (Qxf7# beats 'f7 en prise -100')":
        "e4 e5 Bc4 Nc6 Qh5",
    "In check: 1.e4 d5 2.exd5 Qxd5 3.Nc3 Qe5+":
        "e4 d5 exd5 Qxd5 Nc3 Qe5+",
}


def board_from_moves(san_moves):
    b = chess.Board()
    for san in san_moves.split():
        b.push_san(san)
    return b


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(report(analyze(chess.Board(" ".join(sys.argv[1:])))))
    else:
        for name, moves in EXAMPLES.items():
            print(f"### {name}")
            print(report(analyze(board_from_moves(moves))))

