import sqlite3

import chess
import chess.engine

import bench_stockfish


def test_cache_distinguishes_a_position_with_repetition_history(monkeypatch):
    class Engine:
        def configure(self, options):
            pass

        def analyse(self, board, limit, root_moves):
            next_board = board.copy()
            next_board.push(root_moves[0])
            score = 0 if next_board.is_repetition(3) else 423
            return {"score": chess.engine.PovScore(chess.engine.Cp(score), board.turn),
                    "pv": root_moves}

    with sqlite3.connect(":memory:") as database:
        database.execute("CREATE TABLE sf (k TEXT PRIMARY KEY, win REAL, best TEXT)")
        monkeypatch.setattr(bench_stockfish, "_db", database)
        monkeypatch.setattr(bench_stockfish, "_engine", Engine())
        board = chess.Board("7k/8/8/8/8/8/8/R5K1 b - - 0 1")
        for uci in "h8g8 a1a2 g8h8 a2a1 h8g8 a1a2 g8h8".split():
            board.push_uci(uci)
        move = chess.Move.from_uci("a2a1")
        assert bench_stockfish._analyse(board, move)[0] == 50
        assert bench_stockfish._analyse(chess.Board(board.fen()), move)[0] > 80
        assert bench_stockfish._analyse(board, move)[0] == 50
