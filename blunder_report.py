"""
Blunder report for a match run (bench_play.py): every move of ours that lost at least
--min-loss win% (default 30, Lichess's blunder), diagnosed with Stockfish and the current
engine, written as one HTML page with a game viewer per game.

Per blunder: the position before and after our move (our move red, Stockfish's best
green, Stockfish's refutation orange), what the engine said in the game, our candidates'
win% next to Stockfish's, the opponent's replies in our generation order with the search's
cut-off, the threat at the root (search.find_threat), and what the current engine plays.

Causes (automatic, first match; also shown as tags):
  threat on the board      Stockfish's refutation is the threat our engine finds at the root
                           (the move was an answer to nothing, the threat was already there)
  refutation not searched  the refutation ranks beyond REPLY_WIDTH replies and isn't a check
  best move not generated  Stockfish's best move wasn't among our root candidates
  misjudged                everything was searched; the evaluation at the end of the lines
                           (or the depth) got it wrong
"Fixed now" = the current engine plays a move Stockfish rates at least 10 win% better.

Usage:
    python blunder_report.py data/played/<run>                  # -> <run>/blunders/index.html
    python blunder_report.py data/played/<run> --min-loss 20 --nodes 300000 --jobs 10
"""

import argparse
import html
import json
import math
import os
import re
from concurrent.futures import ProcessPoolExecutor

import chess
import chess.engine
import chess.pgn
import chess.svg

import export
import engine
from candidates import reason_text

NODES = 1_000_000
FIXED_GAIN = 10
CAUSES = ["threat on the board", "refutation not searched", "best move not generated", "misjudged"]


def win(cp):
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def _position(pgn_path, ply):
    """(game, board before our move at `ply`, game comment on our move)."""
    game = chess.pgn.read_game(open(pgn_path))
    node = game
    for _ in range(ply):
        node = node.variations[0]
    board = node.parent.board()
    return game, board, export.EVAL_TAG.sub("", node.comment).strip()


def diagnose(item):
    """Worker: one blunder. item = (pgn path, ply, san, loss, level, nodes)."""
    pgn_path, ply, san, loss, level, nodes = item
    game, b, comment = _position(pgn_path, ply)
    us = b.turn
    sf = chess.engine.SimpleEngine.popen_uci("stockfish")
    lim = chess.engine.Limit(nodes=nodes)

    def sf_after(move):            # Stockfish win% for us after our `move`
        bb = b.copy()
        bb.push(move)
        if bb.is_game_over():
            o = bb.outcome()
            return 50.0 if o.winner is None else (100.0 if o.winner == us else 0.0)
        return round(win(sf.analyse(bb, lim)["score"].pov(us).score(mate_score=10000)), 1)

    try:
        a = engine.analyze(b.copy(), fallback_all=True)
        played = b.parse_san(san)
        sf_cache = {}

        def sfw(uci):
            if uci not in sf_cache:
                sf_cache[uci] = sf_after(chess.Move.from_uci(uci))
            return sf_cache[uci]

        best_info = sf.analyse(b, lim)
        sf_best = best_info["pv"][0]
        rows = [{"move": r["move"], "uci": r["uci"], "ours": r["win"], "sf": sfw(r["uci"]),
                 "pv": r["pv"], "reasons": r["reasons"]} for r in a["ranked"][:6]]
        played_sf = sfw(played.uci())
        best_sf = sfw(sf_best.uci())
        root_ucis = [r["uci"] for r in a["ranked"]]
        after = b.copy()
        after.push(played)
        refutation, ref_line = None, ""
        if not after.is_game_over():
            ref = sf.analyse(after, lim)
            if ref.get("pv"):
                refutation = ref["pv"][0]
                ref_line = after.variation_san(ref["pv"][:8])
        # Replies after our move, in generation order, and which ones the search takes.
        gen = engine.generate(after, positional=True, plans=False)
        threat = a.get("threat")
        replies, ref_rank = [], None
        for i, c in enumerate(gen):
            mv = chess.Move.from_uci(c["uci"])
            is_ref = refutation is not None and mv == refutation
            if is_ref:
                ref_rank = i + 1
            if i < 12 or is_ref:
                check = after.gives_check(mv)
                by = ("top" if i < engine.switch("REPLY_WIDTH") else "check" if check
                      else "threat" if threat and c["uci"] == threat["uci"] else None)
                replies.append({"rank": i + 1, "san": c["move"], "uci": c["uci"], "reasons": c["reasons"],
                                "searched": by, "refutation": is_ref})
        ref_searched = refutation is not None and (
            after.gives_check(refutation) or (ref_rank is not None and ref_rank <= engine.switch("REPLY_WIDTH"))
            or (threat is not None and refutation.uci() == threat["uci"]))
        tags = []
        if threat and refutation is not None and refutation.uci() == threat["uci"]:
            tags.append("threat on the board")
        if refutation is not None and not ref_searched:
            tags.append("refutation not searched")
        if sf_best.uci() not in root_ucis:
            tags.append("best move not generated")
        if not tags:
            tags.append("misjudged")
        top = a["ranked"][0] if a["ranked"] else None
        now_sf = sfw(top["uci"]) if top else None
        return {
            "pgn": os.path.basename(pgn_path), "ply": ply, "level": level, "fen": b.fen(), "us": us,
            "move_no": f"{b.fullmove_number}{'.' if us else '...'}",
            "white": game.headers.get("White", "?"), "black": game.headers.get("Black", "?"),
            "result": game.headers.get("Result", "*"),
            "played": san, "played_uci": played.uci(), "loss": round(loss, 1), "played_sf": played_sf,
            "comment": comment, "kind_now": a["classification"]["kind"],
            "sf_best": b.san(sf_best), "sf_best_uci": sf_best.uci(), "sf_best_win": best_sf,
            "rows": rows, "refutation": after.san(refutation) if refutation else None,
            "ref_uci": refutation.uci() if refutation else None, "ref_line": ref_line,
            "ref_rank": ref_rank, "replies": replies,
            "threat": threat and {k: threat[k] for k in ("move", "uci", "line", "win", "size", "real",
                                                         "stopped_by", "allowed_by") if k in threat},
            "cause": tags[0], "tags": tags,
            "now": top and {"move": top["move"], "uci": top["uci"], "ours": top["win"], "sf": now_sf},
            "fixed": bool(top and top["uci"] != played.uci() and now_sf - played_sf >= FIXED_GAIN),
        }
    finally:
        sf.quit()


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

E = html.escape
RED, GREEN, ORANGE = "#c0392bcc", "#2f8f5bcc", "#e08a1ecc"


def _board(board, arrows, lastmove, us):
    s = chess.svg.board(board, orientation=us, arrows=arrows, lastmove=lastmove, size=300,
                        colors=export.BOARD_COLORS, coordinates=True)
    return re.sub(r'width="300" height="300"', 'width="100%" height="auto"', s, count=1)


def _nag(loss):
    return "??" if loss >= 30 else "?" if loss >= 20 else "?!"


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _case(c):
    b = chess.Board(c["fen"])
    us = b.turn
    played = chess.Move.from_uci(c["played_uci"])
    best = chess.Move.from_uci(c["sf_best_uci"])
    after = b.copy()
    after.push(played)
    gid = c["pgn"][:-4]
    anchor = f"case-{gid}-{c['ply']}"
    arrows = [chess.svg.Arrow(played.from_square, played.to_square, color=RED)]
    if best != played:
        arrows.append(chess.svg.Arrow(best.from_square, best.to_square, color=GREEN))
    ref_arrows = []
    if c["ref_uci"]:
        r = chess.Move.from_uci(c["ref_uci"])
        ref_arrows = [chess.svg.Arrow(r.from_square, r.to_square, color=ORANGE)]

    cand = "".join(
        f"<tr class=\"{'played' if r['uci'] == c['played_uci'] else 'best' if r['uci'] == c['sf_best_uci'] else ''}\">"
        f"<td class=\"mv\">{E(r['move'])}</td><td class=\"num\">{r['ours']:.1f}%</td>"
        f"<td class=\"num\">{r['sf']:.1f}%</td><td class=\"mv line\">{E(' '.join(r['pv']))}</td></tr>"
        for r in c["rows"])
    if c["sf_best_uci"] not in [r["uci"] for r in c["rows"]]:
        cand += (f"<tr class=\"best\"><td class=\"mv\">{E(c['sf_best'])}</td><td class=\"num muted\">"
                 f"{'not in top 6' if 'best move not generated' not in c['tags'] else 'not generated'}</td>"
                 f"<td class=\"num\">{c['sf_best_win']:.1f}%</td><td></td></tr>")

    reps = []
    for r in c["replies"]:
        if r["rank"] == engine.switch("REPLY_WIDTH") + 1:
            reps.append(f'<li class="cut">search width: {engine.switch("REPLY_WIDTH")} replies, plus checks and the threat</li>')
        tag = {"top": "searched", "check": "searched (check)", "threat": "searched (threat)"}.get(r["searched"], "not searched")
        cls = " ".join(x for x in ("ref" if r["refutation"] else "", "searched" if r["searched"] else "skipped") if x)
        reps.append(f"<li class=\"{cls}\"><span class=\"rk\">{r['rank']}</span><span class=\"mv\">{E(r['san'])}</span>"
                    f"<span class=\"why\">{E(reason_text(r['reasons']))}</span><span class=\"tag\">{tag}</span></li>")
    if c["refutation"] and c["ref_rank"] is None:
        reps.append(f"<li class=\"ref skipped\"><span class=\"rk\">–</span><span class=\"mv\">{E(c['refutation'])}</span>"
                    f"<span class=\"why\">not generated at all</span><span class=\"tag\">not searched</span></li>")

    t = c.get("threat")
    threat_html = "<p class=\"muted\">None found (in check, or no candidate after a pass).</p>"
    if t:
        size = f"{t['size']:+.0f}" if "size" in t else ""
        threat_html = (f"<p><b class=\"mv\">{E(t['move'])}</b> ({E(' '.join(t['line']))}), "
                       f"{size} win% for them over now{'' if t.get('real') else ' (not named: small)'}.")
        if t.get("real"):
            threat_html += (f" Stopped by {E(', '.join(t['stopped_by']) or 'none')}; "
                            f"allowed by {E(', '.join(t['allowed_by']) or 'none')}.")
        threat_html += "</p>"

    now = c["now"]
    if c["fixed"]:
        now_html = (f"<p class=\"verdict ok\">Fixed: the current engine plays <b class=\"mv\">{E(now['move'])}</b> "
                    f"(Stockfish {now['sf']:.0f}% vs {c['played_sf']:.0f}%).</p>")
    elif now and now["uci"] != c["played_uci"]:
        now_html = (f"<p class=\"verdict no\">The current engine plays <b class=\"mv\">{E(now['move'])}</b> "
                    f"(Stockfish {now['sf']:.0f}%), no real improvement.</p>")
    else:
        now_html = f"<p class=\"verdict no\">The current engine still plays <b class=\"mv\">{E(c['played'])}</b>.</p>"

    side = "White" if us else "Black"
    tags = "".join(f'<span class="chip c-{_slug(x)}">{E(x)}</span>' for x in c["tags"])
    return f"""<section class="case" id="{anchor}" data-cause="{_slug(c['cause'])}" data-fixed="{int(c['fixed'])}">
<header class="case-head">
  <h2><span class="mv">{c['move_no']} {E(c['played'])}</span><span class="nag">{_nag(c['loss'])}</span> {tags}</h2>
  <p class="meta">Game {E(gid)}: {E(c['white'])} vs {E(c['black'])}, {E(c['result'])} · we play {side} vs {E(str(c['level']))} ·
  loses {c['loss']:.0f} win% · classified "{E(c['kind_now'])}" now · <a href="games/{E(gid)}.html#{c['ply']}">open the game at this move</a></p>
</header>
<div class="grid">
  <figure class="board">{_board(b, arrows, None, us)}
    <figcaption><span class="key red"></span>our move {E(c['played'])} ({c['played_sf']:.0f}%) <span class="key green"></span>Stockfish's {E(c['sf_best'])} ({c['sf_best_win']:.0f}%)</figcaption></figure>
  <figure class="board">{_board(after, ref_arrows, played, us)}
    <figcaption><span class="key orange"></span>refutation {E(c['refutation'] or '-')}{f", reply rank {c['ref_rank']}" if c['ref_rank'] else ''}</figcaption></figure>
  <div class="detail">
    <h3>What the engine said in the game</h3>
    <p class="comment">{E(c['comment']) or '<span class="muted">no comment</span>'}</p>
    <h3>Candidates now: our win% vs Stockfish's</h3>
    <div class="scroll"><table class="cands"><thead><tr><th>move</th><th>ours</th><th>Stockfish</th><th>our expected line</th></tr></thead>
    <tbody>{cand}</tbody></table></div>
    <h3>Current engine</h3>
    {now_html}
  </div>
  <div class="detail">
    <h3>Threat at the root (if we passed)</h3>
    {threat_html}
    <h3>Opponent replies after {E(c['played'])}, in generation order</h3>
    <ol class="replies">{''.join(reps)}</ol>
    <h3>Stockfish's refutation</h3>
    <p class="mv line">{E(c['ref_line']) or '-'}</p>
  </div>
</div>
</section>"""


STYLE = """
/* Layout: summary (counts, filters, table), then one case per blunder: two boards beside the
   engine's reasoning and the reply list. Palette follows the game viewer (export.py). */
:root {
  --bg: #f3f5f7; --surface: #ffffff; --fg: #1b2430; --muted: #5d6b7a; --line: #d6dde4;
  --accent: #1f6f8b; --accent-soft: #e1eef3;
  --bad: #b8232f; --bad-soft: #f8e3e5; --good: #2f7d4f; --good-soft: #e2f2e8; --ref: #a86410; --ref-soft: #fbefdc;
  --c1: #7a3fb0; --c1-soft: #efe5f8; --nag-fg: #ffffff;
  --sans: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SF Mono", Menlo, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #131920; --surface: #1b232c; --fg: #e3e9ef; --muted: #93a1b0; --line: #2d3843;
  --accent: #5fb3cf; --accent-soft: #1d3440;
  --bad: #f0626c; --bad-soft: #3a1d22; --good: #5cc48a; --good-soft: #17301f; --ref: #f0a64b; --ref-soft: #3a2a14;
  --c1: #c39af0; --c1-soft: #2c2140; --nag-fg: #10161c; color-scheme: dark } }
:root[data-theme="dark"] {
  --bg: #131920; --surface: #1b232c; --fg: #e3e9ef; --muted: #93a1b0; --line: #2d3843;
  --accent: #5fb3cf; --accent-soft: #1d3440;
  --bad: #f0626c; --bad-soft: #3a1d22; --good: #5cc48a; --good-soft: #17301f; --ref: #f0a64b; --ref-soft: #3a2a14;
  --c1: #c39af0; --c1-soft: #2c2140; --nag-fg: #10161c; color-scheme: dark }
* { box-sizing: border-box }
body { background: var(--bg); color: var(--fg); font: 15px/1.55 var(--sans);
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); padding-block: 28px 56px }
main { max-width: 1180px; margin: 0 auto; display: grid; gap: 24px }
h1 { font-size: 1.75rem; font-weight: 600; margin: 0; text-wrap: balance; letter-spacing: -0.01em }
h2 { font-size: 1.25rem; font-weight: 600; margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px }
h3 { font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); margin: 0 0 6px; font-weight: 600 }
p { margin: 0 }
a { color: var(--accent) }
a:focus-visible, button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px }
.intro { display: grid; gap: 10px; max-width: 76ch }
.intro p { color: var(--muted) }
.intro b { color: var(--fg); font-weight: 600 }
.mv { font-family: var(--mono); font-weight: 500 }
.num { font-variant-numeric: tabular-nums; text-align: right }
.muted { color: var(--muted) }
.nag { display: inline-block; background: var(--bad); color: var(--nag-fg); font: 600 0.72rem/1 var(--mono); padding: 3px 5px; border-radius: 4px; vertical-align: 2px }
.scroll { overflow-x: auto }
table { border-collapse: collapse; width: 100%; font-size: 0.9rem }
th { text-align: left; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); font-weight: 600; padding: 6px 10px; border-bottom: 1px solid var(--line); white-space: nowrap }
td { padding: 6px 10px; border-bottom: 1px solid var(--line); vertical-align: top }
.panel { background: var(--surface); border: 1px solid var(--line); border-radius: 8px }
.summary td { white-space: nowrap }
.counts { display: flex; flex-wrap: wrap; gap: 8px }
.filter { font: inherit; font-size: 0.85rem; border: 1px solid var(--line); background: var(--surface); color: var(--fg); border-radius: 999px; padding: 4px 12px; cursor: pointer; display: inline-flex; gap: 6px; align-items: baseline }
.filter b { font-variant-numeric: tabular-nums }
.filter[aria-pressed="true"] { background: var(--accent-soft); border-color: var(--accent); color: var(--accent) }
.chip { display: inline-block; font: 500 0.75rem/1.4 var(--sans); padding: 1px 8px; border-radius: 999px; white-space: nowrap }
.c-threat-on-the-board { background: var(--c1-soft); color: var(--c1) }
.c-refutation-not-searched { background: var(--ref-soft); color: var(--ref) }
.c-best-move-not-generated { background: var(--accent-soft); color: var(--accent) }
.c-misjudged { background: var(--bad-soft); color: var(--bad) }
.chip.ok { background: var(--good-soft); color: var(--good) }
.case { background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 20px; display: grid; gap: 16px; scroll-margin-top: 16px }
.case-head { display: grid; gap: 4px }
.meta { color: var(--muted); font-size: 0.9rem }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 20px 24px }
.board { margin: 0; display: grid; gap: 6px; align-content: start; max-width: 360px }
.board svg { display: block; width: 100%; height: auto; border-radius: 4px }
figcaption { font-size: 0.82rem; color: var(--muted); display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px }
.key { width: 14px; height: 4px; border-radius: 2px; display: inline-block }
.key.red { background: #c0392b } .key.green { background: #2f8f5b } .key.orange { background: #e08a1e }
.detail { min-width: 0; display: grid; gap: 14px; align-content: start }
.detail > h3 + * { margin-top: -10px }
.comment { font-size: 0.88rem; background: var(--accent-soft); padding: 10px 12px; border-radius: 6px; overflow-wrap: anywhere }
.line { font-size: 0.85rem; overflow-wrap: anywhere }
.cands td:first-child { white-space: nowrap }
.cands tr.played td { background: var(--bad-soft) }
.cands tr.best td { background: var(--good-soft) }
.replies { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; font-size: 0.86rem }
.replies li { display: grid; grid-template-columns: 1.8em 4.5em 1fr auto; gap: 8px; align-items: baseline; padding: 4px 8px; border-radius: 4px }
.replies .rk { color: var(--muted); font-variant-numeric: tabular-nums; text-align: right }
.replies .why { color: var(--muted); min-width: 0 }
.replies .tag { font-size: 0.75rem; color: var(--muted); white-space: nowrap }
.replies li.skipped { opacity: 0.72 }
.replies li.ref { background: var(--ref-soft); opacity: 1 }
.replies li.ref .mv, .replies li.ref .tag { color: var(--ref); font-weight: 600 }
.replies li.cut { display: block; font-size: 0.75rem; color: var(--accent); border-top: 2px dashed var(--accent); border-radius: 0; padding: 2px 8px 6px; margin-top: 4px }
.verdict { font-size: 0.9rem; padding: 10px 12px; border-radius: 6px }
.verdict.ok { background: var(--good-soft) } .verdict.no { background: var(--bad-soft) }
@media (max-width: 480px) { .replies li { grid-template-columns: 1.6em 4em 1fr } .replies .tag { grid-column: 2 / -1 } .case { padding: 14px } }
"""

SCRIPT = """
(function () {
  const buttons = document.querySelectorAll(".filter");
  const cases = document.querySelectorAll(".case");
  const rows = document.querySelectorAll(".summary tbody tr");
  function apply(f) {
    const show = (el) => f === "all" || (f === "fixed" ? el.dataset.fixed === "1"
                   : f === "unfixed" ? el.dataset.fixed === "0" : el.dataset.cause === f);
    cases.forEach((el) => { el.hidden = !show(el); });
    rows.forEach((el) => { el.hidden = !show(el); });
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === f)));
  }
  buttons.forEach((b) => b.addEventListener("click", () => apply(b.dataset.f)));
})();
"""


def to_html(cases, run_name, min_loss):
    n = len(cases)
    fixed = sum(c["fixed"] for c in cases)
    by_cause = {k: sum(c["cause"] == k for c in cases) for k in CAUSES}
    filters = [("all", "all", n), ("fixed", "fixed now", fixed), ("unfixed", "not fixed", n - fixed)]
    filters += [(_slug(k), k, v) for k, v in by_cause.items() if v]
    buttons = "".join(f'<button type="button" class="filter" data-f="{f}" aria-pressed="{str(f == "all").lower()}">'
                      f'{E(label)} <b>{v}</b></button>' for f, label, v in filters)
    rows = []
    for c in cases:
        anchor = f"case-{c['pgn'][:-4]}-{c['ply']}"
        now = c["now"]
        rows.append(
            f"<tr data-cause=\"{_slug(c['cause'])}\" data-fixed=\"{int(c['fixed'])}\">"
            f"<td><a href=\"#{anchor}\">{E(c['pgn'][:-4])}</a></td><td>{E(str(c['level']))}</td>"
            f"<td class=\"mv\">{c['move_no']} {E(c['played'])}</td><td class=\"num\">{c['loss']:.0f}</td>"
            f"<td class=\"mv\">{E(c['sf_best'])}</td><td class=\"mv\">{E(c['refutation'] or '-')}</td>"
            f"<td class=\"num\">{c['ref_rank'] or '-'}</td>"
            f"<td><span class=\"chip c-{_slug(c['cause'])}\">{E(c['cause'])}</span></td>"
            "<td>" + ('<span class="chip ok">' + E(now['move']) + '</span>' if c['fixed'] else '<span class="muted">no</span>') + "</td></tr>")
    causes_text = "; ".join(f"{k}: {v}" for k, v in by_cause.items() if v)
    return f"""<title>Blunder Report</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>{STYLE}</style>
<main>
<div class="intro">
  <h1>Blunder Report</h1>
  <p>Run <b>{E(run_name)}</b>: <b>{n}</b> of our moves lost at least {min_loss} win% (Stockfish referee). Causes, by
  the first that applies: {E(causes_text)}. The current engine avoids <b>{fixed}</b> of them (Stockfish
  +{FIXED_GAIN} win% or more). Win% is for the side we played.</p>
  <p>Red arrow: our move. Green: Stockfish's best. Orange: Stockfish's refutation of our move. "Misjudged"
  means the refutation was searched and Stockfish's move was a candidate: the evaluation or the depth got it wrong.</p>
</div>
<div class="counts" role="group" aria-label="Filter blunders">{buttons}</div>
<div class="panel summary scroll">
<table>
<thead><tr><th>game</th><th>vs</th><th>our move</th><th class="num">loss</th><th>SF best</th><th>refutation</th><th class="num">rank</th><th>cause</th><th>fixed now</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
</div>
{''.join(_case(c) for c in cases)}
</main>
<script>{SCRIPT}</script>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", help="a bench_play.py output directory (has results.json)")
    ap.add_argument("--min-loss", type=float, default=30)
    ap.add_argument("--nodes", type=int, default=NODES, help="Stockfish nodes per analysis")
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--out", help="output directory (default <run>/blunders)")
    ap.add_argument("--rust", action="store_true", help="the Rust engine (engine.py) instead of the Python reference")
    args = ap.parse_args()
    if args.rust:
        engine.use_rust()
    out = args.out or os.path.join(args.run, "blunders")
    os.makedirs(os.path.join(out, "games"), exist_ok=True)
    results = json.load(open(os.path.join(args.run, "results.json")))
    items = [(g["pgn"] if os.path.exists(g["pgn"]) else os.path.join(args.run, os.path.basename(g["pgn"])),
              m["ply"], m["san"], m["loss"], g["level"], args.nodes)
             for g in results["games"] for m in g["our_moves"]
             if m["loss"] is not None and m["loss"] >= args.min_loss]
    print(f"{len(items)} moves lost >= {args.min_loss} win%; diagnosing with {args.jobs} jobs...", flush=True)
    with ProcessPoolExecutor(args.jobs) as ex:
        cases = list(ex.map(diagnose, items))
    with open(os.path.join(out, "blunders.json"), "w") as f:
        json.dump(cases, f, indent=1)
    for pgn in sorted({i[0] for i in items}):
        game = chess.pgn.read_game(open(pgn))
        with open(os.path.join(out, "games", os.path.basename(pgn)[:-4] + ".html"), "w") as f:
            f.write(export.to_html(export.game_data(game)))
    with open(os.path.join(out, "index.html"), "w") as f:
        f.write(to_html(cases, os.path.basename(os.path.normpath(args.run)), args.min_loss))
    by = {k: sum(c["cause"] == k for c in cases) for k in CAUSES}
    print("by cause:", ", ".join(f"{k} {v}" for k, v in by.items()))
    print(f"fixed by the current engine: {sum(c['fixed'] for c in cases)}/{len(cases)}")
    print(f"wrote {os.path.join(out, 'index.html')}")


if __name__ == "__main__":
    main()
