import chess

import gencache
from features import board_from_moves


def test_cache_returns_the_same_candidates(tmp_path, monkeypatch):
    b = board_from_moves("e4 e5 Nf3 Nc6 Bc4 Nf6")
    monkeypatch.delenv(gencache.ENV, raising=False)
    plain = gencache.generate(b, plans=True)
    monkeypatch.setenv(gencache.ENV, str(tmp_path / "g.sqlite"))
    monkeypatch.setattr(gencache, "_conn", None)
    first = gencache.generate(b, plans=True)      # miss: computed and stored
    second = gencache.generate(b, plans=True)     # hit: read back
    assert plain == first == second
    n = gencache._db().execute("SELECT COUNT(*) FROM gen").fetchone()[0]
    assert n == 1
    monkeypatch.setattr(gencache, "_conn", None)
