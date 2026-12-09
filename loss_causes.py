"""
Why does our move lose? Search errors (our line is refuted) vs evaluation errors (the line
ends are misjudged), and which of Stockfish 11's evaluation categories see the difference.

For each game position where our move (A) loses >= 5 win% to Stockfish's best (B), from
`gap_study.py run` rows: our main line for A and for B (B's line from a search after B when
it wasn't re-searched); at each line's end our static evaluation (named terms), Stockfish
(bench_stockfish's limit and cache) and SF11's static evaluation by category (its `eval`
command; SF11 is GPL: used as a measuring tool only). All from the root side's view.
Cause: "our line refuted" if Stockfish values A's line end 10+ win% above A itself; "line
for best too pessimistic" if it values B's line end 10+ below B; else "ends misjudged".

Input: `gap_study.py run` rows, or `bench_positions.py run --save` rows (Stockfish's value of
each move then comes from bench_stockfish's cache). `--set NAME=VALUE` switches the search,
`--play` searches as games do (no threat search, no explanation pass); our move must be the
one in the rows (positions where it isn't are skipped and counted).

Usage:
    python loss_causes.py run data/cache/gap_a.json --sf11 path/to/stockfish11 --save out.json
    python loss_causes.py run data/cache/posc_play200k.json --play --set AB_NODES=200000 \
        --sf11 path/to/stockfish11 --save out.json
    python loss_causes.py report out.json
"""
import argparse
import ast
import json
import math
import shutil
import subprocess
from collections import defaultdict
from multiprocessing import Pool

import chess
import numpy as np

import bench_stockfish as bs
import rust_client

_w = {}

class SF11Eval:
    def __init__(self, path):
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.send("uci")
        self.until("uciok")

    def send(self, s):
        self.p.stdin.write(s + "\n")

    def until(self, prefix):
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("sf11 exited")
            if line.strip().startswith(prefix):
                return line

    def terms(self, fen):
        """{category: (mg, eg)} in cp from White's side, and the final total (cp, White)."""
        self.send(f"position fen {fen}")
        self.send("eval")
        out = {}
        while True:
            line = self.p.stdout.readline()
            if line.startswith("Total evaluation"):
                v = line.split(":", 1)[1].split()[0]
                return out, (None if v == "none" else round(float(v) * 100))
            if "|" in line:
                parts = [x.strip() for x in line.split("|")]
                name = parts[0]
                if name and name not in ("Term", "Total") and not name.startswith("-"):
                    mg, eg = parts[3].split()
                    out[name] = (round(float(mg) * 100), round(float(eg) * 100))


def init(stockfish, nodes, sf11, search):
    bs._init(stockfish, nodes)
    _w["sf11"] = SF11Eval(sf11)
    _w["search"] = search


def _analyze(fen, moves=()):
    """Our search with the run's settings (--set, --play)."""
    return rust_client.analyze(fen=fen, moves=list(moves), fallback_all=True, **_w["search"])


def play(board, pv):
    b = board.copy()
    for u in pv:
        b.push(chess.Move.null() if u == "0000" else chess.Move.from_uci(u))
    return b


def sf_end(b, root_turn):
    """Stockfish 19's win% at a line's end, root side's view."""
    if b.is_checkmate():
        w = 0.0
    elif b.is_game_over(claim_draw=False):
        w = 50.0
    else:
        w = bs._analyse(chess.Board(b.fen()))[0]   # FEN only: no repetition history
    return w if b.turn == root_turn else 100 - w


def end_info(root, pv):
    b = play(root, pv)
    sign = 1 if root.turn == chess.WHITE else -1
    ours = rust_client.evaluate(b.fen())
    sf11_terms, sf11_total = _w["sf11"].terms(b.fen())
    ph = ours["phase"]
    blend = {k: sign * (mg * ph + eg * (24 - ph)) / 24 for k, (mg, eg) in sf11_terms.items()}
    return {"fen": b.fen(), "plies": len(pv),
            "ours_total": sign * ours["total"], "ours_material": sign * ours["material"],
            "ours_terms": {t["term"]: sign * t["cp"] for t in ours["scored"] if t["cp"]},
            "sf_deep": sf_end(b, root.turn),
            "sf11_total": None if sf11_total is None else sign * sf11_total, "sf11_terms": blend}


def one(r):
    root = chess.Board(r["fen"])
    a = _analyze(r["fen"])
    ranked = {x["uci"]: x for x in a["ranked"]}
    A = a["ranked"][0]
    if "ranked" not in r:                       # bench_positions rows
        if A["uci"] != r["ours"]:
            return None
        r = {**r, "sf_best": r["best"], "sf_best_win": bs._analyse(root)[0],
             "ranked": [{"uci": A["uci"], "sf": bs._score_move(root, chess.Move.from_uci(A["uci"]))}]}
    B_uci = r["sf_best"]
    if B_uci in ranked:
        B = ranked[B_uci]
        b_pv, b_score = B["pv_uci"], B["score"]
    else:
        after = _analyze(r["fen"], [B_uci])
        reply = after["ranked"][0] if after["ranked"] else None
        b_pv = [B_uci] + (reply["pv_uci"] if reply else [])
        b_score = -reply["score"] if reply else 0
    sfA = next(x["sf"] for x in r["ranked"] if x["uci"] == A["uci"])
    return {"fen": r["fen"], "phase": r["phase"], "kind": r["kind"],
            "loss": r["sf_best_win"] - sfA, "A": A["uci"], "B": B_uci,
            "B_ranked": B_uci in ranked, "scoreA": A["score"], "scoreB": b_score,
            "sfA": sfA, "sfB": r["sf_best_win"],
            "endA": end_info(root, A["pv_uci"]), "endB": end_info(root, b_pv)}



K = 0.00368208
OURS_CAT = {
    "material": "Material", "material_lead": "Material", "bishop_pair": "Imbalance",
    "doubled_pawns": "Pawns", "isolated_pawns": "Pawns", "central_pawns": "Pawns",
    "knight_outpost": "Pieces", "bad_bishop": "Pieces", "rook_open_file": "Pieces",
    "rook_half_open_file": "Pieces", "rook_seventh": "Pieces", "undeveloped_minors": "Pieces",
    "mobility_knight": "Mobility", "mobility_bishop": "Mobility", "mobility_rook": "Mobility",
    "mobility_queen": "Mobility",
    "king_shield": "King safety", "king_open_files": "King safety", "king_zone_attacks": "King safety",
    "king_stuck_centre": "King safety", "king_centre_distance": "King safety",
    "passed_pawns": "Passed", "passed_advance": "Passed", "king_passer_race": "Passed",
    "unstoppable_passers": "Passed", "promotion_next": "Passed", "tempo": "Tempo",
    "threat_by_pawn": "Threats", "threat_by_lesser": "Threats", "hanging": "Threats",
    "king_danger": "King safety", "restricted_pieces": "Mobility",
}
SF_CAT = {"Knights": "Pieces", "Bishops": "Pieces", "Rooks": "Pieces", "Queens": "Pieces"}



def report(rows):
    print(f"{len(rows)} positions where our move loses 5+ (>= 10: {sum(r['loss'] >= 10 for r in rows)})")
    mism = sum(abs(r["endA"]["ours_total"] - r["scoreA"]) > 1 for r in rows)
    print(f"  our line's end evaluation != our score for our move: {mism} (mate scores, draws, passes)")

    groups = defaultdict(list)
    for r in rows:
        refuted = r["endA"]["sf_deep"] - r["sfA"] >= 10
        pessimistic = r["sfB"] - r["endB"]["sf_deep"] >= 10
        r["cause"] = ("search: our line refuted" if refuted and not pessimistic else
                      "search: line for best too pessimistic" if pessimistic and not refuted else
                      "search: both lines" if refuted else "evaluation: ends misjudged")
        groups[r["cause"]].append(r)
    print("\nCause (Stockfish at each line's end vs its value of the move, threshold 10 win%):")
    for c in sorted(groups):
        g = groups[c]
        big = [r for r in g if r["loss"] >= 10]
        print(f"  {c:40} {len(g):4}  (losing 10+: {len(big):3}; mean loss {np.mean([r['loss'] for r in g]):5.1f},"
              f" middlegame {sum(r['phase'] >= 16 for r in g)})")

    ev = groups["evaluation: ends misjudged"]
    print(f"\nEvaluation group ({len(ev)}): do the static evaluations order the two line ends as Stockfish does?")
    sf_d = np.array([r["endA"]["sf_deep"] - r["endB"]["sf_deep"] for r in ev])
    ours_d = np.array([r["endA"]["ours_total"] - r["endB"]["ours_total"] for r in ev])
    sf11_d = np.array([(r["endA"]["sf11_total"] or 0) - (r["endB"]["sf11_total"] or 0) for r in ev])
    print(f"  Stockfish (deep) prefers B's end: {np.mean(sf_d < 0):.0%} (mean A-B {sf_d.mean():+.1f} win%)")
    print(f"  ours prefers A's end: {np.mean(ours_d > 0):.0%} (median A-B {np.median(ours_d):+.0f} cp)")
    print(f"  SF11 static prefers B's end: {np.mean(sf11_d < 0):.0%} (median A-B {np.median(sf11_d):+.0f} cp); "
          f"by 30+ cp: {np.mean(sf11_d <= -30):.0%}")

    print("\n  By category, A's end minus B's (cp, root side; + favours our move):")
    cats = ["Material", "Imbalance", "Pawns", "Pieces", "Mobility", "King safety", "Threats", "Passed",
            "Space", "Initiative", "Tempo"]
    print(f"  {'':12} {'ours mean':>9} {'ours>=+30':>9} | {'SF11 mean':>9} {'SF11<=-30':>9} {'SF11>=+30':>9}")
    for cat in cats:
        o, s = [], []
        for r in ev:
            oa = sum(v for k, v in r["endA"]["ours_terms"].items() if OURS_CAT.get(k) == cat)
            ob = sum(v for k, v in r["endB"]["ours_terms"].items() if OURS_CAT.get(k) == cat)
            if cat == "Material":
                oa += r["endA"]["ours_material"]
                ob += r["endB"]["ours_material"]
            sa = sum(v for k, v in r["endA"]["sf11_terms"].items() if SF_CAT.get(k, k) == cat)
            sb = sum(v for k, v in r["endB"]["sf11_terms"].items() if SF_CAT.get(k, k) == cat)
            o.append(oa - ob)
            s.append(sa - sb)
        o, s = np.array(o), np.array(s)
        print(f"  {cat:12} {o.mean():9.0f} {np.mean(o >= 30):9.0%} | {s.mean():9.0f} {np.mean(s <= -30):9.0%} "
              f"{np.mean(s >= 30):9.0%}")
    unmapped = {k for r in rows for e in ("endA", "endB") for k in r[e]["ours_terms"] if k not in OURS_CAT}
    if unmapped:
        print("  unmapped terms:", sorted(unmapped))

    se = [r for c, g in groups.items() if c.startswith("search") for r in g]
    print(f"\nSearch group ({len(se)}): line lengths (plies) for our move: median "
          f"{np.median([r['endA']['plies'] for r in se]):.0f}; Stockfish at our line's end minus the move's value: "
          f"median {np.median([r['endA']['sf_deep'] - r['sfA'] for r in se]):+.0f} win%")
    print("\nExamples (evaluation group, losing 10+):")
    for r in sorted(ev, key=lambda r: -r["loss"])[:8]:
        print(f"  loss {r['loss']:4.0f} {r['A']} vs {r['B']}  ours A-B {r['endA']['ours_total'] - r['endB']['ours_total']:+5.0f}cp"
              f"  SF11 {(r['endA']['sf11_total'] or 0) - (r['endB']['sf11_total'] or 0):+5.0f}cp  SF deep "
              f"{r['endA']['sf_deep'] - r['endB']['sf_deep']:+5.1f}  {r['fen']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("rows", help="gap_study.py rows")
    r.add_argument("--sf11", required=True, help="Stockfish 11 binary (for its eval command)")
    r.add_argument("--save", required=True)
    r.add_argument("--min-loss", type=float, default=5.0)
    r.add_argument("--nodes", type=int, default=1_000_000)
    r.add_argument("--stockfish", default=shutil.which("stockfish") or "stockfish")
    r.add_argument("--jobs", type=int, default=10)
    r.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="a search switch")
    r.add_argument("--play", action="store_true",
                   help="search as games do: no threat search, no explanation pass")
    p = sub.add_parser("report")
    p.add_argument("rows")
    args = ap.parse_args(argv)
    if args.cmd == "report":
        report(json.load(open(args.rows)))
        return
    rust_client.check_binary()
    data = json.load(open(args.rows))
    data = data["rows"] if isinstance(data, dict) else data
    if data and "ranked" in data[0]:            # gap_study rows
        rows = [r for r in data if r["ranked"]
                and r["sf_best_win"] - r["ranked"][0]["sf"] >= args.min_loss
                and r["ranked"][0]["uci"] != r["sf_best"]]
    else:                                       # bench_positions rows
        rows = [r for r in data if r["loss"] >= args.min_loss and r["ours"] != r["best"]]
    switches = {k: ast.literal_eval(v) for k, v in (x.split("=", 1) for x in args.set)}
    search = {}
    if args.play:
        search["threat"] = False
        switches.setdefault("AB_EXPLAIN", 0)
    if switches:
        search["set"] = switches
    with Pool(args.jobs, initializer=init, initargs=(args.stockfish, args.nodes, args.sf11, search)) as pool:
        out = list(pool.imap(one, rows, chunksize=2))
    skipped = sum(r is None for r in out)
    out = [r for r in out if r is not None]
    if skipped:
        print(f"skipped {skipped} positions where our search now plays another move")
    json.dump(out, open(args.save, "w"))
    report(out)


if __name__ == "__main__":
    main()
