"""
Shallow selective search over candidate moves, with win probability,
a stability check and move classification.

The tree is small enough to show: the root searches only the candidates from
candidates.py (each with its reasons), and every later ply of the main search
answers with that side's own top candidates. The same algorithm at every ply:

  ply 0 (us)            generate()[:ROOT_WIDTH] + all checks   candidates with reasons
  plies 1..depth-1      generate()[:REPLY_WIDTH] + checks + pass   includes threat answers
  leaves                captures-only search (quiescence)

Extensions (checks, mate threats) add plies of the same kind: the line stays in full
generation until its nominal depth is used up. (Until 2026-12 plies 3+ tried forcing
moves only; with depth 3 that gave us two quiet moves per line and the opponent one:
docs/plan-symmetric-search.md.)

Depth parity: with full generation everywhere, an odd depth gives the side to move one
quiet move more than the opponent (depth 3: 2 vs 1; depth 5: 3 vs 2). Use even depths
(DEFAULT_DEPTH 4: two each). The iterative search runs over depths of the requested
depth's parity (2, 4), and the stability check compares the last two (d with d - 2).

"pass" (a null move) stands for "some quiet move that changes nothing". It
lets the opponent's threats count: if we pass and they win a piece, a quiet
move would have lost it too. It's wrong in zugzwang (rare outside endgames).

Evaluation (side to move), selectable with eval=:
  "plans" (default):      "positional" + pawn-structure plan candidates at the root
  "positional":           material + named positional terms (positional.py)
  "material":             material only (the earlier engine; kept for comparison)
Mate = +/-(MATE - ply), so faster mates score higher. Win% applies Lichess's
curve after converting our centipawns to Stockfish's scale (positional.EVAL_SCALE,
fitted in fit_weights.py; 1.0 for the material evaluation).

Usage:
    python search.py "<FEN>" [--depth 4]
    python search.py                 # the EXAMPLES from features.py
"""

import argparse
import random
import math

import chess
import chess.polyglot

import positional
import book
import gencache
from candidates import MATE, reason_text
from features import EXAMPLES, VALUES, _see_square, board_from_moves, material, see, trapped

INF = 10 * MATE
ROOT_WIDTH = 10
REPLY_WIDTH = 5
FORCING_WIDTH = 6       # forcing_moves() default (no longer used by the search)
QSEARCH_MAX = 8
# Standing pat at a line's end assumes the side to move can keep its score. Not when one of
# its pieces is en prise: then it must show an escape (a move of that piece, searched with
# quiescence after it) or give up the piece (static score minus the loss). Skewers, forks
# and hunted pieces otherwise score as if nothing were attacked (22.Qxh7? Rh8 23.Rd1+ Kc8
# stood pat with the queen skewered to Bh5: docs/experiments.md).
# On since 2026-12-03, for explanations (keep rule 4): depth 4, combined game positions
# z +1.3, loss 3.43 -> 3.28; a line no longer ends with a pinned queen scored as safe.
STAND_PAT_ESCAPES = True
# Quiescence tries captures only, so at a line's end a quiet mate for the side to move
# (Rh8#) was scored by the static evaluation (found in the big-loss report, 2026-12-04:
# docs/experiments.md). At quiescence depth 0 (the end of the main line), not in check:
# any checking move that mates scores as mate.
LEAF_MATE = True
# ... and after a stand-pat escape too: a line ending with a piece escaping (Bc8) was scored
# by the static evaluation though the other side then mates in one (Qe8#, puzzle 00dRh).
LEAF_MATE_ESCAPES = True
DEFAULT_DEPTH = 4       # even: each side gets two quiet moves per line (see the docstring)
# Fixes from the puzzle-miss diagnosis (CLAUDE.md), switchable for measurement:
ROOT_ALL_CHECKS = True    # search every check at the root, not only the top ROOT_WIDTH
ALL_CHECKS_FULL = True    # ... and at every full-generation ply, not only the top REPLY_WIDTH
# Extensions: a move that keeps the line forcing doesn't use up a ply, as a human
# calculates a forcing line to its end. At most EXTENSIONS per line, shared by:
# (Extending forced replies, <= 2 legal moves, was tried: no change, since such
# replies almost always answer a check. A budget of 3 gained 0.1 point for +15% nodes.)
# 4 since 2026-12-05: puzzles z +3.9 (15 / 0), set A z +2.0, set B z +1.3, +42% nodes;
# 6 added 3 puzzles (00dRh) for +107% nodes, identical on game positions.
EXTENSIONS = 4
# Opening book (book.py): book moves join the root candidates; those the search finds within
# BOOK_MAX_LOSS win% of its own best move are played first, most played first (or, with
# book_choice="weighted", one picked in proportion to how often masters played it).
BOOK = True
BOOK_MAX_LOSS = 10
EXTEND_CHECKS = True      # the move gives check
EXTEND_THREATS = True     # the move threatens mate (candidate reason "threatens mate")
# (A "queen raid" extension, a queen in the enemy half with <= 2 unattacked squares, was
# tried against the queen pawn-grabs in the big losses: neutral on two sets of 1,000 game
# positions, 13 better / 8 worse, docs/experiments.md.)
# A position that already occurred in the game before the root (since the last capture
# or pawn move) scores as a draw: winning, we avoid repeating; losing, we may seek it.
# (Without it the engine repeated checks at 94-95% and drew twice by threefold repetition.)
# Repetitions only within a search line don't count: with 5 replies per ply the opponent's
# escapes are often not searched, so a "forced" repetition in the tree may not be forced
# (counting them lost 7 puzzles and solved none, docs/experiments.md).
REPETITION_DRAW = True
# The opponent's threat, read from the position before choosing a move ("what does the
# opponent want?"): give them a free move (null move) and search their best move at
# THREAT_DEPTH. That move is then tried first among the opponent's replies to every root
# candidate, beyond REPLY_WIDTH, so a quiet threat (Nh5 heading for Nf6+) can't be missed
# because it ranks low on one-move gain. Named in the output when the free move gains the
# opponent at least THREAT_MIN win% over the position as it is (our root search), or when
# the move has a point of its own (capture, check, threat) and it refutes some of our
# candidates but not others (the size then understates it: the damage is often past depth 3,
# as with Nh5 Bf8 Nf6+).
# Deepen the critical candidates (as a strong player prunes, then calculates the moves the
# position hinges on): after the normal search, the top DEEPEN_TOP candidates within
# DEEPEN_GAP win% of the best are searched again with DEEPEN_PLIES more depth (keep it
# even) and DEEPEN_REPLY_WIDTH replies (None = unchanged). Tried on the old tree only.
# The deepened moves are ranked among themselves, ahead of the rest.
DEEPEN = False
DEEPEN_TOP = 3
DEEPEN_GAP = 10
DEEPEN_PLIES = 2
DEEPEN_REPLY_WIDTH = None
THREAT_SEARCH = True
THREAT_DEPTH = 2
THREAT_MIN = 5
# A candidate "stops" the threat if, after it, the threat move gains the opponent at least
# THREAT_MIN win% less than after a pass; otherwise it "allows" it (even when the opponent
# then has something better still, as Rc7+ after ...Qxb2).

# Thresholds in win-probability points (0-100). Lichess uses 10/20/30 for
# inaccuracy/mistake/blunder; we use the same scale.
EQUAL_GAP = 5
ONLY_MOVE_GAP = 20
SECOND_LABELS = ((10, "fine"), (20, "inaccurate"), (30, "mistake"), (INF, "losing"))


def win_probability(cp, scale=1.0):
    """Win chance (0-100) for the side to move: Lichess's curve on scale * cp."""
    if cp >= MATE - 1000:
        return 100.0
    if cp <= -(MATE - 1000):
        return 0.0
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * scale * cp)) - 1)


def evaluate_material(board):
    """Material balance from the side to move's point of view."""
    m = material(board)
    diff = m[chess.WHITE] - m[chess.BLACK]
    return diff if board.turn == chess.WHITE else -diff


evaluate = evaluate_material   # kept for callers that want the material-only number

# eval name -> (evaluation function, win% scale, positional candidate reasons, plan candidates)
EVALS = {
    "material": (evaluate_material, 1.0, False, False),
    "positional": (positional.evaluate, positional.EVAL_SCALE, True, False),
    # + pawn-structure plans, at the root only: plans are strategic ideas for the move
    # to choose now; inside the tree forcing moves and threat answers decide.
    # (Plans at every node gave identical puzzle results at 4x the time.)
    "plans": (positional.evaluate, positional.EVAL_SCALE, True, True),
}
# Default: "plans". On every benchmark it equals "positional" at the same cost
# (plans run at the root only), and it adds the pawn structure and plans to the output.
DEFAULT_EVAL = "plans"


def is_mate_score(score):
    return abs(score) >= MATE - 1000


# ---------------------------------------------------------------------------
# Move lists for inner nodes
# ---------------------------------------------------------------------------

def _capture_value(board, mv):
    if board.is_en_passant(mv):
        return VALUES[chess.PAWN]
    return VALUES[board.piece_type_at(mv.to_square)] if board.is_capture(mv) else 0


def forcing_moves(board, width=FORCING_WIDTH):
    """Captures that don't lose material, checks and queen promotions, best first."""
    if board.is_check():
        moves = list(board.legal_moves)
        moves.sort(key=lambda m: -_capture_value(board, m))
        return moves
    scored = []
    for mv in board.legal_moves:
        if mv.promotion and mv.promotion != chess.QUEEN:
            continue
        if board.is_capture(mv):
            s = see(board, mv)
            if s >= 0:
                scored.append((2, s, mv))
                continue
        if mv.promotion:
            scored.append((2, VALUES[chess.QUEEN] - VALUES[chess.PAWN], mv))
        elif board.gives_check(mv):
            scored.append((1, -VALUES[board.piece_type_at(mv.from_square)], mv))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    return [mv for _, _, mv in scored[:width]]


def _quiescence_moves(board):
    out = []
    for mv in board.legal_moves:
        if mv.promotion and mv.promotion != chess.QUEEN:
            continue
        if board.is_capture(mv) or mv.promotion:
            out.append(mv)
    out.sort(key=lambda m: -(_capture_value(board, m) * 10 - VALUES[board.piece_type_at(m.from_square)] // 10))
    return out


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

def en_prise_losses(board):
    """{square: material the opponent would win there (SEE)} for the side to move's pieces
    (not pawns) that are en prise. Used by stand_pat; explain.py names the loss."""
    us, them = board.turn, not board.turn
    board.push(chess.Move.null())          # the opponent to move: what could it win?
    losses = {}
    for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT):
        for sq in chess.scan_forward(board.pieces_mask(pt, us) & board.occupied_co[us]):
            if board.attackers_mask(them, sq):
                gain = _see_square(board, sq)
                if gain > 0:
                    losses[sq] = gain
    board.pop()
    return losses


class Searcher:
    def __init__(self, reply_width=None, forcing_width=FORCING_WIDTH, eval=DEFAULT_EVAL):
        self.evaluate, self.scale, self.positional, self.plans = EVALS[eval]
        # Read REPLY_WIDTH now, not at import, so --set REPLY_WIDTH=N (bench_positions) works.
        self.reply_width = REPLY_WIDTH if reply_width is None else reply_width
        self.forcing_width = forcing_width
        self.nodes = 0
        self._gen_cache = {}
        self._passes = 0          # null moves ("pass") on the current line
        self.history = set()      # positions played in the game so far (see set_history)
        self.threat = None        # the opponent's threat move at the root (find_threat)
        self.threat_v = None      # its score, opponent's view, as a reply to the current root move

    def set_history(self, board):
        """Remember the positions played before the root, back to the last irreversible move.

        The root itself counts only if it occurred earlier too (then it is in this set): a
        line that merely returns to the root is the search's own repetition."""
        b = board.copy()
        self.history = set()
        while b.move_stack:
            mv = b.pop()
            if b.is_irreversible(mv):
                break
            self.history.add(chess.polyglot.zobrist_hash(b))

    def _repeated(self, board):
        """The position occurred earlier in the game (not merely on this line; not through a pass)."""
        return (REPETITION_DRAW and self._passes == 0 and bool(self.history)
                and chess.polyglot.zobrist_hash(board) in self.history)

    def _candidates(self, board, width):
        """Top `width` candidates (+ all other checks if ALL_CHECKS_FULL), as (move, reasons)."""
        key = board.fen()
        if key not in self._gen_cache:
            self._gen_cache[key] = [(chess.Move.from_uci(c["uci"]), c["reasons"])
                                    for c in gencache.generate(board, positional=self.positional)]
        full = self._gen_cache[key]
        out = full[:width]
        if ALL_CHECKS_FULL:
            out += [c for c in full[width:] if any(r in ("check", "mates") for r in c[1])]
        return out

    def qsearch(self, board, alpha, beta, ply, qd=0, escapes=True):
        """Captures-only search. Returns (score, line of captures/evasions)."""
        self.nodes += 1
        in_check = board.is_check()
        if in_check:
            moves = list(board.legal_moves)
            if not moves:
                return -(MATE - ply), []
        elif not any(board.generate_legal_moves()):
            # Stalemate is a draw here too: a capture that leaves the other side no move
            # (...hxg4 against a lone king with no squares) was scored as a pawn won.
            return 0, []
        if board.is_insufficient_material():
            return 0, []      # e.g. a knight trade into K+N vs K, scored as a knight up
        if in_check:
            best = -INF
        else:
            if LEAF_MATE and (qd == 0 or (LEAF_MATE_ESCAPES and not escapes)):
                for mv in board.legal_moves:
                    if board.gives_check(mv):
                        board.push(mv)
                        mate = board.is_checkmate()
                        board.pop()
                        if mate:
                            return MATE - (ply + 1), [mv]
            stand = self.evaluate(board)
            if qd == 0 and escapes and STAND_PAT_ESCAPES:
                stand, esc_pv = self.stand_pat(board, stand, alpha, beta, ply, qd)
            else:
                esc_pv = []
            if stand >= beta or qd >= QSEARCH_MAX:
                return stand, esc_pv
            alpha = max(alpha, stand)
            best = stand
            moves = _quiescence_moves(board)
        if qd >= QSEARCH_MAX:
            return self.evaluate(board), []
        best_pv = [] if in_check else esc_pv
        for mv in moves:
            if not in_check and board.is_capture(mv) and see(board, mv) < 0:
                continue
            board.push(mv)
            v, pv = self.qsearch(board, -beta, -alpha, ply + 1, qd + 1)
            board.pop()
            v = -v
            if v > best:
                best, best_pv = v, [mv] + pv
            if v > alpha:
                alpha = v
            if alpha >= beta:
                break
        return best, best_pv

    def stand_pat(self, board, static, alpha, beta, ply, qd):
        """At the end of a line only (quiescence depth 0, not inside an escape):
        score the side to move may claim without a capture: `static`, unless one of its
        pieces (not pawns) is en prise. Then the better of giving up the most valuable one
        (static - loss) and the best move of an en prise piece (followed by quiescence).
        Returns (score, line)."""
        losses = en_prise_losses(board)
        if not losses:
            return static, []
        best, best_pv = static - max(losses.values()), []
        if best >= beta:
            return best, []
        a = max(alpha, best)
        for sq in sorted(losses, key=lambda q: -losses[q]):
            for mv in board.generate_legal_moves(from_mask=chess.BB_SQUARES[sq]):
                if board.is_capture(mv):
                    continue                    # captures are searched by quiescence anyway
                board.push(mv)
                v, pv = self.qsearch(board, -beta, -a, ply + 1, qd + 1, escapes=False)
                board.pop()
                v = -v
                if v > best:
                    best, best_pv = v, [mv] + pv
                if v > a:
                    a = v
                if a >= beta:
                    return best, best_pv
        return best, best_pv

    def search(self, board, depth, alpha, beta, ply, allow_null=True, ext=None):
        """Negamax with alpha-beta. Returns (score, principal variation as moves).

        `ext` = extensions left on this line (default EXTENSIONS)."""
        if ext is None:
            ext = EXTENSIONS
        self.nodes += 1
        if board.is_checkmate():
            return -(MATE - ply), []
        if board.is_stalemate() or board.is_insufficient_material():
            return 0, []
        if ply > 0 and self._repeated(board):
            return 0, []
        if depth <= 0:
            return self.qsearch(board, alpha, beta, ply)

        in_check = board.is_check()
        # Full generation at every ply of the main search (extended plies included).
        moves = self._candidates(board, self.reply_width)

        if ply == 1 and self.threat is not None and self.threat in board.legal_moves:
            # The opponent's threat (found at the root) is always a reply, tried first.
            moves = [(self.threat, ("threat",))] + [m for m in moves if m[0] != self.threat]

        best, best_pv = -INF, []
        # The "quiet move" option: pass and let the opponent show its threats.
        if allow_null and not in_check:
            board.push(chess.Move.null())
            self._passes += 1
            v, pv = self.search(board, depth - 1, -beta, -alpha, ply + 1, allow_null=False, ext=ext)
            self._passes -= 1
            board.pop()
            best, best_pv = -v, [chess.Move.null()] + pv
            alpha = max(alpha, best)
        for mv, reasons in moves:
            if alpha >= beta:
                break
            board.push(mv)
            e = 1 if ext > 0 and extends(board, reasons) else 0
            v, pv = self.search(board, depth - 1 + e, -beta, -alpha, ply + 1, ext=ext - e)
            board.pop()
            v = -v
            if ply == 1 and mv == self.threat:
                self.threat_v = v
            if v > best:
                best, best_pv = v, [mv] + pv
            alpha = max(alpha, v)
        if best == -INF:   # no candidates and no pass (after a pass, or in check)
            return self.evaluate(board), []
        return best, best_pv


def _with_trap_reasons(board, cands):
    """Root candidates get a reason "traps <piece>" when the move leaves an enemy piece en
    prise with no safe square (features.trapped). Description only: scores don't change."""
    them = not board.turn
    before = {t["square"] for t in trapped(board, them)}
    out = []
    for c in cands:
        board.push(chess.Move.from_uci(c["uci"]))
        new = [t for t in trapped(board, them) if t["square"] not in before]
        board.pop()
        if new:
            c = dict(c, reasons=c["reasons"] + [f"traps {t['piece']}" for t in new])
        out.append(c)
    return out


def extends(board, reasons):
    """Does the move just played (board = position after it) keep the line forcing?"""
    if EXTEND_CHECKS and board.is_check():
        return True
    if EXTEND_THREATS and any(r.startswith("threatens mate") for r in reasons):
        return True
    return False


def _pv_san(board, pv):
    b = board.copy(stack=False)
    out = []
    for mv in pv:
        if mv == chess.Move.null():
            out.append("(quiet)")
            b.push(mv)
            continue
        out.append(b.san(mv))
        b.push(mv)
    return out


def _second_label(drop):
    for limit, label in SECOND_LABELS:
        if drop < limit:
            return label


def classify(ranked):
    """Move classification from the win-probability gap between the top two moves."""
    if not ranked:
        return {"kind": "no candidates", "gap": None, "second_label": None}
    if len(ranked) == 1:
        return {"kind": "only candidate", "gap": None, "second_label": None}
    gap = ranked[0]["win"] - ranked[1]["win"]
    if gap < EQUAL_GAP:
        kind = "several equal moves"
    elif gap < ONLY_MOVE_GAP:
        kind = "best of several good moves"
    else:
        kind = "only move"
    return {"kind": kind, "gap": round(gap, 1), "second_label": _second_label(gap)}


def find_threat(board, depth=THREAT_DEPTH, eval=DEFAULT_EVAL):
    """The opponent's best move if we passed: {"move", "uci", "line", "win"} (win = the
    opponent's win%), or None when in check (no pass possible) or they have no candidate."""
    if board.is_check() or board.is_game_over():
        return None
    b = board.copy()
    b.push(chess.Move.null())
    r = analyze_moves(b, depth=depth, iterative=False, eval=eval, threat=False, use_book=False)
    if not r["ranked"]:
        return None
    t = r["ranked"][0]
    return {"move": t["move"], "uci": t["uci"], "line": t["pv"], "win": t["win"], "reasons": t["reasons"]}


def analyze_moves(board, depth=DEFAULT_DEPTH, root_width=ROOT_WIDTH, iterative=True, eval=DEFAULT_EVAL,
                  book_choice="popular", rng=None, fallback_all=False, on_depth=None, threat=None,
                  use_book=None):
    """Search the root candidates. Returns a plain dict (see report_search).

    book_choice: "popular" (the most played acceptable book move first; reproducible) or
    "weighted" (pick one in proportion to how often masters played it; rng = random.Random).
    fallback_all: if the generator suggests nothing (quiet endings), search every legal
    move instead (reason "no candidate; legal move"). Play needs a move; the benchmarks
    leave it off so their results don't change.
    on_depth(depth, ranked_rows): called after each completed depth (the UCI front end
    reports progress and can stop the search by raising from it).
    threat: look for the opponent's threat first (default THREAT_SEARCH; see find_threat).
    """
    s = Searcher(eval=eval)
    s.set_history(board)
    if use_book is None:
        use_book = BOOK
    if threat is None:
        threat = THREAT_SEARCH
    threat_info = find_threat(board, eval=eval) if threat and depth >= 2 else None
    if threat_info:
        s.threat = chess.Move.from_uci(threat_info["uci"])
    full = gencache.generate(board, positional=s.positional, plans=s.plans)
    cands = full[:root_width]
    if ROOT_ALL_CHECKS:
        # A sacrificial check ranks low on one-reply safety; let the search judge it.
        cands += [c for c in full[root_width:] if any(r in ("check", "mates") for r in c["reasons"])]
    if not cands and fallback_all:
        cands = [{"uci": m.uci(), "move": board.san(m), "reasons": ["no candidate; legal move"]}
                 for m in board.legal_moves]
    cands = _with_trap_reasons(board, cands)
    bmoves = book.lookup(board) if use_book else []
    book_games = book.position_games(board) if bmoves else 0
    if bmoves:
        why = {m["uci"]: f"book: {m['share']:.0%} of {book_games} master games, scores {m['score']:.0%}"
               for m in bmoves}
        cands = [dict(c, reasons=c["reasons"] + [why[c["uci"]]]) if c["uci"] in why else c for c in cands]
        have = {c["uci"] for c in cands}
        cands += [{"uci": m["uci"], "move": m["san"], "reasons": [why[m["uci"]]]}
                  for m in bmoves if m["uci"] not in have]
    # Iterate over depths of the same parity only (4 -> 2, 4): an odd depth gives the side
    # to move an extra quiet move, so comparing depths of different parity measures the
    # tilt, not stability.
    depths = list(range(2 - depth % 2, depth + 1, 2)) if iterative else [depth]

    def root_row(i, c, d):
        mv = chess.Move.from_uci(c["uci"])
        board.push(mv)
        e = 1 if EXTENSIONS > 0 and extends(board, c["reasons"]) else 0
        s.threat_v = None
        v, pv = s.search(board, d - 1 + e, -INF, INF, 1, ext=EXTENSIONS - e)
        board.pop()
        score = -v
        # Our win% after the opponent's threat move, None if it is no longer legal or
        # wasn't searched (depth 1).
        vs_threat = None if s.threat_v is None else round(win_probability(-s.threat_v, s.scale), 1)
        return {
            "vs_threat": vs_threat,
            "move": c["move"], "uci": c["uci"], "reasons": c["reasons"], "cand_index": i,
            "score": score, "win": round(win_probability(score, s.scale), 1),
            "pv": [c["move"]] + _pv_san(board.copy(stack=False), [mv] + pv)[1:],
            "pv_uci": [mv.uci()] + [m.uci() for m in pv],   # null move = "0000"
        }

    by_depth = []
    for d in depths:
        rows = [root_row(i, c, d) for i, c in enumerate(cands)]
        # Stable sort keeps the candidate order for ties.
        rows.sort(key=lambda r: -r["score"])
        by_depth.append({"depth": d, "ranked": rows})
        if on_depth:
            on_depth(d, rows)

    final = by_depth[-1]["ranked"]
    if DEEPEN and depth >= 2 and len(final) >= 2:
        top = [r for r in final[:DEEPEN_TOP] if final[0]["win"] - r["win"] <= DEEPEN_GAP]
        if len(top) >= 2:
            saved = s.reply_width
            s.reply_width = DEEPEN_REPLY_WIDTH or s.reply_width
            deep = [dict(root_row(r["cand_index"], cands[r["cand_index"]], depth + DEEPEN_PLIES),
                         deepened=True) for r in top]
            s.reply_width = saved
            deep.sort(key=lambda r: -r["score"])
            done = {r["uci"] for r in deep}
            final = deep + [r for r in final if r["uci"] not in done]
            by_depth[-1]["ranked"] = final
    if threat_info and final:
        threat_info = _describe_threat(board, threat_info, final)
    best_by_depth = [bd["ranked"][0]["move"] if bd["ranked"] else None for bd in by_depth]
    stable = len(set(best_by_depth[-2:])) == 1     # depth d vs d - 2
    cls = classify(final)
    gap = cls["gap"] or 0
    roughly_equal = len(final) > 1 and (gap < EQUAL_GAP or (not stable and gap < 10))
    verdict = "roughly equal" if roughly_equal else (f"prefer {final[0]['move']}" if final else "no candidates")
    book_info = None
    if bmoves:
        rows = {r["uci"]: r for r in final}
        best_win = final[0]["win"]
        ok = [m for m in bmoves if best_win - rows[m["uci"]]["win"] <= BOOK_MAX_LOSS]
        if ok and book_choice == "weighted":
            rng = rng or random.Random()
            first = rng.choices(ok, weights=[m["games"] for m in ok])[0]
            ok = [first] + [m for m in ok if m is not first]
        book_info = {"games": book_games, "moves": bmoves,
                     "chosen": ok[0]["san"] if ok else None,
                     "rejected": [{"move": m["san"], "loss": round(best_win - rows[m["uci"]]["win"], 1)}
                                  for m in bmoves if m not in ok]}
        if ok:
            chosen = {m["uci"] for m in ok}
            final = [rows[m["uci"]] for m in ok] + [r for r in final if r["uci"] not in chosen]
            verdict = f"book move {ok[0]['san']}"
    return {
        "fen": board.fen(),
        "to_move": board.turn,
        "depth": depth,
        "eval": eval,
        "nodes": s.nodes,
        "ranked": final,
        "best_by_depth": best_by_depth,
        "depths": depths,      # the depths best_by_depth refers to
        "stable": stable,
        "classification": cls,
        "verdict": verdict,
        "book": book_info,     # None out of book
        "threat": threat_info,  # the opponent's threat (None if none found or in check)
    }


def _describe_threat(board, t, rows):
    """Size of the threat, and which candidates stop or allow it (adds reasons to rows)."""
    t = dict(t)
    # What the free move is worth to them: their win% after it vs now (our best move).
    t["size"] = round(t["win"] - (100 - rows[0]["win"]), 1)
    t["stopped_by"], t["allowed_by"] = [], []
    allows = {}
    if_passed = 100 - t["win"]                    # our win% if we passed and they played it
    for r in rows:
        allows[r["uci"]] = r["vs_threat"] is not None and r["vs_threat"] < if_passed + THREAT_MIN
        (t["allowed_by"] if allows[r["uci"]] else t["stopped_by"]).append(r["move"])
    pointed = any(x.startswith(("captures", "check", "threatens", "mates")) for x in t.get("reasons", []))
    t["real"] = t["size"] >= THREAT_MIN or (pointed and bool(t["stopped_by"]) and bool(t["allowed_by"]))
    for r in rows:
        allows_it = allows[r["uci"]]
        if t["real"]:
            r["reasons"] = r["reasons"] + [f"allows {t['move']}" if allows_it else f"stops threat {t['move']}"]
    return t


def _fmt(score):
    if is_mate_score(score):
        n = (MATE - abs(score) + 1) // 2
        return f"#{n}" if score > 0 else f"#-{n}"
    return f"{score:+d}"


def report_search(r):
    side = "White" if r["to_move"] == chess.WHITE else "Black"
    c = r["classification"]
    lines = [f"FEN: {r['fen']}",
             f"{side} to move. Depth {r['depth']}, {r['nodes']} nodes."]
    if not r["ranked"]:
        lines.append("  No candidates (no forcing moves or threats; positional moves not implemented).")
        return "\n".join(lines)
    for i, m in enumerate(r["ranked"], 1):
        lines.append(f"  {i}. {m['move']:<8} {m['win']:5.1f}%  ({_fmt(m['score']):>6})  "
                     f"{reason_text(m['reasons'])}")
        lines.append(f"       line: {' '.join(m['pv'])}")
    lines.append(f"Best move by depth: {' -> '.join(str(m) for m in r['best_by_depth'])} "
                 f"({'stable' if r['stable'] else 'UNSTABLE'})")
    if c["gap"] is not None:
        lines.append(f"Classification: {c['kind']} (gap {c['gap']} points; second best is {c['second_label']})")
    else:
        lines.append(f"Classification: {c['kind']}")
    if r.get("book"):
        lines.append(report_book(r["book"]))
    if r.get("threat"):
        lines.append(report_threat(r["threat"], side))
    lines.append(f"Verdict: {r['verdict']}")
    return "\n".join(lines)


def report_threat(t, side):
    them = "Black" if side == "White" else "White"
    head = "Threat" if t["real"] else "No real threat"
    out = (f"{head}: if {side} passed, {them} would play {t['move']} ({' '.join(t['line'])}): "
           f"{t['win']:.0f}% for {them}, {t['size']:+.0f} over now.")
    if t["real"]:
        out += f" Stopped by: {', '.join(t['stopped_by']) or 'none'}; allowed by: {', '.join(t['allowed_by']) or 'none'}."
    return out


def report_book(b):
    s = "Book: " + book.describe(b["moves"], b["games"])
    if b["rejected"]:
        s += "; the search rejects " + ", ".join(f"{x['move']} (-{x['loss']} win%)" for x in b["rejected"])
    return s


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("fen", nargs="*")
    ap.add_argument("--depth", type=int, default=DEFAULT_DEPTH)
    ap.add_argument("--eval", choices=list(EVALS), default=DEFAULT_EVAL)
    args = ap.parse_args()
    if args.fen:
        print(report_search(analyze_moves(chess.Board(" ".join(args.fen)), args.depth, eval=args.eval)))
    else:
        for name, moves in EXAMPLES.items():
            print(f"### {name}")
            print(report_search(analyze_moves(board_from_moves(moves), args.depth, eval=args.eval)))
            print()
