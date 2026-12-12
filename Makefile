# Interpreter for the tools and tests.
PY ?= .venv/bin/python

# Homebrew Python, not the system python3 (macOS ships 3.9; the code needs 3.12+).
PYTHON ?= /opt/homebrew/bin/python3.15

# The engine (rust-engine/; the Python tools drive it through rust_client.py). Its binary is
# rebuilt here when a source or a bundled data file (weights, book, openings) changes.
RUST_BIN = rust-engine/target/release/human-chess-analyze
RUST_INPUTS = $(shell find rust-engine/src -name '*.rs') rust-engine/Cargo.toml rust-engine/Cargo.lock \
	fitted_weights.json data/book/book.json $(wildcard data/openings/*.tsv)
$(RUST_BIN): $(RUST_INPUTS)
	cargo build --release --locked --manifest-path rust-engine/Cargo.toml
	touch $@

rust: $(RUST_BIN)

test-rust:
	cargo test --release --locked --manifest-path rust-engine/Cargo.toml

env:
	brew install stockfish zstd python@3.15
	$(PYTHON) -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install chess pytest numpy

# Cargo's test build can relink the release binary. Check its freshness after that build.
test: test-rust
	$(MAKE) rust
	$(PY) -m pytest -q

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


# One game against Stockfish at Elo 1320 (play.py --help for players and options).
play: $(RUST_BIN)
	$(PY) play.py --white us --black stockfish:1320

# Phase 2 sweep: 20 games per level against Stockfish 1320/1600/2000 (~40 min); results in data/played/sweep-*/.
bench-play: $(RUST_BIN)
	$(PY) bench_play.py --levels 1320 1600 2000 --openings 10

# Blunder report for a match run: make blunder-report RUN=data/played/<run>
# Game-position benchmark (docs/status.md, section 3): fixed positions from our games vs
# Stockfish, judged by Stockfish (deterministic, paired). The keep test for changes aimed at
# games. Default: set D (the dev set) in play mode at 144k nodes, the baseline's settings,
# compared with the baseline. Sets A / B: POSITIONS=data/positions/game_positions.json
# POS_BASE=data/cache/posa_ev2.json (B: game_positions_b.json, posb_ev2.json).
#   make bench-positions SAVE=data/cache/posd_x.json
POSITIONS ?= data/positions/game_positions_d.json
POS_BASE ?= data/cache/posd_ev2.json
bench-positions: $(RUST_BIN)
	$(PY) bench_positions.py run --positions $(POSITIONS) --set THREAT_SEARCH=False --set AB_EXPLAIN=0 --set AB_NODES=144000 --jobs 9 $(if $(SAVE),--save $(SAVE)) --compare $(POS_BASE)

blunder-report: $(RUST_BIN)
	$(PY) blunder_report.py $(RUN)

fit: $(RUST_BIN)
	$(PY) fit_eval.py export games leaves lichess --jobs 10
	$(PY) fit_eval.py fit games leaves lichess:120000 --step 5 --exclude endgame_scaling --all-labels --init rust-engine/tests/fixtures/weights_v1.json --steps 1500 --out fitted_weights.json

bench: $(RUST_BIN)
	$(PY) bench_puzzles.py data/puzzles_sample.csv

bench-candidates: $(RUST_BIN)
	$(PY) bench_candidates.py $(PUZZLES) --limit 5000

# Development set: the first 500 puzzles, results saved; compare a change against the
# saved run with  make bench-dev COMPARE=1  (lists puzzles newly solved / lost).
DEV = data/cache/dev_results.json
bench-dev: $(RUST_BIN)
	$(PY) bench_search.py $(PUZZLES) --limit 500 --jobs 10 --save $(DEV).new $(if $(COMPARE),--compare $(DEV))
	mv $(DEV).new $(DEV)

# Held-out puzzles 2,001-4,000: never used to choose between variants. Run only after a
# change has been accepted on the first 2,000; a real gain must hold here too.
HELDOUT = data/cache/heldout_results.json
bench-heldout: $(RUST_BIN)
	$(PY) bench_search.py $(PUZZLES) --offset 2000 --limit 2000 --jobs 10 --save $(HELDOUT).new $(if $(COMPARE),--compare $(HELDOUT))
	mv $(HELDOUT).new $(HELDOUT)

bench-search: $(RUST_BIN)
	$(PY) bench_search.py $(PUZZLES) --limit 2000 --jobs 10

# Focused puzzle sets (puzzle_sets.py; frozen in git): each file is a dev half, then a
# held-out half of the same size. Same keep rule: choose on dev, confirm on held-out.
#   hard:    rating >= 1500 without mateIn1 / mateIn2 / oneMove (800 + 800, from $(PUZZLES))
#   endgame: theme endgame without mate / oneMove (2,000 + 2,000, from the 300k sample)
# Compare with the last run: make bench-hard COMPARE=1
HARD_PUZZLES = data/puzzles_hard.csv
ENDGAME_PUZZLES = data/puzzles_endgame.csv
HARD_DEV = data/cache/hard_results.json
HARD_HELDOUT = data/cache/hard_heldout_results.json
ENDGAME_DEV = data/cache/endgame_results.json
ENDGAME_HELDOUT = data/cache/endgame_heldout_results.json

# Rebuild the frozen sets (needs make puzzles); only when deliberately changing them.
puzzle-sets:
	$(PY) puzzle_sets.py

bench-hard: $(RUST_BIN)
	$(PY) bench_search.py $(HARD_PUZZLES) --limit 800 --jobs 10 --save $(HARD_DEV).new $(if $(COMPARE),--compare $(HARD_DEV))
	mv $(HARD_DEV).new $(HARD_DEV)

bench-hard-heldout: $(RUST_BIN)
	$(PY) bench_search.py $(HARD_PUZZLES) --offset 800 --limit 800 --jobs 10 --save $(HARD_HELDOUT).new $(if $(COMPARE),--compare $(HARD_HELDOUT))
	mv $(HARD_HELDOUT).new $(HARD_HELDOUT)

bench-endgame: $(RUST_BIN)
	$(PY) bench_search.py $(ENDGAME_PUZZLES) --limit 2000 --jobs 10 --save $(ENDGAME_DEV).new $(if $(COMPARE),--compare $(ENDGAME_DEV))
	mv $(ENDGAME_DEV).new $(ENDGAME_DEV)

bench-endgame-heldout: $(RUST_BIN)
	$(PY) bench_search.py $(ENDGAME_PUZZLES) --offset 2000 --limit 2000 --jobs 10 --save $(ENDGAME_HELDOUT).new $(if $(COMPARE),--compare $(ENDGAME_HELDOUT))
	mv $(ENDGAME_HELDOUT).new $(ENDGAME_HELDOUT)

bench-explain: $(RUST_BIN)
	$(PY) bench_explain.py $(PUZZLES) --limit 1000 --jobs 10

# Reference benchmarks: classical master games (make broadcast), judged by the master's move and by Stockfish.
bench-masters: $(RUST_BIN)
	$(PY) bench_games.py data/broadcast/broadcast_2024-01.pgn --source broadcast --positions 600 --jobs 10 --evals plans

bench-stockfish: $(RUST_BIN)
	$(PY) bench_stockfish.py data/broadcast/broadcast_2024-01.pgn --source broadcast --positions 600 --jobs 10

# Lichess blitz sample (make games): kept for comparison with earlier results.
bench-games: $(RUST_BIN)
	$(PY) bench_games.py data/games/games_2024-01_head.pgn --positions 600 --jobs 10

bench-stockfish-blitz: $(RUST_BIN)
	$(PY) bench_stockfish.py data/games/games_2024-01_head.pgn --positions 600 --jobs 10

.PHONY: puzzle-sets bench-hard bench-hard-heldout bench-endgame bench-endgame-heldout rust test-rust env play bench-play bench-positions blunder-report test bench-dev bench-heldout openings book broadcast-feb puzzles evals games broadcast fit bench bench-candidates bench-search bench-explain bench-games bench-masters bench-stockfish bench-stockfish-blitz
