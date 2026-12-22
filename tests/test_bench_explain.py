from bench_explain import (achievement, context_score, format_summary, score_puzzle, summarize,
                           theme_family)


def test_theme_family():
    assert theme_family(["mate", "mateIn2", "short"]) == "mate"
    assert theme_family(["fork", "middlegame"]) == "material"
    assert theme_family(["endgame", "advantage"]) == "other"


def _features(scored=(), context=()):
    return {"total": sum(cp for _, cp in scored),
            "scored": [{"term": t, "label": t, "cp": cp} for t, cp in scored],
            "families": [{"family": t, "label": t, "cp": cp} for t, cp in scored],
            "context": [{"key": k, "label": k, "value": v, "impact": i} for k, v, i in context]}


def test_context_score_direction():
    base = _features(context=[("threat_on_them", 0, 1), ("mate_threat_on_us", 0, -4000)])
    better = _features(context=[("threat_on_them", 300, 1), ("mate_threat_on_us", 0, -4000)])
    worse = _features(context=[("threat_on_them", 0, 1), ("mate_threat_on_us", 1, -4000)])
    assert context_score(better) > context_score(base) > context_score(worse)


def test_achievement_salience():
    start = _features([("material", 0), ("tempo", 10)], [("threat_on_us", 0, -1)])
    assert achievement(_features([("mate", 99_997)]), start) == "checkmate"
    assert achievement(_features([("material", 300), ("tempo", -10)]), start) == "material gain"
    assert achievement(_features([("material", 0), ("bishop_pair", 25)]), start) == "positional"
    # Tempo is never cited; a context difference counts only on a scored tie.
    ctx = _features([("material", 0), ("tempo", -10)], [("threat_on_us", 100, -1)])
    assert achievement(ctx, start) == "context only"
    assert achievement(start, start) == "nothing"


def test_bench_scores_mate_in_two():
    row = {"PuzzleId": "001w5", "FEN": "1rb2rk1/q5P1/4p2p/3p3p/3P1P2/2P5/2QK3P/3R2R1 b - - 0 29",
           "Moves": "f8f7 c2h7 g8h7 g7g8q", "Rating": "1034", "Themes": "mate mateIn2 short"}
    r = score_puzzle(row, eval="material")
    assert r["sol_idx"] == 0 and r["reason"] == "checkmate" and r["unfaithful"] == 0
    s = summarize([r])
    assert s["agree"] == {"mate": {"checkmate": 1}}
    assert "Faithfulness" in format_summary(s)
