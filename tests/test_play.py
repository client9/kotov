import io
import time

import chess
import chess.pgn

import play
import uci


def test_self_play_game_finishes_with_legal_pgn():
    us = play.Ours(depth=1)
    game, records = play.play_game(us, us, moves="e4 e5", max_plies=16)
    assert records and all(r["analysis"] for r in records)
    pgn = str(game)
    back = chess.pgn.read_game(io.StringIO(pgn))
    board = back.board()
    for mv in back.mainline_moves():
        assert mv in board.legal_moves
        board.push(mv)
    assert len(board.move_stack) == 2 + len(records)
    # Our comments and the alternatives' variations survive the round trip.
    node = back.variations[0].variations[0].variations[0]      # first move of ours
    assert "%" in node.comment
    assert len(node.parent.variations) > 1


def test_game_ends_by_rule():
    us = play.Ours(depth=1, explain=False)
    # White mates in one: Qxf7#.
    game, records = play.play_game(us, us, moves="e4 e5 Bc4 Nc6 Qh5 Nf6", max_plies=4)
    assert game.headers["Result"] == "1-0"
    assert records[0]["san"] == "Qxf7#"
    assert "checkmate" in game.end().comment


def test_comment_for_empty_generator_position():
    # Symmetric pawn ending: the candidate generator suggests nothing; play still moves.
    board = chess.Board("8/2p5/3k4/8/8/3K4/2P5/8 w - - 0 1")
    mv, info = play.Ours(depth=1).play(board)
    assert mv in board.legal_moves
    assert play.comment(info).startswith(f"{info['analysis']['ranked'][0]['win']:.0f}%")


def run_uci(commands, wait=5.0):
    lines = []
    e = uci.Engine(out=lines.append)
    for c in commands:
        e.handle(c)
    deadline = time.time() + wait
    while time.time() < deadline and not any(x.startswith("bestmove") for x in lines):
        time.sleep(0.05)
    return lines


def test_uci_handshake():
    lines = run_uci(["uci", "isready"])
    assert lines[0].startswith("id name")
    assert "uciok" in lines and lines[-1] == "readyok"


def test_uci_go_depth_gives_legal_bestmove():
    lines = run_uci(["position startpos moves e2e4 e7e5 g1f3", "go depth 1"])
    best = [x for x in lines if x.startswith("bestmove")]
    assert len(best) == 1
    board = chess.Board()
    for u in ("e2e4", "e7e5", "g1f3"):
        board.push_uci(u)
    assert chess.Move.from_uci(best[0].split()[1]) in board.legal_moves
    assert any(x.startswith("info depth 1 score") for x in lines)


def test_uci_stop_answers_once():
    lines = []
    e = uci.Engine(out=lines.append)
    e.handle("position fen r1bqkb1r/p4pp1/2p2n1p/n3p1N1/8/8/PPPPBPPP/RNBQK2R w KQkq - 0 9")
    e.handle("go infinite")
    time.sleep(0.5)
    e.handle("stop")
    e.stop(wait=True)
    best = [x for x in lines if x.startswith("bestmove")]
    assert len(best) == 1
    board = chess.Board("r1bqkb1r/p4pp1/2p2n1p/n3p1N1/8/8/PPPPBPPP/RNBQK2R w KQkq - 0 9")
    assert chess.Move.from_uci(best[0].split()[1]) in board.legal_moves


def test_export_reads_our_comments_back():
    import export
    us = play.Ours(depth=1)
    game, _ = play.play_game(us, us, moves="e4 e5", max_plies=6)
    data = export.game_data(chess.pgn.read_game(io.StringIO(str(game))))
    ours = [p for p in data["plies"][1:] if p["ours"]]
    assert ours and all(p["note"].get("win") is not None and p["note"].get("kind") for p in ours)
    assert "<svg" in export.to_html(data)


def test_parse_comment_fields():
    import export
    c = export.parse_comment("99% best of several (next Kh2 84%, inaccurate): escapes check, captures Rook e1; "
                             "expects (quiet) Rxg6+ Kh8. vs Kh2: mainly material (Rxe1: +1500; Kh2: +500); "
                             "rook mobility (Rxe1: -9; Kh2: +4) favours Kh2")
    assert c["kind"] == "best of several" and c["next_move"] == "Kh2" and c["next_label"] == "inaccurate"
    assert c["reasons"] == ["escapes check", "captures Rook e1"]
    assert c["expects"] == "(quiet) Rxg6+ Kh8"
    assert c["vs"]["items"][1] == {"text": "rook mobility", "a_move": "Rxe1", "a": "-9", "b_move": "Kh2",
                                   "b": "+4", "favours": "Kh2"}
    eq = export.parse_comment("55% roughly equal: Bc4 55%, Bg5 54% (best by depth Bc4/Bc4/h3): threatens Bxd8")
    assert eq["close"] == [{"move": "Bc4", "win": 55}, {"move": "Bg5", "win": 54}]
    assert eq["best_by_depth"] == ["Bc4", "Bc4", "h3"] and eq["reasons"] == ["threatens Bxd8"]


def test_elo_and_level_report():
    import bench_play
    assert abs(bench_play.elo(5, 10)) < 1e-9                    # 50% = equal strength
    assert bench_play.elo(7.5, 10) > 150                         # 75% ~ +191
    games = [{"score": s} for s in (1, 1, 0.5, 0, 0.5, 1)]
    r = bench_play.level_report(games)
    assert (r["w"], r["d"], r["l"]) == (3, 2, 1) and r["score"] == 4.0
    assert r["elo_lo"] < r["elo_diff"] < r["elo_hi"]


def test_draw_rule_adjudicates_quiet_positions():
    class FakeReferee:
        def score(self, board):
            return 0
    us = play.Ours(depth=1, explain=False)
    game, records = play.play_game(us, us, moves="e4 e5", max_plies=40, referee=FakeReferee(),
                                   draw_rule=(0, 20, 6))
    assert game.headers["Result"] == "1/2-1/2" and len(records) == 6
