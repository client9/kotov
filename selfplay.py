"""
Self-play: our UCI engine against itself with different search settings, at a fixed node
count per move. For search changes and tuning the search's constants (docs/todo.md, item 3).

Why games: the game-position benchmark (set D) resolves about 0.07 win% of mean loss, about
0.4 of a node doubling. Constants tuned one step at a time gain less than that. Games
between two settings of the same engine resolve a few Elo in a few thousand games, need no
Stockfish, and at a fixed node count give the same games however busy the machine is, so
every core can play.

What it can't say: self-play exaggerates differences (the opponent shares our blind spots),
and a node count ignores time per node. A change found here is still confirmed on set D /
set E (CLAUDE.md, "Rule for keeping a change").

Openings: book lines of 8-10 plies (moves drawn by √games), kept when Stockfish (100k
nodes) puts them within ±60 cp; each played twice with colours swapped (a pair). The book is off after the
opening. Games end by the rules, by adjudication on both engines' own scores (both at
±1000 cp or a mate for the side ahead over 4 plies; or after ply 80 both within ±10 cp for
8 plies: a draw), or as a draw at 400 plies.

  match  A against B: Elo for B with a 95% interval from the pairs (pentanomial), and
         optionally an SPRT that stops at a decision.
  spsa   tune numeric switches (fishtest's SPSA): each step plays one pair, theta+ against
         theta-, on a new opening, and moves theta by the result. The state is saved after
         every step (resume with the same --out).

Usage:
    python selfplay.py openings --n 5000                       # once: data/cache/selfplay_openings.json
    python selfplay.py match --b AB_NULL_STEP=116 --nodes 50000 --pairs 2000 --jobs 10 [--sprt 0 5]
    python selfplay.py match --nodes 50000 --b-nodes 100000 --pairs 1000      # what a doubling is worth
    python selfplay.py spsa --params spsa_params.json --steps 20000 --nodes 50000 --jobs 10 --out data/played/spsa-<name>

Settings are switches of search::Options::set as NAME=VALUE (JSON values: true, 1.5),
comma-separated, passed through the UCI option `Set` over play mode's settings.
"""

import argparse
import datetime
import json
import math
import os
import random
import sys
import time
from multiprocessing import Pool

import chess
import chess.engine

import play
import rust_client

OPENINGS = "data/cache/selfplay_openings.json"
WIN_CP, WIN_PLIES = 1000, 4
DRAW_AFTER, DRAW_CP, DRAW_PLIES = 80, 10, 8
MAX_PLIES = 400


# ---------------------------------------------------------------- statistics

def elo(score):
    score = min(max(score, 1e-6), 1 - 1e-6)
    return -400 * math.log10(1 / score - 1)


def expected(elo_diff):
    return 1 / (1 + 10 ** (-elo_diff / 400))


def pair_stats(pairs):
    """pairs: B's points per pair (0, 0.5, ..., 2). Returns (n, Elo, low, high, pentanomial)
    with the 95% interval from the spread of the pairs."""
    n = len(pairs)
    penta = [sum(1 for p in pairs if p == k / 2) for k in range(5)]
    if n < 2:
        return n, 0.0, -math.inf, math.inf, penta
    x = [p / 2 for p in pairs]
    mean = sum(x) / n
    var = sum((v - mean) ** 2 for v in x) / (n - 1)
    se = math.sqrt(var / n)
    return n, elo(mean), elo(mean - 1.96 * se), elo(mean + 1.96 * se), penta


def llr(pairs, elo0, elo1):
    """Log-likelihood ratio of Elo elo1 against elo0 for B (logistic Elo), from the pairs'
    mean and variance (the normal approximation fishtest uses for pentanomial results)."""
    n = len(pairs)
    if n < 2:
        return 0.0
    x = [p / 2 for p in pairs]
    mean = sum(x) / n
    var = sum((v - mean) ** 2 for v in x) / (n - 1)
    if var <= 0:
        return 0.0
    s0, s1 = expected(elo0), expected(elo1)
    return n * (s1 - s0) * (2 * mean - s0 - s1) / (2 * var)


# ---------------------------------------------------------------- games

def settings_string(settings):
    """{"AB_NULL_STEP": 116} -> "AB_NULL_STEP=116" (the UCI option's format)."""
    if not settings:
        return "none"
    return ",".join(f"{k}={json.dumps(v)}" for k, v in settings.items())


def parse_settings(text):
    out = {}
    for pair in filter(None, (text or "").split(",")):
        name, _, value = pair.partition("=")
        out[name.strip().upper()] = json.loads(value.strip().lower())
    return out


class Engines:
    """One worker's two engine processes, reused across games."""

    def __init__(self, path):
        self.path = path
        self.engines = [None, None]

    def get(self, side, settings):
        engine = self.engines[side]
        if engine is None:
            engine = chess.engine.SimpleEngine.popen_uci(self.path)
            engine.configure({"Book": False})
            self.engines[side] = engine
        engine.configure({"Set": settings_string(settings)})
        return engine

    def restart(self):
        for engine in self.engines:
            if engine is not None:
                try:
                    engine.quit()
                except Exception:
                    pass
        self.engines = [None, None]


_ENGINES = None


def _init(path):
    global _ENGINES
    _ENGINES = Engines(path)


def white_cp(info, turn):
    score = info.get("score")
    if score is None:
        return None
    return score.pov(turn).score(mate_score=100_000) * (1 if turn == chess.WHITE else -1)


def play_game(opening, white, black, nodes, game_id):
    """One game from the opening's moves; white/black: settings dicts; nodes: (White's,
    Black's) nodes per move. Returns
    (result for White: 1, 0.5, 0; how it ended; plies played; moves in UCI)."""
    board = chess.Board()
    for san in opening.split():
        board.push_san(san)
    sides = {chess.WHITE: (0, white, nodes[0]), chess.BLACK: (1, black, nodes[1])}
    history = []        # White's view of each move's score
    moves = []
    for _ in range(MAX_PLIES):
        outcome = board.outcome(claim_draw=True)
        if outcome:
            result = {"1-0": 1.0, "0-1": 0.0}.get(outcome.result(), 0.5)
            return result, outcome.termination.name.lower(), len(moves), moves
        slot, settings, side_nodes = sides[board.turn]
        engine = _ENGINES.get(slot, settings)
        reply = engine.play(board, chess.engine.Limit(nodes=side_nodes), info=chess.engine.INFO_SCORE, game=(game_id, slot))
        cp = white_cp(reply.info, board.turn)
        history.append(cp)
        moves.append(reply.move.uci())
        board.push(reply.move)
        recent = history[-WIN_PLIES:]
        if len(recent) == WIN_PLIES and all(c is not None for c in recent):
            if all(c >= WIN_CP for c in recent):
                return 1.0, "adjudicated", len(moves), moves
            if all(c <= -WIN_CP for c in recent):
                return 0.0, "adjudicated", len(moves), moves
        recent = history[-DRAW_PLIES:]
        if (board.ply() >= DRAW_AFTER and len(recent) == DRAW_PLIES
                and all(c is not None and abs(c) <= DRAW_CP for c in recent)):
            return 0.5, "adjudicated draw", len(moves), moves
    return 0.5, "max plies", len(moves), moves


def play_pair(task):
    """Both colours of one opening: (task, B's points, records). task: (index, opening, A
    settings, B settings, nodes per move: a number, or (A's, B's))."""
    index, opening, a, b, nodes = task
    a_nodes, b_nodes = nodes if isinstance(nodes, (tuple, list)) else (nodes, nodes)
    for attempt in range(3):
        try:
            points, records = 0.0, []
            for colour, (white, black, n) in enumerate(((a, b, (a_nodes, b_nodes)),
                                                         (b, a, (b_nodes, a_nodes)))):
                result, how, plies, moves = play_game(opening, white, black, n, (index, colour))
                b_points = result if colour == 1 else 1 - result
                points += b_points
                records.append({"b_white": colour == 1, "b_points": b_points, "how": how,
                                "plies": plies, "moves": " ".join(moves)})
            return task, points, records
        except (chess.engine.EngineTerminatedError, chess.engine.EngineError) as error:
            print(f"pair {index}: engine failed ({error}), retrying", file=sys.stderr)
            _ENGINES.restart()
    raise RuntimeError(f"pair {index}: engine failed three times")


def load_openings(path):
    if not os.path.exists(path):
        sys.exit(f"{path} missing: python selfplay.py openings --n 5000")
    return [o["moves"] for o in json.load(open(path))]


# ---------------------------------------------------------------- commands

def _candidate_lines(n, seed):
    """Distinct book lines of 8-10 plies, each move drawn with weight √games (flatter than
    the masters' frequencies, for variety)."""
    import book
    rng = random.Random(seed)
    seen, out = set(), []
    for _ in range(200 * n):
        if len(out) >= n:
            break
        b, sans = chess.Board(), []
        for _ in range(rng.choice((8, 9, 10))):
            moves = book.lookup(b)
            if not moves:
                break
            m = rng.choices(moves, weights=[math.sqrt(x["games"]) for x in moves])[0]
            sans.append(m["san"])
            b.push_uci(m["uci"])
        if len(sans) >= 8 and b.epd() not in seen and not b.is_game_over():
            seen.add(b.epd())
            out.append((" ".join(sans), b.fen()))
    return out


def _referee(chunk):
    sf = chess.engine.SimpleEngine.popen_uci("stockfish")
    try:
        return [(moves, sf.analyse(chess.Board(fen), chess.engine.Limit(nodes=_REF_NODES))["score"]
                 .white().score(mate_score=100_000)) for moves, fen in chunk]
    finally:
        sf.quit()


_REF_NODES = 100_000
OPENING_CP = 60


def cmd_openings(args):
    lines = _candidate_lines(args.n * 2, args.seed)
    chunks = [lines[i::args.jobs] for i in range(args.jobs)]
    with Pool(args.jobs) as pool:
        judged = [x for chunk in pool.map(_referee, chunks) for x in chunk]
    order = {moves: i for i, (moves, _) in enumerate(lines)}
    judged.sort(key=lambda x: order[x[0]])
    out = [{"moves": m, "referee_cp": cp} for m, cp in judged if abs(cp) <= OPENING_CP][:args.n]
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    json.dump(out, open(args.out, "w"), indent=0)
    print(f"{len(lines)} distinct lines, {len(out)} balanced (Stockfish within ±{OPENING_CP} cp) -> {args.out}")


def report(pairs, args, started):
    n, e, lo, hi, penta = pair_stats(pairs)
    line = (f"{n} pairs  B {e:+.1f} Elo (95% {lo:+.1f} .. {hi:+.1f})  "
            f"pentanomial {penta}  {(time.time() - started) / 60:.0f} min")
    if args.sprt:
        line += f"  LLR {llr(pairs, *args.sprt):+.2f}"
    return line


def cmd_match(args):
    rust_client.check_binary()
    openings = load_openings(args.openings)
    a, b = parse_settings(args.a), parse_settings(args.b)
    if args.pairs > len(openings):
        sys.exit(f"{args.pairs} pairs but only {len(openings)} openings")
    out = args.out or f"data/played/selfplay-{datetime.datetime.now():%Y%m%d-%H%M}"
    os.makedirs(out, exist_ok=True)
    nodes = (args.nodes, args.b_nodes or args.nodes)
    meta = {"a": a, "b": b, "nodes": nodes, "pairs": args.pairs, "sprt": args.sprt,
            "engine": play.engine_version(),
            "openings": args.openings}
    json.dump(meta, open(os.path.join(out, "match.json"), "w"), indent=1)
    print(f"A {settings_string(a)}  B {settings_string(b)}  nodes {nodes[0]} / {nodes[1]}  -> {out}")
    bound = math.log((1 - 0.05) / 0.05)
    tasks = [(i, openings[i], a, b, nodes) for i in range(args.pairs)]
    pairs, started, verdict = [], time.time(), None
    with open(os.path.join(out, "games.jsonl"), "w") as games, \
            Pool(args.jobs, initializer=_init, initargs=(args.engine,)) as pool:
        for task, points, records in pool.imap_unordered(play_pair, tasks):
            pairs.append(points)
            for r in records:
                games.write(json.dumps({"pair": task[0], "opening": task[1], **r}) + "\n")
            games.flush()
            if len(pairs) % args.every == 0:
                print(report(pairs, args, started), flush=True)
            if args.sprt and len(pairs) >= 50:
                ratio = llr(pairs, *args.sprt)
                if abs(ratio) >= bound:
                    verdict = "H1 accepted (B gains)" if ratio > 0 else "H0 accepted (no gain)"
                    pool.terminate()
                    break
    summary = report(pairs, args, started) + (f"\nSPRT {args.sprt}: {verdict}" if verdict else "")
    print(summary)
    open(os.path.join(out, "summary.txt"), "w").write(summary + "\n")


def spsa_constants(param, steps):
    """fishtest's schedule: c_k = c / k^0.101, a_k = a / (A + k)^0.602, chosen so that the
    perturbation ends at c_end and the step at r_end x c_end² per unit result."""
    c = param["c_end"] * steps ** 0.101
    a_end = param["r_end"] * param["c_end"] ** 2
    big_a = 0.1 * steps
    a = a_end * (big_a + steps) ** 0.602
    return c, a, big_a


def perturbed(params, theta, k, steps, rng):
    flips, plus, minus = {}, {}, {}
    for name, p in params.items():
        c, _, _ = spsa_constants(p, steps)
        ck = c / (k + 1) ** 0.101
        d = rng.choice((-1, 1))
        flips[name] = (d, ck)
        hi = theta[name] + ck * d
        lo = theta[name] - ck * d
        clamp = lambda v: min(max(v, p["min"]), p["max"])
        rnd = (lambda v: int(round(v))) if p.get("int", True) else (lambda v: round(v, 4))
        plus[name], minus[name] = rnd(clamp(hi)), rnd(clamp(lo))
    return flips, plus, minus


def cmd_spsa(args):
    rust_client.check_binary()
    openings = load_openings(args.openings)
    params = json.load(open(args.params))
    fixed = parse_settings(args.fixed)
    os.makedirs(args.out, exist_ok=True)
    state_path = os.path.join(args.out, "state.json")
    if os.path.exists(state_path):
        state = json.load(open(state_path))
        print(f"resuming at step {state['k']}")
    else:
        state = {"k": 0, "theta": {n: float(p["start"]) for n, p in params.items()},
                 "params": params, "steps": args.steps, "nodes": args.nodes, "fixed": fixed,
                 "pairs_sum": 0.0}
    theta, steps = state["theta"], state["steps"]
    rng = random.Random(args.seed + state["k"])
    log = open(os.path.join(args.out, "theta.jsonl"), "a")
    started, done_at_start = time.time(), state["k"]

    def task(k):
        flips, plus, minus = perturbed(params, theta, k, steps, rng)
        return (k, openings[k % len(openings)], {**fixed, **minus}, {**fixed, **plus},
                args.nodes), flips

    with Pool(args.jobs, initializer=_init, initargs=(args.engine,)) as pool:
        pending, submitted = {}, state["k"]

        def submit():
            nonlocal submitted
            t, flips = task(submitted)
            pending[submitted] = (pool.apply_async(play_pair, (t,)), flips)
            submitted += 1

        for _ in range(args.jobs * 2):
            if submitted < steps:
                submit()
        while pending:
            ready = [k for k, (r, _) in pending.items() if r.ready()]
            if not ready:
                time.sleep(0.05)
                continue
            for k in ready:
                result, flips = pending.pop(k)
                _, points, _ = result.get()
                outcome = points - 1          # theta+ (B) points minus theta- points, over 2
                for name, p in params.items():
                    d, ck = flips[name]
                    _, a, big_a = spsa_constants(p, steps)
                    ak = a / (big_a + state["k"] + 1) ** 0.602
                    rk = ak / ck ** 2
                    theta[name] += rk * ck * outcome * d
                    theta[name] = min(max(theta[name], p["min"]), p["max"])
                state["k"] += 1
                state["pairs_sum"] += points
                if state["k"] % args.every == 0:
                    rate = (state["k"] - done_at_start) / max(time.time() - started, 1) * 3600
                    shown = "  ".join(f"{n} {v:.2f}" for n, v in theta.items())
                    print(f"step {state['k']}/{steps}  {rate:.0f} pairs/h  {shown}", flush=True)
                    log.write(json.dumps({"k": state["k"], "theta": theta}) + "\n")
                    log.flush()
                    json.dump(state, open(state_path, "w"), indent=1)
                if submitted < steps:
                    submit()
    json.dump(state, open(state_path, "w"), indent=1)
    final = {n: (int(round(v)) if params[n].get("int", True) else round(v, 4)) for n, v in theta.items()}
    print("final:", settings_string(final))
    open(os.path.join(args.out, "final.txt"), "w").write(settings_string(final) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("openings")
    o.add_argument("--n", type=int, default=2000)
    o.add_argument("--seed", type=int, default=101)
    o.add_argument("--jobs", type=int, default=10)
    o.add_argument("--out", default=OPENINGS)
    for name in ("match", "spsa"):
        p = sub.add_parser(name)
        p.add_argument("--nodes", type=int, default=50_000, help="nodes per move")
        p.add_argument("--jobs", type=int, default=10, help="games at once (fixed nodes: any load is fine)")
        p.add_argument("--openings", default=OPENINGS)
        p.add_argument("--engine", default=play.UCI_ENGINE)
        p.add_argument("--out")
        p.add_argument("--every", type=int, default=50, help="report every this many pairs")
    m = sub.choices["match"]
    m.add_argument("--a", default="", help="A's settings, NAME=VALUE,...")
    m.add_argument("--b", default="", help="B's settings")
    m.add_argument("--b-nodes", type=int, help="B's nodes per move (default --nodes)")
    m.add_argument("--pairs", type=int, default=1000)
    m.add_argument("--sprt", type=float, nargs=2, metavar=("ELO0", "ELO1"))
    s = sub.choices["spsa"]
    s.add_argument("--params", required=True,
                   help='JSON: {"NAME": {"start": 370, "min": 50, "max": 1000, "c_end": 40, "r_end": 0.002, "int": true}}')
    s.add_argument("--fixed", default="", help="settings for both sides, NAME=VALUE,...")
    s.add_argument("--steps", type=int, default=20000, help="pairs")
    s.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    {"openings": cmd_openings, "match": cmd_match, "spsa": cmd_spsa}[args.cmd](args)


if __name__ == "__main__":
    main()
