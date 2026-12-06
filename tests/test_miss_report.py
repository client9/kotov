import json

import miss_report


def cand(uci, win, sf_win, loss, move=None):
    return {"move": move or uci, "uci": uci, "win": win, "sf_win": sf_win, "loss": loss,
            "pv": [move or uci], "pv_uci": [uci], "reasons": ""}


def test_classify_causes():
    chosen = cand("e2e4", 60, 30, 40)
    assert miss_report.classify(cand("e2e4", 60, 88, 2), None, False) == "our move also good"
    assert miss_report.classify(chosen, cand("d2d4", 55, 70, 0), False) == "good move searched"
    assert miss_report.classify(chosen, None, True) == "cut from the root"
    assert miss_report.classify(chosen, None, False) == "not generated"


def test_which_side_is_wrong():
    good = lambda win: cand("d2d4", win, 70, 0)
    assert miss_report.which_wrong(cand("e2e4", 60, 30, 40), good(55)) == "both"
    assert miss_report.which_wrong(cand("e2e4", 35, 30, 40), good(55)) == "good move underrated"
    assert miss_report.which_wrong(cand("e2e4", 60, 30, 40), good(68)) == "our move overrated"
    assert miss_report.which_wrong(cand("e2e4", 35, 30, 40), good(68)) == "near-tie"


def test_origin_names_the_move_number():
    src = {"run": "sweep-1", "game": "009_1320_w.pgn"}
    assert miss_report.origin(dict(src, ply=1)) == "sweep-1/009_1320_w.pgn, move 1."
    assert miss_report.origin(dict(src, ply=118)) == "sweep-1/009_1320_w.pgn, move 59..."


def test_position_ids_follow_the_frozen_files():
    sources = miss_report.position_sources()
    for name, path in miss_report.POSITION_SETS:
        positions = json.load(open(path))["positions"]
        assert sources[positions[0]["fen"]]["id"] == f"{name}-0001"
        assert sources[positions[122]["fen"]]["id"] == f"{name}-0123"


def line(cls):
    return {"trace": [{"ply": 1, "move": "e5", "puzzle": None, "sf": 30.0, "ours": 55.0}],
            "diverge": None, "missed": None, "end_fen": "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2",
            "end_sf": 30.0, "class": cls}


def case(source, **meta):
    chosen, good = cand("e2e4", 60, 30, 40, "e4"), cand("d2d4", 55, 70, 0, "d4")
    return dict(meta, source=source, fen="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", us=True,
                cands=[chosen, good], n_gen=20, best_san="d4", best_sf=70.0, ref_san="d4", ref_uci="d2d4",
                ref_sf=70.0, ref_gen_rank=2, chosen="e4", chosen_uci="e2e4", loss=40.0, good="d2d4",
                cause="good move searched", which="both", our_line=line("end misjudged"),
                good_line=line("line astray"), refutation="1... e5")


def test_pages_render_ids_and_summary():
    page = miss_report.to_html([case("positions", id="A-0007", origin="sweep-1/009_1320_w.pgn, move 5.")],
                               "pos.json", "positions", 1000, 20)
    assert 'id="A-0007"' in page and "move 5." in page and "&minus;40 win%" in page
    assert 'data-f="good-move-searched both our-line-end-misjudged good-line-line-astray"' in page
    page = miss_report.to_html([case("puzzles", id="00Vt0", rating=885, themes=["fork"], plies=3,
                                     puzzle_line="1. d4 d5 2. c4")], "search.json", "puzzles", 2000)
    assert 'id="p-00Vt0"' in page and "lichess.org/training/00Vt0" in page and "instead of" in page
