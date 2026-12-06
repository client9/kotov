# Interpreter for tests and benchmarks. PyPy is ~2x faster single-process:
#   make env-pypy, then e.g. make bench-dev PY=.venv-pypy/bin/python
PY ?= .venv/bin/python

# Homebrew Python, not the system python3 (macOS ships 3.9; the code needs 3.12+). Measured
# on 3.15: same results as 3.9, depth 4 1.6x faster.
PYTHON ?= /opt/homebrew/bin/python3.15

env:
	brew install stockfish zstd python@3.15
	$(PYTHON) -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install chess pytest numpy

# PyPy environment (brew install pypy3). numpy isn't needed: only fit_weights.py uses it.
env-pypy:
	pypy3 -m venv .venv-pypy
	.venv-pypy/bin/pip install chess pytest

test:
	$(PY) -m pytest -q

# Including the slow tests (full puzzle searches, ~1 min).
test-all:
	$(PY) -m pytest -m "slow or not slow"

# Stream the first 300k Lichess puzzles (~11k hangingPiece) into data/.
# curl reports "Failure writing output" when head stops reading; that's expected.
puzzles:
	mkdir -p data
	curl -sL https://database.lichess.org/lichess_db_puzzle.csv.zst | zstd -dc | head -n 300001 > data/puzzles_sample.csv || true
	wc -l data/puzzles_sample.csv

# The benchmark puzzles (first 5,000 rows of the sample, frozen in git): Lichess regenerates
# its puzzle file monthly, so a fresh download need not give the same first 2,000.
# dev = 1-500, main = 1-2,000, held-out = 2,001-4,000. Theme searches (bench_candidates.py
# --theme) and bench_puzzles.py still use the full sample (make puzzles).
PUZZLES = data/puzzles_bench.csv

# First 200k positions of the Lichess evaluation database (Stockfish evals), for fit_weights.py.
# Opening names (Lichess chess-openings table, public domain, ~3,900 lines).
openings:
	mkdir -p data/openings
	for f in a b c d e; do curl -sfL -o data/openings/$$f.tsv https://raw.githubusercontent.com/lichess-org/chess-openings/master/$$f.tsv; done

# Opening book from 12 months of master broadcasts (2024-03 to 2025-02; 2024-01 and 2024-02
# are test months and stay out). ~150 MB of .pgn.zst, read compressed.
BOOK_MONTHS = 2024-03 2024-04 2024-05 2024-06 2024-07 2024-08 2024-09 2024-10 2024-11 2024-12 2025-01 2025-02
book:
	mkdir -p data/broadcast
	for m in $(BOOK_MONTHS); do [ -s data/broadcast/broadcast_$$m.pgn.zst ] || curl -sfL -o data/broadcast/broadcast_$$m.pgn.zst https://database.lichess.org/broadcast/lichess_db_broadcast_$$m.pgn.zst; done
	$(PY) book.py build

# Confirmation month for the opening slice (not in the book).
broadcast-feb:
	curl -sL https://database.lichess.org/broadcast/lichess_db_broadcast_2024-02.pgn.zst | zstd -dc > data/broadcast/broadcast_2024-02.pgn

evals:
	mkdir -p data/evals
	curl -sL https://database.lichess.org/lichess_db_eval.jsonl.zst | zstd -dc | head -n 200000 > data/evals/evals_sample.jsonl || true

# First ~400 MB of the January 2024 rated games (~3,400 games with both players >= 2200).
games:
	mkdir -p data/games
	curl -sL https://database.lichess.org/standard/lichess_db_standard_rated_2024-01.pgn.zst | zstd -dc | head -c 400000000 > data/games/games_2024-01_head.pgn || true

# Classical over-the-board games, January 2024 (Lichess broadcast database, 8 MB; ~660 games with both players >= 2400).
broadcast:
	mkdir -p data/broadcast
	curl -sL https://database.lichess.org/broadcast/lichess_db_broadcast_2024-01.pgn.zst | zstd -dc > data/broadcast/broadcast_2024-01.pgn

# RUST=1 on play, bench-play, bench-positions, bench-dev, bench-search, bench-heldout and
# bench-stockfish uses the Rust engine (rust-engine/, via rust_client.py) for our moves;
# on fit, Rust's term values.
ENGINE = $(if $(RUST),--rust)

# One game against Stockfish at Elo 1320 (play.py --help for players and options).
play:
	$(PY) play.py --white us --black stockfish:1320 $(ENGINE)

# Phase 2 sweep: 20 games per level against Stockfish 1320/1600/2000 (~40 min); results in data/played/sweep-*/.
bench-play:
	$(PY) bench_play.py --levels 1320 1600 2000 --openings 10 $(ENGINE)

# Blunder report for a match run: make blunder-report RUN=data/played/<run>
# Game-position benchmark: 1,000 fixed positions from our games vs Stockfish, judged by
# Stockfish (deterministic, paired). The keep test for changes aimed at games.
#   make bench-positions SAVE=data/cache/pos_x.json COMPARE=data/cache/pos_head.json
bench-positions:
	$(PY) bench_positions.py run --jobs 10 $(ENGINE) $(if $(SAVE),--save $(SAVE)) $(if $(COMPARE),--compare $(COMPARE))

blunder-report:
	$(PY) blunder_report.py $(RUN)

fit:
	$(PY) fit_weights.py data/evals/evals_sample.jsonl --jobs 10 $(ENGINE)

bench:
	$(PY) bench_puzzles.py data/puzzles_sample.csv

bench-candidates:
	$(PY) bench_candidates.py $(PUZZLES) --limit 5000

# Development set: the first 500 puzzles, results saved; compare a change against the
# saved run with  make bench-dev COMPARE=1  (lists puzzles newly solved / lost).
DEV = data/cache/dev_results.json
bench-dev:
	$(PY) bench_search.py $(PUZZLES) --limit 500 --jobs 10 $(ENGINE) --save $(DEV).new $(if $(COMPARE),--compare $(DEV))
	mv $(DEV).new $(DEV)

# Held-out puzzles 2,001-4,000: never used to choose between variants. Run only after a
# change has been accepted on the first 2,000; a real gain must hold here too.
HELDOUT = data/cache/heldout_results.json
bench-heldout:
	$(PY) bench_search.py $(PUZZLES) --offset 2000 --limit 2000 --jobs 10 $(ENGINE) --save $(HELDOUT).new $(if $(COMPARE),--compare $(HELDOUT))
	mv $(HELDOUT).new $(HELDOUT)

bench-search:
	$(PY) bench_search.py $(PUZZLES) --limit 2000 --jobs 10 $(ENGINE)

bench-explain:
	$(PY) bench_explain.py $(PUZZLES) --limit 1000 --jobs 10

# Reference benchmarks: classical master games (make broadcast), judged by the master's move and by Stockfish.
bench-masters:
	$(PY) bench_games.py data/broadcast/broadcast_2024-01.pgn --source broadcast --positions 600 --jobs 10 --evals plans

bench-stockfish:
	$(PY) bench_stockfish.py data/broadcast/broadcast_2024-01.pgn --source broadcast --positions 600 --jobs 10 $(ENGINE)

# Lichess blitz sample (make games): kept for comparison with earlier results.
bench-games:
	$(PY) bench_games.py data/games/games_2024-01_head.pgn --positions 600 --jobs 10

bench-stockfish-blitz:
	$(PY) bench_stockfish.py data/games/games_2024-01_head.pgn --positions 600 --jobs 10

bench-structures:
	$(PY) bench_structures.py data/games/games_2024-01_head.pgn

.PHONY: env env-pypy play bench-play bench-positions blunder-report test test-all bench-dev bench-heldout openings book broadcast-feb puzzles evals games broadcast fit bench bench-candidates bench-search bench-explain bench-games bench-structures bench-masters bench-stockfish bench-stockfish-blitz
