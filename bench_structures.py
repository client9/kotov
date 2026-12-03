"""
Validate the pawn-structure classifier against opening names.

Many openings lead to a known structure: the Queen's Gambit Declined Exchange
Variation to the Carlsbad, the French Advance to the French chain, and so on.
Lichess tags each game with its opening, so we can check: at moves 10, 15 and
20, does the classifier find the structure (and the side holding it) that the
opening implies? Games of all ratings are used: the structure depends on the
opening, not on the players' strength.

The expected structures are a table (EXPECTED), so the check itself is readable.
Agreement well below 100% is expected at move 10 (the structure may not have
formed yet) and at move 20 (it may have changed); the question is whether the
classifier recognises the structure when the opening produces it.

Also reports how often strong-game positions (bench_games.py positions) have a
named structure at all, and which ones.

Usage:
    python bench_structures.py data/games/games_2024-01_head.pgn
"""

import argparse
from collections import Counter, defaultdict

import chess
import chess.pgn

from structures import STRUCTURE_INFO, classify

W, B = chess.WHITE, chess.BLACK
# opening-name prefix -> (acceptable structure keys, owner of the structure (None = either))
EXPECTED = [
    ("Queen's Gambit Declined: Exchange Variation", {"carlsbad"}, W),
    ("Caro-Kann Defense: Exchange Variation", {"carlsbad"}, B),
    ("Caro-Kann Defense: Classical Variation", {"caro_kann"}, W),
    ("Caro-Kann Defense: Panov Attack", {"iqp"}, None),
    ("French Defense: Advance Variation", {"french"}, W),
    ("King's Indian Defense: Orthodox Variation", {"kid"}, W),
    ("Benoni Defense: Modern Variation", {"benoni"}, W),
    ("Dutch Defense: Stonewall", {"stonewall"}, B),
    ("Sicilian Defense: Scheveningen Variation", {"scheveningen"}, W),
    ("Sicilian Defense: Najdorf Variation", {"scheveningen", "boleslavsky", "open_sicilian"}, W),
    ("Sicilian Defense: Dragon Variation", {"open_sicilian"}, W),
    ("Ruy Lopez: Closed", {"spanish"}, W),
    ("Ruy Lopez: Morphy Defense", {"spanish"}, W),
    ("Italian Game: Giuoco Pianissimo", {"spanish"}, W),
    ("Sicilian Defense: Accelerated Dragon, Maroczy Bind", {"maroczy", "hedgehog"}, W),
    ("Tarrasch Defense", {"iqp", "hanging"}, None),
]
PLIES = (20, 30, 40)
MAX_GAMES = 300


def _expected_for(opening):
    for prefix, keys, owner in EXPECTED:
        if opening.startswith(prefix) or (prefix == "Tarrasch Defense" and "Tarrasch Defense" in opening):
            return prefix, keys, owner
    return None


def run(path, max_games=MAX_GAMES):
    stats = defaultdict(lambda: {"games": 0, **{p: Counter() for p in PLIES}})
    with open(path, encoding="utf-8", errors="replace") as f:
        while True:
            offset = f.tell()
            headers = chess.pgn.read_headers(f)
            if headers is None:
                break
            exp = _expected_for(headers.get("Opening", ""))
            if not exp or stats[exp[0]]["games"] >= max_games:
                continue
            f.seek(offset)
            game = chess.pgn.read_game(f)
            prefix, keys, owner = exp
            st = stats[prefix]
            st["games"] += 1
            board = game.board()
            for ply, mv in enumerate(game.mainline_moves(), 1):
                board.push(mv)
                if ply in PLIES:
                    found = classify(board)
                    match = [s for s in found if s["key"] in keys and (owner is None or s["owner"] == owner)]
                    st[ply]["n"] += 1
                    st[ply]["any"] += bool(match)
                    st[ply]["primary"] += bool(found and found[0] in match)
                    st[ply]["none"] += not found
                    if found and not match:
                        st[ply]["other:" + found[0]["key"]] += 1
            if all(s["games"] >= max_games for s in stats.values()) and len(stats) == len(EXPECTED):
                break
    return stats


def format_stats(stats):
    lines = [f"{'opening':<52} {'games':>5}   " + "   ".join(f"move {p // 2:>2}: found (primary)" for p in PLIES)]
    tot = {p: Counter() for p in PLIES}
    for prefix, _, _ in EXPECTED:
        st = stats.get(prefix)
        if not st or not st["games"]:
            lines.append(f"  {prefix:<50} {0:>5}   (no games in sample)")
            continue
        cells = []
        for p in PLIES:
            c = st[p]
            for k in ("n", "any", "primary"):
                tot[p][k] += c[k]
            cells.append(f"{c['any'] / c['n']:>9.0%} ({c['primary'] / c['n']:.0%})" if c["n"] else f"{'-':>15}")
        lines.append(f"  {prefix:<50} {st['games']:>5}   " + "   ".join(f"{x:>21}" for x in cells))
    lines.append(f"  {'ALL':<50} {'':>5}   " + "   ".join(
        f"{tot[p]['any'] / tot[p]['n']:>9.0%} ({tot[p]['primary'] / tot[p]['n']:.0%})".rjust(21) for p in PLIES))
    # What was found instead, at move 15
    lines += ["", "When the expected structure was not found at move 15, the classifier said:"]
    for prefix, _, _ in EXPECTED:
        st = stats.get(prefix)
        if not st or not st["games"]:
            continue
        c = st[30]
        others = [(k.split(":", 1)[1], v) for k, v in c.items() if k.startswith("other:")]
        others.sort(key=lambda kv: -kv[1])
        parts = [f"no named structure {c['none']}"] + [f"{STRUCTURE_INFO[k][0]} {v}" for k, v in others[:3]]
        lines.append(f"  {prefix:<50} " + ", ".join(parts))
    return "\n".join(lines)


def coverage(path, n_positions=600):
    from bench_games import positions_from_pgn
    pos = positions_from_pgn(path, n_positions)
    c = Counter()
    for p in pos:
        found = classify(chess.Board(p["fen"]))
        c[found[0]["name"] if found else "(none)"] += 1
    n = len(pos)
    lines = [f"Strong-game positions with a named structure: {n - c['(none)']}/{n} ({1 - c['(none)'] / n:.0%})"]
    lines += [f"  {k:<36} {v:>4} ({v / n:.0%})" for k, v in c.most_common()]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--max-games", type=int, default=MAX_GAMES)
    args = ap.parse_args(argv)
    print(format_stats(run(args.path, args.max_games)))
    print()
    print(coverage(args.path))


if __name__ == "__main__":
    main()
