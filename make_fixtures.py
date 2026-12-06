"""
Regenerate the Rust parity fixtures (rust-engine/tests/fixtures/<kind>-<commit>.jsonl) from
the Python reference.

The cases (positions and settings) are the ones already in the fixtures; only the expected
values are recomputed. Run after any change to the Python reference that the Rust engine
mirrors, then point the Rust tests at the new files (done here) and run cargo test.

    python make_fixtures.py            # write <kind>-<HEAD commit>.jsonl, remove the old ones
    python make_fixtures.py --check    # recompute and diff against the current fixtures
    python make_fixtures.py --add positional '{"fen": "..."}'   # a new case (any kind; its
        # input fields as in the fixture: candidates fen/positional/plans, search origin/moves/...)

positional: positional.evaluate_breakdown with the fitted and the textbook weights.
candidates: structures.classify / plans_for and candidates.generate.
search:     search.analyze_moves on the origin plus moves (the history matters for
            repetition), with search.EXTENSIONS set per case, without the book.
features:   features.analyze, the position summary (colours as "white" / "black").
"""

import argparse
import glob
import json
import os
import re
import subprocess

import chess

import candidates
import features
import positional
import search
import structures

ROOT = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(ROOT, "rust-engine", "tests", "fixtures")
TESTS = os.path.join(ROOT, "rust-engine", "tests")
KINDS = ("positional", "candidates", "search", "features")


def positional_case(case):
    b = chess.Board(case["fen"])
    fitted = positional.evaluate_breakdown(b)
    textbook = positional.evaluate_breakdown(b, weights=positional.TEXTBOOK_WEIGHTS)
    return {"fen": case["fen"], "phase": fitted["phase"], "material": fitted["material"],
            "fitted_total": fitted["total"], "textbook_total": textbook["total"],
            "terms": [[t["term"], t["us"], t["them"], t["cp"], u["cp"]]
                      for t, u in zip(fitted["terms"], textbook["terms"])]}


def candidates_case(case):
    b = chess.Board(case["fen"])
    rows = candidates.generate(b, positional=case["positional"], plans=case["plans"])
    return {"fen": case["fen"], "positional": case["positional"], "plans": case["plans"],
            "structures": [[s["key"], s["name"], s["owner"] == chess.WHITE]
                           for s in structures.classify(b)],
            "plan_names": [p["plan"] for p in structures.plans_for(b)],
            "candidates": [{k: v for k, v in c.items() if not k.startswith("_")} for c in rows]}


def search_case(case):
    b = chess.Board(case["origin"])
    for u in case["moves"]:
        b.push_uci(u)
    saved = search.EXTENSIONS
    search.EXTENSIONS = case["extensions"]
    try:
        a = search.analyze_moves(b, depth=case["depth"], eval=case["evaluation"],
                                 threat=case["use_threat"], fallback_all=case["fallback"],
                                 use_book=False)
    finally:
        search.EXTENSIONS = saved
    keys = ("origin", "moves", "extensions", "depth", "evaluation", "use_threat", "fallback")
    return {**{k: case[k] for k in keys}, "expected": a}


def features_case(case):
    f = features.analyze(chess.Board(case["fen"]))
    by_colour = lambda d: {"white": d[chess.WHITE], "black": d[chess.BLACK]}
    return {"fen": case["fen"], "expected": {"fen": f["fen"], "to_move": f["to_move"],
                                             "material": by_colour(f["material"]),
                                             "sides": by_colour(f["sides"])}}


BUILD = {"positional": positional_case, "candidates": candidates_case, "search": search_case,
         "features": features_case}


def current(kind):
    """The kind's fixture file, or None for a new kind (its cases all come from --add)."""
    paths = glob.glob(os.path.join(FIXTURES, f"{kind}-*.jsonl"))
    if len(paths) > 1:
        raise SystemExit(f"expected one {kind} fixture, found {paths}")
    return paths[0] if paths else None


def normalized(row):
    return json.loads(json.dumps(row))       # tuples -> lists, as read back from the file


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="diff against the current fixtures, write nothing")
    ap.add_argument("--add", nargs=2, action="append", default=[], metavar=("KIND", "JSON"),
                    help="add a case: its input fields as JSON")
    args = ap.parse_args()
    added = {kind: [] for kind in KINDS}
    for kind, case in args.add:
        added[kind].append(json.loads(case))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip() or "unknown"
    changed = 0
    for kind in KINDS:
        old_path = current(kind)
        old = []
        if old_path:
            with open(old_path) as f:
                old = [json.loads(line) for line in f if line.strip()]
        new = [normalized(BUILD[kind](case)) for case in old + added[kind]]
        diff = [(o, n) for o, n in zip(old, new) if o != n]
        changed += len(diff)
        print(f"{kind}: {len(old)} cases, {len(diff)} changed, {len(added[kind])} added")
        for o, n in diff:
            print("   ", o.get("fen") or f"{o['origin']} + {' '.join(o['moves'])}")
        if args.check or not (diff or added[kind]):
            continue                    # unchanged: keep the file and its name
        new_path = os.path.join(FIXTURES, f"{kind}-{commit}.jsonl")
        with open(new_path, "w") as f:
            for row in new:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
        if old_path and new_path != old_path:
            os.remove(old_path)
            old_name, new_name = os.path.basename(old_path), os.path.basename(new_path)
            for test in glob.glob(os.path.join(TESTS, "*.rs")):
                with open(test) as f:
                    text = f.read()
                if old_name in text:
                    with open(test, "w") as f:
                        f.write(re.sub(re.escape(old_name), new_name, text))
            print(f"    -> {os.path.relpath(new_path, ROOT)}")
    return changed


if __name__ == "__main__":
    main()
