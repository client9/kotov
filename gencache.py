"""
Disk cache for candidates.generate(), used by the search during benchmarks.

90% of search time is generate() (profiled: the one-reply safety check on every
legal move). Most experiments change only the search, so the candidates of a
position don't change between runs. This cache stores them on disk.

Enabled only when the environment variable HC_GEN_CACHE names a cache file (the
benchmarks set it; normal use is uncached). The key includes a hash of every
file generate() depends on plus candidates.py's tuning constants, so editing the
generator, the features, the evaluation or the weights starts a fresh cache;
results can't go stale silently. Runtime overrides of other module constants
are NOT seen, so don't monkeypatch generator internals with the cache on.

Stored per position: the candidates' uci, SAN and reasons (all the search uses).
"""

import hashlib
import json
import os
import sqlite3
import zlib

import candidates

HERE = os.path.dirname(os.path.abspath(__file__))
DEPS = ("candidates.py", "features.py", "positional.py", "structures.py", "fitted_weights.json")
ENV = "HC_GEN_CACHE"
DEFAULT_PATH = os.path.join(HERE, "data", "cache", "generate.sqlite")

_conn = None
_version = None


def _code_version():
    h = hashlib.sha1()
    for name in DEPS:
        with open(os.path.join(HERE, name), "rb") as f:
            h.update(f.read())
    consts = (candidates.MAX_PER_THREAT_ANSWER, candidates.POSITIONAL_SUGGESTIONS,
              candidates.PLAN_SUGGESTIONS)
    h.update(repr(consts).encode())
    return h.hexdigest()[:16]


def _db():
    global _conn, _version
    if _conn is None:
        path = os.environ[ENV]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _conn = sqlite3.connect(path, timeout=60, isolation_level=None)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=OFF")
        _conn.execute("CREATE TABLE IF NOT EXISTS gen (k TEXT PRIMARY KEY, v BLOB)")
        _version = _code_version()
    return _conn


def generate(board, positional=True, plans=False):
    """generate() as a list of {"uci", "move", "reasons"}; cached when HC_GEN_CACHE is set."""
    if not os.environ.get(ENV):
        return _compact(candidates.generate(board, positional=positional, plans=plans))
    db = _db()
    key = f"{_version}|{int(positional)}{int(plans)}|{board.fen()}"
    row = db.execute("SELECT v FROM gen WHERE k = ?", (key,)).fetchone()
    if row:
        return [{"uci": u, "move": m, "reasons": r} for u, m, r in json.loads(zlib.decompress(row[0]))]
    out = _compact(candidates.generate(board, positional=positional, plans=plans))
    blob = zlib.compress(json.dumps([(c["uci"], c["move"], c["reasons"]) for c in out]).encode())
    db.execute("INSERT OR IGNORE INTO gen VALUES (?, ?)", (key, blob))
    return out


def _compact(cands):
    return [{"uci": c["uci"], "move": c["move"], "reasons": c["reasons"]} for c in cands]


def enable(path=DEFAULT_PATH):
    """Turn the cache on for this process and the worker processes it starts."""
    os.environ[ENV] = path
