from uci_depths import parse_depths


def test_parse_depths_skips_bounds_and_the_last_line():
    lines = [
        "info string NNUE disabled",
        "info depth 1 seldepth 1 score cp 20 nodes 40 nps 40000 pv e2e4",
        "info depth 2 seldepth 2 score cp 15 nodes 110 nps 55000 pv e2e4 e7e5",
        "info depth 3 seldepth 4 score cp 60 lowerbound nodes 150 nps 50000 pv d2d4",
        "info depth 3 seldepth 4 score cp 30 nodes 230 nps 57500 pv d2d4 d7d5 c2c4",
        # Repeated depth (another PV line of the same iteration): the first one counts.
        "info depth 3 seldepth 4 score cp 30 nodes 260 nps 57500 pv d2d4 d7d5 c2c4",
        # The iteration the search was stopped in (Stockfish 11) or a repeat (Clockwork).
        "info depth 4 seldepth 6 score cp 25 nodes 900 nps 60000 pv d2d4",
        "bestmove d2d4 ponder d7d5",
    ]
    assert parse_depths(lines) == {1: 40, 2: 110, 3: 230}


def test_parse_depths_ignores_lines_without_a_pv():
    lines = [
        "info depth 1 currmove e2e4 currmovenumber 1",
        "info depth 1 seldepth 1 score cp 20 nodes 40 pv e2e4",
        "info depth 2 seldepth 2 score cp 15 nodes 110 pv e2e4 e7e5",
        "bestmove e2e4",
    ]
    assert parse_depths(lines) == {1: 40}
