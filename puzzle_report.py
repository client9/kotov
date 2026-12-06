"""
Puzzle-miss report: every puzzle in a bench_search.py run where our top move is not the
solution, diagnosed, as one HTML page (the puzzle counterpart of bigloss_report.py).

Per puzzle:
  - cause: "not generated" (the solution is not in the generator's list), "cut from the
    root" (generated, but outside the root's ROOT_WIDTH and not a check) or "searched,
    ranked lower" (searched; its rank and our win% next to our top move's);
  - Stockfish's view: win% for the solution and for our move. When our move loses less
    than ALSO_GOOD win% by Stockfish the miss is "our move also good" (Lichess accepts
    only one move; ours may be as good);
  - for a searched solution, which side of the comparison is wrong: the solution
    underrated (our win% below Stockfish's) and / or our move overrated;
  - our expected line for the solution next to the puzzle's line: the first ply where
    they differ, with Stockfish's and our win% along our line, and whether its end is
    misjudged (Stockfish disagrees with our score there) or the line went astray earlier;
  - Stockfish's refutation of our move when it loses.

Usage:
    python puzzle_report.py data/cache/search_leafmate.json [--puzzles data/puzzles_bench.csv]
                            [--out page.html] [--jobs 10] [--html-only]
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
import candidates
import engine
import gencache
from bench_puzzles import iter_puzzles, open_puzzles, puzzle_position
from bigloss_report import EXTRA
from blunder_report import E, GREEN, ORANGE, RED, STYLE, _board

ALSO_GOOD = 5     # our move loses less than this (Stockfish win%): as good as the solution
AGREE = 15        # our score within this of Stockfish's: they agree
WRONG = 10        # our score this far from Stockfish's counts as under- / overrated


def _init():
    bs._init("stockfish", 1_000_000, True)
    gencache.enable()


def _us(w, board, us):
    return w if board.turn == us else 100 - w


def _ours(board, us):
    a = engine.analyze(board, fallback_all=True)
    return None if not a["ranked"] else _us(a["ranked"][0]["win"], board, us)


def _trace(board, line, us, puzzle_line):
    """Along our line: our search's and Stockfish's win% (for us) after every ply, and the
    puzzle's move at that ply. Returns (trace, end position, first ply that differs)."""
    pos = board.copy()
    trace, diverge = [], None
    for k, u in enumerate(line):
        mv = chess.Move.from_uci(u) if u != "0000" else chess.Move.null()
        san = "pass" if u == "0000" else pos.san(mv)
        pz = puzzle_line[k] if k < len(puzzle_line) else None
        pz_san = pos.san(pz) if pz is not None and pz in pos.legal_moves else None
        if diverge is None and pz is not None and pz != mv:
            diverge = k + 1
        pos.push(mv)
        if pos.is_game_over() or u == "0000":
            trace.append({"ply": k + 1, "move": san, "puzzle": pz_san, "sf": None, "ours": None})
            continue
        sf_w, _ = bs._analyse(pos)
        trace.append({"ply": k + 1, "move": san, "puzzle": pz_san, "sf": round(_us(sf_w, pos, us), 1),
                      "ours": _ours(pos, us)})
    return trace, pos, diverge


def diagnose(item):
    row, moves = item
    board = chess.Board(row["fen"])
    us = board.turn
    solution = [chess.Move.from_uci(u) for u in moves]
    sol = solution[0]
    a = engine.analyze(board, fallback_all=True)
    best_w, best_uci = bs._analyse(board)
    cands = []
    for c in a["ranked"]:
        w = best_w if c["uci"] == best_uci else bs._score_move(board, chess.Move.from_uci(c["uci"]))
        cands.append({"move": c["move"], "uci": c["uci"], "win": c["win"], "sf_win": round(w, 1),
                      "pv": c["pv"], "pv_uci": c["pv_uci"], "reasons": candidates.reason_text(c["reasons"])})
    gen = [c["uci"] for c in engine.generate(board, positional=True, plans=True)]
    sol_w = best_w if sol.uci() == best_uci else bs._score_move(board, sol)
    top = max(sol_w, best_w)
    chosen = cands[0] if cands else None
    sol_row = next((c for c in cands if c["uci"] == sol.uci()), None)
    out = {"id": row["id"], "rating": row["rating"], "themes": row["themes"], "fen": row["fen"], "us": us,
           "solution": board.san(sol), "sol_uci": sol.uci(), "plies": len(solution),
           "puzzle_line": board.variation_san(solution),
           "sol_sf": round(sol_w, 1), "best_san": board.san(chess.Move.from_uci(best_uci)), "best_sf": round(best_w, 1),
           "gen_rank": gen.index(sol.uci()) + 1 if sol.uci() in gen else None, "n_gen": len(gen),
           "cands": cands, "sol_rank": cands.index(sol_row) + 1 if sol_row else None}
    if chosen is None:
        out.update(cause="no candidates", loss=round(top, 1))
        return out
    out["chosen"] = chosen["move"]
    out["chosen_uci"] = chosen["uci"]
    out["loss"] = round(max(0.0, top - chosen["sf_win"]), 1)
    if sol_row:
        out["cause"] = "searched, ranked lower"
    elif out["gen_rank"]:
        out["cause"] = "cut from the root"
    else:
        out["cause"] = "not generated"
    out["also_good"] = out["loss"] < ALSO_GOOD
    out["ours_over"] = round(chosen["win"] - chosen["sf_win"], 1)          # our move overrated by
    if sol_row:
        out["sol_win"] = sol_row["win"]
        out["sol_under"] = round(sol_row["sf_win"] - sol_row["win"], 1)    # solution underrated by
        out["ours_gap"] = round(chosen["win"] - sol_row["win"], 1)
        trace, end, diverge = _trace(board, sol_row["pv_uci"], us, solution)
        out["trace"], out["diverge"] = trace, diverge
        out["end_fen"] = end.fen()
        last = next((t for t in reversed(trace) if t["sf"] is not None), None)
        out["end_sf"] = last["sf"] if last else None
        out["line_class"] = ("line astray" if last and abs(last["sf"] - sol_row["win"]) <= AGREE
                             else "end misjudged")
        if not end.is_game_over():
            out["end_sf_best"] = bs._analyse(end)[1]
    if not out["also_good"]:
        after = board.copy()
        after.push(chess.Move.from_uci(chosen["uci"]))
        if not after.is_game_over():
            info = bs._engine.analyse(after, chess.engine.Limit(nodes=1_000_000))
            out["refutation"] = after.variation_san(info["pv"][:10])
    return out


def _which(c):
    """Which side of the comparison is wrong (searched solutions only)."""
    if c["cause"] != "searched, ranked lower":
        return None
    under, over = c["sol_under"] >= WRONG, c["ours_over"] >= WRONG
    return ("both" if under and over else "solution underrated" if under
            else "our move overrated" if over else "near-tie")


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

def _cands_table(c):
    rows = []
    for x in c["cands"]:
        cls = "good" if x["uci"] == c["sol_uci"] else "bad" if x["uci"] == c.get("chosen_uci") else ""
        rows.append(f"<tr class=\"{cls}\"><td class=\"mv\">{E(x['move'])}</td><td class=\"num\">{x['win']:.1f}</td>"
                    f"<td class=\"num\">{x['sf_win']:.0f}</td><td class=\"mv small\">{E(' '.join(x['pv'][1:6]))}</td>"
                    f"<td class=\"small muted\">{E(x['reasons'])}</td></tr>")
    return ("<table><thead><tr><th>candidate</th><th class=\"num\">our win%</th><th class=\"num\">SF win%</th>"
            "<th>our expected line</th><th>reasons</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def _trace_table(c):
    def num(x):
        return "" if x is None else f"{x:.0f}"
    rows = []
    for t in c["trace"]:
        diff = "" if t["sf"] is None or t["ours"] is None else f"{t['ours'] - t['sf']:+.0f}"
        mark = " class=\"bad\"" if t["ply"] == c["diverge"] else ""
        rows.append(f"<tr{mark}><td class=\"num\">{t['ply']}</td><td class=\"mv\">{E(t['move'])}</td>"
                    f"<td class=\"mv muted\">{E(t['puzzle'] or '')}</td>"
                    f"<td class=\"num\">{num(t['ours'])}</td><td class=\"num\">{num(t['sf'])}</td>"
                    f"<td class=\"num\">{diff}</td></tr>")
    return ("<table><thead><tr><th class=\"num\">ply</th><th>our line</th><th>puzzle</th><th class=\"num\">ours</th>"
            "<th class=\"num\">SF</th><th class=\"num\">ours − SF</th></tr></thead><tbody>" + "".join(rows)
            + "</tbody></table>")


def _slug(s):
    return s.replace(",", "").replace(" ", "-")


def _case(i, c):
    board = chess.Board(c["fen"])
    sol = chess.Move.from_uci(c["sol_uci"])
    arrows = [chess.svg.Arrow(sol.from_square, sol.to_square, color=GREEN)]
    if c.get("chosen_uci"):
        ch = chess.Move.from_uci(c["chosen_uci"])
        arrows.insert(0, chess.svg.Arrow(ch.from_square, ch.to_square, color=RED))
    boards = f"<figure><figcaption>Puzzle (red: ours, green: solution)</figcaption>{_board(board, arrows, None, c['us'])}</figure>"
    if c.get("end_fen"):
        end = chess.Board(c["end_fen"])
        ea = []
        if c.get("end_sf_best"):
            m = chess.Move.from_uci(c["end_sf_best"])
            ea = [chess.svg.Arrow(m.from_square, m.to_square, color=ORANGE)]
        boards += (f"<figure><figcaption>End of our line for the solution (orange: Stockfish's move)</figcaption>"
                   f"{_board(end, ea, end.peek() if end.move_stack else None, c['us'])}</figure>")
    side = "White" if c["us"] else "Black"
    which = _which(c)
    chips = f"<span class=\"chip c-misjudged\">{E(c['cause'])}</span>"
    if which:
        chips += f"<span class=\"chip c-threat-on-the-board\">{E(which)}</span>"
    if c.get("line_class"):
        chips += f"<span class=\"chip c-refutation-not-searched\">{E(c['line_class'])}</span>"
    if c.get("also_good"):
        chips += "<span class=\"chip\">our move also good</span>"
    if c["cause"] == "no candidates":
        detail = "<p>Our generator suggested no move.</p>"
    else:
        detail = (f"<p>Solution <b class=\"mv\">{E(c['solution'])}</b>: Stockfish {c['sol_sf']:.0f}%"
                  + (f", ours {c['sol_win']:.1f}% (rank {c['sol_rank']} of {len(c['cands'])} searched)" if c.get("sol_rank")
                     else "")
                  + f". Generator rank: {c['gen_rank'] or 'not generated'} of {c['n_gen']}"
                  + f" (root searches the top {engine.switch("ROOT_WIDTH")} plus checks).</p>"
                  f"<p>Our move <b class=\"mv\">{E(c['chosen'])}</b>: ours {c['cands'][0]['win']:.1f}%, "
                  f"Stockfish {c['cands'][0]['sf_win']:.0f}% (loses {c['loss']:.0f}). "
                  f"Stockfish's best: <span class=\"mv\">{E(c['best_san'])}</span> {c['best_sf']:.0f}%.</p>")
    trace = ""
    if c.get("trace"):
        dv = (f"Our line leaves the puzzle's at ply {c['diverge']}." if c["diverge"]
              else "Our line follows the puzzle's as far as it goes.")
        trace = (f"<div class=\"scroll\"><h3>Our line for the solution, win% for {side}</h3>"
                 f"<p class=\"small\">{dv} End: ours {c['sol_win']:.0f}, Stockfish {c['end_sf'] if c['end_sf'] is not None else '–'}"
                 f" ({E(c['line_class'])}).</p>{_trace_table(c)}</div>")
    ref = (f"<p><b>Stockfish's refutation of {E(c['chosen'])}:</b> <span class=\"mv\">{E(c['refutation'])}</span></p>"
           if c.get("refutation") else "")
    return f"""
<section class="case panel" id="p-{E(c['id'])}" data-f="{_slug(c['cause'])} {_slug(which or '')} {'alsogood' if c.get('also_good') else 'real'}">
  <h2><span class="nag">{c['loss']:.0f}</span> <a href="https://lichess.org/training/{E(c['id'])}">{E(c['id'])}</a>
    ({c['rating']}), {side} to move: <span class="mv">{E(c.get('chosen') or '–')}</span> instead of
    <span class="mv">{E(c['solution'])}</span> {chips}</h2>
  <p class="small muted">{E(' '.join(c['themes']))}; puzzle line ({c['plies']} plies): <span class="mv">{E(c['puzzle_line'])}</span></p>
  {detail}
  <div class="boards">{boards}</div>
  <div class="grid2">
    <div class="scroll"><h3>Candidates (green: solution, red: ours)</h3>{_cands_table(c)}</div>
    {trace}
  </div>
  {ref}
  <p class="small muted mono">{E(c['fen'])}</p>
</section>"""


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


def to_html(cases, source, n_puzzles):
    n = len(cases)
    real = [c for c in cases if not c.get("also_good")]
    cause = Counter(c["cause"] for c in real)
    which = Counter(_which(c) for c in real if _which(c))
    line = Counter(c["line_class"] for c in real if c.get("line_class"))
    filters = ([("all", "all", n), ("real", "real misses", len(real)), ("alsogood", "our move also good", n - len(real))]
               + [(_slug(k), k, v) for k, v in cause.most_common()]
               + [(_slug(k), k, v) for k, v in which.most_common()])
    buttons = "".join(f'<button type="button" class="filter" data-f="{f}" aria-pressed="{str(f == "all").lower()}">'
                      f'{E(label)} <b>{v}</b></button>' for f, label, v in filters)
    longer = sum(c["plies"] > engine.switch("DEFAULT_DEPTH") for c in real)
    return f"""<title>Puzzle Misses</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>{STYLE}{EXTRA}</style>
<main>
<div class="intro">
  <h1>Puzzle Misses</h1>
  <p>{E(os.path.basename(source))}: our top move is not the solution in <b>{n}</b> of {n_puzzles} puzzles.
  By Stockfish our move is as good (loses under {ALSO_GOOD} win%) in <b>{n - len(real)}</b>; the other
  <b>{len(real)}</b> are real misses. Of those: not generated <b>{cause['not generated']}</b>, generated but cut from
  the root <b>{cause['cut from the root']}</b>, searched and ranked lower <b>{cause['searched, ranked lower']}</b>.
  Among the searched: solution underrated (our win% {WRONG}+ below Stockfish's) <b>{which['solution underrated']}</b>,
  our move overrated <b>{which['our move overrated']}</b>, both <b>{which['both']}</b>, near-tie <b>{which['near-tie']}</b>;
  our line for the solution ends misjudged in <b>{line['end misjudged']}</b> and goes astray earlier in
  <b>{line['line astray']}</b>. Solutions longer than our depth ({engine.switch("DEFAULT_DEPTH")} plies): <b>{longer}</b>.</p>
  <p>Win% is for the side to move. Sorted: real misses first, by how much our move loses.</p>
</div>
<div class="counts" role="group" aria-label="Filter puzzles">{buttons}</div>
{''.join(_case(i, c) for i, c in enumerate(cases))}
</main>
<script>{SCRIPT}</script>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rows", help="bench_search.py --save output")
    ap.add_argument("--puzzles", default="data/puzzles_bench.csv")
    ap.add_argument("--out")
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--html-only", action="store_true", help="rebuild the page from the saved .json")
    ap.add_argument("--rust", action="store_true", help="the Rust engine (engine.py) instead of the Python reference")
    args = ap.parse_args()
    if args.rust:
        engine.use_rust()
    out = args.out or os.path.splitext(args.rows)[0] + "_misses.html"
    rows = json.load(open(args.rows))
    if args.html_only:
        cases = json.load(open(os.path.splitext(out)[0] + ".json"))
    else:
        ids = {r["id"] for r in rows if r["search_rank"] != 0}
        with open_puzzles(args.puzzles) as f:
            lines = {p["PuzzleId"]: [m.uci() for m in puzzle_position(p)[1]] for p in iter_puzzles(f)
                     if p["PuzzleId"] in ids}
        items = [(r, lines[r["id"]]) for r in rows if r["id"] in ids]
        with Pool(args.jobs, initializer=_init) as pool:
            cases = pool.map(diagnose, items, chunksize=1)
    cases.sort(key=lambda c: (bool(c.get("also_good")), -c["loss"]))
    with open(os.path.splitext(out)[0] + ".json", "w") as f:
        json.dump(cases, f, indent=1)
    with open(out, "w") as f:
        f.write(to_html(cases, args.rows, len(rows)))
    print(f"{len(cases)} misses -> {out}")


if __name__ == "__main__":
    main()
