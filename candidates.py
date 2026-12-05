"""
Candidate-move generator: a few moves worth calculating, each with its reasons.

Generation is by reason. A move is a candidate only if a person could name why
it's worth looking at:
  - it mates, checks, captures or promotes (forcing moves)
  - it creates a new threat: if it were our move again, we'd mate or win
    more material than we can right now
  - it escapes check (when in check, every legal move does)
  - it answers the opponent's threat: saves the threatened piece, or stops a
    mate threat, or otherwise reduces what the opponent wins next move
  - positional (when positional=True): a quiet move that improves the
    positional score (positional.py) and loses nothing to the best reply.
    Its reason names the term that improved most ("rooks on open files +57").
    At most POSITIONAL_SUGGESTIONS of these, best first.
  - plan (when plans=True): a move suggested by a plan for the current pawn
    structure (structures.py), e.g. "plan (Carlsbad): minority attack b4-b5".
    Quiet plan moves must also lose nothing to the best reply; at most
    PLAN_SUGGESTIONS of them. Moves that already have a reason get the plan
    added to their reasons.

Ranking is a one-reply safety check:
    score = material this move captures - material the opponent's best reply wins (SEE)
with mate = +MATE and allowing mate-in-1 = -MATE. With positional=True the
positional change of the move is added (same centipawn units). "Having the
move" is left out of that change: it flips identically after every move. The captured value (not SEE)
is used for our move because the opponent's reply already accounts for any
recapture on that square.

Usage:
    python candidates.py "<FEN>"
    python candidates.py            # the EXAMPLES from features.py
"""

import sys

import chess

from features import (EXAMPLES, VALUES, _as_side_to_move, _king_capturable,
                      board_from_moves, captures, gives_mate, hanging,
                      mate_threats, piece_label, see)

MATE = 100_000
DEFAULT_K = 5
MAX_PER_THREAT_ANSWER = 2   # keep "saves X" from crowding out other ideas
POSITIONAL_SUGGESTIONS = 3  # quiet moves suggested by positional terms
PLAN_SUGGESTIONS = 2        # quiet moves suggested only by a pawn-structure plan
# Order: a move that threatens to win material ranks by half of what the threat would win
# on top of its immediate gain (fixed before testing). Without it a quiet attacking move
# ranked by its one-move gain only: in 10 of 30 game blunders the opponent's refutation (a
# move attacking our queen, a rook or a minor piece) ranked 6th-16th and the search, taking
# the top 5 replies, never saw it; with half the threat all 10 rank in the top 5
# (docs/experiments.md). The reported "score" stays the one-move estimate.
THREAT_ORDER_WEIGHT = 0.5
THREAT_ORDER_CAP = 1000     # a mate threat counts as 1000 here


def _captured_value(board, move):
    """Material `move` captures right now, plus any promotion gain."""
    if board.is_en_passant(move):
        gain = VALUES[chess.PAWN]
    elif board.is_capture(move):
        gain = VALUES[board.piece_type_at(move.to_square)]
    else:
        gain = 0
    if move.promotion:
        gain += VALUES[move.promotion] - VALUES[chess.PAWN]
    return gain


def best_reply(board):
    """The side to move's best immediate gain: mate-in-1, else its best capture or queen
    promotion by SEE (a promotion threat is a threat to win material: 00AuR h7 threatens h8=Q).

    Returns {"move": san or None, "loss": centipawns (>= 0), "mates": bool}, where
    "loss" is from the point of view of the side that just moved.
    """
    best = {"move": None, "loss": 0, "mates": False}
    for mv in board.legal_moves:
        if gives_mate(board, mv):
            return {"move": board.san(mv), "loss": 0, "mates": True}
        if (board.is_capture(mv) and not mv.promotion) or mv.promotion == chess.QUEEN:
            v = see(board, mv)
            if v > best["loss"]:
                best = {"move": board.san(mv), "loss": v, "mates": False}
    return best


def _threats_against(board, color):
    """What the opponent of `color` threatens if it were their move (None if not computable)."""
    enemy = _as_side_to_move(board, not color)
    if _king_capturable(enemy):
        return None
    caps = [c for c in captures(board, not color) if c["see"] > 0 or c["mates"]]
    return {
        "mates": [m["move"] for m in mate_threats(board, not color)],
        "best_capture": caps[0] if caps else None,
        "en_prise": hanging(board, color)["en_prise"],
    }


def _forcing_priority(reasons):
    """Tie-break among equal scores: mates > captures/promotions > checks/threats > the rest."""
    text = " ".join(reasons)
    if "mates" in reasons:
        return 3
    if "captures" in text or "promotes" in text:
        return 2
    if "check" in reasons or "threatens" in text:
        return 1
    return 0


def discovered_check(board, mv):
    """Name a check given by a piece other than the one that moved: "discovered check by
    Rook h3", or "double check (King e4 and Rook h3)" when the moved piece checks too.
    None for ordinary checks and castling (the rook's check is a normal check)."""
    if board.is_castling(mv):
        return None
    board.push(mv)
    try:
        checkers = list(board.checkers())
        if not checkers:
            return None
        others = [sq for sq in checkers if sq != mv.to_square]
        if not others:
            return None
        names = [piece_label(board, sq) for sq in others]
        if mv.to_square in checkers or len(others) > 1:
            first = [piece_label(board, mv.to_square)] if mv.to_square in checkers else []
            return "double check (" + " and ".join(first + names) + ")"
        return "discovered check by " + names[0]
    finally:
        board.pop()


def reason_text(reasons):
    """Reasons for display: a discovered / double check label replaces the plain "check"
    (the data keeps both; code tests for "check")."""
    named = any(r.startswith(("discovered check", "double check")) for r in reasons)
    return ", ".join(r for r in reasons if not (named and r == "check"))


def _positional_terms(board, us):
    """{term: cp} without tempo, from `us`'s point of view."""
    from positional import evaluate_breakdown   # local import: positional imports features only
    return {t["term"]: t["cp"] for t in evaluate_breakdown(board, us)["terms"] if t["term"] != "tempo"}


def _labels():
    from positional import active_weights
    return {t: w[0] for t, w in active_weights().items()}


def generate(board, positional=True, plans=False):
    """All candidate moves for the side to move, ranked best first (no cap)."""
    me = board.turn
    if plans:
        from structures import plan_moves   # local import keeps the dependency one-way
        planned = plan_moves(board)
    else:
        planned = {}
    before = _positional_terms(board, me) if positional else None
    labels = _labels() if positional else None
    in_check = board.is_check()
    threats = None if in_check else _threats_against(board, me)
    threat_level = 0
    threat_label = None
    if threats:
        if threats["mates"]:
            threat_level, threat_label = MATE, f"stops mate threat {threats['mates'][0]}"
        elif threats["best_capture"]:
            threat_level = threats["best_capture"]["see"]
            threat_label = f"meets threat {threats['best_capture']['move']}"
    threatened = {chess.parse_square(e["square"]): e for e in (threats["en_prise"] if threats else [])}
    # What we could already win now; a move "threatens" only if it adds to this.
    already = best_reply(board)
    already_level = MATE if already["mates"] else already["loss"]

    out = []
    for mv in board.legal_moves:
        san = board.san(mv)
        reasons = []
        mates = gives_mate(board, mv)
        if in_check:
            reasons.append("escapes check")
        if mates:
            reasons.append("mates")
        elif board.gives_check(mv):
            reasons.append("check")
        if mates or "check" in reasons:
            disc = discovered_check(board, mv)
            if disc:
                reasons.append(disc)
        if board.is_capture(mv):
            sq = mv.to_square
            if board.is_en_passant(mv):
                sq = chess.square(chess.square_file(mv.to_square), chess.square_rank(mv.from_square))
            reasons.append(f"captures {piece_label(board, sq)}")
        if mv.promotion:
            reasons.append(f"promotes to {chess.piece_name(mv.promotion)}")
        if board.is_castling(mv):
            # Always a candidate: on positional gain alone it was generated in only 15 of
            # 51 positions where legal, though Stockfish's best in 13 (CLAUDE.md). Its
            # value still comes only from the named terms (king shield, files, mobility).
            reasons.append("castles")

        gain = _captured_value(board, mv)
        board.push(mv)
        reply = {"move": None, "loss": 0, "mates": False} if mates else best_reply(board)
        stalemate = board.is_stalemate()
        pos_delta, pos_reason = 0, None
        if positional:
            after = _positional_terms(board, me)
            deltas = {t: after[t] - before[t] for t in after}
            pos_delta = sum(deltas.values())
            top = max(deltas, key=lambda t: deltas[t])
            if deltas[top] > 0:
                pos_reason = f"{labels[top]} {deltas[top]:+d}"
        threat, threat_gain = None, 0
        if not mates and not board.is_check():
            again = _as_side_to_move(board, me)
            nxt = best_reply(again)
            if (MATE if nxt["mates"] else nxt["loss"]) > already_level:
                threat = f"threatens {'mate ' if nxt['mates'] else ''}{nxt['move']}"
                threat_gain = (MATE if nxt["mates"] else nxt["loss"]) - already_level
                # No credit if their best reply captures the piece that makes the threat
                # (Nxg5 "threatens Rxc8#", but ...Rxc2 takes the rook).
                if reply["move"] and board.parse_san(reply["move"]).to_square == again.parse_san(nxt["move"]).from_square:
                    threat_gain = 0
        board.pop()

        # Threat answers: only count if the move actually reduces what the opponent gets.
        reply_level = MATE if reply["mates"] else reply["loss"]
        if threat_level and reply_level < threat_level:
            if mv.from_square in threatened:
                reasons.append(f"saves {threatened[mv.from_square]['piece']}")
            else:
                reasons.append(threat_label)
        if threat:
            reasons.append(threat)
        if stalemate:
            reasons.append("stalemates (draw)")
        quiet_positional = quiet_plan = False
        plan = planned.get(mv.uci())
        if not reasons:
            safe = not reply["mates"] and gain - reply["loss"] >= 0
            if positional and pos_delta > 0 and safe and pos_reason:
                reasons.append(f"positional: {pos_reason}")
                quiet_positional = True
            if plan and safe:
                reasons.append(plan)
                quiet_plan = not quiet_positional
            if not reasons:
                continue
        elif plan:
            reasons.append(plan)

        score = MATE if mates else (-MATE if reply["mates"] else gain - reply["loss"] + pos_delta)
        out.append({
            "move": san, "uci": mv.uci(), "score": score, "gain": gain,
            "reply": reply, "reasons": reasons, "positional": pos_delta, "threat_gain": threat_gain,
            "positional_reason": pos_reason, "_quiet_positional": quiet_positional,
            "_quiet_plan": quiet_plan,
        })

    out.sort(key=lambda c: (-(c["score"] + THREAT_ORDER_WEIGHT * min(c["threat_gain"], THREAT_ORDER_CAP)),
                            -_forcing_priority(c["reasons"]), c["move"]))

    # Several ways to answer the same threat (e.g. five safe squares for a knight)
    # are one idea; keep the best couple.
    kept, per_answer, n_positional, n_plan = [], {}, 0, 0
    for c in out:
        if c.pop("_quiet_plan"):
            n_plan += 1
            if n_plan > PLAN_SUGGESTIONS:
                c.pop("_quiet_positional")
                continue
        if c.pop("_quiet_positional"):
            n_positional += 1
            if n_positional > POSITIONAL_SUGGESTIONS:
                continue
        answer = next((r for r in c["reasons"] if r.startswith(("saves ", "meets ", "stops "))), None)
        pure_answer = answer and _forcing_priority(c["reasons"]) == 0
        if pure_answer:
            per_answer[answer] = per_answer.get(answer, 0) + 1
            if per_answer[answer] > MAX_PER_THREAT_ANSWER:
                continue
        kept.append(c)
    return kept


def candidates(board, k=DEFAULT_K, positional=True, plans=False):
    """Top-k candidates plus context, as a plain dict."""
    ranked = generate(board, positional=positional, plans=plans)
    return {
        "fen": board.fen(),
        "to_move": board.turn,
        "in_check": board.is_check(),
        "considered": len(ranked),
        "candidates": ranked[:k],
    }


def _fmt_score(score):
    if score >= MATE:
        return "mate"
    if score <= -MATE:
        return "allows mate"
    return f"{score:+d}"


def report_candidates(c):
    side = "White" if c["to_move"] == chess.WHITE else "Black"
    lines = [f"FEN: {c['fen']}",
             f"{side} to move{' (in check)' if c['in_check'] else ''}; "
             f"{c['considered']} candidate(s) with a reason, showing {len(c['candidates'])}"]
    if not c["candidates"]:
        lines.append("  (no forcing moves or threats to answer; positional candidates not implemented)")
    for i, m in enumerate(c["candidates"], 1):
        r = m["reply"]
        if r["mates"]:
            reply = f"reply {r['move']} mates"
        elif r["move"] and r["loss"] > 0:
            reply = f"best reply {r['move']} wins {r['loss']}"
        else:
            reply = "no reply wins material"
        lines.append(f"  {i}. {m['move']:<8} {_fmt_score(m['score']):>11}   "
                     f"{reason_text(m['reasons'])}; {reply}")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(report_candidates(candidates(chess.Board(" ".join(sys.argv[1:])))))
    else:
        for name, moves in EXAMPLES.items():
            print(f"### {name}")
            print(report_candidates(candidates(board_from_moves(moves))))
            print()
