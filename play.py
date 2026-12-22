"""
Play full games and write them as PGN with our reasoning.

Players (--white / --black):
  us                 our engine (--depth, --book-choice, --no-book, --seed)
  human              you, typing moves (SAN or UCI) in the terminal; "resign" resigns
  stockfish          Stockfish at full strength (--movetime per move)
  stockfish:1600     Stockfish limited to UCI_Elo 1600 (1320..3190)
  skill:5            Stockfish at Skill Level 5 (0..20; below 1320)
  uci:/path/engine   any UCI engine

Each of our moves gets a comment built from the analysis dict (win%, book share,
classification, reasons, expected line, and why the best move beats the second),
and the next best candidates' main lines become PGN variations, so the game can be
pasted into https://lichess.org/paste or a chess.com analysis board.

A separate referee Stockfish (fixed nodes; never the opponent) adds [%eval] to every
move and adjudicates: beyond ±ADJ_CP for ADJ_PLIES consecutive plies wins the game.

Usage:
    python play.py --white us --black stockfish:1320
    python play.py --white human --black us
    python play.py --white us --black us --moves "e4 c5" --depth 2
Output: data/played/<time>_<white>_<black>.pgn, and the PGN on stdout.
"""

import argparse
import datetime
import os
import random
import re
import shutil
import subprocess
import time

import chess
import chess.engine
import chess.pgn

import openings
import rust_client
from rust_client import reason_text

HERE = os.path.dirname(os.path.abspath(__file__))
PLAYED_DIR = os.path.join(HERE, "data", "played")
ADJ_CP = 1000           # referee eval (White's view) beyond this ...
ADJ_PLIES = 5           # ... for this many consecutive plies ends the game
REFEREE_NODES = 200_000
VARIATIONS = 2          # alternatives shown as PGN variations per move of ours
MATE_CP = 10_000


def engine_version():
    """Git short hash, with "+" if the working tree has uncommitted changes to tracked files."""
    try:
        h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE,
                           capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=HERE,
                               capture_output=True, text=True).stdout.strip()
        return h + ("+" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# ---------------------------------------------------------------------------
# Players: play(board) -> (move, info); info is the analysis for our engine, else None
# ---------------------------------------------------------------------------

class Ours:
    def __init__(self, depth=rust_client.DEFAULT_DEPTH, book_choice="popular", use_book=True, seed=None,
                 explain=True):
        self.depth, self.book_choice, self.use_book, self.explain = depth, book_choice, use_book, explain
        self.rng = random.Random(seed)
        self.name = f"human-chess {engine_version()} d{depth} " + (book_choice if use_book else "nobook")

    def analyze(self, board):
        t = time.time()
        draw = self.rng.random() if self.use_book and self.book_choice == "weighted" else None
        a = rust_client.analyze_board(board, depth=self.depth, book=self.use_book, fallback_all=True,
                                      explain=self.explain, book_draw=draw)
        e = a.pop("explanation", None)
        return {"analysis": a, "explanation": e, "seconds": round(time.time() - t, 2)}

    def play(self, board):
        info = self.analyze(board)
        return chess.Move.from_uci(info["analysis"]["ranked"][0]["uci"]), info

    def close(self):
        pass


class UCIPlayer:
    """A UCI engine. `limit` is its time per move, replaced by the game clock when there is
    one; `nodes` instead fixes its nodes per move, with or without a clock."""

    def __init__(self, command, options=None, movetime=0.2, name=None, nodes=None):
        self.engine = chess.engine.SimpleEngine.popen_uci(command)
        if options:
            self.engine.configure(options)
        self.limit = chess.engine.Limit(time=movetime)
        self.nodes = nodes
        self.last_nodes = None      # the nodes its last move reported (`info nodes`), if any
        self.name = name or self.engine.id.get("name", command)

    def play(self, board):
        limit = chess.engine.Limit(nodes=self.nodes) if self.nodes else self.limit
        result = self.engine.play(board, limit, info=chess.engine.INFO_BASIC)
        self.last_nodes = result.info.get("nodes")
        return result.move, None

    def close(self):
        self.engine.quit()


class Resign(Exception):
    pass


class Human:
    name = "human"

    def play(self, board):
        print(board.unicode(invert_color=True, borders=True, orientation=board.turn))
        while True:
            text = input(f"{'White' if board.turn else 'Black'} to move> ").strip()
            if text in ("resign", "quit"):
                raise Resign()
            for parse in (board.parse_san, chess.Move.from_uci):
                try:
                    mv = parse(text)
                    if mv in board.legal_moves:
                        return mv, None
                except ValueError:
                    pass
            print(f"  not a legal move: {text!r}; legal: {' '.join(board.san(m) for m in board.legal_moves)}")

    def close(self):
        pass


UCI_ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "human-chess-uci")


def make_player(spec, args):
    if spec == "us" and getattr(args, "play_mode", False):
        # As a GUI plays it: the UCI engine in play mode (no explanations), --movetime per
        # move with its clock-based node budget and hard stop, its own book.
        # With --our-nodes a fixed node count per move instead (deterministic), and with
        # --our-set switches over play mode (the UCI option Set).
        nodes = getattr(args, "our_nodes", None)
        switches = getattr(args, "our_set", None)
        name = f"human-chess {engine_version()} UCI play mode"
        if nodes:
            name += f" {nodes} nodes"
        if switches:
            name += f" {switches}"
        return UCIPlayer(UCI_ENGINE, {"Set": switches} if switches else None,
                         movetime=args.movetime, name=name, nodes=nodes)
    if spec == "us":
        return Ours(args.depth, args.book_choice, not args.no_book, args.seed, not args.no_explain)
    if spec == "human":
        return Human()
    if spec == "stockfish":
        return UCIPlayer("stockfish", movetime=args.movetime, name="Stockfish")
    if spec.startswith("stockfish:"):
        elo = int(spec.split(":")[1])
        return UCIPlayer("stockfish", {"UCI_LimitStrength": True, "UCI_Elo": elo},
                         movetime=args.movetime, name=f"Stockfish Elo {elo}")
    if spec.startswith("sfnodes:"):
        # Full strength (no handicap), limited only by its nodes per move.
        n = int(spec.split(":")[1])
        return UCIPlayer("stockfish", nodes=n, name=f"Stockfish {n} nodes")
    if spec.startswith("nodes:"):
        # Another UCI engine at fixed nodes per move: nodes:N:PATH.
        _, n, path = spec.split(":", 2)
        return UCIPlayer(path, nodes=int(n), name=f"{os.path.basename(path)} {n} nodes")
    if spec.startswith("skill:"):
        lvl = int(spec.split(":")[1])
        return UCIPlayer("stockfish", {"Skill Level": lvl}, movetime=args.movetime,
                         name=f"Stockfish skill {lvl}")
    if spec.startswith("uci:"):
        return UCIPlayer(spec[4:], movetime=args.movetime)
    raise SystemExit(f"unknown player {spec!r}")


class Referee:
    """Stockfish at fixed nodes; eval in centipawns from White's view (mate = ±MATE_CP)."""

    def __init__(self, nodes=REFEREE_NODES):
        self.engine = chess.engine.SimpleEngine.popen_uci("stockfish")
        self.limit = chess.engine.Limit(nodes=nodes)

    def score(self, board):
        info = self.engine.analyse(board, self.limit)
        return info["score"].white().score(mate_score=MATE_CP)

    def close(self):
        self.engine.quit()


# ---------------------------------------------------------------------------
# Presentation: analysis dict -> comment text and variations
# ---------------------------------------------------------------------------

def _reasons(row):
    return reason_text([r for r in row["reasons"] if not r.startswith("book:")])


def comment(info):
    """One readable comment for our move from Ours.analyze()'s result."""
    a = info["analysis"]
    ranked = a["ranked"]
    best = ranked[0]
    head = f"{best['win']:.0f}%"
    b = a.get("book")
    if b and b["chosen"]:
        m = next(m for m in b["moves"] if m["san"] == b["chosen"])
        return f"{head} book: {m['share']:.0%} of {b['games']} master games"
    c = a["classification"]
    if len(ranked) == 1:
        text = f"{head} only legal candidate"
    elif a["verdict"] == "roughly equal":
        close = [r for r in ranked[:4] if best["win"] - r["win"] < rust_client.switches()["EQUAL_GAP"]] or ranked[:2]
        text = f"{head} roughly equal: " + ", ".join(f"{r['move']} {r['win']:.0f}%" for r in close)
        if not a["stable"]:
            text += f" (best by depth {'/'.join(map(str, a['best_by_depth']))})"
    elif c["kind"] == "only move":
        text = f"{head} only move (next {ranked[1]['move']} {ranked[1]['win']:.0f}%)"
    else:
        text = f"{head} best of several (next {ranked[1]['move']} {ranked[1]['win']:.0f}%, {c['second_label']})"
    why = _reasons(best)
    if why:
        text += f": {why}"
    if len(best["pv"]) > 1:
        text += f"; expects {' '.join(best['pv'][1:])}"
    e = info.get("explanation")
    if e and e["versus"]:
        v = e["versus"][0]
        text += f". vs {v['move']}: {v['reason']}"
    return text


def _line(board, pv_uci):
    """The legal prefix of a main line, stopping at a null move ("pass")."""
    b = board.copy(stack=False)
    out = []
    for u in pv_uci:
        mv = chess.Move.from_uci(u)
        if not mv or mv not in b.legal_moves:
            break
        out.append(mv)
        b.push(mv)
    return out


def add_variations(node, board, info, played, n=VARIATIONS):
    """Add the next n candidates' main lines as variations at `node` (the position before our move)."""
    for row in [r for r in info["analysis"]["ranked"] if r["uci"] != played.uci()][:n]:
        line = _line(board, row["pv_uci"])
        if not line:
            continue
        v = node.add_variation(line[0], comment=f"{row['win']:.0f}%" + (f" {_reasons(row)}" if _reasons(row) else ""))
        for mv in line[1:]:
            v = v.add_variation(mv)


def _eval_tag(cp):
    if abs(cp) >= MATE_CP - 1000:
        n = MATE_CP - abs(cp)
        return f"[%eval #{n if cp > 0 else -n}]"
    return f"[%eval {cp / 100:.2f}]"


# ---------------------------------------------------------------------------
# The game
# ---------------------------------------------------------------------------

TERMINATION = {
    chess.Termination.CHECKMATE: "checkmate",
    chess.Termination.STALEMATE: "stalemate",
    chess.Termination.INSUFFICIENT_MATERIAL: "insufficient material",
    chess.Termination.SEVENTYFIVE_MOVES: "75-move rule",
    chess.Termination.FIVEFOLD_REPETITION: "fivefold repetition",
    chess.Termination.FIFTY_MOVES: "50-move rule",
    chess.Termination.THREEFOLD_REPETITION: "threefold repetition",
}


def play_game(white, black, fen=None, moves=None, max_plies=300, referee=None, log=print, draw_rule=None,
              clock=None):
    """Play one game. Returns (chess.pgn.Game, records); records has one dict per ply played here.

    draw_rule = (after_ply, cp, plies): with a referee, a draw once the referee's eval has
    stayed within ±cp for `plies` consecutive plies after ply `after_ply` (off by default).

    clock = (seconds, increment): a game clock for both sides (UCI players only). A player
    whose time runs out loses; the referee's time isn't counted.
    """
    board = chess.Board(fen) if fen else chess.Board()
    game = chess.pgn.Game()
    if fen:
        game.setup(board)
    node = game
    for san in (moves or "").split():
        mv = board.parse_san(san)
        node = node.add_main_variation(mv)
        board.push(mv)
    players = {chess.WHITE: white, chess.BLACK: black}
    left = dict.fromkeys(players, float(clock[0])) if clock else None
    records, streak, quiet, result, how, detail = [], 0, 0, "*", "unterminated", "max plies"
    outcome = board.outcome(claim_draw=True)
    for _ in range(max_plies):
        if outcome:
            break
        player = players[board.turn]
        san_ply = f"{board.fullmove_number}{'.' if board.turn else '...'}"
        if clock:
            player.limit = chess.engine.Limit(white_clock=left[chess.WHITE], black_clock=left[chess.BLACK],
                                              white_inc=clock[1], black_inc=clock[1])
        t = time.perf_counter()
        try:
            mv, info = player.play(board)
        except Resign:
            result = "0-1" if board.turn == chess.WHITE else "1-0"
            how, detail = "normal", f"{'White' if board.turn else 'Black'} resigns"
            break
        used = time.perf_counter() - t
        secs = round(used, 2)
        if clock:
            left[board.turn] -= used
            if left[board.turn] < 0:
                result = "0-1" if board.turn == chess.WHITE else "1-0"
                how, detail = "time forfeit", f"{'White' if board.turn else 'Black'} loses on time"
                break
            left[board.turn] += clock[1]
        text = comment(info) if info else None
        before = board.copy(stack=False)
        san = board.san(mv)
        board.push(mv)
        outcome = board.outcome(claim_draw=True)
        cp = referee.score(board) if referee and outcome is None else None
        if cp is not None:
            text = f"{text} {_eval_tag(cp)}" if text else _eval_tag(cp)
        parent = node
        node = node.add_main_variation(mv, comment=text or "")
        if info:
            add_variations(parent, before, info, mv)
        records.append({"ply": len(board.move_stack), "san": san, "side": "white" if before.turn else "black",
                        "player": player.name, "seconds": secs, "nodes": getattr(player, "last_nodes", None),
                        "referee_cp": cp, "fen_before": before.fen(),
                        "analysis": info["analysis"] if info else None})
        log(f"{san_ply} {san:<7} {secs:5.1f}s" + (f"  ref {cp:+d}" if cp is not None else "")
            + (f"  {{{comment(info)}}}" if info else ""))
        if outcome:
            break
        if cp is not None:
            sign = (cp >= ADJ_CP) - (cp <= -ADJ_CP)
            streak = streak + sign if sign and (streak == 0 or (streak > 0) == (sign > 0)) else sign
            if abs(streak) >= ADJ_PLIES:
                result = "1-0" if streak > 0 else "0-1"
                how = "adjudication"
                detail = f"referee eval beyond {ADJ_CP} cp for {ADJ_PLIES} plies"
                break
            if draw_rule:
                after, dcp, dplies = draw_rule
                quiet = quiet + 1 if len(board.move_stack) > after and abs(cp) <= dcp else 0
                if quiet >= dplies:
                    result, how = "1/2-1/2", "adjudication"
                    detail = f"referee eval within {dcp} cp for {dplies} plies"
                    break
    if outcome:
        result, how, detail = outcome.result(), "normal", TERMINATION[outcome.termination]
    game.headers.update({
        "Event": "human-chess game", "Site": "local",
        "Date": datetime.date.today().strftime("%Y.%m.%d"), "Round": "-",
        "White": white.name, "Black": black.name, "Result": result,
        "Termination": how, "Annotator": f"human-chess {engine_version()}",
    })
    op = openings.opening(board)
    if op:
        game.headers["ECO"], game.headers["Opening"] = op["eco"], op["name"]
    if clock:
        game.headers["TimeControl"] = f"{clock[0]:g}+{clock[1]:g}"
    game.headers["TerminationDetail"] = detail
    node.comment = (node.comment + " " if node.comment else "") + detail
    return game, records


def _slug(name):
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:30]


def save(game, out_dir=PLAYED_DIR):
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(out_dir, f"{stamp}_{_slug(game.headers['White'])}_{_slug(game.headers['Black'])}.pgn")
    with open(path, "w") as f:
        print(game, file=f, end="\n\n")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--white", default="us")
    ap.add_argument("--black", default="stockfish:1320")
    ap.add_argument("--fen")
    ap.add_argument("--moves", help='opening moves in SAN, e.g. "e4 c5 Nf3"')
    ap.add_argument("--depth", type=int, default=rust_client.DEFAULT_DEPTH)
    ap.add_argument("--book-choice", choices=["popular", "weighted"], default="popular")
    ap.add_argument("--no-book", action="store_true")
    ap.add_argument("--no-explain", action="store_true", help="leave out the 'vs second move' explanation")
    ap.add_argument("--play-mode", action="store_true",
                    help="our engine through the UCI engine in play mode (as a GUI plays it), --movetime "
                         "per move; no analysis or comments in the PGN")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--movetime", type=float, default=0.2, help="seconds per move for UCI opponents")
    ap.add_argument("--max-moves", type=int, default=150)
    ap.add_argument("--referee-nodes", type=int, default=REFEREE_NODES, help="0 = no referee")
    ap.add_argument("--out", default=PLAYED_DIR)
    args = ap.parse_args()
    rust_client.check_binary()
    use_referee = args.referee_nodes > 0 and shutil.which("stockfish")
    white, black = make_player(args.white, args), make_player(args.black, args)
    referee = Referee(args.referee_nodes) if use_referee else None
    try:
        game, _ = play_game(white, black, args.fen, args.moves, 2 * args.max_moves, referee)
    finally:
        for p in (white, black, referee):
            if p:
                p.close()
    print()
    print(game)
    print(f"\nsaved {save(game, args.out)}")


if __name__ == "__main__":
    main()
