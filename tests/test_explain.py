import chess

import search

from bench_explain import context_score, score_puzzle, summarize, format_summary, theme_family
from explain import compare, end_features, explain, report_explanations, select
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
    assert best["pv"][:3] == ["Nxd5", "Bxd8", "Nxe3"]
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
