"""
Match runner: our engine against Stockfish at set strength levels (phase 2 of
docs/plan-games.md).

Openings: balanced positions after 6-8 plies, built by walking the opening book
(book.py: master games from 2024-03 to 2025-02, so the test months 2024-01/02 stay
clean), each move picked in proportion to how often masters played it, kept only if
the referee rates the position within ±OPENING_CP. Every opening is played twice
with colours swapped, at every level.

Per level: score, Elo difference with a 95% interval, how games ended; per game the
PGN (viewable with export.py). Summary: our time per move (book / out of book), and
the referee's loss for our moves by phase (Lichess scale: 10 inaccuracy, 20 mistake,
30 blunder).

Usage:
    python bench_play.py --levels 1320 1600 2000 --openings 10      # the sweep (20 games per level)
    python bench_play.py --levels skill:3 --openings 5 --depth 2     # Stockfish Skill Level 3
Output: data/played/<run>/ (PGNs, results.json, summary.txt).
"""

import argparse
import datetime
import json
import math
import os
import random
from argparse import Namespace
from multiprocessing import Pool

import chess
import chess.engine

import book
import play
import rust_client

OPENING_CP = 60
DRAW_RULE = (80, 20, 10)     # after ply 80, referee within ±20 cp for 10 plies: draw
MATE_CP = play.MATE_CP


def win_white(cp):
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def make_openings(n, seed, referee_nodes):
    """n distinct balanced book lines of 6-8 plies (SAN strings)."""
    rng = random.Random(seed)
    ref = chess.engine.SimpleEngine.popen_uci("stockfish")
    seen, out, tries = set(), [], 0
    try:
        while len(out) < n and tries < 50 * n:
            tries += 1
            b, sans = chess.Board(), []
            for _ in range(rng.choice((6, 7, 8))):
                moves = book.lookup(b)
                if not moves:
                    break
                m = rng.choices(moves, weights=[x["games"] for x in moves])[0]
                sans.append(m["san"])
                b.push_uci(m["uci"])
            if len(sans) < 6 or b.epd() in seen:
                continue
            cp = ref.analyse(b, chess.engine.Limit(nodes=referee_nodes))["score"].white().score(mate_score=MATE_CP)
            if abs(cp) <= OPENING_CP:
                seen.add(b.epd())
                out.append({"moves": " ".join(sans), "referee_cp": cp})
    finally:
        ref.quit()
    return out


def level_spec(level):
    return level if ":" in str(level) else f"stockfish:{level}"


def play_one(job):
    """Worker: one game. Returns a summary dict (no analysis dicts, to keep results small)."""
    args = Namespace(depth=job["depth"], book_choice="popular", no_book=False, seed=job["seed"],
                     no_explain=False, movetime=job["movetime"], play_mode=job.get("play_mode", False))
    us = play.make_player("us", args)
    them = play.make_player(level_spec(job["level"]), args)
    referee = play.Referee(job["referee_nodes"])
    white, black = (us, them) if job["us_white"] else (them, us)
    try:
        game, records = play.play_game(white, black, moves=job["opening"], max_plies=2 * job["max_moves"],
                                       referee=referee, log=lambda *a: None, draw_rule=DRAW_RULE)
    finally:
        for p in (us, them, referee):
            p.close()
    game.headers["Event"] = f"human-chess vs {them.name}"
    game.headers["Round"] = str(job["index"] + 1)
    path = os.path.join(job["out"], f"{job['index'] + 1:03d}_{play._slug(str(job['level']))}_"
                                    f"{'w' if job['us_white'] else 'b'}.pgn")
    with open(path, "w") as f:
        print(game, file=f, end="\n\n")
    result = game.headers["Result"]
    ours = {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}.get(result, 0.5)
    if not job["us_white"]:
        ours = 1 - ours
    moves, prev_w = [], None
    for r in records:
        w = None if r["referee_cp"] is None else win_white(r["referee_cp"])
        mine = r["player"] == us.name
        if mine:
            loss = None
            if w is not None and prev_w is not None:
                loss = (prev_w - w) if r["side"] == "white" else (w - prev_w)
            a = r["analysis"] or {}     # None in play mode (the UCI engine reports no analysis)
            moves.append({"ply": r["ply"], "san": r["san"], "seconds": r["seconds"],
                          "phase": rust_client.game_phase(chess.Board(r["fen_before"])),
                          "book": bool(a.get("book") and a["book"]["chosen"]),
                          "kind": a.get("classification", {}).get("kind", "unknown (play mode)"),
                          "loss": loss})
        if w is not None:
            prev_w = w
    return {"index": job["index"], "level": job["level"], "us_white": job["us_white"], "opening": job["opening"],
            "result": result, "score": ours, "termination": game.headers.get("TerminationDetail", ""),
            "plies": len(records), "pgn": path, "our_moves": moves}


def elo(score, n):
    p = min(max(score / n, 0.5 / n), 1 - 0.5 / n)
    return -400 * math.log10(1 / p - 1)


def level_report(games):
    n = len(games)
    w = sum(g["score"] == 1 for g in games)
    d = sum(g["score"] == 0.5 for g in games)
    l = n - w - d
    s = w + d / 2
    p = s / n
    var = sum((g["score"] - p) ** 2 for g in games) / n
    se = math.sqrt(var / n) if n > 1 else 0
    clip = lambda x: min(max(x, 0.5 / n), 1 - 0.5 / n)       # all won or all lost: se = 0
    lo, hi = clip(p - 1.96 * se), clip(p + 1.96 * se)
    e = elo(s, n)
    e_lo, e_hi = (-400 * math.log10(1 / x - 1) for x in (lo, hi))
    return {"n": n, "w": w, "d": d, "l": l, "score": s, "pct": 100 * p, "elo_diff": e, "elo_lo": e_lo, "elo_hi": e_hi}


def phase_name(m):
    if m["book"]:
        return "book"
    if m["phase"] >= 16:
        return "middlegame (phase 16-24)"
    if m["phase"] >= 7:
        return "late middlegame (7-15)"
    return "endgame (0-6)"


def summary(results, levels):
    lines = []
    lines.append(f"{'level':<12} {'games':>5}  {'W-D-L':>9}  {'score':>6}  {'Elo vs level (95%)':>24}")
    for lv in levels:
        g = [r for r in results if r["level"] == lv]
        if not g:
            continue
        x = level_report(g)
        name = f"SF {lv}" if ":" not in str(lv) else str(lv)
        lines.append(f"{name:<12} {x['n']:>5}  {x['w']:>3}-{x['d']}-{x['l']:<3}  {x['pct']:5.1f}%  "
                     f"{x['elo_diff']:+6.0f} ({x['elo_lo']:+.0f} .. {x['elo_hi']:+.0f})")
    lines.append("")
    ends = {}
    for r in results:
        t = r["termination"]
        key = ("adjudicated decisive" if t.startswith("referee eval beyond") else
               "adjudicated draw" if t.startswith("referee eval within") else t)
        ends[key] = ends.get(key, 0) + 1
    lines.append("How games ended: " + ", ".join(f"{k} {v}" for k, v in sorted(ends.items(), key=lambda kv: -kv[1])))
    lines.append(f"Mean game length: {sum(r['plies'] for r in results) / len(results):.0f} plies after the opening")
    lines.append("")
    lines.append("Our moves by phase (referee loss in win% for the side to move):")
    lines.append(f"  {'phase':<26} {'moves':>6} {'sec/move':>8} {'mean loss':>9} {'?! 10+':>7} {'? 20+':>6} {'?? 30+':>7}")
    allm = [m for r in results for m in r["our_moves"]]
    order = ["book", "middlegame (phase 16-24)", "late middlegame (7-15)", "endgame (0-6)"]
    for ph in order + ["all"]:
        ms = allm if ph == "all" else [m for m in allm if phase_name(m) == ph]
        if not ms:
            continue
        ls = [m["loss"] for m in ms if m["loss"] is not None]
        mean = sum(ls) / len(ls) if ls else float("nan")
        c = lambda t, u=None: sum(1 for x in ls if x >= t and (u is None or x < u))
        lines.append(f"  {ph:<26} {len(ms):>6} {sum(m['seconds'] for m in ms) / len(ms):8.1f} {mean:9.1f} "
                     f"{c(10, 20):>7} {c(20, 30):>6} {c(30):>7}")
    lines.append("")
    lines.append("Our blunders (loss >= 30) by our classification of the move:")
    kinds = {}
    for m in allm:
        if m["loss"] is not None and m["loss"] >= 30:
            kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    lines.append("  " + (", ".join(f"{k}: {v}" for k, v in kinds.items()) or "none"))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--levels", nargs="+", default=["1320", "1600", "2000"])
    ap.add_argument("--openings", type=int, default=10, help="openings per level (each played with both colours)")
    ap.add_argument("--depth", type=int, default=rust_client.DEFAULT_DEPTH)
    ap.add_argument("--movetime", type=float, default=0.2, help="Stockfish seconds per move")
    ap.add_argument("--referee-nodes", type=int, default=play.REFEREE_NODES)
    ap.add_argument("--max-moves", type=int, default=150)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out")
    ap.add_argument("--play-mode", action="store_true",
                    help="our engine through the UCI engine in play mode (as a GUI plays it), the same "
                         "--movetime as Stockfish; book moves aren't marked and moves aren't classified")
    args = ap.parse_args()
    rust_client.check_binary()
    out = args.out or os.path.join(play.PLAYED_DIR, "sweep-" + datetime.datetime.now().strftime("%Y%m%d-%H%M"))
    os.makedirs(out, exist_ok=True)
    openings = make_openings(args.openings, args.seed, args.referee_nodes)
    print(f"{len(openings)} openings:", "; ".join(o["moves"] for o in openings), flush=True)
    jobs = []
    for lv in args.levels:
        for o in openings:
            for us_white in (True, False):
                jobs.append({"index": len(jobs), "level": lv, "opening": o["moves"], "us_white": us_white,
                             "depth": args.depth, "movetime": args.movetime, "referee_nodes": args.referee_nodes,
                             "max_moves": args.max_moves, "seed": args.seed, "out": out,
                             "play_mode": args.play_mode})
    results = []
    # multiprocessing.Pool, not ProcessPoolExecutor: the latter checks
    # os.sysconf("SC_SEM_NSEMS_MAX") at start, which the macOS sandbox refuses.
    with Pool(args.jobs) as pool:
        for r in pool.imap_unordered(play_one, jobs, chunksize=1):
            results.append(r)
            print(f"[{len(results)}/{len(jobs)}] {r['level']} {'W' if r['us_white'] else 'B'} {r['result']:7} "
                  f"({r['termination']}, {r['plies']} plies)  {r['opening']}", flush=True)
    results.sort(key=lambda r: r["index"])
    with open(os.path.join(out, "results.json"), "w") as f:
        json.dump({"args": vars(args), "openings": openings, "engine": play.engine_version(), "games": results}, f,
                  indent=1)
    text = summary(results, args.levels)
    with open(os.path.join(out, "summary.txt"), "w") as f:
        f.write(text + "\n")
    print("\n" + text)
    print(f"\nsaved {out}")


if __name__ == "__main__":
    main()
