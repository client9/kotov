import csv

import pytest

import puzzle_sets


def row(pid, rating=1600, themes="crushing middlegame"):
    return {"PuzzleId": pid, "Rating": str(rating), "Themes": themes}


def test_hard_keeps_rated_puzzles_without_saturated_themes():
    assert puzzle_sets.is_hard(row("a", 1500))
    assert not puzzle_sets.is_hard(row("b", 1499))
    assert not puzzle_sets.is_hard(row("c", 2200, "mate mateIn2 short"))
    assert not puzzle_sets.is_hard(row("d", 2200, "oneMove crushing"))
    assert puzzle_sets.is_hard(row("e", 2200, "mate mateIn3 long"))


def test_endgame_excludes_mates_and_one_movers():
    assert puzzle_sets.is_endgame(row("a", themes="endgame pawnEndgame quietMove"))
    assert not puzzle_sets.is_endgame(row("b", themes="middlegame quietMove"))
    assert not puzzle_sets.is_endgame(row("c", themes="endgame mate mateIn3"))
    assert not puzzle_sets.is_endgame(row("d", themes="endgame oneMove"))


def test_hard_halves_come_from_the_main_dev_and_held_out_rows(monkeypatch):
    monkeypatch.setattr(puzzle_sets, "HARD_SIZE", 2)
    rows = [row(f"{i:05}", 1000 if i % 2 else 1600) for i in range(4000)]
    chosen = [r["PuzzleId"] for r in puzzle_sets.hard_set(rows)]
    assert chosen == ["00000", "00002", "02000", "02002"]


def test_endgame_set_skips_benchmark_puzzles_and_fails_when_short(monkeypatch):
    monkeypatch.setattr(puzzle_sets, "ENDGAME_SIZE", 1)
    rows = [row(p, themes="endgame") for p in ("a", "b", "c")]
    assert [r["PuzzleId"] for r in puzzle_sets.endgame_set(rows, {"a"})] == ["b", "c"]
    with pytest.raises(SystemExit):
        puzzle_sets.endgame_set(rows, {"a", "b"})


def test_frozen_files_match_their_rules():
    for path, keep, size in ((puzzle_sets.HARD, puzzle_sets.is_hard, 2 * puzzle_sets.HARD_SIZE),
                             (puzzle_sets.ENDGAME, puzzle_sets.is_endgame, 2 * puzzle_sets.ENDGAME_SIZE)):
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == size
        assert all(keep(r) for r in rows)
        assert len({r["PuzzleId"] for r in rows}) == size
