"""
Pawn-structure classifier and a table of plans per structure.

Structures and plans follow the standard treatment in Flores Rios, *Chess
Structures* (and general opening/middlegame theory; the "Open Sicilian" and
"Spanish centre" entries are broad families added because they are common in
games, see bench_structures.py). Everything is a readable
table, so every classification and every suggested move can be traced to a rule.

Classification
--------------
Each structure is a rule with two roles, written as if side A were White:
    "a": conditions on A's pawns, "b": conditions on B's pawns
Conditions:
    has      - pawns on all these squares
    has_any  - for each group, a pawn on at least one of its squares
    no_file  - no pawn of that side on these files
    not_on   - no pawn of that side on these squares
A rule is tried with A = White on the board, then with A = Black on the
mirrored board (colours swapped, ranks flipped), so one rule covers both colours.
Rules are tried in table order (more specific first); all matches are returned,
the first is the primary structure. If none match, the centre is described
instead (open / closed / fluid).

Plans
-----
For each structure, 2-3 plans per role, each with move generators (squares in
the same A-is-White orientation, mirrored when A is Black):
    ("pawn", sq)        a pawn move to sq (push or capture): breaks, expansions
    ("piece", "N", sq)  a knight/bishop/rook/queen move to sq: outposts, blockades
    ("file", f)         a rook move onto file f (from another file)
    ("trade",)          a capture of a piece (not a pawn) that is an even trade by SEE
Plans only *suggest* moves (candidates.py, safe ones only); the search and the
evaluation decide. Nothing here changes the score.

Usage:
    python structures.py "<FEN>"
"""

import re
import sys

import chess

from features import VALUES, see

# key, name, rule (A = White orientation), one-line description ({a}/{b} = side names)
STRUCTURES = [
    ("hedgehog", "Hedgehog",
     {"a": {"has": ["c4", "e4"], "no_file": ["d"]},
      "b": {"has": ["b6", "d6", "e6"], "no_file": ["c"]}},
     "{a}'s c4+e4 against {b}'s compact b6/d6/e6 pawns; {b} waits for ...b5 or ...d5"),
    ("maroczy", "Maroczy bind",
     {"a": {"has": ["c4", "e4"], "no_file": ["d"]},
      "b": {"has_any": [["d6", "d7"]], "no_file": ["c"]}},
     "{a}'s c4+e4 clamp d5; {b} has the d-pawn and no c-pawn"),
    ("scheveningen", "Scheveningen (small centre)",
     {"a": {"has": ["e4"], "no_file": ["d"], "not_on": ["c4"]},
      "b": {"has": ["d6", "e6"], "no_file": ["c"]}},
     "{b}'s d6+e6 'small centre' against {a}'s e4; open c- and d-files"),
    ("boleslavsky", "Boleslavsky hole (d6-e5)",
     {"a": {"has": ["e4"], "no_file": ["d"]},
      "b": {"has": ["d6", "e5"], "no_file": ["c"]}},
     "{b}'s d6+e5 leave a hole on d5; {a}'s pieces aim at it"),
    ("open_sicilian", "Open Sicilian (d6 vs e4)",
     {"a": {"has": ["e4"], "no_file": ["d"]},
      "b": {"has": ["d6"], "no_file": ["c"], "not_on": ["e6", "e5"]}},
     "{a}'s e4 against {b}'s d6 with the c-file half-open for {b}: {a} attacks the king, {b} counterattacks on the queenside"),
    ("iqp", "Isolated queen's pawn (IQP)",
     {"a": {"has": ["d4"], "no_file": ["c", "e"]},
      "b": {"no_file": ["d"]}},
     "{a}'s d4 has no neighbours: active pieces and the e5 square for {a}, the d5 blockade for {b}"),
    ("hanging", "Hanging pawns",
     {"a": {"has": ["c4", "d4"], "no_file": ["b", "e"]},
      "b": {"no_file": ["c", "d"]}},
     "{a}'s c4+d4 side by side with no pawns on the b- or e-files"),
    ("carlsbad", "Carlsbad",
     {"a": {"has": ["d4"], "has_any": [["e2", "e3"]], "no_file": ["c"]},
      "b": {"has": ["c6", "d5"], "no_file": ["e"]}},
     "{a}'s d4/e3 against {b}'s c6/d5: half-open c-file for {a}, half-open e-file for {b}"),
    ("caro_kann", "Caro-Kann formation",
     {"a": {"has": ["d4"], "no_file": ["e"]},
      "b": {"has": ["c6", "e6"], "no_file": ["d"]}},
     "{a}'s d4 against {b}'s c6+e6: {a} has more space, {b} is solid and aims for ...c5 or ...e5"),
    ("french", "French chain (d4-e5 vs d5-e6)",
     {"a": {"has": ["d4", "e5"]}, "b": {"has": ["d5", "e6"]}},
     "Locked chain: {a} attacks on the kingside, {b} strikes at the base (...c5) or head (...f6)"),
    ("kid", "King's Indian (d5-e4 vs d6-e5)",
     {"a": {"has": ["d5", "e4"]}, "b": {"has": ["d6", "e5"]}},
     "Locked centre: {a} plays on the queenside, {b} on the kingside with ...f5"),
    ("benoni", "Benoni",
     {"a": {"has": ["d5"]}, "b": {"has": ["c5", "d6"], "no_file": ["e"]}},
     "{a}'s d5 wedge against {b}'s c5/d6: {a}'s central majority vs {b}'s queenside majority"),
    ("stonewall", "Stonewall",
     {"a": {"has": ["d4", "e3", "f4"]}, "b": {}},
     "{a}'s d4/e3/f4 wall controls e5 but leaves a hole on e4"),
    ("spanish", "Spanish centre (e4 vs d6-e5)",
     {"a": {"has": ["e4"], "has_any": [["d3", "d4"]]},
      "b": {"has": ["d6", "e5"]}},
     "{a}'s e4 with d3/d4 against {b}'s d6+e5: maneuvering, central breaks for both"),
    ("big_centre", "Big centre (d4+e4)",
     {"a": {"has": ["d4", "e4"]}, "b": {"no_file": ["d", "e"]}},
     "{a} has both centre pawns, {b} has none: {a} expands, {b} pressures d4"),
]
STRUCTURE_INFO = {k: (name, rule, desc) for k, name, rule, desc in STRUCTURES}

# key -> role -> [(plan text, [generators])]  (squares in A-is-White orientation)
PLANS = {
    "iqp": {
        "a": [("d4-d5 break", [("pawn", "d5")]),
              ("knight to the e5 outpost", [("piece", "N", "e5")])],
        "b": [("blockade d5 with a knight", [("piece", "N", "d5")]),
              ("pressure the isolani on the d-file", [("file", "d")]),
              ("trade pieces toward an endgame", [("trade",)])],
    },
    "hanging": {
        "a": [("advance c4-c5 or d4-d5", [("pawn", "c5"), ("pawn", "d5")])],
        "b": [("pressure the pawns on the c- and d-files", [("file", "c"), ("file", "d")]),
              ("trade pieces", [("trade",)])],
    },
    "carlsbad": {
        "a": [("minority attack b4-b5", [("pawn", "b4"), ("pawn", "b5")]),
              ("central break f3 and e3-e4", [("pawn", "f3"), ("pawn", "e4")])],
        "b": [("knight to the e4 outpost", [("piece", "N", "e4")]),
              ("rooks to the half-open e-file", [("file", "e")])],
    },
    "caro_kann": {
        "a": [("d4-d5 break", [("pawn", "d5")]),
              ("knight to the e5 outpost", [("piece", "N", "e5")]),
              ("c2-c4 for space", [("pawn", "c4")])],
        "b": [("...c6-c5 break", [("pawn", "c5")]),
              ("...e6-e5 break", [("pawn", "e5")])],
    },
    "french": {
        "a": [("kingside attack with f2-f4-f5", [("pawn", "f4"), ("pawn", "f5")]),
              ("support the chain with c2-c3", [("pawn", "c3")])],
        "b": [("...c7-c5 break at the base", [("pawn", "c5")]),
              ("...f7-f6 break at the head", [("pawn", "f6")])],
    },
    "kid": {
        "a": [("queenside attack c4-c5", [("pawn", "c5")]),
              ("b2-b4 expansion", [("pawn", "b4")])],
        "b": [("kingside attack ...f7-f5", [("pawn", "f5")]),
              ("pawn storm ...f5-f4 and ...g7-g5", [("pawn", "f4"), ("pawn", "g5")])],
    },
    "benoni": {
        "a": [("central break e4-e5", [("pawn", "e5")]),
              ("f2-f4 to prepare e5", [("pawn", "f4")])],
        "b": [("queenside majority ...b7-b5", [("pawn", "b5")]),
              ("knight to e5", [("piece", "N", "e5")])],
    },
    "stonewall": {
        "a": [("knight to the e5 outpost", [("piece", "N", "e5")]),
              ("kingside pawn storm g2-g4", [("pawn", "g4")])],
        "b": [("knight to the e4 hole", [("piece", "N", "e4")]),
              ("...c7-c5 break against d4", [("pawn", "c5")])],
    },
    "maroczy": {
        "a": [("knight to the d5 outpost", [("piece", "N", "d5")])],
        "b": [("...b7-b5 break", [("pawn", "b5")]),
              ("...d6-d5 break", [("pawn", "d5")]),
              ("...f7-f5 break", [("pawn", "f5")])],
    },
    "hedgehog": {
        "a": [("knight to the d5 outpost", [("piece", "N", "d5")]),
              ("pressure d6 on the d-file", [("file", "d")])],
        "b": [("...b6-b5 break", [("pawn", "b5")]),
              ("...d6-d5 break", [("pawn", "d5")])],
    },
    "scheveningen": {
        "a": [("kingside pawn storm g2-g4-g5", [("pawn", "g4"), ("pawn", "g5")]),
              ("f2-f4", [("pawn", "f4")])],
        "b": [("...d6-d5 break", [("pawn", "d5")]),
              ("queenside expansion ...b7-b5", [("pawn", "b5")])],
    },
    "boleslavsky": {
        "a": [("knight to the d5 hole", [("piece", "N", "d5")]),
              ("pressure d6 on the d-file", [("file", "d")])],
        "b": [("...d6-d5 break", [("pawn", "d5")]),
              ("...f7-f5 break", [("pawn", "f5")])],
    },
    "open_sicilian": {
        "a": [("kingside pawn storm g2-g4 / h2-h4", [("pawn", "g4"), ("pawn", "h4")]),
              ("knight to the d5 square", [("piece", "N", "d5")])],
        "b": [("queenside counterattack ...b7-b5", [("pawn", "b5")]),
              ("rooks to the half-open c-file", [("file", "c")]),
              ("...d6-d5 break", [("pawn", "d5")])],
    },
    "spanish": {
        "a": [("central break d3-d4", [("pawn", "d4")]),
              ("knight to f5", [("piece", "N", "f5")]),
              ("queenside lever a2-a4", [("pawn", "a4")])],
        "b": [("...d6-d5 break", [("pawn", "d5")]),
              ("queenside space ...c7-c5", [("pawn", "c5")]),
              ("kingside break ...f7-f5", [("pawn", "f5")])],
    },
    "big_centre": {
        "a": [("advance for space with d4-d5 or e4-e5", [("pawn", "d5"), ("pawn", "e5")])],
        "b": [("pressure d4 with ...c7-c5", [("pawn", "c5")])],
    },
}

PIECE_LETTERS = {"N": chess.KNIGHT, "B": chess.BISHOP, "R": chess.ROOK, "Q": chess.QUEEN}


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _pawn_on(board, color, name):
    p = board.piece_at(chess.parse_square(name))
    return p is not None and p.piece_type == chess.PAWN and p.color == color


def _file_has_pawn(board, color, f):
    bb = board.pieces_mask(chess.PAWN, color) & chess.BB_FILES[chess.FILE_NAMES.index(f)]
    return bool(bb)


def _side_matches(board, color, cond):
    """Check one role's conditions; returns evidence strings or None."""
    ev = []
    for sq in cond.get("has", []):
        if not _pawn_on(board, color, sq):
            return None
        ev.append(sq)
    for group in cond.get("has_any", []):
        hit = next((sq for sq in group if _pawn_on(board, color, sq)), None)
        if hit is None:
            return None
        ev.append(hit)
    for f in cond.get("no_file", []):
        if _file_has_pawn(board, color, f):
            return None
        ev.append(f"no {f}-pawn")
    for sq in cond.get("not_on", []):
        if _pawn_on(board, color, sq):
            return None
    return ev


def _mirror_name(name):
    return chess.square_name(chess.square_mirror(chess.parse_square(name)))


def _evidence_text(ev, mirrored):
    return ", ".join(e if e.startswith("no ") or not mirrored else _mirror_name(e) for e in ev)


def classify(board):
    """All matching structures, primary first. Each: key, name, owner (side A), evidence."""
    out = []
    for key, name, rule, desc in STRUCTURES:
        for mirrored in (False, True):
            b = board.mirror() if mirrored else board
            ea = _side_matches(b, chess.WHITE, rule["a"])
            if ea is None:
                continue
            eb = _side_matches(b, chess.BLACK, rule["b"])
            if eb is None:
                continue
            owner = chess.BLACK if mirrored else chess.WHITE
            out.append({
                "key": key, "name": name, "owner": owner, "mirrored": mirrored, "description": desc,
                "evidence": {owner: _evidence_text(ea, mirrored), (not owner): _evidence_text(eb, mirrored)},
            })
            break
    return out


def centre_type(board):
    """Fallback description when no named structure matches."""
    centre = [s for s in chess.SQUARES if chess.square_file(s) in (3, 4)]
    pawns = [s for s in centre if board.piece_type_at(s) == chess.PAWN]
    if not pawns:
        return "open centre (no d- or e-pawns)"
    locked = 0
    for s in pawns:
        p = board.piece_at(s)
        ahead = s + 8 if p.color == chess.WHITE else s - 8
        if 0 <= ahead < 64:
            q = board.piece_at(ahead)
            if q and q.piece_type == chess.PAWN and q.color != p.color:
                locked += 1
    if locked >= 2:
        return "closed centre (locked d/e pawns)"
    return "fluid centre"


# ---------------------------------------------------------------------------
# Plans and their moves
# ---------------------------------------------------------------------------

def _sq(name, mirrored):
    s = chess.parse_square(name)
    return chess.square_mirror(s) if mirrored else s


def _gen_moves(board, gen, mirrored):
    kind = gen[0]
    out = []
    for mv in board.legal_moves:
        pt = board.piece_type_at(mv.from_square)
        if mv.promotion and mv.promotion != chess.QUEEN:
            continue
        if kind == "pawn":
            if pt == chess.PAWN and mv.to_square == _sq(gen[1], mirrored):
                out.append(mv)
        elif kind == "piece":
            if pt == PIECE_LETTERS[gen[1]] and mv.to_square == _sq(gen[2], mirrored):
                out.append(mv)
        elif kind == "file":
            f = chess.FILE_NAMES.index(gen[1])
            if pt == chess.ROOK and chess.square_file(mv.to_square) == f and chess.square_file(mv.from_square) != f:
                out.append(mv)
        elif kind == "trade":
            victim = board.piece_type_at(mv.to_square) if board.is_capture(mv) else None
            if victim and victim != chess.PAWN and pt not in (chess.PAWN, chess.KING) \
                    and abs(VALUES[victim] - VALUES[pt]) <= 30 and see(board, mv) >= 0:
                out.append(mv)
    return out


_MOVE_TOKEN = re.compile(r"(\.\.\.)?([a-h][1-8](?:-[a-h][1-8])+)|\b([a-h][1-8])\b")


def plan_text(text, mirrored, mover):
    """Plan text in real squares: mirror squares if A is Black; '...' marks Black's moves."""
    def sub(m):
        if m.group(2):                                  # a move like b4-b5
            sqs = m.group(2).split("-")
            if mirrored:
                sqs = [_mirror_name(x) for x in sqs]
            return ("..." if mover == chess.BLACK else "") + "-".join(sqs)
        sq = m.group(3)                                 # a lone square like "e5 outpost"
        return _mirror_name(sq) if mirrored else sq
    return _MOVE_TOKEN.sub(sub, text)


def describe_text(text, mirrored):
    """Structure description in real squares (descriptions are written with A = White)."""
    if not mirrored:
        return text
    text = text.replace("...", "")      # B's moves were Black's; with A = Black they are White's
    return re.sub(r"\b([a-h][1-8])\b", lambda m: _mirror_name(m.group(1)), text)


def plans_for(board, color=None):
    """Plans for `color` (default: side to move) in every matching structure."""
    color = board.turn if color is None else color
    out = []
    for s in classify(board):
        role = "a" if s["owner"] == color else "b"
        for text, gens in PLANS.get(s["key"], {}).get(role, []):
            out.append({"structure": s["name"], "key": s["key"], "role": role,
                        "plan": plan_text(text, s["mirrored"], color),
                        "generators": gens, "mirrored": s["mirrored"]})
    return out


def plan_moves(board):
    """{uci: label} of legal moves the side to move's plans suggest (first plan wins)."""
    out = {}
    for p in plans_for(board):
        for gen in p["generators"]:
            for mv in _gen_moves(board, gen, p["mirrored"]):
                out.setdefault(mv.uci(), f"plan ({p['structure']}): {p['plan']}")
    return out


def describe(board):
    """Plain dict: structures (or centre type) and plans for both sides."""
    found = classify(board)
    return {
        "structures": found,
        "centre": None if found else centre_type(board),
        "plans": {c: plans_for(board, c) for c in chess.COLORS},
    }


def report_structure(d):
    name = {chess.WHITE: "White", chess.BLACK: "Black"}
    lines = []
    if not d["structures"]:
        lines.append(f"Structure: no named structure; {d['centre']}.")
    for i, s in enumerate(d["structures"]):
        owner, other = s["owner"], not s["owner"]
        lead = "Structure" if i == 0 else "Also"
        lines.append(f"{lead}: {s['name']} - {name[owner]} {s['evidence'][owner]}; "
                     f"{name[other]} {s['evidence'][other] or '(any)'}.")
        lines.append("  " + describe_text(s["description"], s["mirrored"]).format(a=name[owner], b=name[other]))
    for c in chess.COLORS:
        ps = d["plans"][c]
        if ps:
            lines.append(f"Plans for {name[c]}: " + "; ".join(p["plan"] for p in ps))
    return "\n".join(lines)


if __name__ == "__main__":
    board = chess.Board(" ".join(sys.argv[1:])) if len(sys.argv) > 1 else chess.Board()
    print(report_structure(describe(board)))
    pm = plan_moves(board)
    if pm:
        print("Plan moves for the side to move: " + ", ".join(
            f"{board.san(chess.Move.from_uci(u))} ({l.split(': ', 1)[1]})" for u, l in pm.items()))
