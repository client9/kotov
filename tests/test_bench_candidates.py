from pathlib import Path

from bench_candidates import format_summary, score_puzzle, summarize
from bench_puzzles import iter_puzzles
from rust_client import MATE

FIXTURE = Path(__file__).parent / "puzzles_fixture.csv"


def _rows():
    with open(FIXTURE, newline="") as f:
        return {r["PuzzleId"]: r for r in iter_puzzles(f)}


def test_bench_scores_fixture():
    rows = _rows()
    r = score_puzzle(rows["00008"], positional=False)
    assert r["solution"] == "Rxe7" and r["rank"] == 0
    r = score_puzzle(rows["01zWA"], positional=False)            # mate in one
    assert r["rank"] == 0
    s = summarize([score_puzzle(row, positional=False) for row in rows.values()])
    assert s["overall"]["n"] == 5
    assert "top5" in format_summary(s)


def test_bench_any_mate_in_one_counts():
    # 00l3p: the solution is Qxf4#, but Qg4# also mates and ranks first. Lichess accepts any
    # mate-in-1, so this counts as rank 0.
    row = {"PuzzleId": "00l3p", "FEN": "3q4/1p6/p4N2/5QPk/4Pn2/2P4r/1P3K2/8 b - - 4 40",
           "Moves": "h5h4 f5f4", "Rating": "976", "Themes": "endgame hangingPiece mate mateIn1 oneMove"}
    r = score_puzzle(row, positional=False)
    assert r["solution"] == "Qxf4#"
    assert [m for m, sc in r["top"] if sc >= MATE] == ["Qg4#", "Qxf4#"]
    assert r["rank"] == 0
