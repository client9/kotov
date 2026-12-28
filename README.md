# human-chess

A chess engine that explains its moves in terms a person can read. For any position it gives
the best move, the other moves worth considering, how much better or worse each one is (as a
win probability), and the chess reasons for the difference: king safety, threats, pawn
structure, mobility and so on.

There is no neural network. The evaluation is a sum of named chess concepts, and an
explanation is the search's own numbers and lines, not a story told afterwards.

It plays at about 2880 on the scale Stockfish uses to limit its strength (`UCI_Elo`, at
120 s + 1 s per game). That isn't a human rating. The goal is readable reasoning, not beating
Stockfish.

## Setup

You need Rust 1.97 or later (`rustup`) and, for the Python tools, Homebrew.

```sh
make rust    # build the engine
make env     # Python 3.15, Stockfish and the Python packages (tools and tests only)
make test    # run all tests
```

## Use

Explain a position, given as a FEN or as moves:

```sh
./human-chess-report --moves "e4 e6 d4 d5 Nc3 Bb4"
./human-chess-report "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"
```

Part of the output for the first one:

```
Best: e5 (54%), line e5 Ne7 Nf3 h5 a3 Bxc3+ bxc3 Bd7
  vs Ne2 (50%): mobility (e5 +6, Ne2 +45: mostly rook mobility -23, bishop mobility -16),
  king safety (e5 -8, Ne2 -38: pawn shelter +17, enemy pawn storm +13), material (e5 +31, Ne2 +4).
```

Play against it in the terminal:

```sh
.venv/bin/python play.py --white human --black us
```

Or add `./human-chess-uci` as an engine in any UCI chess program. Its `Explain` option (off by
default) adds the reasons for each move, at some cost in strength.

## Layout

- `rust-engine/`: the engine.
- `*.py`: benchmarks, matches, reports and the evaluation fit. Each file's docstring says what
  it does.
- `fitted_weights.json`: the evaluation's weights, fitted to Stockfish's judgements.
- `data/`: opening book, opening names, benchmark positions and puzzles.
- `docs/status.md`: where the engine stands, how changes are tested, and what has been tried.
- `docs/todo.md`: what comes next.
