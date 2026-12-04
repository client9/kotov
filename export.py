"""
Turn a game PGN written by play.py into a readable, self-contained HTML page.

The page shows the board for every move (click a move, or use the arrow keys), the
engine's reasoning for each of its moves split into parts (verdict, reasons, the line it
expects, why it beat the runner-up, the alternatives it searched), and the referee
Stockfish's view: an eval graph and a mark on every move that lost 10+ win% for the
side that played it (Lichess's scale: 10 inaccuracy, 20 mistake, 30 blunder).

Usage:
    python export.py data/played/<game>.pgn            # writes <game>.html beside it
    python export.py <game>.pgn --out viewer.html
    python export.py <game>.pgn --fragment             # without <html>/<head>/<body> (Artifact publishing)

Data and presentation stay split: game_data() returns a plain dict (parse_comment()
reads our comment format back into fields); to_html() renders it.
"""

import argparse
import html
import json
import math
import os
import re

import chess
import chess.pgn
import chess.svg

MATE_CP = 10_000
EVAL_TAG = re.compile(r"\s*\[%eval [^\]]*\]")
ENDING = re.compile(r"\s*(checkmate|stalemate|insufficient material|75-move rule|fivefold repetition|"
                    r"50-move rule|threefold repetition|(White|Black) resigns|"
                    r"referee eval (?:beyond|within) \d+ cp for \d+ plies|max plies)\s*$")
SEVERITY = ((30, "blunder"), (20, "mistake"), (10, "inaccuracy"))
BOARD_COLORS = {
    "square light": "#e3e7ea", "square dark": "#8b9db0",
    "square light lastmove": "#f0d98c", "square dark lastmove": "#c9ad5a",
    "margin": "#27313c", "coord": "#c3ccd6",
}


def win_white(cp):
    """Lichess's win% curve, White's view."""
    if cp is None:
        return None
    return round(50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1), 1)


def split_top(text, sep):
    """Split on sep only outside parentheses."""
    parts, depth, cur, i = [], 0, "", 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth == 0 and text.startswith(sep, i):
            parts.append(cur)
            cur, i = "", i + len(sep)
            continue
        cur += ch
        i += 1
    if cur:
        parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


DIFF = re.compile(r"^(.*?) \((\S+): (.*?); (\S+): (.*?)\)(?: favours (\S+))?$")


def _diff(item):
    m = DIFF.match(item)
    if not m:
        return {"text": item}
    return {"text": m[1], "a_move": m[2], "a": m[3], "b_move": m[4], "b": m[5], "favours": m[6]}


def parse_comment(text):
    """Our move comment (play.comment) back into fields. Unknown text stays in "raw"."""
    out = {"raw": text}
    m = re.match(r"^(\d+)%\s*(.*)$", text, re.S)
    if not m:
        return out
    out["win"] = int(m[1])
    rest = m[2]
    b = re.match(r"^book: (\d+)% of (\d+) master games$", rest)
    if b:
        out.update(kind="book", book_share=int(b[1]), book_games=int(b[2]))
        return out
    rest, _, vs = rest.partition(". vs ")
    if vs:
        move, _, why = vs.partition(": ")
        items = split_top(why[len("mainly "):], "; ") if why.startswith("mainly ") else [why]
        out["vs"] = {"move": move, "items": [_diff(x) for x in items]}
    rest, _, expects = rest.partition("; expects ")
    if expects:
        out["expects"] = expects
    reasons = None
    if rest.startswith("only legal candidate"):
        out["kind"] = "only candidate"
    elif (r := re.match(r"^roughly equal: ((?:\S+ \d+%, )*\S+ \d+%)(?: \(best by depth ([^)]*)\))?(?:: (.*))?$",
                        rest, re.S)):
        out["kind"] = "roughly equal"
        out["close"] = [{"move": x.rsplit(" ", 1)[0], "win": int(x.rsplit(" ", 1)[1][:-1])}
                        for x in r[1].split(", ")]
        if r[2]:
            out["best_by_depth"] = r[2].split("/")
        reasons = r[3]
    elif (r := re.match(r"^(only move|best of several) \(next (\S+) (\d+)%(?:, (\w+))?\)(?:: (.*))?$", rest, re.S)):
        out.update(kind=r[1], next_move=r[2], next_win=int(r[3]), next_label=r[4])
        reasons = r[5]
    else:
        out["kind"] = "other"
        reasons = rest
    if reasons:
        out["reasons"] = split_top(reasons, ", ")
    return out


def _ref_cp(node):
    s = node.eval()
    return None if s is None else s.white().score(mate_score=MATE_CP)


def _severity(loss):
    if loss is None:
        return None
    for limit, name in SEVERITY:
        if loss >= limit:
            return name
    return None


def _short(name):
    return "human-chess" if name.startswith("human-chess") else name


def game_data(game):
    """A plain dict for the viewer: headers, and one entry per position (index 0 = start)."""
    h = dict(game.headers)
    ours = {chess.WHITE: h.get("White", "").startswith("human-chess"),
            chess.BLACK: h.get("Black", "").startswith("human-chess")}
    orientation = chess.BLACK if ours[chess.BLACK] and not ours[chess.WHITE] else chess.WHITE
    board = game.board()

    plies = [{"index": 0, "fen": board.board_fen(), "last": None, "label": "Start"}]
    prev_w = None
    node = game
    while node.variations:
        parent, node = node, node.variations[0]
        mv = node.move
        mover = board.turn
        num = f"{board.fullmove_number}{'.' if mover == chess.WHITE else '...'}"
        san = board.san(mv)
        before = board.copy()
        board.push(mv)
        comment = EVAL_TAG.sub("", node.comment or "")
        comment = ENDING.sub("", comment).strip()
        cp = _ref_cp(node)
        if board.is_checkmate():
            cp = MATE_CP if mover == chess.WHITE else -MATE_CP
        w = win_white(cp)
        loss = None
        if w is not None and prev_w is not None:
            loss = round((prev_w - w) if mover == chess.WHITE else (w - prev_w), 1)
        alts = []
        for var in parent.variations[1:]:
            b = before.copy()
            line = []
            for n in _line_nodes(var):
                line.append(b.san(n.move))
                b.push(n.move)
            c = parse_comment(EVAL_TAG.sub("", var.comment or "").strip()) if var.comment else {}
            alts.append({"move": line[0], "line": line, "win": c.get("win"), "reasons": c.get("reasons", [])})
        plies.append({
            "index": len(plies), "num": num, "san": san, "white": mover == chess.WHITE,
            "ours": ours[mover] and bool(comment), "player": h.get("White" if mover else "Black", ""),
            "fen": board.board_fen(), "last": [chess.square_name(mv.from_square), chess.square_name(mv.to_square)],
            "ref_cp": cp, "ref_white": w, "loss": loss, "severity": _severity(loss),
            "note": parse_comment(comment) if ours[mover] and comment else None,
            "alts": alts,
        })
        if w is not None:
            prev_w = w
    return {"headers": h, "white": _short(h.get("White", "?")), "black": _short(h.get("Black", "?")),
            "orientation": "white" if orientation == chess.WHITE else "black", "colors": BOARD_COLORS,
            "plies": plies}


def _line_nodes(var):
    """The variation's first node and its main continuation."""
    out, n = [var], var
    while n.variations:
        n = n.variations[0]
        out.append(n)
    return out


def to_html(data, fragment=False):
    title = html.escape(f"{data['white']} vs {data['black']}")    # names come from PGN headers
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    pieces = "".join(chess.svg.PIECES.values())     # piece drawings, once; the page draws boards from FENs
    # One pass, so a value containing a placeholder name is never substituted again.
    values = {"__TITLE__": title, "__PIECES__": pieces, "__DATA__": payload}
    page = re.sub(r"__(TITLE|PIECES|DATA)__", lambda m: values[m[0]], TEMPLATE)
    if fragment:
        return page
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">\n"
            "</head>\n<body>\n" + page + "\n</body>\n</html>\n")


TEMPLATE = r"""<title>__TITLE__</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;600&family=Space+Grotesk:wght@500;700&display=swap">
<style>
/* Layout: board + eval graph on the left, the selected move's reasoning and the score sheet on the right; one column on phones. */
:root {
  --bg: #f3f5f7; --surface: #ffffff; --fg: #1b2430; --muted: #5d6b7a; --line: #d6dde4;
  --accent: #1f6f8b; --accent-soft: #e1eef3;
  --inacc: #9a6c00; --mistake: #c2551a; --blunder: #b8232f; --good: #2f7d4f; --nag-fg: #ffffff;
  --white-area: #e9edf1; --black-area: #3a4552;
  --display: "Space Grotesk", "Inter", system-ui, sans-serif;
  --body: "Inter", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "JetBrains Mono", ui-monospace, "SF Mono", Menlo, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #131920; --surface: #1b232c; --fg: #e3e9ef; --muted: #93a1b0; --line: #2d3843;
  --accent: #5fb3cf; --accent-soft: #1d3440;
  --inacc: #e0b43c; --mistake: #f08a4b; --blunder: #f0626c; --good: #5cc48a; --nag-fg: #10161c;
  --white-area: #d9dfe5; --black-area: #0d1217; color-scheme: dark } }
:root[data-theme="dark"] {
  --bg: #131920; --surface: #1b232c; --fg: #e3e9ef; --muted: #93a1b0; --line: #2d3843;
  --accent: #5fb3cf; --accent-soft: #1d3440;
  --inacc: #e0b43c; --mistake: #f08a4b; --blunder: #f0626c; --good: #5cc48a; --nag-fg: #10161c;
  --white-area: #d9dfe5; --black-area: #0d1217; color-scheme: dark }
* { box-sizing: border-box; }
body { background: var(--bg); color: var(--fg); font: 15px/1.5 var(--body); margin: 0; }
.wrap { max-width: 1180px; margin: 0 auto; padding-block: 20px 40px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }
header { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px 16px; margin-bottom: 18px; }
h1 { font: 700 clamp(1.4rem, 3vw, 1.9rem)/1.15 var(--display); margin: 0; text-wrap: balance; }
h1 .vs { color: var(--muted); font-weight: 500; }
.result { font: 600 1rem var(--mono); padding: 2px 10px; border-radius: 6px; background: var(--accent-soft); color: var(--accent); }
.meta { width: 100%; color: var(--muted); font-size: .9rem; }
.grid { display: grid; grid-template-columns: minmax(0, 480px) minmax(0, 1fr); gap: 24px; align-items: start; }
@media (max-width: 820px) { .grid { grid-template-columns: minmax(0, 1fr); } }
.left { position: sticky; top: calc(env(safe-area-inset-top, 0px) + 12px); display: grid; gap: 12px; }
@media (max-width: 820px) { .left { position: static; } }
#board svg { width: 100%; height: auto; display: block; border-radius: 6px; }
.nav { display: flex; gap: 8px; align-items: center; }
.nav button { font: 600 .95rem var(--mono); min-width: 44px; padding: 7px 10px; border-radius: 6px; border: 1px solid var(--line);
  background: var(--surface); color: var(--fg); cursor: pointer; }
.nav button:hover { border-color: var(--accent); }
.nav button:focus-visible, .mv:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.nav .where { margin-left: auto; color: var(--muted); font: .85rem var(--mono); }
.chart { background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 8px; }
.chart svg { display: block; width: 100%; height: 110px; cursor: pointer; }
.chart .cap { display: flex; justify-content: space-between; color: var(--muted); font-size: .75rem; padding: 0 2px 4px; }
.panel { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 18px 20px; display: grid; gap: 14px; min-width: 0; }
.move-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 12px; }
.move-title .san { font: 700 1.6rem var(--display); }
.move-title .who { color: var(--muted); font-size: .9rem; }
.label { font-size: .72rem; letter-spacing: .08em; text-transform: uppercase; color: var(--muted); font-weight: 600; margin-bottom: 4px; }
.views { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }
.view { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; }
.view .big { font: 600 1.35rem var(--mono); font-variant-numeric: tabular-nums; }
.view .sub { color: var(--muted); font-size: .82rem; }
.chip { display: inline-block; font-size: .8rem; font-weight: 600; padding: 2px 9px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }
.sev { font-weight: 600; }
.sev.inaccuracy { color: var(--inacc); } .sev.mistake { color: var(--mistake); } .sev.blunder { color: var(--blunder); }
.reasons { display: flex; flex-wrap: wrap; gap: 6px; padding: 0; margin: 0; list-style: none; }
.reasons li { border: 1px solid var(--line); border-radius: 6px; padding: 2px 8px; font-size: .88rem; }
.line { font: .92rem var(--mono); overflow-wrap: anywhere; }
.diffs { margin: 0; padding: 0; list-style: none; display: grid; gap: 6px; }
.diffs li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 12px; font-size: .9rem; border-bottom: 1px dashed var(--line); padding-bottom: 5px; }
.diffs .vals { font: .85rem var(--mono); color: var(--muted); font-variant-numeric: tabular-nums; white-space: nowrap; }
.diffs .fav { grid-column: 1 / -1; font-size: .8rem; color: var(--mistake); }
.alts { width: 100%; border-collapse: collapse; font-size: .9rem; }
.alts th { text-align: left; font-size: .72rem; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); font-weight: 600; padding: 4px 6px; border-bottom: 1px solid var(--line); }
.alts td { padding: 6px; border-bottom: 1px solid var(--line); vertical-align: top; }
.alts td.n { font: 600 .9rem var(--mono); white-space: nowrap; font-variant-numeric: tabular-nums; }
.tablewrap { overflow-x: auto; }
.muted { color: var(--muted); }
.sheet { margin-top: 18px; background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 12px; }
.moves { max-height: 340px; overflow-y: auto; display: grid; grid-template-columns: 3.2em minmax(0, 1fr) minmax(0, 1fr); gap: 2px 4px; font: .92rem var(--mono); }
.moves .no { color: var(--muted); padding: 4px 0; text-align: right; padding-right: 6px; }
.mv { text-align: left; font: inherit; color: var(--fg); background: none; border: 0; border-radius: 5px; padding: 4px 8px; cursor: pointer; display: flex; align-items: center; gap: 6px; }
.mv:hover { background: var(--accent-soft); }
.mv.on { background: var(--accent); color: var(--surface); }
.mv .ours { font-size: .7rem; color: var(--accent); }
.mv.on .ours { color: inherit; }
.nag { font: 700 .78rem/1 var(--mono); padding: 3px 5px; border-radius: 4px; color: var(--nag-fg); letter-spacing: 0; }
.nag.inaccuracy { background: var(--inacc); } .nag.mistake { background: var(--mistake); } .nag.blunder { background: var(--blunder); }
.move-title .nag { font-size: 1rem; padding: 4px 7px; align-self: center; }
.legend { color: var(--muted); font-size: .82rem; margin-top: 10px; display: flex; flex-wrap: wrap; gap: 4px 16px; }
.legend .nag { margin-right: 5px; }
</style>

<div class="wrap">
  <header>
    <h1 id="title"></h1>
    <span class="result" id="result"></span>
    <div class="meta" id="meta"></div>
  </header>
  <div class="grid">
    <div class="left">
      <div id="board" aria-live="polite"></div>
      <div class="nav">
        <button id="first" aria-label="Start">|&lt;</button>
        <button id="prev" aria-label="Previous move">&lt;</button>
        <button id="next" aria-label="Next move">&gt;</button>
        <button id="last" aria-label="Last move">&gt;|</button>
        <button id="flip" aria-label="Flip board" title="Flip board">&#8645;</button>
        <span class="where" id="where"></span>
      </div>
      <div class="chart">
        <div class="cap"><span>Stockfish (referee): White's win chance</span><span id="chartcap"></span></div>
        <svg id="chart" role="img" aria-label="Referee evaluation over the game"></svg>
      </div>
    </div>
    <div style="min-width:0">
      <section class="panel" id="panel"></section>
      <section class="sheet">
        <div class="label">Moves (click to jump; arrow keys step)</div>
        <div class="moves" id="moves"></div>
        <div class="legend">
          <span><span class="nag inaccuracy">?!</span>inaccuracy: lost 10+ win%</span>
          <span><span class="nag mistake">?</span>mistake: 20+</span>
          <span><span class="nag blunder">??</span>blunder: 30+</span>
          <span><span class="ours">&#9679;</span> our engine's move</span>
        </div>
      </section>
    </div>
  </div>
</div>

<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>__PIECES__</defs></svg>
<script id="game-data" type="application/json">__DATA__</script>
<script>
(function () {
  const D = JSON.parse(document.getElementById("game-data").textContent);
  const P = D.plies, H = D.headers;
  let cur = P.length > 1 ? 1 : 0;
  const fromHash = parseInt(location.hash.slice(1), 10);     // viewer.html#34 opens at ply 34
  if (fromHash >= 0 && fromHash < P.length) cur = fromHash;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  $("title").innerHTML = `${esc(D.white)} <span class="vs">vs</span> ${esc(D.black)}`;
  $("result").textContent = H.Result || "*";
  const metaBits = [H.Opening && `${H.Opening}${H.ECO ? " (" + H.ECO + ")" : ""}`,
    H.TerminationDetail || H.Termination, H.Date && H.Date.replace(/\./g, "-"),
    `White: ${H.White}`, `Black: ${H.Black}`].filter(Boolean);
  $("meta").textContent = metaBits.join(" · ");

  const KIND = {"book": "Book move", "only move": "Only move", "best of several": "Best of several good moves",
    "roughly equal": "Several moves roughly equal", "only candidate": "Only candidate", "other": "Engine's choice"};
  const NAG = {inaccuracy: "?!", mistake: "?", blunder: "??"};
  const nag = (sev) => sev ? `<span class="nag ${sev}" title="${sev}">${NAG[sev]}</span>` : "";
  const pct = (x) => x == null ? "–" : `${Math.round(x)}%`;
  const fmtCp = (cp) => cp == null ? "" : Math.abs(cp) >= 9000 ? (cp > 0 ? "White mates" : "Black mates") : `${cp > 0 ? "+" : ""}${(cp / 100).toFixed(2)}`;

  const C = D.colors, NAMES = {p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king"};
  let flip = D.orientation === "black";
  function boardSvg(fen, last) {
    const M = 15, S = 45, Z = 8 * S + 2 * M;
    let s = `<svg viewBox="0 0 ${Z} ${Z}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Board">`;
    s += `<rect width="${Z}" height="${Z}" fill="${C.margin}"/>`;
    const ranks = fen.split("/");
    for (let r = 0; r < 8; r++) {
      const rank = 7 - r;
      let file = 0;
      for (const ch of ranks[r]) {
        if (/\d/.test(ch)) { for (let k = 0; k < +ch; k++) { s += sq(file, rank, null); file++; } continue; }
        s += sq(file, rank, ch); file++;
      }
    }
    for (let i = 0; i < 8; i++) {
      const f = flip ? 7 - i : i, rk = flip ? i : 7 - i;
      s += `<text x="${M + i * S + S / 2}" y="${Z - 3}" font-size="11" text-anchor="middle" fill="${C.coord}" font-family="sans-serif">${"abcdefgh"[f]}</text>`;
      s += `<text x="${M / 2}" y="${M + i * S + S / 2 + 4}" font-size="11" text-anchor="middle" fill="${C.coord}" font-family="sans-serif">${rk + 1}</text>`;
    }
    return s + "</svg>";
    function sq(f, rk, piece) {
      const x = M + (flip ? 7 - f : f) * S, y = M + (flip ? rk : 7 - rk) * S;
      const name = "abcdefgh"[f] + (rk + 1), light = (f + rk) % 2 === 1;
      const hl = last && last.includes(name);
      const fill = C[`square ${light ? "light" : "dark"}${hl ? " lastmove" : ""}`];
      let t = `<rect x="${x}" y="${y}" width="${S}" height="${S}" fill="${fill}"/>`;
      if (piece) {
        const color = piece === piece.toUpperCase() ? "white" : "black";
        t += `<use href="#${color}-${NAMES[piece.toLowerCase()]}" xlink:href="#${color}-${NAMES[piece.toLowerCase()]}" transform="translate(${x},${y})"/>`;
      }
      return t;
    }
  }

  function moverView(p) {   // referee win% for the side that just moved
    if (p.ref_white == null) return null;
    return p.white ? p.ref_white : 100 - p.ref_white;
  }

  function panel(p) {
    if (p.index === 0) {
      return `<div class="move-title"><span class="san">Start position</span></div>
        <p class="muted" style="margin:0">Step through the game with the arrow keys or click a move. For each move by our engine this panel shows what it thought, which moves it compared, and how the referee (Stockfish at a fixed search) judged the move.</p>`;
    }
    const n = p.note;
    let h = `<div class="move-title"><span class="san">${esc(p.num)} ${esc(p.san)}</span>${nag(p.severity)}<span class="who">${esc(p.player)}</span></div>`;
    const sev = p.severity ? ` · <span class="sev ${p.severity}">${NAG[p.severity]} ${p.severity}</span>` : "";
    const lossTxt = p.loss == null ? "" : p.loss > 0.5 ? `lost ${p.loss.toFixed(1)} win%` : p.loss < -0.5 ? `gained ${(-p.loss).toFixed(1)} win%` : "kept the eval";
    h += `<div class="views">`;
    if (n && n.win != null) h += `<div class="view"><div class="label">Our engine's view</div><div class="big">${pct(n.win)}</div><div class="sub">its win chance after this move</div></div>`;
    h += `<div class="view"><div class="label">Referee's view</div><div class="big">${pct(moverView(p))}</div><div class="sub">${fmtCp(p.ref_cp)}${lossTxt ? " · " + lossTxt : ""}${sev}</div></div>`;
    h += `</div>`;
    if (!n) {
      h += `<p class="muted" style="margin:0">${p.ours ? "No reasoning recorded for this move." : "Opponent's move: no reasoning recorded."}</p>`;
      return h;
    }
    h += `<div><div class="label">Decision</div><span class="chip">${esc(KIND[n.kind] || n.kind || "")}</span>`;
    if (n.kind === "book") h += ` <span class="muted">${n.book_share}% of ${n.book_games.toLocaleString()} master games reached this position and played it</span>`;
    if (n.kind === "only move" || n.kind === "best of several") h += ` <span class="muted">next best ${esc(n.next_move)} at ${n.next_win}%${n.next_label ? " (" + esc(n.next_label) + ")" : ""}</span>`;
    if (n.kind === "roughly equal" && n.close) h += ` <span class="muted">${n.close.map((c) => `${esc(c.move)} ${c.win}%`).join(", ")}</span>`;
    if (n.best_by_depth) h += `<div class="muted" style="font-size:.85rem;margin-top:4px">Best move at successive search depths (2 then 4 by default): ${n.best_by_depth.map(esc).join(" → ")} (changed with depth, so the preference is weak)</div>`;
    h += `</div>`;
    if (n.reasons && n.reasons.length) h += `<div><div class="label">Why this move</div><ul class="reasons">${n.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>`;
    if (n.expects) h += `<div><div class="label">Line it expects</div><div class="line">${esc(p.san)} ${esc(n.expects).replace(/\(quiet\)/g, '<span class="muted" title="the side makes some quiet move">(quiet)</span>')}</div></div>`;
    if (n.vs && n.vs.items.length) {
      h += `<div><div class="label">Why ${esc(p.san)} beats ${esc(n.vs.move)} (features at the end of each line)</div><ul class="diffs">`;
      for (const d of n.vs.items) {
        h += `<li><span>${esc(d.text)}</span>`;
        if (d.a != null) h += `<span class="vals">${esc(d.a_move)} ${esc(d.a)} · ${esc(d.b_move)} ${esc(d.b)}</span>`;
        if (d.favours) h += `<span class="fav">this one favours ${esc(d.favours)}</span>`;
        h += `</li>`;
      }
      h += `</ul></div>`;
    }
    if (p.alts && p.alts.length) {
      h += `<div><div class="label">Other moves it searched</div><div class="tablewrap"><table class="alts"><thead><tr><th>Move</th><th>Win</th><th>Idea</th><th>Expected line</th></tr></thead><tbody>`;
      for (const a of p.alts) h += `<tr><td class="n">${esc(a.move)}</td><td class="n">${pct(a.win)}</td><td>${esc((a.reasons || []).join(", "))}</td><td class="line">${esc(a.line.join(" "))}</td></tr>`;
      h += `</tbody></table></div></div>`;
    }
    return h;
  }

  // Score sheet
  const moves = $("moves");
  let row = null;
  for (const p of P.slice(1)) {
    if (p.white || !row) {
      const no = document.createElement("div");
      no.className = "no"; no.textContent = p.num.replace(/\.+$/, ".");
      moves.appendChild(no);
      if (!p.white) { const pad = document.createElement("div"); moves.appendChild(pad); }
      row = true;
    }
    const b = document.createElement("button");
    b.className = "mv"; b.dataset.i = p.index; b.type = "button";
    b.innerHTML = `${esc(p.san)}${nag(p.severity)}${p.ours ? ' <span class="ours" title="our engine">&#9679;</span>' : ""}`;
    b.addEventListener("click", () => go(p.index));
    moves.appendChild(b);
  }

  // Eval chart
  const svg = $("chart");
  function drawChart() {
    const W = Math.max(200, svg.clientWidth), Hh = 110, n = P.length - 1;
    svg.setAttribute("viewBox", `0 0 ${W} ${Hh}`);
    if (n < 1) { svg.innerHTML = ""; return; }
    const x = (i) => 4 + (W - 8) * (i - 1) / Math.max(1, n - 1);
    const y = (w) => 4 + (Hh - 8) * (1 - w / 100);
    let last = 50, pts = [];
    for (let i = 1; i <= n; i++) { const w = P[i].ref_white ?? last; last = w; pts.push([x(i), y(w)]); }
    const line = pts.map((q, k) => `${k ? "L" : "M"}${q[0].toFixed(1)},${q[1].toFixed(1)}`).join("");
    const area = `${line}L${x(n).toFixed(1)},${Hh}L${x(1).toFixed(1)},${Hh}Z`;
    let s = `<rect x="0" y="0" width="${W}" height="${Hh}" fill="var(--black-area)"/>`;
    s += `<path d="${area}" fill="var(--white-area)"/>`;
    s += `<line x1="0" x2="${W}" y1="${y(50)}" y2="${y(50)}" stroke="var(--muted)" stroke-dasharray="3 4" stroke-width="1"/>`;
    let prevX = -1e9, prevAbove = false;
    for (let i = 1; i <= n; i++) {
      if (!P[i].severity) continue;
      const c = `var(--${P[i].severity === "inaccuracy" ? "inacc" : P[i].severity})`, cx = x(i), cy = pts[i - 1][1];
      const tw = NAG[P[i].severity].length * 7 + 6;
      let above = cy > 30;
      if (cx - prevX < tw + 4) above = !prevAbove && cy > 30;   // neighbour's label in the way: other side
      if (cx - prevX < tw + 4 && above === prevAbove) above = !above;
      const ty = above ? cy - 9 : cy + 19;
      prevX = cx; prevAbove = above;
      s += `<circle cx="${cx}" cy="${cy}" r="3.5" fill="${c}" stroke="var(--surface)" stroke-width="1.5"/>`;
      s += `<rect x="${(cx - tw / 2).toFixed(1)}" y="${ty - 11}" width="${tw}" height="14" rx="3" fill="${c}"/>`;
      s += `<text x="${cx}" y="${ty}" text-anchor="middle" font-size="11" font-weight="700" font-family="var(--mono)" fill="var(--nag-fg)">${NAG[P[i].severity]}</text>`;
    }
    if (cur > 0) s += `<line x1="${x(cur)}" x2="${x(cur)}" y1="0" y2="${Hh}" stroke="var(--accent)" stroke-width="2"/>`;
    svg.innerHTML = s;
    $("chartcap").textContent = cur > 0 && P[cur].ref_white != null ? `${P[cur].num} ${P[cur].san}: ${pct(P[cur].ref_white)}` : "";
    svg.onclick = (e) => {
      const r = svg.getBoundingClientRect();
      const i = Math.round(1 + (n - 1) * ((e.clientX - r.left) * W / r.width - 4) / (W - 8));
      go(Math.min(n, Math.max(1, i)));
    };
  }

  function go(i) {
    cur = Math.max(0, Math.min(P.length - 1, i));
    const p = P[cur];
    $("board").innerHTML = boardSvg(p.fen, p.last);
    $("panel").innerHTML = panel(p);
    $("where").textContent = cur ? `${p.num} ${p.san} · ply ${cur}/${P.length - 1}` : `start · ${P.length - 1} plies`;
    for (const b of moves.querySelectorAll(".mv")) {
      const on = +b.dataset.i === cur;
      b.classList.toggle("on", on);
      if (on) {   // keep the current move visible inside the score sheet without scrolling the page
        const top = b.offsetTop - moves.offsetTop, bottom = top + b.offsetHeight;
        if (top < moves.scrollTop) moves.scrollTop = top - 4;
        else if (bottom > moves.scrollTop + moves.clientHeight) moves.scrollTop = bottom - moves.clientHeight + 4;
      }
    }
    drawChart();
  }

  $("first").onclick = () => go(0);
  $("prev").onclick = () => go(cur - 1);
  $("next").onclick = () => go(cur + 1);
  $("last").onclick = () => go(P.length - 1);
  $("flip").onclick = () => { flip = !flip; go(cur); };
  document.addEventListener("keydown", (e) => {
    if (e.target.closest && e.target.closest("input, textarea")) return;
    if (e.key === "ArrowLeft") { go(cur - 1); e.preventDefault(); }
    else if (e.key === "ArrowRight") { go(cur + 1); e.preventDefault(); }
    else if (e.key === "Home") { go(0); e.preventDefault(); }
    else if (e.key === "End") { go(P.length - 1); e.preventDefault(); }
  });
  window.addEventListener("resize", drawChart);
  go(cur);
})();
</script>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pgn")
    ap.add_argument("--out")
    ap.add_argument("--fragment", action="store_true", help="page content only (for publishing as an Artifact)")
    args = ap.parse_args()
    with open(args.pgn) as f:
        game = chess.pgn.read_game(f)
    out = args.out or os.path.splitext(args.pgn)[0] + ".html"
    with open(out, "w") as f:
        f.write(to_html(game_data(game), fragment=args.fragment))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
