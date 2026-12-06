"""
Miss report: positions where our engine's move is worse than a reference move, diagnosed, as
one HTML page. Two sources, the same diagnosis:

  positions: game-position benchmark rows (bench_positions.py run --save) where our move
             loses at least --min-loss win% by Stockfish; the reference is Stockfish's best.
  puzzles:   puzzle benchmark rows (bench_search.py --save) where our top move is not the
             solution; the reference is the puzzle's solution, shown next to its line.

Per position:
  - cause: "our move also good" (our move loses under ALSO_GOOD win%), "good move searched"
    (a searched candidate, the reference when searched, loses under GOOD and we ranked it
    lower), "cut from the root" (the reference was generated but not searched) or "not
    generated";
  - for a searched good move, which side of the comparison is wrong: the good move
    underrated (our win% WRONG+ below Stockfish's), our move overrated, both, or a near-tie;
  - our move's expected line, with our and Stockfish's win% after every ply: the first
    opponent reply Stockfish finds MISSED+ win% better for them than our line's (its rank
    in our generator and whether our search looked at it); whether the line went astray
    (Stockfish agrees with our score at its end, so it went wrong earlier) or its end is
    misjudged; the end position's largest terms, en prise and trapped pieces, and checks;
  - the good move's expected line the same way (for puzzles, next to the puzzle's line,
    with the first ply where they differ);
  - Stockfish's refutation of our move.

IDs: puzzles by their Lichess ID; game positions by set and index in the frozen position
files ("A-0123": data/positions/game_positions.json, position 123), with the game they came
from. Both are page anchors.

Usage:
    python miss_report.py positions data/cache/pos_parity.json [--min-loss 20]
    python miss_report.py puzzles data/cache/search_parity.json [--puzzles data/puzzles_bench.csv]
    options for both: [--out page.html] [--jobs 10] [--html-only]
Writes <rows>_bigloss.html (positions) or <rows>_misses.html (puzzles), and the data as .json.
"""

import argparse
import json
import os
from collections import Counter
from multiprocessing import Pool

import chess
import chess.engine
import chess.svg

import bench_stockfish as bs
import rust_client
from bench_puzzles import iter_puzzles, open_puzzles, puzzle_position
from blunder_report import E, GREEN, ORANGE, RED, STYLE, _board

ALSO_GOOD = 5     # our move loses less than this (Stockfish win%): as good as the reference
GOOD = 10         # a searched candidate losing less than this is a good move
AGREE = 15        # our score within this of Stockfish's at a line's end: they agree
WRONG = 10        # our score this far from Stockfish's: under- / overrated
MISSED = 10       # an opponent reply this much better for them than our line's is "missed"
REFUTATION_NODES = 1_000_000
REFUTATION_PLIES = 10

POSITION_SETS = (("A", os.path.join("data", "positions", "game_positions.json")),
                 ("B", os.path.join("data", "positions", "game_positions_b.json")))

CAUSES = ("our move also good", "good move searched", "cut from the root", "not generated", "no candidates")


# ---------------------------------------------------------------------------
# Diagnosis
# ---------------------------------------------------------------------------

def _init():
    bs._init("stockfish", REFUTATION_NODES, True)


def _us(w, board, us):
    """Stockfish's win% for the side to move -> win% for `us`."""
    return w if board.turn == us else 100 - w


def _ours(board, us):
    """Our engine's win% for `us` in `board` (its own search from there), or None."""
    a = rust_client.analyze_board(board, fallback_all=True)
    if not a["ranked"]:
        return None
    w = a["ranked"][0]["win"]
    return round(w if board.turn == us else 100 - w, 1)


def _gen(board, root):
    """The generator's list as the search uses it: at the root with plans when the default
    evaluation uses them, in the tree without."""
    plans = root and rust_client.switches()["DEFAULT_EVAL"] == "plans"
    return [c["uci"] for c in rust_client.candidates(board, positional=True, plans=plans)]


def classify(chosen, good, reference_generated):
    """The cause of a miss: see the module docstring."""
    if chosen["loss"] < ALSO_GOOD:
        return "our move also good"
    if good is not None:
        return "good move searched"
    return "cut from the root" if reference_generated else "not generated"


def which_wrong(chosen, good):
    """Which side of the comparison is wrong, for a searched good move."""
    under = good["sf_win"] - good["win"] >= WRONG
    over = chosen["win"] - chosen["sf_win"] >= WRONG
    return ("both" if under and over else "good move underrated" if under
            else "our move overrated" if over else "near-tie")


def _missed_reply(pos, k, line, sf_w, sf_best, root_threat=None):
    """The opponent's reply after ply k+1 when Stockfish's is MISSED+ win% better for them.
    `root_threat`: the opponent's threat found at the root (uci); the search tries it first
    as the reply to every root move."""
    ours_reply = chess.Move.from_uci(line[k + 1])
    if sf_best == ours_reply.uci():
        return None
    w_ours = bs._score_move(pos, ours_reply)
    if sf_w - w_ours < MISSED:
        return None
    g = _gen(pos, root=False)
    sb = chess.Move.from_uci(sf_best)
    rank = g.index(sf_best) + 1 if sf_best in g else None
    # Full generation at every ply of the main search, then quiescence (captures and
    # promotions; every move when in check). Extensions not counted.
    switches = rust_client.switches()
    full = k + 1 < switches["DEFAULT_DEPTH"]
    width = switches["REPLY_WIDTH"] if full else None
    if k == 0 and sf_best == root_threat:
        looked = True
    elif full:
        looked = pos.gives_check(sb) or (rank is not None and rank <= width)
    else:
        looked = pos.is_check() or pos.is_capture(sb) or bool(sb.promotion)
    return {"after_ply": k + 1, "sf_reply": pos.san(sb), "our_reply": pos.san(ours_reply),
            "gain": round(sf_w - w_ours, 1), "rank": rank, "searched": looked,
            "width": width, "full": full, "n_gen": len(g)}


def follow(board, line, us, our_win, puzzle_line=None, check_replies=False, root_threat=None):
    """Our expected line from `board`: our and Stockfish's win% (for us) after every ply,
    the puzzle's move at each ply, a missed opponent reply, and the end position."""
    pos = board.copy()
    trace, diverge, missed = [], None, None
    for k, u in enumerate(line):
        mv = chess.Move.from_uci(u) if u != "0000" else chess.Move.null()
        san = "pass" if u == "0000" else pos.san(mv)
        pz = puzzle_line[k] if puzzle_line and k < len(puzzle_line) else None
        pz_san = pos.san(pz) if pz is not None and pz in pos.legal_moves else None
        if diverge is None and pz is not None and pz != mv:
            diverge = k + 1
        pos.push(mv)
        if pos.is_game_over() or u == "0000":
            trace.append({"ply": k + 1, "move": san, "puzzle": pz_san, "sf": None, "ours": None})
            continue
        sf_w, sf_best = bs._analyse(pos)
        trace.append({"ply": k + 1, "move": san, "puzzle": pz_san, "sf": round(_us(sf_w, pos, us), 1),
                      "ours": _ours(pos, us)})
        if (check_replies and missed is None and pos.turn != us and k + 1 < len(line)
                and line[k + 1] != "0000"):
            missed = _missed_reply(pos, k, line, sf_w, sf_best, root_threat)
    last = next((t for t in reversed(trace) if t["sf"] is not None), None)
    out = {"trace": trace, "diverge": diverge, "missed": missed, "end_fen": pos.fen(),
           "end_sf": last["sf"] if last else None,
           "class": "line astray" if last and abs(last["sf"] - our_win) <= AGREE else "end misjudged"}
    if not pos.is_game_over():
        out["end_sf_best"] = bs._analyse(pos)[1]
        b = rust_client.breakdown(pos, us)
        out["end_terms"] = sorted(((t["label"], t["cp"]) for t in b["terms"] if t["cp"]),
                                  key=lambda x: -abs(x[1]))[:6]
        out["end_material"] = b["material"]
        out["end_en_prise"] = {side: [f"{e['piece']} (-{e['loses']})" for e in rust_client.hanging(pos, c)["en_prise"]]
                               for side, c in (("us", us), ("them", not us))}
        out["end_trapped"] = {side: [t["piece"] for t in rust_client.trapped(pos, c)]
                              for side, c in (("us", us), ("them", not us))}
        out["end_checks"] = [pos.san(m) for m in pos.legal_moves if pos.gives_check(m)][:8]
    return out


def diagnose(board, meta, reference=None, puzzle_line=None):
    """The diagnosis of our move in `board` against `reference` (a move; Stockfish's best
    when None). `meta` (source, id, ...) is copied into the result."""
    us = board.turn
    best_w, best_uci = bs._analyse(board)
    ref = reference or chess.Move.from_uci(best_uci)
    ref_w = best_w if ref.uci() == best_uci else bs._score_move(board, ref)
    top = max(best_w, ref_w)
    a = rust_client.analyze_board(board, fallback_all=True)
    cands = []
    for c in a["ranked"]:
        w = best_w if c["uci"] == best_uci else ref_w if c["uci"] == ref.uci() else \
            bs._score_move(board, chess.Move.from_uci(c["uci"]))
        cands.append({"move": c["move"], "uci": c["uci"], "win": c["win"], "sf_win": round(w, 1),
                      "loss": round(max(0.0, top - w), 1), "pv": c["pv"], "pv_uci": c["pv_uci"],
                      "reasons": rust_client.reason_text(c["reasons"])})
    gen = _gen(board, root=True)
    out = dict(meta, fen=board.fen(), us=us, cands=cands, n_gen=len(gen),
               best_san=board.san(chess.Move.from_uci(best_uci)), best_sf=round(best_w, 1),
               ref_san=board.san(ref), ref_uci=ref.uci(), ref_sf=round(ref_w, 1),
               ref_gen_rank=gen.index(ref.uci()) + 1 if ref.uci() in gen else None)
    if not cands:
        out.update(cause="no candidates", loss=round(top, 1))
        return out
    chosen = cands[0]
    ref_row = next((c for c in cands if c["uci"] == ref.uci()), None)
    others = [c for c in cands[1:] if c["loss"] < GOOD]
    good = ref_row if ref_row is not None and ref_row is not chosen else min(others, key=lambda c: c["loss"], default=None)
    out.update(chosen=chosen["move"], chosen_uci=chosen["uci"], loss=chosen["loss"],
               good=good["uci"] if good else None, cause=classify(chosen, good, ref.uci() in gen))
    if good is not None:
        out["which"] = which_wrong(chosen, good)
        out["good_line"] = follow(board, good["pv_uci"], us, good["win"],
                                  puzzle_line if good is ref_row else None)
    threat = (a.get("threat") or {}).get("uci")
    out["our_line"] = follow(board, chosen["pv_uci"], us, chosen["win"], check_replies=True, root_threat=threat)
    if out["cause"] != "our move also good":
        after = board.copy()
        after.push(chess.Move.from_uci(chosen["uci"]))
        if not after.is_game_over():
            info = bs._engine.analyse(after, chess.engine.Limit(nodes=REFUTATION_NODES))
            out["refutation"] = after.variation_san(info["pv"][:REFUTATION_PLIES])
    return out


def _work(item):
    fen, meta, reference, line = item
    return diagnose(chess.Board(fen), meta, chess.Move.from_uci(reference) if reference else None,
                    [chess.Move.from_uci(u) for u in line] if line else None)


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def position_sources():
    """{fen: source} for the frozen game-position sets: a stable ID ("A-0123": set A, its
    123rd position, 1-based) and the game it came from (sweep run, PGN, ply)."""
    sources = {}
    for name, path in POSITION_SETS:
        if not os.path.exists(path):
            continue
        for index, p in enumerate(json.load(open(path))["positions"], start=1):
            sources[p["fen"]] = dict(p, id=f"{name}-{index:04d}")
    return sources


def origin(src):
    """Where a game position came from: 'run/game.pgn, move 12...'."""
    ply = src["ply"]
    return f"{src['run']}/{src['game']}, move {(ply + 1) // 2}{'.' if ply % 2 else '...'}"


def position_items(rows, min_loss):
    sources = position_sources()
    items = []
    for i, r in enumerate(rows):
        if r["loss"] < min_loss:
            continue
        src = sources.get(r["fen"])
        meta = {"source": "positions", "id": src["id"] if src else f"position-{i + 1}",
                "origin": origin(src) if src else None}
        items.append((r["fen"], meta, None, None))
    return items


def puzzle_items(rows, puzzles_path):
    ids = {r["id"] for r in rows if r["search_rank"] != 0}
    with open_puzzles(puzzles_path) as f:
        found = {p["PuzzleId"]: p for p in iter_puzzles(f) if p["PuzzleId"] in ids}
    if ids - set(found):
        raise SystemExit(f"{len(ids - set(found))} puzzles of the run are not in {puzzles_path}: pass --puzzles")
    items = []
    for r in rows:
        if r["id"] not in ids:
            continue
        board, solution = puzzle_position(found[r["id"]])
        meta = {"source": "puzzles", "id": r["id"], "rating": r["rating"], "themes": r["themes"],
                "plies": len(solution), "puzzle_line": board.variation_san(solution)}
        items.append((board.fen(), meta, solution[0].uci(), [m.uci() for m in solution]))
    return items


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

def _slug(s):
    return s.replace(",", "").replace(" ", "-").replace(":", "")


def _num(x):
    return "" if x is None else f"{x:.0f}"


def _cands_table(c):
    rows = []
    for x in c["cands"]:
        cls = "good" if x["uci"] == c.get("good") else "bad" if x["uci"] == c.get("chosen_uci") else ""
        rows.append(f"<tr class=\"{cls}\"><td class=\"mv\">{E(x['move'])}</td><td class=\"num\">{x['win']:.1f}</td>"
                    f"<td class=\"num\">{x['sf_win']:.0f}</td><td class=\"mv small\">{E(' '.join(x['pv'][1:6]))}</td>"
                    f"<td class=\"small muted\">{E(x['reasons'])}</td></tr>")
    return ("<table><thead><tr><th>candidate</th><th class=\"num\">our win%</th><th class=\"num\">SF win%</th>"
            "<th>our expected line</th><th>reasons</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def _trace_table(line):
    puzzle = any(t["puzzle"] for t in line["trace"])
    rows = []
    for t in line["trace"]:
        diff = "" if t["sf"] is None or t["ours"] is None else f"{t['ours'] - t['sf']:+.0f}"
        mark = " class=\"bad\"" if t["ply"] == line["diverge"] else ""
        pz = f"<td class=\"mv muted\">{E(t['puzzle'] or '')}</td>" if puzzle else ""
        rows.append(f"<tr{mark}><td class=\"num\">{t['ply']}</td><td class=\"mv\">{E(t['move'])}</td>{pz}"
                    f"<td class=\"num\">{_num(t['ours'])}</td><td class=\"num\">{_num(t['sf'])}</td>"
                    f"<td class=\"num\">{diff}</td></tr>")
    head = "<th>puzzle</th>" if puzzle else ""
    return ("<table><thead><tr><th class=\"num\">ply</th><th>move</th>" + head + "<th class=\"num\">ours</th>"
            "<th class=\"num\">SF</th><th class=\"num\">ours − SF</th></tr></thead><tbody>" + "".join(rows)
            + "</tbody></table>")


def _line_block(c, key, title):
    line = c.get(key)
    if not line:
        return ""
    side = "White" if c["us"] else "Black"
    end = (f"End: Stockfish {_num(line['end_sf']) or '–'} for {side}: <b>{E(line['class'])}</b>"
           f" ({'Stockfish agrees with our score there' if line['class'] == 'line astray' else 'Stockfish disagrees with our score there'}).")
    if any(t["puzzle"] for t in line["trace"]):
        end = (f"Leaves the puzzle's line at ply {line['diverge']}. " if line["diverge"]
               else "Follows the puzzle's line as far as it goes. ") + end
    m = line.get("missed")
    if m:
        where = f"full generation, width {m['width']}" if m["full"] else "quiescence: captures only"
        missed = (f"<p class=\"small\"><b>Missed reply</b> after ply {m['after_ply']}: Stockfish's "
                  f"<b class=\"mv\">{E(m['sf_reply'])}</b> instead of our line's <span class=\"mv\">{E(m['our_reply'])}</span>, "
                  f"worth {m['gain']:.0f} win% to them. Generator rank {m['rank'] or 'none'} of {m['n_gen']} ({where}): "
                  f"{'searched' if m['searched'] else '<b>not searched</b>'}.</p>")
    elif key == "our_line":
        missed = f"<p class=\"small muted\">No opponent reply along this line is {MISSED}+ win% better for them than Stockfish's choice.</p>"
    else:
        missed = ""
    facts = ""
    if line.get("end_terms") is not None:
        ep, tr = line.get("end_en_prise", {}), line.get("end_trapped", {})
        terms = "".join(f"<li>{E(lbl)} <span class=\"num\">{cp:+d}</span></li>" for lbl, cp in line["end_terms"])
        facts = (f"<div class=\"grid2\"><div><h4>Largest terms at the end (our view)</h4><ul class=\"facts\">{terms}</ul></div>"
                 f"<div><h4>Perception at the end</h4><ul class=\"facts\">"
                 f"<li>Material (our view): {line.get('end_material', 0):+d}</li>"
                 f"<li>En prise, ours: {E(', '.join(ep.get('us', [])) or 'none')}; theirs: {E(', '.join(ep.get('them', [])) or 'none')}</li>"
                 f"<li>Trapped, ours: {E(', '.join(tr.get('us', [])) or 'none')}; theirs: {E(', '.join(tr.get('them', [])) or 'none')}</li>"
                 f"<li>Checks for the side to move: {E(', '.join(line.get('end_checks', [])) or 'none')}</li></ul></div></div>")
    return (f"<div class=\"line\"><h3>{E(title)}, win% for {side}</h3><p class=\"small\">{end}</p>"
            f"<div class=\"scroll\">{_trace_table(line)}</div>{missed}{facts}</div>")


def _end_board(c, key, caption):
    line = c.get(key)
    if not line:
        return ""
    end = chess.Board(line["end_fen"])
    arrows = []
    if line.get("end_sf_best"):
        m = chess.Move.from_uci(line["end_sf_best"])
        arrows = [chess.svg.Arrow(m.from_square, m.to_square, color=ORANGE)]
    return f"<figure><figcaption>{E(caption)} (orange: Stockfish's move there)</figcaption>{_board(end, arrows, None, c['us'])}</figure>"


def _tags(c):
    tags = [c["cause"]]
    if c.get("which"):
        tags.append(c["which"])
    if c.get("our_line"):
        tags.append(f"our line: {c['our_line']['class']}")
    if c.get("good_line"):
        tags.append(f"good line: {c['good_line']['class']}")
    return tags


def _case(c):
    puzzle = c["source"] == "puzzles"
    board = chess.Board(c["fen"])
    side = "White" if c["us"] else "Black"
    ref_name = "solution" if puzzle else "Stockfish's best"
    good = next((x for x in c["cands"] if x["uci"] == c.get("good")), None)
    arrows = []
    if c.get("chosen_uci"):
        ch = chess.Move.from_uci(c["chosen_uci"])
        arrows.append(chess.svg.Arrow(ch.from_square, ch.to_square, color=RED))
    shown = chess.Move.from_uci(good["uci"] if good else c["ref_uci"])
    arrows.append(chess.svg.Arrow(shown.from_square, shown.to_square, color=GREEN))
    boards = (f"<figure><figcaption>Position (red: ours, green: {'best searched' if good else ref_name})</figcaption>"
              f"{_board(board, arrows, None, c['us'])}</figure>"
              + _end_board(c, "our_line", "End of our line") + _end_board(c, "good_line", "End of the good move's line"))
    ref_row = next((x for x in c["cands"] if x["uci"] == c["ref_uci"]), None)
    detail = (f"<p>{ref_name.capitalize()} <b class=\"mv\">{E(c['ref_san'])}</b>: Stockfish {c['ref_sf']:.0f}%"
              + (f", ours {ref_row['win']:.1f}% (rank {c['cands'].index(ref_row) + 1} of {len(c['cands'])} searched)" if ref_row
                 else ", not searched")
              + f". Generator rank {c['ref_gen_rank'] or 'none'} of {c['n_gen']} (the root searches the top "
              f"{rust_client.switches()['ROOT_WIDTH']} plus checks).</p>")
    if c.get("chosen"):
        chosen = c["cands"][0]
        detail += (f"<p>Our move <b class=\"mv\">{E(c['chosen'])}</b>: ours {chosen['win']:.1f}%, Stockfish "
                   f"{chosen['sf_win']:.0f}% (loses {c['loss']:.0f})."
                   + (f" Good move searched: <b class=\"mv\">{E(good['move'])}</b>, ours {good['win']:.1f}%, "
                      f"Stockfish {good['sf_win']:.0f}%." if good and good["uci"] != c["ref_uci"] else "")
                   + (f" Stockfish's best: <span class=\"mv\">{E(c['best_san'])}</span> {c['best_sf']:.0f}%." if puzzle else "")
                   + "</p>")
    else:
        detail += "<p>Our engine returned no move.</p>"
    if puzzle:
        anchor = f"p-{c['id']}"
        ident = f"<a class=\"pid\" href=\"https://lichess.org/training/{E(c['id'])}\">{E(c['id'])}</a> ({c['rating']}), "
        about = (f"<p class=\"small muted\">{E(' '.join(c['themes']))}; puzzle line ({c['plies']} plies): "
                 f"<span class=\"mv\">{E(c['puzzle_line'])}</span></p>")
    else:
        anchor = c["id"]
        ident = f"<a class=\"pid\" href=\"#{E(c['id'])}\">{E(c['id'])}</a> "
        about = ""
    instead = f" instead of <span class=\"mv\">{E(c['ref_san'])}</span>" if puzzle else ""
    chips = "".join(f"<span class=\"chip {cls}\">{E(t)}</span>"
                    for t, cls in zip(_tags(c), ("c-misjudged", "c-threat-on-the-board", "c-refutation-not-searched",
                                                 "c-best-move-not-generated")))
    ref = (f"<p><b>Stockfish's refutation of {E(c['chosen'])}:</b> <span class=\"mv\">{E(c['refutation'])}</span></p>"
           if c.get("refutation") else "")
    where = f"{E(c['origin'])} &middot; " if c.get("origin") else ""
    return f"""
<section class="case panel" id="{E(anchor)}" data-f="{' '.join(_slug(t) for t in _tags(c))}">
  <h2>{ident}<span class="nag" title="Stockfish: our move's win% below the best move's">&minus;{c['loss']:.0f} win%</span>
    {side} to move: <span class="mv">{E(c.get('chosen') or '–')}</span>{instead} {chips}</h2>
  {about}
  {detail}
  <div class="boards">{boards}</div>
  <div class="scroll"><h3>Candidates (red: ours, green: good move)</h3>{_cands_table(c)}</div>
  <div class="grid2">{_line_block(c, "our_line", "Our line")}{_line_block(c, "good_line", "The good move's line, as we expected it")}</div>
  {ref}
  <p class="small muted mono">{where}{E(c['fen'])}</p>
</section>"""


EXTRA = """
.boards { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; max-width: 960px }
.boards figure { margin: 0; display: grid; gap: 6px; min-width: 0 }
.boards figcaption { font-size: 0.8rem; color: var(--muted) }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px }
.grid2 > div { min-width: 0 }
.line { display: grid; gap: 8px; align-content: start }
.line h4 { margin: 0; font-size: 0.85rem }
.facts { margin: 0; padding-left: 18px; display: grid; gap: 2px }
.case { display: grid; gap: 14px }
.case table tr.bad td { background: var(--bad-soft) }
.case table tr.good td { background: var(--good-soft) }
.small { font-size: 0.82rem } .mono { font-family: var(--mono); overflow-wrap: anywhere }
"""

SCRIPT = """
(function () {
  const buttons = document.querySelectorAll(".filter");
  const cases = document.querySelectorAll(".case");
  function apply(f) {
    cases.forEach((el) => { el.hidden = !(f === "all" || el.dataset.f.split(" ").includes(f)); });
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === f)));
  }
  buttons.forEach((b) => b.addEventListener("click", () => apply(b.dataset.f)));
})();
"""


def summary(cases):
    """Counts for the page's summary and filters."""
    count = lambda key: Counter(c[key]["class"] for c in cases if c.get(key))
    missed = [c["our_line"]["missed"] for c in cases if c.get("our_line") and c["our_line"]["missed"]]
    return {"cause": Counter(c["cause"] for c in cases), "which": Counter(c["which"] for c in cases if c.get("which")),
            "our_line": count("our_line"), "good_line": count("good_line"),
            "missed": len(missed), "missed_unsearched": sum(not m["searched"] for m in missed)}


def to_html(cases, source, kind, n_rows, min_loss=None):
    s = summary(cases)
    n = len(cases)
    depth = rust_client.switches()["DEFAULT_DEPTH"]
    title = "Puzzle Misses" if kind == "puzzles" else "Big Losses"
    ref = "the solution" if kind == "puzzles" else "Stockfish's best move"
    if kind == "puzzles":
        scope = f"our top move is not the solution in <b>{n}</b> of {n_rows} puzzles."
        ids = ("Each puzzle's ID links to Lichess; the page anchor is <span class=\"mono\">#p-ID</span>.")
        extra = f"<li>Solutions longer than our depth ({depth} plies): <b>{sum(c['plies'] > depth for c in cases)}</b>.</li>"
    else:
        scope = f"<b>{n}</b> of our moves lose at least {min_loss} win% (of {n_rows} positions)."
        ids = ("Each position's ID (e.g. <span class=\"mono\">A-0123</span>: set A, position 123 of "
               "<span class=\"mono\">data/positions/game_positions.json</span>) is stable across runs and is the page "
               "anchor; the line under each position names the game it came from.")
        extra = ""
    cause, which = s["cause"], s["which"]
    filters = ([("all", "all", n)] + [(_slug(k), k, cause[k]) for k in CAUSES if cause[k]]
               + [(_slug(k), k, v) for k, v in which.most_common()]
               + [(_slug(f"our line: {k}"), f"our line: {k}", v) for k, v in s["our_line"].most_common()]
               + [(_slug(f"good line: {k}"), f"good line: {k}", v) for k, v in s["good_line"].most_common()])
    buttons = "".join(f'<button type="button" class="filter" data-f="{f}" aria-pressed="{str(f == "all").lower()}">'
                      f'{E(label)} <b>{v}</b></button>' for f, label, v in filters)
    return f"""<title>{title}</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>{STYLE}{EXTRA}</style>
<main>
<div class="intro">
  <h1>{title}</h1>
  <p>{E(os.path.basename(source))}, judged by Stockfish against {ref}: {scope}</p>
  <ul class="facts">
    <li>Our move as good as {ref} (loses under {ALSO_GOOD} win%): <b>{cause['our move also good']}</b>.</li>
    <li>A good move (loses under {GOOD}) was searched and ranked lower: <b>{cause['good move searched']}</b>.
      Of these: good move underrated (our win% {WRONG}+ below Stockfish's) <b>{which['good move underrated']}</b>;
      our move overrated <b>{which['our move overrated']}</b>; both <b>{which['both']}</b>; near-tie <b>{which['near-tie']}</b>.</li>
    <li>{ref.capitalize()} generated but cut from the root: <b>{cause['cut from the root']}</b>; not generated:
      <b>{cause['not generated']}</b>{f"; no move at all: <b>{cause['no candidates']}</b>" if cause['no candidates'] else ""}.</li>
    <li>Our line: end misjudged <b>{s['our_line']['end misjudged']}</b>; went astray earlier <b>{s['our_line']['line astray']}</b>.
      The good move's line: end misjudged <b>{s['good_line']['end misjudged']}</b>; went astray earlier
      <b>{s['good_line']['line astray']}</b>.</li>
    <li>An opponent reply {MISSED}+ win% better for them than our line's: <b>{s['missed']}</b>; our search never looked at
      <b>{s['missed_unsearched']}</b> of these.</li>
    {extra}
  </ul>
  <p>Win% is for the side to move in the position. Each heading shows how much our move loses (Stockfish's win% for
  its best move minus ours). Sorted: real misses first, then by that loss, largest first. "Ours" in a line table is our
  engine's own search from that position. A line "went astray" when Stockfish agrees with our score at its end (so it
  went wrong earlier); its "end is misjudged" when Stockfish disagrees there. {ids}</p>
</div>
<div class="counts" role="group" aria-label="Filter">{buttons}</div>
{''.join(_case(c) for c in cases)}
</main>
<script>{SCRIPT}</script>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=("positions", "puzzles"))
    ap.add_argument("rows", help="bench_positions.py run --save (positions) or bench_search.py --save (puzzles) output")
    ap.add_argument("--min-loss", type=float, default=20, help="positions: our move loses at least this (win%%)")
    ap.add_argument("--puzzles", default="data/puzzles_bench.csv", help="puzzles: the CSV the run was made from")
    ap.add_argument("--out")
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--html-only", action="store_true", help="rebuild the page from the saved .json")
    args = ap.parse_args(argv)
    rust_client.check_binary()
    suffix = "_misses" if args.kind == "puzzles" else "_bigloss"
    out = args.out or os.path.splitext(args.rows)[0] + suffix + ".html"
    data = os.path.splitext(out)[0] + ".json"
    rows = json.load(open(args.rows))
    if args.html_only:
        cases = json.load(open(data))
    else:
        items = (puzzle_items(rows, args.puzzles) if args.kind == "puzzles"
                 else position_items(rows, args.min_loss))
        with Pool(args.jobs, initializer=_init) as pool:
            cases = pool.map(_work, items, chunksize=1)
    cases.sort(key=lambda c: (c["cause"] == "our move also good", -c["loss"]))
    with open(data, "w") as f:
        json.dump(cases, f, indent=1)
    with open(out, "w") as f:
        f.write(to_html(cases, args.rows, args.kind, len(rows), args.min_loss))
    print(f"{len(cases)} {'misses' if args.kind == 'puzzles' else 'positions'} -> {out}")


if __name__ == "__main__":
    main()
