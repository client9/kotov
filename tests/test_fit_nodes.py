"""fit_nodes.py: the 50% node count from a two-count match."""

import pytest

import fit_nodes


def games(level, opening, scores):
    return [{"level": level, "opening": opening, "score": s} for s in scores]


def test_the_50_percent_point_lies_between_the_counts_in_log_nodes():
    # 75% at 1,000 nodes and 25% at 4,000: symmetric, so even at 2,000.
    run = (games("nodes:1000:x", "a", [1, 1, 1, 0]) + games("nodes:4000:x", "a", [1, 0, 0, 0])
           + games("nodes:1000:x", "b", [1, 0.5, 0.5, 1]) + games("nodes:4000:x", "b", [0, 0.5, 0.5, 0]))
    table, counts = fit_nodes.by_opening(run)
    assert counts == [1000, 4000]
    p1, p2, x, per_doubling = fit_nodes.fit(table, counts)
    assert (p1, p2) == (0.75, 0.25)
    assert x == pytest.approx(2000)
    assert per_doubling == pytest.approx(fit_nodes.elo(0.75))
    (lo, hi), _ = fit_nodes.bootstrap(table, counts, rounds=200)
    assert lo <= x <= hi


def test_levels_name_the_node_count_and_two_counts_are_required():
    assert fit_nodes.level_nodes("sfnodes:3400") == 3400
    assert fit_nodes.level_nodes("nodes:62000:data/cache/engines/clockwork") == 62000
    with pytest.raises(ValueError):
        fit_nodes.by_opening(games("nodes:1000:x", "a", [1]))
