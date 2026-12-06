"""
The engine behind the Python tools (benchmarks, games, reports, the weight fit): the Rust
engine (rust-engine/, through rust_client.py), by default, or the frozen Python reference
(search.py, candidates.py, positional.py, features.py) with --python. Engine changes are made
in Rust (CLAUDE.md); the Python engine stays as the parity reference.

    import engine
    engine.add_argument(ap); ...; engine.configure(ap.parse_args())   # a script's --python
    engine.rust()                          # True unless --python
    engine.analyze(board, fallback_all=True)
    engine.generate(board, positional=True, plans=False)
    engine.breakdown(board, us)            # positional.evaluate_breakdown's terms
    engine.hanging(board, colour), engine.trapped(board, colour)
    engine.switch("REPLY_WIDTH")           # a search setting by its search.py name

The choice is kept in the HUMAN_CHESS_ENGINE environment variable ("rust" or "python"), so
worker processes (multiprocessing starts them fresh) use the same engine as the script that
started them.
"""

import os

import chess

ENV = "HUMAN_CHESS_ENGINE"


def add_argument(ap):
    """The --python option shared by the scripts."""
    ap.add_argument("--python", action="store_true",
                    help="the frozen Python reference engine instead of the Rust engine (engine.py)")


def configure(args):
    use_rust(not getattr(args, "python", False))


def use_rust(on=True):
    """Drive the Rust engine (checks that the build is current) or the Python reference."""
    if on:
        import rust_client
        rust_client.check_binary()
    os.environ[ENV] = "rust" if on else "python"


def rust():
    return os.environ.get(ENV, "rust") != "python"


def name():
    return "Rust" if rust() else "Python"


def analyze(board, **kw):
    """search.analyze_moves(board, **kw): the board's move stack is the game history."""
    if rust():
        import rust_client
        return rust_client.analyze_board(board, **kw)
    import search
    return search.analyze_moves(board, **kw)


def generate(board, positional=True, plans=False):
    """The candidate generator's list, best first (candidates.generate; cached by gencache
    when it is enabled). Each row has at least move, uci and reasons (gencache keeps only
    those; Rust sends every field of candidates.generate)."""
    if rust():
        import rust_client
        return rust_client.candidates(board, positional=positional, plans=plans)
    import gencache
    return gencache.generate(board, positional=positional, plans=plans)


def breakdown(board, us):
    """Material and the scored terms from `us`'s side: {"phase", "material", "positional",
    "total", "terms": [{"term", "label", "cp"}]} (positional.evaluate_breakdown)."""
    if rust():
        import rust_client
        e = rust_client.evaluate(board.fen())
        sign = 1 if us == chess.WHITE else -1
        return {"phase": e["phase"], "material": sign * e["material"],
                "positional": sign * e["positional"], "total": sign * e["total"],
                "terms": [{"term": t["term"], "label": t["label"], "cp": sign * t["cp"]}
                          for t in e["scored"]]}
    import positional
    return positional.evaluate_breakdown(board, us)


def _summary(board):
    import rust_client
    return rust_client.features(fen=board.fen())


def hanging(board, colour):
    """{"loose": [...], "en_prise": [...]} for `colour`'s pieces (features.hanging)."""
    if rust():
        return _summary(board)["sides"][colour]["hanging"]
    import features
    return features.hanging(board, colour)


def trapped(board, colour):
    """`colour`'s trapped pieces (features.trapped)."""
    if rust():
        return _summary(board)["sides"][colour]["trapped"]
    import features
    return features.trapped(board, colour)


def switch(name):
    """A search setting by its search.py name, e.g. "REPLY_WIDTH"."""
    if rust():
        import rust_client
        return rust_client.switches()[name]
    import search
    return getattr(search, name)
