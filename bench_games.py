"""
Strong-player move-prediction benchmark on Lichess games.

Positions from rated games where both players are rated >= --min-elo (default
2200) at 3+ minute time controls. For each position: is the move actually played
among the engine's top 1/3/5, (a) from the candidate generator alone and
(b) after search, for the material-only and the positional evaluation?

This is the "master games" benchmark from CLAUDE.md, with strong Lichess
players standing in for masters. Unlike puzzles, most moves here are quiet, so
it measures what the positional features add.

Positions: two per game, at plies 16..80 (moves 8-40), chosen from a hash of
the game id so runs are repeatable. Positions with a single legal move are
skipped (nothing to predict).

Sources (--source):
  lichess    rated Lichess games, both players >= 2200, 3+ minutes (mostly blitz).
             make games   (streams ~400 MB of the January 2024 database)
  broadcast  classical over-the-board games from the Lichess broadcast database,
             both players >= 2400 FIDE (default). Events whose name or time control
             says blitz/rapid/bullet/armageddon, or whose time control starts
             with a base under 30 minutes, are excluded.
             make broadcast   (January 2024, 8 MB download)
  The broadcast source is the reference: masters' moves lose 1.1 win% on average
  by Stockfish's judgement (bench_stockfish.py), the blitz sample's 4.5.

Usage:
    python bench_games.py data/broadcast/broadcast_2024-01.pgn --source broadcast --jobs 10
    python bench_games.py data/games/games_2024-01_head.pgn --positions 600 --jobs 10
"""

import argparse
import hashlib
import re
import time
from collections import defaultdict
from multiprocessing import Pool

import chess
import chess.pgn

from openings import opening

from positional import game_phase
import search
from search import EVALS
import engine

KS = (1, 3, 5)
PLY_MIN, PLY_MAX, PER_GAME = 16, 80, 2


def _qualifies(headers, min_elo, min_base):
    try:
        w, b = int(headers.get("WhiteElo", 0)), int(headers.get("BlackElo", 0))
        base = int(headers.get("TimeControl", "0+0").split("+")[0])
    except ValueError:
        return False
    return (w >= min_elo and b >= min_elo and base >= min_base
            and headers.get("Variant", "Standard") == "Standard" and "FEN" not in headers)


SOURCES = ("lichess", "broadcast")
DEFAULT_MIN_ELO = {"lichess": 2200, "broadcast": 2400}
_FAST = re.compile(r"blitz|rapid|bullet|armageddon|lightning", re.I)
_LEADING_MINUTES = re.compile(r"\s*(\d+)\s*(?:min|'|\+|\s|$)")


def _classical_master(headers, min_elo):
    """Broadcast game: both players >= min_elo, not a fast event (see module docstring)."""
    try:
        w, b = int(headers.get("WhiteElo", 0)), int(headers.get("BlackElo", 0))
    except ValueError:
        return False
    if w < min_elo or b < min_elo or headers.get("Variant", "Standard") != "Standard" or "FEN" in headers:
        return False
    tc = headers.get("TimeControl", "")
    if _FAST.search(" ".join(headers.get(k, "") for k in ("Event", "BroadcastName", "StudyName")) + " " + tc):
        return False
    m = _LEADING_MINUTES.match(tc)       # "3 + 2''", "15' + 10''", "25 min": minutes, not seconds
    return not (m and int(m.group(1)) < 30)


def parse_plies(text):
    """"0-23" -> (0, 23); None -> the default range (PLY_MIN, PLY_MAX)."""
    if not text:
        return PLY_MIN, PLY_MAX
    lo, hi = (int(x) for x in text.split("-"))
    return lo, hi


def positions_from_pgn(path, n_positions, min_elo=None, min_base=180, source="lichess", plies=None):
    """Stream games, keep qualifying ones, take PER_GAME positions from each.

    plies: (lo, hi) range of plies to sample from (default PLY_MIN-PLY_MAX, i.e. moves
    9-40; the opening slice is (0, 23), moves 1-12). Each position records the opening
    name the game was in (openings.py), if the opening table is downloaded.
    """
    ply_lo, ply_hi = plies or (PLY_MIN, PLY_MAX)
    if min_elo is None:
        min_elo = DEFAULT_MIN_ELO[source]
    keep = (lambda h: _classical_master(h, min_elo)) if source == "broadcast" \
        else (lambda h: _qualifies(h, min_elo, min_base))
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        while len(out) < n_positions:
            offset = f.tell()
            headers = chess.pgn.read_headers(f)
            if headers is None:
                break
            if not keep(headers):
                continue
            f.seek(offset)
            game = chess.pgn.read_game(f)
            moves = list(game.mainline_moves())
            if len(moves) <= ply_lo:
                continue
            gid = (headers.get("GameURL") or headers.get("Site", "")).rstrip("/").rsplit("/", 1)[-1] \
                if source == "lichess" else (headers.get("GameURL") or
                                             "|".join(headers.get(k, "") for k in ("Event", "Round", "White", "Black")))
            h = int(hashlib.sha1(gid.encode()).hexdigest(), 16)
            hi = min(ply_hi, len(moves) - 1)
            chosen = sorted({ply_lo + (h >> (16 * i)) % (hi - ply_lo + 1) for i in range(PER_GAME)})
            board = game.board()
            for ply, mv in enumerate(moves):
                if ply in chosen and board.legal_moves.count() > 1:
                    op = opening(board)
                    out.append({"game": gid, "ply": ply, "fen": board.fen(), "played": mv.uci(),
                                "elo": (int(headers["WhiteElo"]) + int(headers["BlackElo"])) // 2,
                                "opening": op["name"] if op else None,
                                "named": bool(op and op["named"])})
                board.push(mv)
    return out[:n_positions]


def phase_label(board):
    p = game_phase(board)
    if p >= 20:
        return "opening/early (phase 20-24)"
    if p >= 10:
        return "middlegame (phase 10-19)"
    return "endgame (phase 0-9)"


def score_position(args):
    pos, evals, depth = args
    board = chess.Board(pos["fen"])
    out = {**pos, "phase": phase_label(board), "legal": board.legal_moves.count()}
    for name in evals:
        _, _, positional, plans = EVALS[name]
        cands = engine.generate(board, positional=positional, plans=plans)
        if plans:
            pr = next((c for c in cands if c["uci"] == pos["played"]), None)
            out[f"{name}:played_is_plan"] = bool(pr and any(r.startswith("plan (") for r in pr["reasons"]))
            out[f"{name}:n_plan"] = sum(any(r.startswith("plan (") for r in c["reasons"]) for c in cands)
        out[f"{name}:cand"] = next((i for i, c in enumerate(cands) if c["uci"] == pos["played"]), None)
        out[f"{name}:n_cand"] = len(cands)
        r = engine.analyze(board, depth=depth, eval=name)
        out[f"{name}:search"] = next((i for i, m in enumerate(r["ranked"]) if m["uci"] == pos["played"]), None)
        out[f"{name}:kind"] = r["classification"]["kind"]
    return out


def _hit(rank, k):
    return rank is not None and rank < k


def _rates(rs, evals):
    n = len(rs)
    out = {"n": n}
    for e in evals:
        for stage in ("cand", "search"):
            for k in KS:
                out[f"{e}:{stage}@{k}"] = sum(_hit(r[f"{e}:{stage}"], k) for r in rs) / n if n else 0.0
        out[f"{e}:generated"] = sum(r[f"{e}:cand"] is not None for r in rs) / n if n else 0.0
        out[f"{e}:n_cand"] = sum(r[f"{e}:n_cand"] for r in rs) / n if n else 0.0
    return out


def summarize(results, evals):
    by_phase = defaultdict(list)
    for r in results:
        by_phase[r["phase"]].append(r)
    plan_stats = {}
    for e in evals:
        if f"{e}:n_plan" in (results[0] if results else {}):
            with_plans = [r for r in results if r[f"{e}:n_plan"]]
            sugg = sum(r[f"{e}:n_plan"] for r in with_plans)
            hits = sum(r[f"{e}:played_is_plan"] for r in with_plans)
            chance = sum(r[f"{e}:n_plan"] / r["legal"] for r in with_plans)
            plan_stats[e] = {"positions": len(with_plans), "suggestions": sugg, "hits": hits,
                             "chance_hits": chance}
    return {"plans": plan_stats,
            "overall": _rates(results, evals),
            "by_phase": {p: _rates(rs, evals) for p, rs in sorted(by_phase.items())},
            "mean_legal": sum(r["legal"] for r in results) / len(results) if results else 0}


def format_summary(s, evals):
    lines = []
    for label, r in [("all", s["overall"])] + list(s["by_phase"].items()):
        lines.append(f"{label} (n={r['n']}):")
        lines.append(f"  {'eval':<11} {'generated':>9} {'#cand':>6}   {'cand@1':>6} {'@3':>6} {'@5':>6}"
                     f"   {'srch@1':>6} {'@3':>6} {'@5':>6}")
        for e in evals:
            lines.append(f"  {e:<11} {r[f'{e}:generated']:9.1%} {r[f'{e}:n_cand']:6.1f}   "
                         + " ".join(f"{r[f'{e}:cand@{k}']:6.1%}" for k in KS) + "   "
                         + " ".join(f"{r[f'{e}:search@{k}']:6.1%}" for k in KS))
        lines.append("")
    for e, p in s["plans"].items():
        if p["positions"]:
            lines.append(f"Plans ({e}): {p['positions']} positions had plan candidates ({p['suggestions']} moves). "
                         f"The move played was one of them in {p['hits']} "
                         f"({p['hits'] / p['positions']:.0%}); random moves would match ~{p['chance_hits']:.0f}.")
    lines.append(f"Average legal moves per position: {s['mean_legal']:.1f} "
                 f"(random top-5 would be ~{5 / s['mean_legal']:.0%}).")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--positions", type=int, default=600)
    ap.add_argument("--plies", default=None, metavar="LO-HI",
                    help=f"plies to sample from (default {PLY_MIN}-{PLY_MAX}; opening slice: 0-23)")
    ap.add_argument("--source", choices=SOURCES, default="lichess")
    ap.add_argument("--min-elo", type=int, default=None, help="default: 2200 lichess, 2400 broadcast")
    ap.add_argument("--depth", type=int, default=search.DEFAULT_DEPTH)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--evals", default="material,positional")
    ap.add_argument("--no-cache", action="store_true",
                    help="don't cache generate() results on disk (gencache.py)")
    ap.add_argument("--rust", action="store_true", help="the Rust engine (engine.py) instead of the Python reference")
    args = ap.parse_args(argv)
    if args.rust:
        engine.use_rust()
    if not args.no_cache:
        import gencache
        gencache.enable()
    evals = args.evals.split(",")

    t0 = time.time()
    min_elo = args.min_elo or DEFAULT_MIN_ELO[args.source]
    positions = positions_from_pgn(args.path, args.positions, min_elo, source=args.source,
                                   plies=parse_plies(args.plies))
    work = [(p, evals, args.depth) for p in positions]
    if args.jobs > 1:
        with Pool(args.jobs) as pool:
            results = pool.map(score_position, work, chunksize=4)
    else:
        results = [score_position(w) for w in work]
    print(f"Positions: {len(results)} from {len({p['game'] for p in positions})} games "
          f"({args.source}, both players >= {min_elo}), depth {args.depth} ({time.time() - t0:.0f}s wall)\n")
    print(format_summary(summarize(results, evals), evals))


if __name__ == "__main__":
    main()
