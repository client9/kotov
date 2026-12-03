"""
Explanations by feature differences.

For each searched candidate, play out its main line (which now runs through the
captures-only search, so it ends where the score was taken), extract named
features at the end, and compare:
  - best move vs the starting position: what the best move achieves
  - best move vs each alternative: why the best move is better

Features are framed from the side to move at the root ("us"). Two kinds:
  scored   - what the search evaluates: mate, material, and (with the
             positional evaluation) each named positional term in centipawns
             (positional.py). Their difference accounts for the score gap.
  context  - not in the evaluation: threats left on the board (and, with the
             material-only evaluation, king safety). Shown only when the scored
             features tie, marked "not scored", so the explanation doesn't
             claim more than the search knows.

Differences are ranked by a rough centipawn weight per unit (the "sensitivity"
salience rule). The weights rank explanations; they are not an evaluation.

Usage:
    python explain.py "<FEN>" [--depth 3]
    python explain.py                 # the EXAMPLES from features.py
"""

import argparse

import chess

from features import (COLOR_NAME, EXAMPLES, board_from_moves, hanging,
                      king_safety, mate_threats, material, trapped)
from positional import TERMS, active_weights, evaluate_breakdown
from search import DEFAULT_DEPTH, DEFAULT_EVAL, analyze_moves, is_mate_score, report_book, report_threat
from openings import opening, report_opening
from structures import describe as describe_structure, report_structure

# name, kind, weight (cp per unit), +1 if higher is good for us, description
# Used with eval="material" (the earlier engine).
FEATURES = [
    ("mate", "scored", 100_000, +1, "checkmate"),
    ("material", "scored", 1, +1, "material"),
    ("mate_threat_on_us", "context", 2_000, -1, "{them} threatens mate"),
    ("mate_threat_on_them", "context", 2_000, +1, "{us} threatens mate"),
    ("threat_on_us", "context", 0.5, -1, "{them} threatens to win material"),
    ("threat_on_them", "context", 0.5, +1, "{us} threatens to win material"),
    # Trapped pieces (features.trapped): material in pieces that are en prise with no safe
    # square. Not scored; always cited when the lines differ (an alarm, like a threat to
    # a piece that cannot run).
    ("trapped_us", "context", 1, -1, "{us}'s trapped pieces"),
    ("trapped_them", "context", 1, +1, "{them}'s trapped pieces"),
    ("shield_us", "context", 40, +1, "{us}'s king pawn shield"),
    ("shield_them", "context", 40, -1, "{them}'s king pawn shield"),
    ("zone_attacks_us", "context", 15, -1, "attacks on {us}'s king zone"),
    ("zone_attacks_them", "context", 15, +1, "attacks on {them}'s king zone"),
    ("open_files_us", "context", 30, -1, "open files near {us}'s king"),
    ("open_files_them", "context", 30, +1, "open files near {them}'s king"),
]
THREAT_CONTEXT = [f for f in FEATURES if f[0].startswith(("mate_threat", "threat", "trapped"))]
ALARMS = {"trapped_us", "trapped_them"}   # context cited even when scored features differ
# Used with eval="positional": positional terms are scored, in cp (weight 1).
POSITIONAL_FEATURES = (FEATURES[:2]
                       + [(f"term:{t}", "scored", 1, +1, active_weights()[t][0]) for t in TERMS]
                       + THREAT_CONTEXT)
SPECS = {"material": FEATURES, "positional": POSITIONAL_FEATURES, "plans": POSITIONAL_FEATURES}
MAX_REASONS = 3


def _play(board, pv_uci):
    b = board.copy(stack=False)
    for u in pv_uci:
        b.push(chess.Move.from_uci(u) if u != "0000" else chess.Move.null())
    return b


def _max_threat(board, victim):
    """Largest material the opponent of `victim` threatens to win (0 if not computable)."""
    ep = hanging(board, victim)["en_prise"]
    return max((e["loses"] for e in ep), default=0)


def end_features(board, us, eval=DEFAULT_EVAL):
    """Named scalar features of `board`, from `us`'s point of view."""
    them = not us
    spec = {f[0]: f for f in SPECS[eval]}
    f = {}
    if board.is_checkmate():
        f["mate"] = 1 if board.turn == them else -1
    else:
        f["mate"] = 0
    m = material(board)
    f["material"] = m[us] - m[them]
    mt_them = mate_threats(board, them)    # them mating us
    mt_us = mate_threats(board, us)
    f["mate_threat_on_us"] = int(bool(mt_them))
    f["mate_threat_on_them"] = int(bool(mt_us))
    f["threat_on_us"] = _max_threat(board, us)
    f["threat_on_them"] = _max_threat(board, them)
    f["trapped_us"] = sum(t["loses"] for t in trapped(board, us))
    f["trapped_them"] = sum(t["loses"] for t in trapped(board, them))
    if eval == "material":
        for side, key in ((us, "us"), (them, "them")):
            k = king_safety(board, side)
            f[f"shield_{key}"] = int(k["pawn_shield"].split("/")[0])
            f[f"zone_attacks_{key}"] = k["king_zone_attacks"]
            f[f"open_files_{key}"] = len(k["open_files"]) + len(k["half_open_files"])
    else:
        for t in evaluate_breakdown(board, us)["terms"]:
            f[f"term:{t['term']}"] = t["cp"]
    if f["mate"]:
        # After mate, nothing else matters; keep only mate and material.
        for name in f:
            if name not in ("mate", "material"):
                f[name] = 0
    return f


def scored_total(f):
    """Material + positional terms: should equal the search score (faithfulness)."""
    return f["material"] + sum(v for k, v in f.items() if k.startswith("term:"))


def compare(a, b, us, eval=DEFAULT_EVAL):
    """Feature differences a - b, ranked by weighted impact. Positive impact favours a."""
    names = {"us": COLOR_NAME[us], "them": COLOR_NAME[not us]}
    out = []
    for name, kind, weight, sign, desc in SPECS[eval]:
        delta = a[name] - b[name]
        if not delta:
            continue
        out.append({
            "feature": name, "kind": kind, "a": a[name], "b": b[name], "delta": delta,
            "impact": sign * delta * weight, "text": desc.format(**names),
        })
    out.sort(key=lambda d: (d["kind"] != "scored", -abs(d["impact"])))
    return out


def explain(board, analysis=None, depth=DEFAULT_DEPTH, eval=DEFAULT_EVAL):
    """Search (unless `analysis` is given) and explain. Returns a plain dict."""
    r = analysis or analyze_moves(board, depth=depth, eval=eval)
    eval = r.get("eval", eval)
    us = board.turn
    start = end_features(board, us, eval)
    ends = []
    for m in r["ranked"]:
        end_board = _play(board, m["pv_uci"])
        ends.append({"move": m["move"], "score": m["score"], "win": m["win"],
                     "pv": m["pv"], "features": end_features(end_board, us, eval)})
    out = {"fen": board.fen(), "to_move": us, "eval": eval, "analysis": r, "start": start,
           "opening": opening(board), "structure": describe_structure(board), "lines": ends, "achieves": None, "versus": []}
    if not ends:
        return out
    best = ends[0]
    out["achieves"] = compare(best["features"], start, us, eval)
    for other in ends[1:]:
        diffs = compare(best["features"], other["features"], us, eval)
        scored_gap = scored_total(best["features"]) - scored_total(other["features"])
        out["versus"].append({
            "move": other["move"], "win": other["win"], "score": other["score"],
            "diffs": diffs,
            # Faithfulness: the scored features should account for the score gap.
            "score_gap": best["score"] - other["score"],
            "material_gap": scored_gap,
            "mate_involved": is_mate_score(best["score"]) or is_mate_score(other["score"]),
        })
    return out


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

def _value(feature, v):
    if feature == "material":
        return f"{v:+d}"
    if feature == "mate":
        return {1: "mates", 0: "no mate", -1: "gets mated"}[v]
    if feature.startswith("mate_threat"):
        return "yes" if v else "no"
    if feature.startswith("term:"):
        return f"{v:+d}"
    return str(v)


# Part of the score but not a chess reason: at the end of a line it only says whether
# the line had an odd or even number of moves. Kept in the data and totals, never cited.
NOT_CITED = {"term:tempo"}


def select(diffs, limit=MAX_REASONS):
    """Salience: mate alone if it differs; else scored features; context only on a scored tie."""
    diffs = [d for d in diffs if d["feature"] not in NOT_CITED]
    mate = [d for d in diffs if d["feature"] == "mate"]
    if mate:
        return mate, []
    scored = [d for d in diffs if d["kind"] == "scored"][:limit]
    alarms = [d for d in diffs if d["feature"] in ALARMS]
    others = [d for d in diffs if d["kind"] == "context" and d["feature"] not in ALARMS]
    context = alarms if scored else (alarms + others)[:limit]
    return scored, context


def _describe(diffs, a_label, b_label, arrow=False):
    scored, context = select(diffs)

    def one(d):
        a, b = _value(d["feature"], d["a"]), _value(d["feature"], d["b"])
        if arrow:   # a = after, b = before
            text = f"{d['text']} {b} \u2192 {a}"
            if d["kind"] == "scored" and d["impact"] > 0:
                return text
            return f"{text} ({'good' if d['impact'] > 0 else 'bad'})"
        text = f"{d['text']} ({a_label}: {a}; {b_label}: {b})"
        if d["kind"] == "context" or d["impact"] < 0:
            text += f" favours {a_label if d['impact'] > 0 else b_label}"
        return text

    if scored:
        text = "mainly " + "; ".join(one(d) for d in scored)
        if context:
            text += "; also " + "; ".join(one(d) for d in context) + " (not scored)"
        return text
    if context:
        return "same material; differs in " + "; ".join(one(d) for d in context) + " (not scored)"
    return "same material and features at the end of both lines"


def report_explanations(e):
    r = e["analysis"]
    side = COLOR_NAME[e["to_move"]]
    lines = [f"FEN: {e['fen']}"]
    if e.get("opening"):
        lines.append(report_opening(e["opening"]))
    lines += [report_structure(e["structure"]),
             f"{side} to move. Verdict: {r['verdict']} ({r['classification']['kind']})."]
    if r.get("book"):
        lines.append(report_book(r["book"]))
    if r.get("threat") and r["threat"]["real"]:
        lines.append(report_threat(r["threat"], side))
    if not e["lines"]:
        lines.append("  No candidates to explain.")
        return "\n".join(lines)
    best = e["lines"][0]
    lines.append(f"Best: {best['move']} ({best['win']:.0f}%), line {' '.join(best['pv'])}")
    lines.append(f"  Achieves: {_describe(e['achieves'], best['move'], 'now', arrow=True)}.")
    for v in e["versus"]:
        lines.append(f"  vs {v['move']} ({v['win']:.0f}%): {_describe(v['diffs'], best['move'], v['move'])}.")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("fen", nargs="*")
    ap.add_argument("--depth", type=int, default=DEFAULT_DEPTH)
    ap.add_argument("--eval", choices=list(SPECS), default=DEFAULT_EVAL)
    args = ap.parse_args()
    if args.fen:
        print(report_explanations(explain(chess.Board(" ".join(args.fen)), depth=args.depth, eval=args.eval)))
    else:
        for name, moves in EXAMPLES.items():
            print(f"### {name}")
            print(report_explanations(explain(board_from_moves(moves), depth=args.depth, eval=args.eval)))
            print()
