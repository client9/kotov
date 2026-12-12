import json

import chess
import chess.pgn

import bench_positions
import eval_corpus


def test_openings_that_share_a_position_stay_together():
    groups = bench_positions.opening_groups({"a": {1, 2}, "b": {3}, "c": {2, 4}, "d": {4}, "e": {5}})
    assert groups == [["a", "c", "d"], ["b"], ["e"]]


def _run(tmp_path, games):
    run = tmp_path / "data" / "played" / "sweep-x"
    run.mkdir(parents=True)
    records = []
    for i, sans in enumerate(games):
        game = chess.pgn.Game()
        node = game
        for san in sans.split():
            node = node.add_variation(node.board().parse_san(san))
        pgn = run / f"{i:03}.pgn"
        pgn.write_text(str(game))
        n = len(sans.split())
        records.append({"pgn": str(pgn), "opening": " ".join(sans.split()[:2]),
                        "our_moves": [{"ply": p, "book": p <= 2} for p in range(1, n + 1, 2)]})
    (run / "results.json").write_text(json.dumps({"games": records}))
    return run


def test_a_half_set_and_the_training_games_share_no_position(tmp_path, monkeypatch):
    run = _run(tmp_path, ["e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7", "d4 d5 c4 e6 Nc3 Nf6 Bg5 Be7 e3 O-O",
                          "c4 e5 Nc3 Nf6 g3 d5 cxd5 Nxd5 Bg2 Nb6", "Nf3 d5 g3 c5 Bg2 Nc6 O-O e5 d3 Nf6"])
    halves = bench_positions.opening_halves([str(run)], 1)
    assert sorted(halves[0] + halves[1]) == ["Nf3 d5", "c4 e5", "d4 d5", "e4 e5"]
    assert len(halves[0]) == len(halves[1]) == 2

    monkeypatch.setattr(bench_positions.rust_client, "game_phase", lambda board: 24)
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "data" / "positions" / "half.json"
    bench_positions.build([str(run)], 100, 1, str(out), half=1)
    built = json.loads(out.read_text())
    assert built["openings"] == halves[0]
    test = {chess.Board(p["fen"]).epd() for p in built["positions"]}
    train = eval_corpus.from_games([str(run)])
    assert len(test) == 8
    assert len({group for _, group in train}) == 2
    assert not test & {chess.Board(fen).epd() for fen, _ in train}
