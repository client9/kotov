"""
Scorecard: one run that measures a change on everything we care about, old build against new.

One measure decides, a few can veto, the rest explain (docs/status.md, section 3):

  play          DECIDES. Mean loss on the game positions (set D) at equal time: the new
                build's nodes are scaled by its measured time per node. Keep for play:
                paired t >= 2 on set D, then on set F (--confirm), and no veto.
  vetoes        Moves losing 20+ win%, or one game phase, clearly worse (paired t <= -2);
                an explained line whose named terms don't add up to its score.
  explanations  Keep for explanations: they clearly improve (fewer moves flipped by a small
                weight change, or the blind comparison) and play is shown not to be worse by
                more than LIMIT win% (the 95% interval, sets D and F together).
  diagnosis     Never decides: time per node, depth and nodes per depth at equal nodes, loss
                by phase, moves losing 10+ and 30+, near-ties.

Elo isn't here: a match takes hours and resolves +-25 Elo in 1,000 games. Play one on a
bundle that passed (bench_play.py at fixed nodes, then pair_games.py).

A side is an engine build, optionally with a weights file and search switches. The engine is
deterministic, so each side's results are kept in data/cache/scorecard/ under a hash of the
build, the weights, the switches and the settings: the same side is never searched twice.
Time per node is measured every time; run it with nothing else running.

Usage:
    python scorecard.py run --old PATH [--new PATH] [--new-weights FILE] [--new-set NAME=VALUE]
                            [--confirm] [--save out.json]
    python scorecard.py blind --old PATH [--new PATH] [--out blind.md]
        (after a run: the positions where the two sides cite different reasons for the same
        move, as A and B in random order, with the key in a separate file)
"""

import argparse
import ast
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import time
from multiprocessing import Pool

import bench_explain
import bench_positions
import rust_client

VERSION = 1                      # raise when a stage's rows change: old cached rows are then ignored
CACHE = os.path.join("data", "cache", "scorecard")
SETS = {k: os.path.join("data", "positions", f"game_positions_{k.lower()}.json") for k in "CDF"}
NODES = 144_000                  # the old side's nodes per move (the baseline's)
STOCKFISH_NODES = 1_000_000
SEARCH_NODES = 600_000           # nodes for the depth comparison
SPEED_NODES = 100_000
SAME_SPEED = 0.01                # time ratios this close to 1 are noise: equal nodes
CONTROL = {"TERM_knight_mobility": 0.67}
BAND = 5.0                       # win%: moves this close to the best are near-ties
LIMIT = 0.07                     # win%: the most play may lose for better explanations
PHASES = ("middlegame (16-24)", "late middlegame (7-15)", "endgame (0-6)")


# --- A side, and its cached results ---

def side(engine, weights=None, switches=()):
    return {"engine": os.path.abspath(engine), "weights": os.path.abspath(weights) if weights else None,
            "set": {k: ast.literal_eval(v) for k, v in (x.split("=", 1) for x in switches)}}


def _digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def cache_key(s, stage, params, positions):
    parts = [VERSION, stage, _digest(s["engine"]), _digest(s["weights"]) if s["weights"] else None,
             sorted(s["set"].items()), sorted(params.items()), positions]
    return f"{stage}-{hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:20]}"


def _use(s):
    """Point this (worker) process at the side's build and weights."""
    os.environ.pop("HUMAN_CHESS_WEIGHTS", None)
    if s["weights"]:
        os.environ["HUMAN_CHESS_WEIGHTS"] = s["weights"]
    rust_client.use_engine(s["engine"])


def stage(s, name, one, init, initargs, params, positions, jobs):
    """`one` over the positions for one side, from the cache when it is there."""
    path = os.path.join(CACHE, cache_key(s, name, params, positions) + ".json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    with Pool(jobs, initializer=init, initargs=initargs) as pool:
        rows = pool.map(one, positions, chunksize=2)
    os.makedirs(CACHE, exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(rows, f)
    os.replace(path + ".tmp", path)
    return rows


def load_positions(name, n=None):
    with open(SETS[name]) as f:
        return [{"fen": p["fen"], "phase": p["phase"]} for p in json.load(f)["positions"][:n]]


# --- Stages ---

def _seconds_per_node(s, fens):
    requests = "".join(json.dumps({"fen": f, "book": False, "fallback_all": True,
                                   "set": {"PLAY_MODE": True, "AB_NODES": SPEED_NODES, **s["set"]}}) + "\n"
                       for f in fens)
    env = {k: v for k, v in os.environ.items() if k != "HUMAN_CHESS_WEIGHTS"}
    if s["weights"]:
        env["HUMAN_CHESS_WEIGHTS"] = s["weights"]
    start = time.perf_counter()
    out = subprocess.run([s["engine"]], input=requests, text=True, capture_output=True, check=True, env=env)
    seconds = time.perf_counter() - start
    return seconds / sum(json.loads(line)["nodes"] for line in out.stdout.splitlines())


def speed(old, new, rounds=6, n=40):
    """Time per node, the two sides alternating: {old_ns, new_ns, ratio, ratios}."""
    fens = [p["fen"] for p in load_positions("C", n)]
    a, b = [], []
    for i in range(rounds):
        for s, out in ((old, a), (new, b))[::1 if i % 2 else -1]:
            out.append(_seconds_per_node(s, fens))
    return {"old_ns": min(a) * 1e9, "new_ns": min(b) * 1e9, "ratio": min(b) / min(a),
            "ratios": [y / x for x, y in zip(a, b)]}


def equal_time_nodes(nodes, ratio):
    return nodes if abs(ratio - 1) <= SAME_SPEED else round(nodes / ratio, -2)


def _play_init(s, consts):
    _use(s)
    bench_positions._init(shutil.which("stockfish") or "stockfish", STOCKFISH_NODES, {}, consts)


def play(s, name, nodes, jobs, n=None):
    nodes = int(nodes)
    consts = {"PLAY_MODE": True, "AB_NODES": nodes, **s["set"]}
    return stage(s, "play", bench_positions.one, _play_init, (s, consts),
                 {"nodes": nodes, "stockfish": STOCKFISH_NODES}, load_positions(name, n), jobs)


_SET = {}


def _set_init(s):
    _use(s)
    _SET.update(s["set"])


def _search_one(p):
    a = rust_client.analyze(fen=p["fen"], fallback_all=True, threat=False, stats=True, book=False,
                            set={"PLAY_MODE": True, "AB_NODES": SEARCH_NODES, **_SET})
    return {"fen": p["fen"], "depth": a["depth"], "iterations": a["stats"]["iteration_nodes"]}


def search(s, jobs, n=300):
    return stage(s, "search", _search_one, _set_init, (s,), {"nodes": SEARCH_NODES}, load_positions("C", n), jobs)


def _explain_one(p):
    a = rust_client.analyze(fen=p["fen"], fallback_all=True, explain=True, book=False, set=_SET)
    b = rust_client.analyze(fen=p["fen"], fallback_all=True, book=False, set={**_SET, **CONTROL})
    ranked, x = a["ranked"], a["explanation"]
    scored = [r for r in ranked if not rust_client.is_mate_score(r["score"])]
    return {"fen": p["fen"], "move": ranked[0]["uci"], "control_move": b["ranked"][0]["uci"],
            "moves": len(ranked), "band": sum(scored[0]["win"] - r["win"] <= BAND for r in scored),
            "lines": len(x["lines"]),
            "faithful": sum(bench_explain.is_faithful(m, line["features"]) for m, line in zip(ranked, x["lines"])),
            "san": ranked[0]["move"], "win": ranked[0]["win"], "pv": " ".join(ranked[0]["pv"]),
            "achieves": x["achieves"], "versus": x["versus"][:1]}


def explanations(s, jobs, n=2500):
    positions = load_positions("C")[::2][:n]
    return stage(s, "explain", _explain_one, _set_init, (s,), {"control": CONTROL}, positions, jobs)


# --- Statistics ---

def paired(old, new):
    """The mean change new - old, its standard error, t (> 0: new is lower, better) and 95%
    interval; for losses, blunders and flips alike lower is better."""
    d = [b - a for a, b in zip(old, new, strict=True)]
    mean = sum(d) / len(d)
    se = math.sqrt(sum((x - mean) ** 2 for x in d) / max(len(d) - 1, 1) / len(d))
    return {"old": sum(old) / len(old), "new": sum(new) / len(new), "change": mean, "se": se,
            "t": -mean / se if se else 0.0, "low": mean - 1.96 * se, "high": mean + 1.96 * se}


def play_stats(old, new):
    if [r["fen"] for r in old] != [r["fen"] for r in new]:
        raise ValueError("the two sides played different positions")
    out = {"n": len(old), "changed": sum(a["ours"] != b["ours"] for a, b in zip(old, new)),
           "loss": paired([r["loss"] for r in old], [r["loss"] for r in new]), "phases": {}, "blunders": {}}
    for name in PHASES:
        rows = [(a["loss"], b["loss"]) for a, b in zip(old, new) if bench_positions.phase_name(a["phase"]) == name]
        if rows:
            out["phases"][name] = paired(*zip(*rows))
    for k in (10, 20, 30):
        a, b = [int(r["loss"] >= k) for r in old], [int(r["loss"] >= k) for r in new]
        out["blunders"][k] = {**paired(a, b), "old_count": sum(a), "new_count": sum(b)}
    return out


def search_stats(old, new, depths=(8, 10)):
    out = {"depth": paired([-r["depth"] for r in old], [-r["depth"] for r in new]), "nodes": {}}
    for d in depths:
        logs = [math.log(b["iterations"][d - 1] / a["iterations"][d - 1]) for a, b in zip(old, new)
                if min(len(a["iterations"]), len(b["iterations"])) >= d]
        if logs:
            out["nodes"][d] = {"ratio": math.exp(sum(logs) / len(logs)), "n": len(logs)}
    return out


def explain_stats(old, new):
    def flips(rows):
        return [int(r["move"] != r["control_move"]) for r in rows]

    def near(rows):
        return [int(r["band"] >= 2) for r in rows]

    return {"n": len(old), "flips": paired(flips(old), flips(new)), "near_ties": paired(near(old), near(new)),
            "faithful": [sum(r["faithful"] for r in rows) for rows in (old, new)],
            "lines": [sum(r["lines"] for r in rows) for rows in (old, new)]}


def verdict(card):
    """What the rule says: {"vetoes", "play", "explanations"} (texts)."""
    d, f = card["play"]["D"], card["play"].get("F")
    x = card["explanations"]
    vetoes = []
    for name, p in card["play"].items():
        if p["blunders"][20]["t"] <= -2:
            vetoes.append(f"set {name}: more moves lose 20+ (t {p['blunders'][20]['t']:+.1f})")
        vetoes += [f"set {name}: {phase} is worse (t {q['t']:+.1f})" for phase, q in p["phases"].items()
                   if q["t"] <= -2]
    if x["faithful"][1] < x["lines"][1]:
        vetoes.append(f"{x['lines'][1] - x['faithful'][1]} explained lines don't add up to their score")

    if d["changed"] < bench_positions.MIN_CHANGED:
        play_text = f"NOT TESTED: only {d['changed']} moves changed (needs {bench_positions.MIN_CHANGED})"
    elif d["loss"]["t"] < 2:
        play_text = f"NO: set D t {d['loss']['t']:+.2f} (needs 2)"
    elif vetoes:
        play_text = "NO: vetoed"
    elif not f:
        play_text = f"SO FAR: set D t {d['loss']['t']:+.2f}; confirm on set F (--confirm)"
    else:
        ok = f["loss"]["t"] >= 2
        play_text = f"{'YES' if ok else 'NO'}: set F t {f['loss']['t']:+.2f} (needs 2)"

    # Set D alone can't show that play is safe: a neutral change would pass half the time.
    pooled = card.get("pooled")
    better = x["flips"]["t"] >= 2
    if vetoes:
        explain_text = "NO: vetoed"
    elif not pooled:
        explain_text = ("SO FAR: fewer moves flip" if better else "ONLY IF the blind comparison prefers it (no "
                        "fewer moves flip)") + "; then --confirm must show that play is safe"
    elif pooled["high"] > LIMIT:
        explain_text = f"NO: play could be {pooled['high']:.3f} win% worse (sets D and F, 95%; limit {LIMIT})"
    else:
        explain_text = (("YES: fewer moves flip" if better else "ONLY IF the blind comparison prefers it (no fewer "
                         "moves flip)") + f"; play is at most {pooled['high']:.3f} win% worse (limit {LIMIT})")
    return {"vetoes": vetoes, "play": play_text, "explanations": explain_text}


# --- The report ---

def _row(name, old, new, note=""):
    return f"  {name:36} {old:>10} {new:>10}   {note}"


def report(card):
    s, x, q = card["speed"], card["explanations"], card["search"]
    v = card["verdict"]
    L = [_row("", "old", "new"), "PLAY, at equal time (decides)"]
    for name, p in card["play"].items():
        note = "change {change:+.3f} (se {se:.3f}), t {t:+.2f}"
        L.append(_row(f"set {name}: mean loss, win%", f"{p['loss']['old']:.2f}", f"{p['loss']['new']:.2f}",
                      note.format(**p["loss"]) + f"; {p['changed']:,} of {p['n']:,} moves changed"))
        for phase, r in p["phases"].items():
            L.append(_row(f"  {phase}", f"{r['old']:.2f}", f"{r['new']:.2f}", note.format(**r)))
        for k, r in p["blunders"].items():
            L.append(_row(f"  moves losing {k}+", r["old_count"], r["new_count"], f"t {r['t']:+.2f}"))
    L += ["EXPLANATIONS",
          _row("lines that add up to their score", *(f"{a / b:.2%}" for a, b in zip(x["faithful"], x["lines"])),
               f"{x['faithful'][1]:,} of {x['lines'][1]:,}"),
          _row("moves a small weight change flips", f"{x['flips']['old']:.1%}", f"{x['flips']['new']:.1%}",
               f"t {x['flips']['t']:+.2f}"),
          _row(f"positions with 2+ moves within {BAND:g}", f"{x['near_ties']['old']:.1%}",
               f"{x['near_ties']['new']:.1%}"),
          "SEARCH (diagnosis only)",
          _row("time per node, ns", f"{s['old_ns']:.0f}", f"{s['new_ns']:.0f}",
               f"x{s['ratio']:.3f} (rounds {min(s['ratios']):.3f} to {max(s['ratios']):.3f}); nodes per move "
               f"{card['nodes'][0]:,.0f} / {card['nodes'][1]:,.0f}"),
          _row(f"mean depth at {SEARCH_NODES:,} nodes", f"{-q['depth']['old']:.2f}", f"{-q['depth']['new']:.2f}",
               f"t {q['depth']['t']:+.2f}")]
    L += [_row(f"nodes to complete depth {d}", "1.00", f"{r['ratio']:.2f}", f"{r['n']} positions")
          for d, r in q["nodes"].items()]
    L += ["VERDICT", *(f"  veto: {t}" for t in v["vetoes"]), f"  keep for play?         {v['play']}",
          f"  keep for explanations? {v['explanations']}", "  Elo: not measured (match play, on bundles)"]
    return "\n".join(L)


def run(old, new, jobs=10, confirm=False, limit=None):
    card = {"old": old, "new": new, "speed": speed(old, new)}
    card["nodes"] = [NODES, equal_time_nodes(NODES, card["speed"]["ratio"])]
    card["search"] = search_stats(search(old, jobs, limit or 300), search(new, jobs, limit or 300))
    card["explanations"] = explain_stats(explanations(old, jobs, limit or 2500), explanations(new, jobs, limit or 2500))
    card["play"], losses = {}, ([], [])
    for name in ("D", "F") if confirm else ("D",):
        a, b = (play(s, name, nodes, jobs, limit) for s, nodes in zip((old, new), card["nodes"]))
        card["play"][name] = play_stats(a, b)
        for out, rows in zip(losses, (a, b)):
            out.extend(r["loss"] for r in rows)
    if confirm:
        card["pooled"] = paired(*losses)
    card["verdict"] = verdict(card)
    return card


# --- The blind comparison ---

def cited(row):
    """The names an explanation cites, without the moves and numbers."""
    text = "; ".join([row["achieves"], *(v["reason"] for v in row["versus"])])
    return {name.strip(" -") for name in re.findall(r"[a-z][a-z' -]{3,}", text)}


def blind(old, new, n=20, seed=1):
    """(the sheet, the key) for `n` positions where the sides give the same move and compare it
    with the same alternative, but cite different things."""
    def comparable(a, b):
        return (a["move"] == b["move"] and [v["move"] for v in a["versus"]] == [v["move"] for v in b["versus"]]
                and cited(a) != cited(b))

    cases = [(a, b) for a, b in zip(old, new, strict=True) if comparable(a, b)]
    rng = random.Random(seed)
    sheet, key = [f"# Which explanation is better?\n\n{min(n, len(cases))} of the {len(cases)} positions where the two "
                  f"sides explain the same move differently. Mark A, B or = for each.\n"], []
    for i, (a, b) in enumerate(rng.sample(cases, min(n, len(cases))), 1):
        swap = rng.random() < 0.5
        key.append({"position": i, "A": "new" if swap else "old", "B": "old" if swap else "new"})
        sheet.append(f"## {i}. {a['san']}\n\n`{a['fen']}`\n")
        for label, r in zip("AB", (b, a) if swap else (a, b)):
            sheet.append(f"**{label}** ({r['win']:.0f}%, line {r['pv']})\n\n- Achieves: {r['achieves']}\n" +
                         "".join(f"- Against {v['move']}: {v['reason']}\n" for v in r["versus"]))
        sheet.append("Better: \n")
    return "\n".join(sheet), key


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "blind"):
        p = sub.add_parser(name)
        for which in ("old", "new"):
            p.add_argument(f"--{which}", required=which == "old", default=rust_client.BIN, metavar="PATH",
                           help="engine build (human-chess-analyze)" + ("" if which == "old" else "; default: the current one"))
            p.add_argument(f"--{which}-weights", metavar="FILE")
            p.add_argument(f"--{which}-set", action="append", default=[], metavar="NAME=VALUE")
        p.add_argument("--jobs", type=int, default=10)
        p.add_argument("--limit", type=int, help="positions per stage (a quick check of the tool, not a test)")
        if name == "run":
            p.add_argument("--confirm", action="store_true", help="also set F: once per change, never to choose")
            p.add_argument("--save")
        else:
            p.add_argument("--out", default="blind.md")
    args = ap.parse_args(argv)
    if args.new == rust_client.BIN:
        rust_client.check_binary()
    old = side(args.old, args.old_weights, args.old_set)
    new = side(args.new, args.new_weights, args.new_set)
    if args.cmd == "blind":
        sheet, key = blind(*(explanations(s, args.jobs, args.limit or 2500) for s in (old, new)))
        with open(args.out, "w") as f:
            f.write(sheet)
        with open(args.out + ".key.json", "w") as f:
            json.dump(key, f, indent=1)
        print(f"{args.out}; key: {args.out}.key.json")
        return
    card = run(old, new, args.jobs, args.confirm, args.limit)
    print(report(card))
    if args.save:
        with open(args.save, "w") as f:
            json.dump(card, f, indent=1)


if __name__ == "__main__":
    main()
