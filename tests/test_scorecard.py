import pytest

import scorecard


def rows(losses, phase=20, moves=None):
    return [{"fen": str(i), "phase": phase, "ours": (moves or {}).get(i, "a"), "loss": loss}
            for i, loss in enumerate(losses)]


def card(old, new, confirm=None, flips=(1, 1), faithful=(10, 10)):
    """A scorecard over rows, with `flips` of 10 moves flipped (old, new) and 10 lines a side."""
    def explained(n, ok):
        return [{"move": "a", "control_move": "b" if i < n else "a", "band": 1, "lines": 1,
                 "faithful": int(i < ok)} for i in range(10)]

    c = {"play": {"D": scorecard.play_stats(old, new)},
         "explanations": scorecard.explain_stats(explained(flips[0], faithful[0]), explained(flips[1], faithful[1]))}
    if confirm:
        c["play"]["F"] = scorecard.play_stats(*confirm)
        c["pooled"] = scorecard.paired(*([r["loss"] for r in a + b] for a, b in zip((old, new), confirm)))
    return scorecard.verdict(c)


BASE = rows([2.0, 4.0] * 200)
CHANGED = {i: "b" for i in range(300)}
BETTER = rows([1.0, 4.0] * 200, moves=CHANGED)


def test_paired_is_positive_when_the_new_side_loses_less():
    p = scorecard.paired([3, 1, 2, 2], [1, 1, 2, 1])
    assert p["change"] == pytest.approx(-0.75) and p["t"] > 0
    assert p["low"] < p["change"] < p["high"]


def test_equal_time_scales_the_nodes_unless_the_ratio_is_noise():
    assert scorecard.equal_time_nodes(144_000, 1.2) == 120_000
    assert scorecard.equal_time_nodes(144_000, 0.9) == 160_000
    assert scorecard.equal_time_nodes(144_000, 1.008) == 144_000


def test_play_needs_set_d_then_set_f():
    assert card(BASE, BETTER)["play"].startswith("SO FAR")
    assert card(BASE, BETTER, (BASE, BETTER))["play"].startswith("YES")
    assert card(BASE, BETTER, (BASE, BASE))["play"].startswith("NO")
    assert card(BASE, rows([2.0, 4.0] * 200, moves=CHANGED))["play"].startswith("NO")


def test_too_few_changed_moves_are_not_a_test():
    assert card(BASE, rows([1.0, 4.0] * 200, moves={0: "b"}))["play"].startswith("NOT TESTED")


def test_new_blunders_veto_a_better_mean():
    old = rows([10.0] * 400)
    new = rows([25.0] * 20 + [5.0] * 380, moves=CHANGED)
    v = card(old, new)
    assert v["play"] == "NO: vetoed" and v["explanations"] == "NO: vetoed"
    assert "20+" in v["vetoes"][0]


def test_a_worse_phase_vetoes():
    old = rows([5.0] * 300) + rows([1.0, 2.0] * 50, phase=3)
    new = rows([1.0] * 300, moves=CHANGED) + rows([2.0, 4.0] * 50, phase=3)
    assert card(old, new)["vetoes"] == ["set D: endgame (0-6) is worse (t -29.8)"]


def test_an_unfaithful_line_vetoes():
    assert "1 explained lines" in card(BASE, BETTER, faithful=(10, 9))["vetoes"][0]


def test_explanations_need_play_shown_safe_on_both_sets():
    same = rows([2.0, 4.0] * 200, moves=CHANGED)
    noisy = rows([0.0, 6.0] * 200, moves=CHANGED)      # the same mean, a wider interval
    assert card(BASE, same, flips=(9, 1))["explanations"].startswith("SO FAR")
    assert card(BASE, same, (BASE, same), flips=(9, 1))["explanations"].startswith("YES")
    assert card(BASE, same, (BASE, same))["explanations"].startswith("ONLY IF the blind")
    assert card(BASE, noisy, (BASE, noisy), flips=(9, 1))["explanations"].startswith("NO: play could be")


def test_different_positions_are_refused():
    with pytest.raises(ValueError):
        scorecard.play_stats(BASE, BASE[1:])


def test_search_compares_nodes_at_depths_both_reached():
    old = [{"depth": 10, "iterations": list(range(100, 1100, 100))}] * 3
    new = [{"depth": 9, "iterations": [2 * n for n in range(100, 1000, 100)]}] * 3
    s = scorecard.search_stats(old, new)
    assert s["nodes"][8] == {"ratio": pytest.approx(2.0), "n": 3} and 10 not in s["nodes"]
    assert s["depth"]["change"] == 1


def test_the_cache_key_follows_the_build_and_its_settings(tmp_path):
    engine, weights = tmp_path / "engine", tmp_path / "w.json"
    engine.write_bytes(b"one")
    weights.write_text("{}")

    def key(s, params=None):
        return scorecard.cache_key(s, "play", params or {"nodes": 1}, [{"fen": "x"}])

    s = scorecard.side(engine)
    keys = [key(s), key(scorecard.side(engine, weights)), key(scorecard.side(engine, switches=["A=1"])),
            key(s, {"nodes": 2})]
    engine.write_bytes(b"two")
    keys.append(key(s))
    assert len(set(keys)) == 5


def explained(move, achieves, reason):
    return {"fen": "f", "move": move, "san": move, "win": 50.0, "pv": move, "achieves": achieves,
            "versus": [{"move": "Nf3", "reason": reason}]}


def test_the_blind_sheet_takes_the_same_move_explained_differently_and_hides_the_sides():
    old = [explained("e4", "mobility (e4 +3, now +1)", "threats (e4 +1, Nf3 +0)"),
           explained("e4", "mobility (e4 +3, now +1)", "threats (e4 +1, Nf3 +0)"),
           explained("d4", "mobility (d4 +3, now +1)", "threats (d4 +1, Nf3 +0)")]
    new = [explained("e4", "mobility (e4 +9, now +1)", "threats (e4 +7, Nf3 +0)"),       # only numbers
           explained("e4", "king safety (e4 +3, now +1)", "threats (e4 +1, Nf3 +0)"),
           explained("c4", "king safety (c4 +3, now +1)", "threats (c4 +1, Nf3 +0)")]    # another move
    sheet, key = scorecard.blind(old, new)
    assert len(key) == 1 and {key[0]["A"], key[0]["B"]} == {"old", "new"}
    assert "king safety" in sheet and "old" not in sheet and "new" not in sheet
