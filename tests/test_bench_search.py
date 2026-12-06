import bench_search

# Puzzle 00hpL: a king-and-pawn ending where the candidate generator suggests nothing.
ROW = {"PuzzleId": "00hpL", "FEN": "8/7p/4K2P/8/4k3/8/8/8 b - - 4 53",
       "Moves": "e4f4 e6f6 f4e4 f6g7 e4f5 g7h7 f5f6 h7g8", "Rating": "1239",
       "Themes": "crushing endgame pawnEndgame"}


def test_puzzles_are_searched_like_games_when_the_generator_is_empty():
    result = bench_search.score_puzzle(ROW)
    assert result["kind"] != "no candidates"
    assert result["search_rank"] == 0
