import io
import shutil
import subprocess
from pathlib import Path

import chess
import pytest

from bench_puzzles import (captured_square, format_summary, iter_puzzles, main,
                           open_puzzles, puzzle_position, score_hanging_piece, summarize)

FIXTURE = Path(__file__).parent / "puzzles_fixture.csv"


def fixture_rows(theme=None):
    with open(FIXTURE, newline="") as f:
        return {r["PuzzleId"]: r for r in iter_puzzles(f, theme)}


def make_row(fen, moves, pid="test", rating=1500, themes="hangingPiece"):
    return {"PuzzleId": pid, "FEN": fen, "Moves": moves, "Rating": str(rating), "Themes": themes}


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def test_iter_puzzles_filters_by_theme_and_limit():
    assert set(fixture_rows()) == {"00008", "0000D", "01zWA", "0HdXY", "0Mbjw"}
    assert "0000D" not in fixture_rows("hangingPiece")
    with open(FIXTURE, newline="") as f:
        assert len(list(iter_puzzles(f, "hangingPiece", limit=2))) == 2


@pytest.mark.skipif(not shutil.which("zstd"), reason="requires zstd")
def test_truncated_puzzle_stream_fails_on_eof_but_allows_a_row_limit(tmp_path):
    frame = subprocess.check_output(["zstd", "-qc", FIXTURE])
    path = tmp_path / "puzzles.csv.zst"
    path.write_bytes(frame + frame[:len(frame) // 2])
    with open_puzzles(path) as stream:
        assert len(list(iter_puzzles(stream, limit=1))) == 1
    with pytest.raises(subprocess.CalledProcessError):
        with open_puzzles(path) as stream:
            list(iter_puzzles(stream))


def test_puzzle_position_applies_setup_move():
    row = fixture_rows()["00008"]
    board, solution = puzzle_position(row)
    # Setup move f2g3 is Black's (Bxg3); White is now to move.
    assert board.turn == chess.WHITE
    assert board.piece_at(chess.G3) == chess.Piece(chess.BISHOP, chess.BLACK)
    assert solution[0] == chess.Move.from_uci("e6e7")


def test_captured_square_en_passant_and_quiet():
    b = chess.Board()
    for san in "e4 a6 e5 d5".split():
        b.push_san(san)
    assert captured_square(b, chess.Move.from_uci("e5d6")) == chess.D5
    assert captured_square(b, chess.Move.from_uci("g1f3")) is None


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def test_score_hit():
    # 00008: Rxe7 takes the loose rook.
    r = score_hanging_piece(fixture_rows()["00008"])
    assert r["status"] == "scored"
    assert r["target"] == "e7"
    assert r["en_prise"] and r["en_prise_top"] and r["loose"] and r["best_capture"]


def test_score_mating_capture_ranks_first():
    # 01zWA: Rxf1# takes a bishop (+330) with mate; Rxg5 would win a rook (+500).
    # Mates rank first, so the bishop tops the list.
    r = score_hanging_piece(fixture_rows()["01zWA"])
    assert r["solution"] == "Rxf1#"
    assert r["solution_mates"] is True
    assert r["en_prise"] and r["en_prise_top"] and r["best_capture"]
    assert r["en_prise_list"] == [("f1", 330), ("g5", 500)]


def test_score_miss_when_static_exchange_is_even():
    # 0Mbjw: Nxe4 is an even trade by SEE; the win comes later in the line.
    r = score_hanging_piece(fixture_rows()["0Mbjw"])
    assert r["en_prise"] is False
    assert r["solution_see"] == 0


def test_score_skips_non_capture_first_move():
    # 0HdXY: the solution starts with ...Kg6 (an intermezzo), not a capture.
    r = score_hanging_piece(fixture_rows()["0HdXY"])
    assert r["status"] == "skipped"
    assert r["target"] is None


def test_score_synthetic_elephant_gambit():
    # After 1.e4 e5 2.Nf3, the "setup" move ...d5 lets White play Nxe5.
    fen = "rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"
    r = score_hanging_piece(make_row(fen, "d7d5 f3e5"))
    assert r["target"] == "e5"
    assert r["en_prise"] and r["en_prise_top"] and r["best_capture"]
    assert r["solution_see"] == 100
    # Same position, but "solution" exd5 is an even trade: a miss.
    r = score_hanging_piece(make_row(fen, "d7d5 e4d5"))
    assert r["target"] == "d5" and r["en_prise"] is False


# ---------------------------------------------------------------------------
# Summary and CLI
# ---------------------------------------------------------------------------

def test_summarize_fixture():
    results = [score_hanging_piece(r) for r in fixture_rows("hangingPiece").values()]
    s = summarize(results)
    assert s["total"] == 4 and s["skipped"] == 1
    o = s["overall"]
    assert o["n"] == 3
    assert abs(o["en_prise"] - 2 / 3) < 1e-9       # 00008, 01zWA
    assert abs(o["en_prise_top"] - 2 / 3) < 1e-9   # 00008, 01zWA
    assert s["miss_see"] == {0: 1}                 # 0Mbjw
    assert set(s["by_rating"]) == {"500-999", "1000-1499", "1500-1999"}
    assert "target in en prise list" in format_summary(s)


def test_summarize_empty():
    s = summarize([])
    assert s["overall"]["n"] == 0 and s["overall"]["en_prise"] == 0.0
    format_summary(s)   # must not crash


def test_main_runs_on_fixture(capsys):
    main([str(FIXTURE), "--show-misses", "5"])
    out = capsys.readouterr().out
    assert "scored: 3" in out
    assert "0Mbjw" in out
