"""
UCI front end, so chess GUIs (Cute Chess, En Croissant, Arena) and lichess-bot can run
the engine.

    python uci.py            (or ./human-chess-uci, which GUIs can launch directly)

Commands: uci, isready, ucinewgame, setoption, position startpos|fen ... [moves ...],
go [depth N] [movetime MS] [wtime/btime/winc/binc MS] [infinite], stop, quit.

The search runs in a worker thread, so stop / isready / quit are answered while it runs.
The search is iterative over depths of Depth's parity (2, 4 for the default 4: an odd
depth gives the side to move an extra quiet move, search.py); stop returns the best move
of the last completed depth (or, before the first completes, the first candidate).

Time management, first version: full depth unless the clock is short. The budget per
move is (time left) / 20 + 0.8 x increment (or movetime); if the average time of our
full-depth moves so far exceeds it, search two plies less (never below 2, so the depth
stays even). A timer stops the search at a hard limit (movetime, or a tenth of the time left).

Options: Depth (1-6), Book (on/off), BookChoice (popular/weighted), Explain (send the
move's reasoning as "info string").
"""

import random
import sys
import threading
import time

import chess

import explain
import play
import search
from candidates import MATE

NAME = "human-chess"
DEFAULT_AVG = 6.0       # assumed seconds per full-depth move before we have measured any (depth 4: 1-14 s, mean ~6)


class Stop(Exception):
    pass


class Engine:
    def __init__(self, out=None):
        self.out = out or (lambda line: print(line, flush=True))
        self.lock = threading.Lock()
        self.board = chess.Board()
        self.depth = search.DEFAULT_DEPTH
        self.use_book = True
        self.book_choice = "popular"
        self.explain = True
        self.rng = random.Random()
        self.times = []          # seconds per move searched at full depth
        self.thread = None
        self.job = None

    def send(self, line):
        with self.lock:
            self.out(line)

    # -- commands -------------------------------------------------------------

    def handle(self, line):
        """Handle one command. Returns False on quit."""
        tokens = line.split()
        if not tokens:
            return True
        cmd, args = tokens[0], tokens[1:]
        if cmd == "uci":
            self.send(f"id name {NAME} {play.engine_version()}")
            self.send("id author human-chess")
            self.send(f"option name Depth type spin default {search.DEFAULT_DEPTH} min 1 max 6")
            self.send("option name Book type check default true")
            self.send("option name BookChoice type combo default popular var popular var weighted")
            self.send("option name Explain type check default true")
            self.send("uciok")
        elif cmd == "isready":
            self.send("readyok")
        elif cmd == "ucinewgame":
            self.stop(wait=True)
            self.board = chess.Board()
        elif cmd == "setoption":
            self.setoption(args)
        elif cmd == "position":
            self.stop(wait=True)
            self.position(args)
        elif cmd == "go":
            self.stop(wait=True)
            self.go(args)
        elif cmd == "stop":
            self.stop()
        elif cmd == "quit":
            self.stop()
            return False
        return True                 # unknown commands (debug, register, ponderhit) are ignored

    def setoption(self, args):
        if "name" not in args:
            return
        i = args.index("name")
        j = args.index("value") if "value" in args else len(args)
        name, value = " ".join(args[i + 1:j]).lower(), " ".join(args[j + 1:])
        if name == "depth":
            self.depth = max(1, min(6, int(value)))
        elif name == "book":
            self.use_book = value.lower() == "true"
        elif name == "bookchoice" and value in ("popular", "weighted"):
            self.book_choice = value
        elif name == "explain":
            self.explain = value.lower() == "true"

    def position(self, args):
        if not args:
            return
        moves = args.index("moves") if "moves" in args else len(args)
        if args[0] == "startpos":
            board = chess.Board()
        elif args[0] == "fen":
            board = chess.Board(" ".join(args[1:moves]))
        else:
            return
        for u in args[moves + 1:]:
            board.push_uci(u)
        self.board = board

    # -- search ---------------------------------------------------------------

    def plan(self, params):
        """(depth, hard time limit in seconds or None) for a go command."""
        if "depth" in params:
            return max(1, min(self.depth, int(params["depth"]))), None
        us = "w" if self.board.turn == chess.WHITE else "b"
        left, inc = params.get(f"{us}time"), params.get(f"{us}inc", 0)
        if "movetime" in params:
            budget = hard = params["movetime"] / 1000
        elif left is not None:
            budget = left / 1000 / 20 + 0.8 * inc / 1000
            hard = left / 1000 / 10 + 0.8 * inc / 1000
        else:
            return self.depth, None
        avg = sum(self.times[-10:]) / len(self.times[-10:]) if self.times else DEFAULT_AVG
        depth = self.depth
        if avg > budget and depth > 2:
            depth = max(2, depth - 2)    # same parity: an odd depth tilts the tree
        return depth, hard

    def go(self, args):
        params, i = {}, 0
        while i < len(args):
            if args[i] in ("infinite", "ponder"):
                params[args[i]] = True
                i += 1
            elif i + 1 < len(args):
                try:
                    params[args[i]] = int(args[i + 1])
                except ValueError:
                    pass
                i += 2
            else:
                i += 1
        depth, hard = self.plan(params)
        board = self.board.copy()
        job = {"board": board, "best": None, "stop": threading.Event(), "answered": False,
               "infinite": params.get("infinite", False), "done": threading.Event(), "start": time.time()}
        legal = list(board.legal_moves)
        if legal:
            job["best"] = {"uci": legal[0].uci()}
        self.job = job
        self.thread = threading.Thread(target=self._search, args=(job, depth), daemon=True)
        self.thread.start()
        if hard:
            t = threading.Timer(hard, self._timeout, args=(job,))
            t.daemon = True
            t.start()

    def _timeout(self, job):
        if self.job is job:
            self.stop()

    def _search(self, job, depth):
        board = job["board"]

        def on_depth(d, rows):
            if rows:
                job["best"] = rows[0]
                self.send(self.info(d, rows[0], job))
            if job["stop"].is_set():
                raise Stop()

        saved = search.BOOK
        search.BOOK = self.use_book
        analysis = None
        try:
            if board.legal_moves.count():
                analysis = search.analyze_moves(board, depth=depth, book_choice=self.book_choice,
                                                rng=self.rng, fallback_all=True, on_depth=on_depth)
        except Stop:
            pass
        finally:
            search.BOOK = saved
        if analysis and analysis["ranked"]:
            job["best"] = analysis["ranked"][0]
            if analysis.get("book"):    # the played book move may not be the search's top row
                self.send(self.info(depth, job["best"], job))
            if depth == self.depth:
                self.times.append(time.time() - job["start"])
            if self.explain:
                e = explain.explain(board, analysis=analysis)
                self.send("info string " + play.comment({"analysis": analysis, "explanation": e}))
        if job["infinite"]:
            job["stop"].wait()
        self._answer(job)
        job["done"].set()

    def info(self, depth, row, job):
        score = row["score"]
        if search.is_mate_score(score):
            n = (MATE - abs(score) + 1) // 2
            s = f"mate {n if score > 0 else -n}"
        else:
            s = f"cp {round(score * search.positional.EVAL_SCALE)}"
        pv = []
        for u in row["pv_uci"]:
            if u == "0000":
                break
            pv.append(u)
        ms = int((time.time() - job["start"]) * 1000)
        return f"info depth {depth} score {s} time {ms} pv {' '.join(pv)}"

    def _answer(self, job):
        with self.lock:
            if job["answered"]:
                return
            job["answered"] = True
            best = job["best"]["uci"] if job["best"] else "0000"
            self.out(f"bestmove {best}")

    def stop(self, wait=False):
        job = self.job
        if not job:
            return
        job["stop"].set()
        if not job["done"].is_set():
            self._answer(job)       # answer now with the last completed depth
        if wait and self.thread:
            self.thread.join()
        if job["done"].is_set():
            self.job = None


def main():
    engine = Engine()
    for line in sys.stdin:
        if not engine.handle(line.strip()):
            break


if __name__ == "__main__":
    main()
