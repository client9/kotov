"""bench_play.py: the fitted rating and the time control."""

import pytest

import bench_play
import play


def games(level, wins, draws, losses):
    return [{"level": level, "score": s} for s in [1.0] * wins + [0.5] * draws + [0.0] * losses]


def test_rating_is_the_level_we_score_half_against():
    r, se = bench_play.rating(games("2400", 8, 4, 8))
    assert r == pytest.approx(2400, abs=0.1)
    assert se > 0


def test_rating_agrees_with_one_levels_elo_and_combines_levels():
    r, _ = bench_play.rating(games("2400", 15, 0, 5))
    assert r == pytest.approx(2400 + bench_play.elo(15, 20), abs=0.1)
    both, _ = bench_play.rating(games("2400", 15, 0, 5) + games("2800", 5, 0, 15))
    assert both == pytest.approx(2600, abs=0.1)
    assert bench_play.rating(games("2400", 5, 0, 0)) is None
    assert bench_play.rating(games("skill:3", 2, 0, 3)) is None


def test_time_control():
    assert bench_play.time_control("120+1") == (120, 1)
    assert bench_play.time_control("60") == (60, 0)


class Slow:
    """Plays the first legal move and takes `seconds` of the faked clock."""

    def __init__(self, name, now, seconds):
        self.name, self.now, self.seconds, self.limits = name, now, seconds, []

    def play(self, board):
        self.limits.append(self.limit)
        self.now[0] += self.seconds
        return next(iter(board.legal_moves)), None


def test_a_clock_counts_down_adds_the_increment_and_flags(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(play.time, "perf_counter", lambda: now[0])
    white, black = Slow("white", now, 2), Slow("black", now, 4)
    game, records = play.play_game(white, black, max_plies=20, clock=(10, 1), log=lambda *a: None)
    # Black: 10 -> 7 -> 4 -> 1, then the fourth move takes 4.
    assert [x.black_clock for x in black.limits] == [10, 7, 4, 1]
    assert black.limits[1].white_clock == 8 and black.limits[0].black_inc == 1
    assert game.headers["Result"] == "1-0"
    assert game.headers["TerminationDetail"] == "Black loses on time"
    assert game.headers["TimeControl"] == "10+1"
    assert len(records) == 7


def test_level_spec():
    assert bench_play.level_spec("2800") == "stockfish:2800"
    assert bench_play.level_spec("stockfish") == "stockfish"
    assert bench_play.level_spec("sfnodes:4000") == "sfnodes:4000"
