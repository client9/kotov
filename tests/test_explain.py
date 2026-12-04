import chess
import pytest

import search

from bench_explain import context_score, score_puzzle, summarize, format_summary, theme_family
from explain import (compare, draw_kind, end_features, explain, given_up, repeats_game_position,
                     report_explanations, scored_total, select)
from features import board_from_moves

SCHOLAR = "e4 e5 Bc4 Nc6 Qh5"
COUNTER_CAPTURE = "r2qk2r/pp1n1ppp/4pn2/3N2B1/1b1P4/4QN1P/PPb1BPP1/R4RK1 b kq - 0 12"   # 00LI0


def versus(e, move):
    return next(v for v in e["versus"] if v["move"] == move)


# ---------------------------------------------------------------------------
# Features at the end of a line
# ---------------------------------------------------------------------------

def test_end_features_from_side_to_move():
    b = board_from_moves(SCHOLAR)                  # Black to move
    f = end_features(b, chess.BLACK, "material")
    assert f["mate"] == 0 and f["material"] == 0
    assert f["mate_threat_on_us"] == 1             # White threatens Qxf7#
    assert f["mate_threat_on_them"] == 0
    assert f["threat_on_us"] == 100                # f7 (and the mate)


def test_end_features_checkmate_clears_context():
    b = board_from_moves("f3 e5 g4 Qh4")           # Fool's mate, White is mated
    assert b.is_checkmate()
    assert end_features(b, chess.BLACK, "material")["mate"] == 1
    f = end_features(b, chess.WHITE, "material")
    assert f["mate"] == -1
    assert all(f[k] == 0 for k in f if k not in ("mate", "material"))


# Lichess 000jr after 33...Kg8: Qd5+ Kf8 Qf5+ returns to the position before the puzzle
# (search.REPETITION_DRAW scores it 0).
PERPETUAL = ("5k2/1p4pp/p5n1/5Q2/3BpP2/1P2PP1K/P1q4P/7r b - - 1 33", "f8g8")


def perpetual_board():
    b = chess.Board(PERPETUAL[0])
    b.push_uci(PERPETUAL[1])
    return b


def test_repetition_of_a_game_position_is_a_draw_feature():
    b = perpetual_board()
    line = ["f5d5", "g8f8", "d5f5"]
    assert repeats_game_position(b, line)
    assert not repeats_game_position(b, line[:2])
    assert not repeats_game_position(b, ["0000", "g8f8", "d5f5"])   # a pass: not the game's position
    end = b.copy()
    for u in line:
        end.push_uci(u)
    assert draw_kind(b, line, 0) == 1 and draw_kind(b, line, 25) == 0   # only a line scored 0
    f = end_features(end, chess.WHITE, "plans", draw=1)
    assert f["draw"] == 1 and scored_total(f) == 0                 # the search's score
    assert all(v == 0 for k, v in f.items() if k != "draw")
    g = end_features(end, chess.WHITE, "plans")
    assert g["draw"] == 0 and scored_total(g) != 0
    # A draw is worth 0: good against a lost line, bad against a won one.
    lost = dict(g, material=-900)
    assert compare(f, lost, chess.WHITE, "plans")[0]["impact"] == -scored_total(lost)
    assert [d["feature"] for d in select(compare(f, lost, chess.WHITE, "plans"))[0]] == ["draw"]


@pytest.mark.slow
def test_explanation_names_the_repetition_draw():
    e = explain(perpetual_board())
    draws = [l for l in e["lines"] if l["features"]["draw"]]
    assert draws and all(l["score"] == 0 and scored_total(l["features"]) == 0 for l in draws)
    assert "draw (Qd5+: repetition of an earlier position" in report_explanations(e)


def test_draw_by_insufficient_material():
    # Lichess 00XCT: Rh5+ Kg7 Rg5+ Kh8 Rxg8+ Kxg8 leaves king against king.
    b = chess.Board("6QK/8/2k5/3r4/8/8/8/8 b - - 6 82")
    line = []
    x = b.copy()
    for san in "Rh5+ Kg7 Rg5+ Kh8 Rxg8+ Kxg8".split():
        line.append(x.push_san(san).uci())
    assert draw_kind(b, line, 0) == 3
    assert draw_kind(b, line, 14) == 0      # scored by quiescence: not a draw for the search
    f = end_features(x, chess.BLACK, "plans", draw=3)
    assert scored_total(f) == 0


def test_piece_given_up_at_the_line_end_is_named():
    # Lichess 0009B: Bf1 Qd4 Bxc5 Bxc5 ends with White to move and the a1 rook en prise
    # (Qxa1). With STAND_PAT_ESCAPES the search counts it as lost (SEE 500) when no escape
    # is better; the explanation must name it for the terms to add up to the score.
    b = chess.Board("r2qr1k1/b1p2ppp/p5n1/P1p1p3/4P1n1/B2P2Pb/3NBP1P/RN1QR1K1 w - - 0 17")
    end = b.copy()
    for san in "Bf1 Qd4 Bxc5 Bxc5".split():
        end.push_san(san)
    f = end_features(end, chess.WHITE, "plans")
    static = scored_total(f)
    assert given_up(end, chess.WHITE, f, static - 500) == -500
    assert given_up(end, chess.WHITE, f, static) == 0           # the search kept the piece
    fb = end_features(end, chess.BLACK, "plans")                  # from Black: White's loss is a gain
    assert given_up(end, chess.BLACK, fb, scored_total(fb) + 500) == 500
    f["en_prise_end"] = -500
    assert scored_total(f) == static - 500


def test_compare_signs_and_order():
    a = {**end_features(chess.Board(), chess.WHITE, "material"), "material": 300, "shield_them": 1}
    b = end_features(chess.Board(), chess.WHITE, "material")
    diffs = compare(a, b, chess.WHITE, "material")
    assert diffs[0]["feature"] == "material" and diffs[0]["impact"] == 300
    shield = next(d for d in diffs if d["feature"] == "shield_them")
    assert shield["impact"] > 0                    # fewer enemy shield pawns is good for us
    assert "Black's king pawn shield" == shield["text"]


def test_select_salience():
    a = {**end_features(chess.Board(), chess.WHITE, "material"), "mate": 1, "material": -500}
    b = end_features(chess.Board(), chess.WHITE, "material")
    scored, context = select(compare(a, b, chess.WHITE, "material"))
    assert [d["feature"] for d in scored] == ["mate"] and context == []
    # Same material: context is shown instead.
    a = {**b, "zone_attacks_them": 4}
    scored, context = select(compare(a, b, chess.WHITE, "material"))
    assert scored == [] and [d["feature"] for d in context] == ["zone_attacks_them"]


# ---------------------------------------------------------------------------
# Whole explanations
# ---------------------------------------------------------------------------

def test_explanation_counter_capture():
    e = explain(chess.Board(COUNTER_CAPTURE), eval="material")
    best = e["lines"][0]
    assert best["move"] == "Nxd5"
    # White's reply is a material tie (Bxd8 Nxe3 or Qc1 Qc7: Black +320 either way); the
    # depth-4 tree picks Qc1, the old depth-3 tree Bxd8. Check the score, not the tie-break.
    assert best["pv"][0] == "Nxd5" and best["score"] == 320
    scored, _ = select(e["achieves"])
    assert scored[0]["feature"] == "material" and scored[0]["a"] == 320
    text = report_explanations(e)
    assert "material +0 → +320" in text


def test_explanation_mate_vs_blunder():
    e = explain(board_from_moves(SCHOLAR), eval="material")
    v = versus(e, "Nf6")                           # ...Nf6?? Qxf7#
    scored, context = select(v["diffs"])
    assert [d["feature"] for d in scored] == ["mate"]
    assert scored[0]["a"] == 0 and scored[0]["b"] == -1
    assert "gets mated" in report_explanations(e)


def test_explanation_ties_use_context_and_say_unscored():
    e = explain(board_from_moves(SCHOLAR), eval="material")
    tied = [v for v in e["versus"] if v["score_gap"] == 0]
    assert tied
    text = report_explanations(e)
    assert "not scored" in text and "favours" in text


def test_faithfulness_on_examples():
    for moves in ("e4 e5 Nf3 d5", SCHOLAR, "e4 d5 exd5 Qxd5 Nc3 Qe5+"):
        e = explain(board_from_moves(moves), eval="material")
        for m, line in zip(e["analysis"]["ranked"], e["lines"]):
            f = line["features"]
            if abs(m["score"]) < 90_000:
                assert f["material"] == m["score"], (moves, m["move"])
            else:
                assert f["mate"] == (1 if m["score"] > 0 else -1)
        for v in e["versus"]:
            if not v["mate_involved"]:
                assert v["score_gap"] == v["material_gap"]


def test_no_candidates(monkeypatch):
    # The generator has no reasons in the start position; the book would supply moves.
    monkeypatch.setattr(search, "BOOK", False)
    e = explain(chess.Board(), depth=1, eval="material")
    assert e["lines"] == [] and e["achieves"] is None
    assert "No candidates" in report_explanations(e)


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------

def test_theme_family():
    assert theme_family(["mate", "mateIn2", "short"]) == "mate"
    assert theme_family(["fork", "middlegame"]) == "material"
    assert theme_family(["endgame", "advantage"]) == "other"


def test_context_score_direction():
    base = end_features(chess.Board(), chess.WHITE, "material")
    assert context_score({**base, "threat_on_them": 300}, "material") > context_score(base, "material")
    assert context_score({**base, "mate_threat_on_us": 1}, "material") < context_score(base, "material")


def test_bench_scores_mate_in_two():
    row = {"PuzzleId": "001w5", "FEN": "1rb2rk1/q5P1/4p2p/3p3p/3P1P2/2P5/2QK3P/3R2R1 b - - 0 29",
           "Moves": "f8f7 c2h7 g8h7 g7g8q", "Rating": "1034", "Themes": "mate mateIn2 short"}
    r = score_puzzle(row, eval="material")
    assert r["sol_idx"] == 0 and r["reason"] == "checkmate" and r["unfaithful"] == 0
    s = summarize([r])
    assert s["agree"] == {"mate": {"checkmate": 1}}
    assert "Faithfulness" in format_summary(s)


def test_trapped_pieces_are_cited_as_alarm():
    from explain import select
    diffs = [{"feature": "material", "kind": "scored", "impact": 100},
             {"feature": "trapped_them", "kind": "context", "impact": 320},
             {"feature": "threat_on_us", "kind": "context", "impact": -50}]
    scored, context = select(diffs)
    assert [d["feature"] for d in context] == ["trapped_them"]    # cited although scored differ
