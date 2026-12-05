import chess
import pytest

from features import (EXAMPLES, analyze, board_from_moves, captures, gives_mate,
                      hanging, king_safety, mate_threats, material, report, see,
                      _as_side_to_move)


def mv(uci):
    return chess.Move.from_uci(uci)


# ---------------------------------------------------------------------------
# SEE
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fen, move, expected", [
    # Undefended pawn: win it outright.
    ("4k3/8/8/4p3/8/8/4R3/4K3 w - - 0 1", "e2e5", 100),
    # Rook takes a pawn defended by a rook: loses the exchange (100 - 500).
    ("4r1k1/8/8/4p3/8/8/4R3/6K1 w - - 0 1", "e2e5", -400),
    # Same, but with a second rook behind (x-ray): wins the pawn.
    ("4r1k1/8/8/4p3/8/8/4R3/4R1K1 w - - 0 1", "e2e5", 100),
    # Queen takes a pawn defended by a pawn.
    ("6k1/8/2p5/3p4/8/8/8/3Q2K1 w - - 0 1", "d1d5", -800),
    # Capture-promotion, no recapture: rook + (queen - pawn).
    ("1r4k1/P7/8/8/8/8/8/6K1 w - - 0 1", "a7b8q", 1300),
])
def test_see(fen, move, expected):
    assert see(chess.Board(fen), mv(move)) == expected


def test_see_en_passant():
    # 1.e4 a6 2.e5 d5 3.exd6 e.p. - pawn for pawn after ...cxd6 / ...exd6.
    b = board_from_moves("e4 a6 e5 d5")
    assert b.is_en_passant(mv("e5d6"))
    assert see(b, mv("e5d6")) == 0


def test_see_respects_pins():
    # Pawn e6 is defended only by Bf7. White plays Qxe6.
    # King on g8: the bishop is free, so Qxe6 Bxe6 loses the queen.
    b = chess.Board("6k1/5b2/4p3/8/8/8/4Q3/5RK1 w - - 0 1")
    assert see(b, mv("e2e6")) == 100 - 900
    # King on f8: Rf1 pins the bishop, so it can't recapture.
    b = chess.Board("5k2/5b2/4p3/8/8/8/4Q3/5RK1 w - - 0 1")
    assert b.is_pinned(chess.BLACK, chess.F7)
    assert see(b, mv("e2e6")) == 100


# ---------------------------------------------------------------------------
# Hanging pieces and captures
# ---------------------------------------------------------------------------

def test_elephant_gambit_both_e_pawns_en_prise():
    b = board_from_moves("e4 e5 Nf3 d5")
    assert [e["square"] for e in hanging(b, chess.WHITE)["en_prise"]] == ["e4"]
    assert [e["square"] for e in hanging(b, chess.BLACK)["en_prise"]] == ["e5"]

    white = captures(b, chess.WHITE)
    assert [(c["move"], c["see"]) for c in white] == [("Nxe5", 100), ("exd5", 0)]
    assert white[0]["uci"] == "f3e5"
    # The waiting side's captures are computed too (as if it were their move).
    assert [(c["move"], c["see"]) for c in captures(b, chess.BLACK)] == [("dxe4", 100)]


def test_pinned_defender_does_not_count():
    # 1.e4 e5 2.Nf3 Nc6 3.Bb5 d5?: Nc6 is pinned, so e5 is loose and en prise.
    b = board_from_moves("e4 e5 Nf3 Nc6 Bb5 d5")
    assert b.is_pinned(chess.BLACK, chess.C6)
    h = hanging(b, chess.BLACK)
    loose = {l["square"]: l["attacked"] for l in h["loose"]}
    assert loose["e5"] is True
    assert loose["a8"] is False and loose["h8"] is False
    assert h["en_prise"] == [{"piece": "Pawn e5", "square": "e5", "loses": 100, "mates": False}]


def test_defended_piece_attacked_by_cheaper_piece_is_en_prise():
    # 4.d5 attacks the defended Nc6 with a pawn: losing N for nothing back is -320 + 0.
    b = board_from_moves("e4 e5 Nf3 Nf6 d4 Nc6 d5")
    ep = {e["square"]: e["loses"] for e in hanging(b, chess.BLACK)["en_prise"]}
    # dxc6 wins N for P: 320 - 100.
    assert ep["c6"] == 220


def test_start_position_has_nothing_en_prise():
    b = chess.Board()
    for color in chess.COLORS:
        assert hanging(b, color)["en_prise"] == []
        assert captures(b, color) == []


# ---------------------------------------------------------------------------
# Check handling (null move not valid)
# ---------------------------------------------------------------------------

def test_in_check_skips_waiting_side_threats():
    # 1.e4 d5 2.exd5 Qxd5 3.Nc3 Qe5+: White to move, in check.
    b = board_from_moves("e4 d5 exd5 Qxd5 Nc3 Qe5+")
    ks = king_safety(b, chess.WHITE)
    assert ks["in_check"] is True
    assert ks["enemy_checks"] is None
    assert captures(b, chess.BLACK) == []
    assert hanging(b, chess.WHITE)["en_prise"] == []
    assert "n/a" in report(analyze(b))


# ---------------------------------------------------------------------------
# King safety and material
# ---------------------------------------------------------------------------

def test_start_position_king_safety():
    ks = king_safety(chess.Board(), chess.WHITE)
    assert ks == {
        "king": "e1", "in_check": False, "pawn_shield": "3/3",
        "open_files": [], "half_open_files": [],
        "king_zone_attacks": 0, "enemy_checks": [],
    }


def test_king_safety_open_and_half_open_files():
    # White Kg1 with only an h-pawn; black pawn on g6. f open, g half-open.
    b = chess.Board("6k1/8/6p1/8/8/8/7P/6K1 w - - 0 1")
    ks = king_safety(b, chess.WHITE)
    assert ks["open_files"] == ["f"]
    assert ks["half_open_files"] == ["g"]
    assert ks["pawn_shield"] == "1/3"


def test_enemy_checks_listed():
    # Black queen on d4 vs Kg1 behind unmoved pawns: Qxf2+ and two back-rank mates.
    b = chess.Board("6k1/8/8/8/3q4/8/5PPP/6K1 w - - 0 1")
    checks = king_safety(b, chess.WHITE)["enemy_checks"]
    assert sorted(checks) == ["Qa1#", "Qd1#", "Qxf2+"]


def test_material():
    assert material(chess.Board()) == {chess.WHITE: 4000, chess.BLACK: 4000}
    b = board_from_moves("e4 d5 exd5")
    assert material(b) == {chess.WHITE: 4000, chess.BLACK: 3900}


# ---------------------------------------------------------------------------
# analyze() / report() smoke tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("moves", list(EXAMPLES.values()))
def test_examples_analyze_and_report(moves):
    f = analyze(board_from_moves(moves))
    assert set(f) == {"fen", "to_move", "material", "sides"}
    assert set(f["sides"]) == {chess.WHITE, chess.BLACK}
    text = report(f)
    assert text.startswith("FEN: ")


# ---------------------------------------------------------------------------
# Mate threats
# ---------------------------------------------------------------------------

SCHOLAR = "e4 e5 Bc4 Nc6 Qh5"   # White threatens Qxf7#


def test_gives_mate():
    b = board_from_moves("f3 e5 g4")
    assert gives_mate(b, mv("d8h4"))          # Fool's mate
    assert not gives_mate(b, mv("f8c5"))
    assert b.fen() == board_from_moves("f3 e5 g4").fen()   # board restored


def test_mate_threat_of_waiting_side():
    b = board_from_moves(SCHOLAR)
    assert b.turn == chess.BLACK
    assert mate_threats(b, chess.WHITE) == [{"move": "Qxf7#", "uci": "h5f7"}]
    assert mate_threats(b, chess.BLACK) == []


def test_mating_capture_outranks_material():
    b = board_from_moves(SCHOLAR)
    ep = hanging(b, chess.BLACK)["en_prise"]
    assert ep[0] == {"piece": "Pawn f7", "square": "f7", "loses": 100, "mates": True}
    caps = captures(b, chess.WHITE)
    assert caps[0]["move"] == "Qxf7#" and caps[0]["mates"] is True
    assert "THREATENS MATE" in report(analyze(b))


def test_back_rank_mate_depends_on_defender():
    rxd8 = mv("d1d8")
    # Rook d8 defended by Qd6: Rxd8+ Qxd8 is a plain rook trade, not mate.
    b = chess.Board("3r2k1/5ppp/3q4/8/8/8/8/3R2K1 w - - 0 1")
    assert see(b, rxd8) == 0
    assert not gives_mate(b, rxd8)
    assert mate_threats(b, chess.WHITE) == []
    # Without the queen, Rxd8# is mate.
    b = chess.Board("3r2k1/5ppp/8/8/8/8/8/3R2K1 w - - 0 1")
    assert gives_mate(b, rxd8)
    assert hanging(b, chess.BLACK)["en_prise"] == [
        {"piece": "Rook d8", "square": "d8", "loses": 500, "mates": True}]


def test_see_of_mating_capture_is_full_gain():
    # After a mating capture there are no legal recaptures, so SEE counts the
    # whole captured piece. In the Scholar position, f7 is "defended" by the king.
    b = board_from_moves(SCHOLAR)
    w = _as_side_to_move(b, chess.WHITE)
    assert see(w, mv("h5f7")) == 100


def test_underpromotion_mate_is_found():
    # f8=N# : the king on h7 is boxed in by its own pieces; f8=Q gives no check.
    b = chess.Board("6bq/5Ppk/6pp/8/8/8/8/K7 w - - 0 1")
    assert mate_threats(b, chess.WHITE) == [{"move": "f8=N#", "uci": "f7f8n"}]


def test_mate_threats_none_when_waiting_side_and_in_check():
    b = board_from_moves("e4 d5 exd5 Qxd5 Nc3 Qe5+")
    assert mate_threats(b, chess.BLACK) is None
    assert mate_threats(b, chess.WHITE) == []


# ---------------------------------------------------------------------------
# Trapped pieces: en prise and no safe square (positions from the sweep games)
# ---------------------------------------------------------------------------

def test_knight_on_the_rim_trapped_by_pawn():
    from features import trapped
    b = chess.Board("r1bqkb1r/ppp2ppp/2np1n2/8/2P1p2N/P1N1P3/1P1P1PPP/R1BQKB1R b KQkq - 1 6")
    b.push_san("g5")                                   # the knight on h4 has nowhere to go
    t = trapped(b, chess.WHITE)
    assert [x["square"] for x in t] == ["h4"] and t[0]["loses"] == 320


def test_queen_trapped_on_a2():
    from features import trapped
    b = chess.Board("r3k1nr/pp1n1ppp/2p1p3/3pP3/3P4/R2P1N2/q2B1PPP/2Q1K2R b Kkq - 3 13")
    assert [x["square"] for x in trapped(b, chess.BLACK)] == ["a2"]


def test_attacked_piece_with_a_safe_square_is_not_trapped():
    from features import trapped
    b = board_from_moves("e4 e5 Nf3 Nc6 Bb5 a6")      # Bb5 attacked, can retreat or take
    assert trapped(b, chess.WHITE) == []


def test_even_trade_is_not_a_trap():
    from features import trapped
    # Bishop e7 "en prise" only by 10 (bishop for knight): below a pawn, not a trap.
    b = chess.Board("r1bq1rk1/ppp1bppp/2np1n2/3Np1N1/2P5/P3P1PB/1PQP1P1P/R1B1K2R b KQ - 1 10")
    assert trapped(b, chess.BLACK) == []


def test_trapped_in_features_report():
    from features import analyze, report
    b = chess.Board("r3k1nr/pp1n1ppp/2p1p3/3pP3/3P4/R2P1N2/q2B1PPP/2Q1K2R b Kkq - 3 13")
    assert "Trapped (en prise, no safe square): Queen a2" in report(analyze(b))


# 13...Bxh3? 14.Rxh3 (game 008 of the second sweep): the rook hits the queen on h4 and
# b4 hits the bishop on a5. Black can save only one of them.
QUEEN_AND_BISHOP_HIT = "r3r1k1/ppp2ppp/2np4/b7/1PP1p2q/P3P2R/2QPBPP1/R1B1K3 b Q - 0 14"


def test_double_attack_queen_and_bishop():
    from features import double_attack
    b = chess.Board(QUEEN_AND_BISHOP_HIT)
    hit = double_attack(b, chess.BLACK)
    assert [chess.square_name(sq) for _, sq in hit] == ["h4", "a5"]
    assert hit[1][0] == 230                         # bxa5 Nxa5: bishop for pawn


def test_one_attacked_piece_is_not_a_double_attack():
    from features import double_attack
    b = board_from_moves("e4 e5 Nf3 Nc6 Bb5 a6")      # only Bb5 is hit
    assert double_attack(b, chess.WHITE) == []


def test_double_attack_cost_counts_the_second_piece():
    from features import double_attack_cost
    assert double_attack_cost(chess.Board(QUEEN_AND_BISHOP_HIT))[0] == 230


def test_fork_escaped_with_check_costs_nothing():
    # Game 009 (sweep 3), the line after 8.Nxe5?: d4 forks Bc5 and Ne5, but ...Bb4+ saves
    # the bishop with tempo and the knight moves next. The unchecked term scored +320.
    from features import double_attack, double_attack_cost
    b = chess.Board("r1bqk2r/1ppp1pp1/7p/p1bPnB2/3P4/4P3/PP3PPP/R1BQK2R b KQkq - 0 10")
    assert len(double_attack(b, chess.BLACK)) == 2
    assert double_attack_cost(b)[0] == 0


def test_check_by_another_piece_does_not_save_a_fork():
    from features import double_attack_cost
    # d4 forks Nc5 and Be5; d4 and c3 are defended, the white king is out of reach.
    plain = chess.Board("4k3/8/8/2n1b3/3P4/2P1P3/1P6/7K b - - 0 1")
    assert double_attack_cost(plain)[0] > 0
    # A queen check (...Qe1+) gains a tempo but saves neither piece.
    checks = chess.Board("4k3/8/8/q1n1b3/3P4/2P1P3/1P6/7K b - - 0 1")
    assert double_attack_cost(checks)[0] == double_attack_cost(plain)[0]


def test_fork_escaped_by_the_checking_piece():
    from features import double_attack_cost
    # Same fork with the king on e1: ...Bg3+ saves the bishop with tempo, then the knight.
    assert double_attack_cost(chess.Board("4k3/8/8/2n1b3/3P4/2P1P3/1P6/4K3 b - - 0 1"))[0] == 0


def test_gives_check_fast_matches_python_chess():
    import random
    from features import gives_check_fast
    rng = random.Random(1)
    n = 0
    for _ in range(60):
        b = chess.Board()
        for _ in range(rng.randint(0, 100)):
            moves = list(b.legal_moves)
            if not moves:
                break
            b.push(rng.choice(moves))
            for m in b.legal_moves:
                assert gives_check_fast(b, m) == b.gives_check(m), (b.fen(), m.uci())
                n += 1
    assert n > 50_000


def test_king_attack_queen_and_pawns_near_the_king():
    # Game 012 of sweep 2, before 26...Nxa2?: Qg6 with pawns f5 and h6 around Black's king
    # (27.f6! wins). Without White's queen the same pawns are no attack.
    from features import king_attack
    b = chess.Board("2r3k1/pp1b1rp1/1q2p1QP/4pP2/1nPp4/1P3p2/P4P2/1B3RK1 b - - 2 26")
    a = king_attack(b, chess.BLACK)
    assert sorted(a["attackers"]) == ["Pawn f5", "Pawn h6", "Queen g6"]
    assert a["units"] == 7 and a["danger"] == 49
    b.remove_piece_at(chess.G6)
    assert king_attack(b, chess.BLACK)["danger"] == 0


def test_see_of_non_capturing_promotion():
    # a8=Q wins queen minus pawn; with a rook on b8 the new queen is taken; axb8=Q wins both.
    assert see(chess.Board("8/P7/7k/8/8/8/8/K7 w - - 0 1"), mv("a7a8q")) == 800
    b = chess.Board("1r6/P7/7k/8/8/8/8/K7 w - - 0 1")
    assert see(b, mv("a7a8q")) == 800 - 900
    assert see(b, mv("a7b8q")) == 500 + 800
