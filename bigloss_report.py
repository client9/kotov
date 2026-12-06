"""
Big-loss report for the game-position benchmark (bench_positions.py): every position where
our move loses at least --min-loss win% (default 20), diagnosed, as one HTML page.

Per position:
  - our root candidates with our win% next to Stockfish's win% for each, so near-ties
    (our scores within a few win%, Stockfish's far apart) are visible;
  - kind: "good move searched" (some root candidate loses < GOOD win%: we had it and ranked
    it lower) or "no good candidate" (generation);
  - our expected line for the chosen move, with our search's win% and Stockfish's at every
    position along it, and the first opponent reply where Stockfish's choice is much better
    for the opponent than ours ("missed reply": its rank in our generator and whether the
    search looked at it);
  - the line's end: "line wrong" if Stockfish agrees with our score there (the line went
    astray earlier), else "end misjudged", with the end position's largest evaluation terms,
    en prise and trapped pieces, and available checks;
  - Stockfish's refutation of our move (10 plies).

Usage:
    python bigloss_report.py data/cache/pos_head.json [--min-loss 20] [--out page.html] [--jobs 10]
"""

import argparse
import json
import os
from multiprocessing import Pool

import chess
import chess.engine
import chess.svg

import bench_stockfish as bs
import candidates
import gencache
import engine
from blunder_report import E, GREEN, ORANGE, RED, STYLE, _board

GOOD = 10        # a root candidate losing less than this counts as a good move
AGREE = 15       # our score within this of Stockfish's: they agree
MISSED = 10      # an opponent reply this much better (for them) than our line's reply is "missed"


def _init():
    bs._init("stockfish", 1_000_000, True)
    gencache.enable()


def _us(w, board, us):
    return w if board.turn == us else 100 - w


def _ours(board, us):
    a = engine.analyze(board, fallback_all=True)
    return None if not a["ranked"] else _us(a["ranked"][0]["win"], board, us)


def diagnose(row):
    board = chess.Board(row["fen"])
    us = board.turn
    best_w, best_uci = bs._analyse(board)
    a = engine.analyze(board, fallback_all=True)
    cands = []
    for c in a["ranked"]:
        w = best_w if c["uci"] == best_uci else bs._score_move(board, chess.Move.from_uci(c["uci"]))
        cands.append({"move": c["move"], "uci": c["uci"], "win": c["win"], "sf_win": round(w, 1),
                      "loss": round(max(0, best_w - w), 1),
                      "pv": c["pv"], "reasons": candidates.reason_text(c["reasons"])})
    chosen = cands[0]
    good = min(cands, key=lambda c: c["loss"])
    gen = [c["uci"] for c in engine.generate(board, positional=True, plans=False)]
    out = {"fen": row["fen"], "us": us, "loss": row["loss"], "best": best_uci, "best_win": round(best_w, 1),
           "best_san": board.san(chess.Move.from_uci(best_uci)), "best_gen_rank": (gen.index(best_uci) + 1
                                                                                  if best_uci in gen else None),
           "cands": cands, "chosen": chosen, "good": good,
           "kind": "good move searched" if good["loss"] < GOOD else "no good candidate",
           "ours_gap": round(chosen["win"] - good["win"], 1), "sf_gap": round(chosen["loss"] - good["loss"], 1)}

    # Along our expected line.
    pos = board.copy()
    trace, missed = [], None
    line = a["ranked"][0]["pv_uci"]
    for k, u in enumerate(line):
        mv = chess.Move.from_uci(u) if u != "0000" else chess.Move.null()
        san = "pass" if u == "0000" else pos.san(mv)
        pos.push(mv)
        if pos.is_game_over() or u == "0000":
            trace.append({"ply": k + 1, "move": san, "sf": None, "ours": None})
            continue
        sf_w, sf_best = bs._analyse(pos)
        trace.append({"ply": k + 1, "move": san, "sf": round(_us(sf_w, pos, us), 1), "ours": _ours(pos, us)})
        # Opponent to move here, and our line continues: did we give them a much worse reply?
        if missed is None and pos.turn != us and k + 1 < len(line) and line[k + 1] != "0000":
            ours_reply = chess.Move.from_uci(line[k + 1])
            if sf_best != ours_reply.uci():
                w_ours = bs._score_move(pos, ours_reply)            # opponent's win% after our line's reply
                if sf_w - w_ours >= MISSED:
                    g = [c["uci"] for c in engine.generate(pos, positional=True, plans=False)]
                    sb = chess.Move.from_uci(sf_best)
                    rank = g.index(sf_best) + 1 if sf_best in g else None
                    tree_ply = k + 1          # plies from the root of our search (root move = ply 1)
                    # Full generation at every ply of the main search, then quiescence
                    # (captures and promotions; every move when in check). Extensions not counted.
                    full = tree_ply < engine.switch("DEFAULT_DEPTH")
                    width = engine.switch("REPLY_WIDTH") if full else None
                    if full:
                        looked = pos.gives_check(sb) or (rank is not None and rank <= width)
                    else:
                        looked = pos.is_check() or pos.is_capture(sb) or bool(sb.promotion)
                    missed = {"after_ply": k + 1, "sf_reply": pos.san(sb), "our_reply": pos.san(ours_reply),
                              "gain": round(sf_w - w_ours, 1), "rank": rank, "searched": looked,
                              "width": width, "full": full, "n_gen": len(g)}
    out["trace"], out["missed"] = trace, missed
    end = pos
    out["end_fen"] = end.fen()
    last = next((t for t in reversed(trace) if t["sf"] is not None), None)
    out["end_sf"] = last["sf"] if last else None
    out["line_class"] = ("line wrong" if last and abs(last["sf"] - chosen["win"]) <= AGREE else "end misjudged")
    if not end.is_game_over():
        out["end_sf_best"] = bs._analyse(end)[1]
        b = engine.breakdown(end, us)
        out["end_terms"] = sorted(((t["label"], t["cp"]) for t in b["terms"] if t["cp"]), key=lambda x: -abs(x[1]))[:6]
        out["end_material"] = b["material"]
        out["end_en_prise"] = {side: [f"{e['piece']} (-{e['loses']})" for e in engine.hanging(end, c)["en_prise"]]
                               for side, c in (("us", us), ("them", not us))}
        out["end_trapped"] = {side: [t["piece"] for t in engine.trapped(end, c)] for side, c in (("us", us), ("them", not us))}
        out["end_checks"] = [end.san(m) for m in end.legal_moves if end.gives_check(m)][:8]
    # Stockfish's refutation of our move.
    after = board.copy()
    after.push(chess.Move.from_uci(chosen["uci"]))
    if not after.is_game_over():
        info = bs._engine.analyse(after, chess.engine.Limit(nodes=1_000_000))
        out["refutation"] = after.variation_san(info["pv"][:10])
    return out


def _cands_table(c):
    rows = []
    for x in c["cands"]:
        cls = "bad" if x is c["cands"][0] and x["loss"] >= 20 else "good" if x["uci"] == c["good"]["uci"] else ""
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
        rows.append(f"<tr><td class=\"num\">{t['ply']}</td><td class=\"mv\">{E(t['move'])}</td>"
                    f"<td class=\"num\">{num(t['ours'])}</td><td class=\"num\">{num(t['sf'])}</td>"
                    f"<td class=\"num\">{diff}</td></tr>")
    return ("<table><thead><tr><th class=\"num\">ply</th><th>move</th><th class=\"num\">ours</th>"
            "<th class=\"num\">SF</th><th class=\"num\">ours − SF</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def _case(i, c):
    board = chess.Board(c["fen"])
    ch = chess.Move.from_uci(c["chosen"]["uci"])
    gd = chess.Move.from_uci(c["good"]["uci"])
    arrows = [chess.svg.Arrow(ch.from_square, ch.to_square, color=RED)]
    if gd != ch:
        arrows.append(chess.svg.Arrow(gd.from_square, gd.to_square, color=GREEN))
    before = _board(board, arrows, None, c["us"])
    end = chess.Board(c["end_fen"])
    end_arrows = []
    if c.get("end_sf_best"):
        m = chess.Move.from_uci(c["end_sf_best"])
        end_arrows = [chess.svg.Arrow(m.from_square, m.to_square, color=ORANGE)]
    end_svg = _board(end, end_arrows, end.peek() if end.move_stack else None, c["us"])
    side = "White" if c["us"] else "Black"
    m = c["missed"]
    if m:
        where = f"full generation, width {m['width']}" if m["full"] else "quiescence: captures only"
        missed = (f"<p><b>Missed reply</b> after ply {m['after_ply']}: Stockfish's <b class=\"mv\">{E(m['sf_reply'])}</b> "
                  f"instead of our line's <span class=\"mv\">{E(m['our_reply'])}</span>, worth {m['gain']:.0f} win% to them. "
                  f"In our generator it ranks {m['rank'] or 'nowhere'} of {m['n_gen']} "
                  f"({where}): {'searched' if m['searched'] else '<b>not searched</b>'}.</p>")
    else:
        missed = "<p class=\"muted\">No opponent reply along our line is 10+ win% worse for them than Stockfish's choice.</p>"
    terms = "".join(f"<li>{E(l)} <span class=\"num\">{cp:+d}</span></li>" for l, cp in c.get("end_terms", []))
    ep = c.get("end_en_prise", {})
    tr = c.get("end_trapped", {})
    facts = (f"<li>Material (our view): {c.get('end_material', 0):+d}</li>"
             f"<li>En prise, ours: {E(', '.join(ep.get('us', [])) or 'none')}; theirs: {E(', '.join(ep.get('them', [])) or 'none')}</li>"
             f"<li>Trapped, ours: {E(', '.join(tr.get('us', [])) or 'none')}; theirs: {E(', '.join(tr.get('them', [])) or 'none')}</li>"
             f"<li>Checks for the side to move: {E(', '.join(c.get('end_checks', [])) or 'none')}</li>")
    kind_cls = "c-misjudged" if c["kind"] == "good move searched" else "c-best-move-not-generated"
    line_cls = "c-refutation-not-searched" if c["line_class"] == "line wrong" else "c-threat-on-the-board"
    return f"""
<section class="case panel" id="case-{i}" data-kind="{'searched' if c['kind'] == 'good move searched' else 'notgen'}" data-line="{'line' if c['line_class'] == 'line wrong' else 'end'}">
  <h2><span class="nag">{c['loss']:.0f}</span> {side} to move: <span class="mv">{E(c['chosen']['move'])}</span>
    <span class="chip {kind_cls}">{E(c['kind'])}</span><span class="chip {line_cls}">{E(c['line_class'])}</span></h2>
  <p>Our score: <b>{E(c['chosen']['move'])}</b> {c['chosen']['win']:.1f}% vs <b>{E(c['good']['move'])}</b> {c['good']['win']:.1f}%
    (gap {c['ours_gap']:+.1f}); Stockfish: {c['chosen']['sf_win']:.0f}% vs {c['good']['sf_win']:.0f}% (gap {-c['sf_gap']:+.0f}).
    Stockfish's best: <span class="mv">{E(c['best_san'])}</span> {c['best_win']:.0f}%.
    Our generator rank of Stockfish's best: {c['best_gen_rank'] or 'not generated'}.</p>
  <div class="boards">
    <figure><figcaption>Position (red: ours, green: best searched)</figcaption>{before}</figure>
    <figure><figcaption>End of our line (orange: Stockfish's move there)</figcaption>{end_svg}</figure>
  </div>
  <div class="grid2">
    <div class="scroll"><h3>Candidates</h3>{_cands_table(c)}</div>
    <div class="scroll"><h3>Our line, win% for {side}</h3>{_trace_table(c)}</div>
  </div>
  {missed}
  <div class="grid2">
    <div><h3>End of our line: largest terms (our view)</h3><ul class="facts">{terms}</ul></div>
    <div><h3>End of our line: perception</h3><ul class="facts">{facts}</ul></div>
  </div>
  <p><b>Stockfish's refutation:</b> <span class="mv">{E(c.get('refutation', ''))}</span></p>
  <p class="small muted mono">{E(c['fen'])}</p>
</section>"""


EXTRA = """
.boards { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 16px; max-width: 640px }
.boards figure { margin: 0; display: grid; gap: 6px; min-width: 0 }
.boards figcaption { font-size: 0.8rem; color: var(--muted) }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px }
.grid2 > div { min-width: 0 }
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
    cases.forEach((el) => { el.hidden = !(f === "all" || el.dataset.kind === f || el.dataset.line === f); });
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === f)));
  }
  buttons.forEach((b) => b.addEventListener("click", () => apply(b.dataset.f)));
})();
"""


def to_html(cases, source, min_loss):
    n = len(cases)
    k_s = sum(c["kind"] == "good move searched" for c in cases)
    l_w = sum(c["line_class"] == "line wrong" for c in cases)
    near = sum(c["kind"] == "good move searched" and c["ours_gap"] <= 5 for c in cases)
    mis = [c for c in cases if c["missed"]]
    not_searched = sum(not c["missed"]["searched"] for c in mis)
    filters = [("all", "all", n), ("searched", "good move searched", k_s), ("notgen", "no good candidate", n - k_s),
               ("line", "line wrong", l_w), ("end", "end misjudged", n - l_w)]
    buttons = "".join(f'<button type="button" class="filter" data-f="{f}" aria-pressed="{str(f == "all").lower()}">'
                      f'{E(label)} <b>{v}</b></button>' for f, label, v in filters)
    return f"""<title>Big Losses</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>{STYLE}{EXTRA}</style>
<main>
<div class="intro">
  <h1>Big Losses</h1>
  <p>Game-position benchmark ({E(os.path.basename(source))}): <b>{n}</b> of our moves lose at least {min_loss} win%
  by Stockfish. In <b>{k_s}</b> a good move (Stockfish loss under {GOOD}) was among our searched candidates, and in
  <b>{near}</b> of those our engine scored it within 5 win% of the move it chose. Our expected line is wrong
  (Stockfish agrees with our score at its end) in <b>{l_w}</b>; its end position is misjudged in <b>{n - l_w}</b>.
  A missed opponent reply (10+ win% better for them than our line's) appears in <b>{len(mis)}</b>, of which
  <b>{not_searched}</b> our search never looked at.</p>
  <p>Win% is for the side we played. "Ours" in the line table is our engine's own search from that position.</p>
</div>
<div class="counts" role="group" aria-label="Filter positions">{buttons}</div>
{''.join(_case(i, c) for i, c in enumerate(cases))}
</main>
<script>{SCRIPT}</script>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rows", help="bench_positions.py run --save output")
    ap.add_argument("--min-loss", type=float, default=20)
    ap.add_argument("--out")
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--html-only", action="store_true", help="rebuild the page from the saved .json")
    ap.add_argument("--rust", action="store_true", help="the Rust engine (engine.py) instead of the Python reference")
    args = ap.parse_args()
    if args.rust:
        engine.use_rust()
    out = args.out or os.path.splitext(args.rows)[0] + "_bigloss.html"
    if args.html_only:
        cases = json.load(open(os.path.splitext(out)[0] + ".json"))
        if any("sf_win" not in x for c in cases for x in c["cands"]):
            _init()
            for c in cases:
                c["best_win"] = round(bs._analyse(chess.Board(c["fen"]))[0], 1)
                for x in c["cands"]:
                    x["sf_win"] = round(c["best_win"] - x["loss"], 1)
            bs._engine.quit()
        for c in cases:          # chosen / good are copies in the JSON: re-link to the candidate rows
            c["chosen"] = c["cands"][0]
            c["good"] = next(x for x in c["cands"] if x["uci"] == c["good"]["uci"])
    else:
        rows = [r for r in json.load(open(args.rows)) if r["loss"] >= args.min_loss]
        with Pool(args.jobs, initializer=_init) as pool:
            cases = pool.map(diagnose, rows, chunksize=1)
    cases.sort(key=lambda c: (c["kind"] != "good move searched", -c["sf_gap"]))
    with open(os.path.splitext(out)[0] + ".json", "w") as f:
        json.dump(cases, f, indent=1)
    with open(out, "w") as f:
        f.write(to_html(cases, args.rows, args.min_loss))
    print(f"{len(cases)} positions -> {out}")


if __name__ == "__main__":
    main()
