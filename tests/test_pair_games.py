import json

import pytest

import pair_games


def write_run(tmp_path, name, scores):
    run = tmp_path / name
    run.mkdir()
    games = [{"level": "L", "opening": opening, "us_white": white, "score": score}
             for (opening, white), score in scores.items()]
    (run / "results.json").write_text(json.dumps({"games": games}))
    return str(run)


def test_pairs_games_by_opening_and_colour(tmp_path):
    a = write_run(tmp_path, "a", {("e4", True): 0.5, ("e4", False): 0.5, ("d4", True): 1.0, ("d4", False): 0.0})
    b = write_run(tmp_path, "b", {("e4", True): 1.0, ("e4", False): 0.5, ("d4", True): 1.0, ("d4", False): 0.5,
                                  ("c4", True): 1.0})
    r = pair_games.compare(pair_games.load(a), pair_games.load(b))
    assert (r["games"], r["better"], r["worse"], r["same"]) == (4, 2, 0, 2)
    assert r["mean"] == pytest.approx(0.25)
    assert r["score_a"] == pytest.approx(0.5) and r["score_b"] == pytest.approx(0.75)
    # The differences 0.5, 0, 0, 0.5: standard deviation 0.2887, error 0.1443.
    assert r["se"] == pytest.approx(0.144338, rel=1e-4)
    assert r["elo"] == pytest.approx(190.85, abs=0.1)


def test_identical_runs_differ_by_nothing(tmp_path):
    scores = {("e4", True): 1.0, ("e4", False): 0.5}
    r = pair_games.compare(pair_games.load(write_run(tmp_path, "a", scores)),
                           pair_games.load(write_run(tmp_path, "b", scores)))
    assert (r["mean"], r["se"], r["t"], r["elo"]) == (0.0, 0.0, 0.0, 0.0)
