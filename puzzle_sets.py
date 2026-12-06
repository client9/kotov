"""
Focused puzzle sets, frozen in data/ like the main benchmark (Lichess regenerates its puzzle
file monthly). Each file holds a dev half followed by a held-out half of equal size, so the
keep rule carries over: choose on the dev half, confirm on the held-out half.

  hard:    from data/puzzles_bench.csv, rating >= 1500 without mateIn1 / mateIn2 / oneMove
           (those are solved at 100% and carry no signal). Dev from rows 1-2,000, held-out
           from rows 2,001-4,000, so the main benchmark's held-out rows stay held out.
  endgame: from the 300k sample (make puzzles), theme endgame without mate / oneMove,
           disjoint from data/puzzles_bench.csv, in file order.

Run: python puzzle_sets.py   (writes data/puzzles_hard.csv and data/puzzles_endgame.csv)
"""

import csv
import os

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "data", "puzzles_bench.csv")
SAMPLE = os.path.join(HERE, "data", "puzzles_sample.csv")
HARD = os.path.join(HERE, "data", "puzzles_hard.csv")
ENDGAME = os.path.join(HERE, "data", "puzzles_endgame.csv")

HARD_SIZE = 800          # per half
ENDGAME_SIZE = 2000      # per half
HARD_MIN_RATING = 1500
HARD_EXCLUDED = {"mateIn1", "mateIn2", "oneMove"}
ENDGAME_EXCLUDED = {"mate", "oneMove"}


def themes(row):
    return set(row["Themes"].split())


def is_hard(row):
    return int(row["Rating"]) >= HARD_MIN_RATING and not themes(row) & HARD_EXCLUDED


def is_endgame(row):
    return "endgame" in themes(row) and not themes(row) & ENDGAME_EXCLUDED


def take(rows, keep, size):
    """The first `size` rows passing `keep`; fails if there are fewer."""
    chosen = []
    for row in rows:
        if keep(row):
            chosen.append(row)
            if len(chosen) == size:
                return chosen
    raise SystemExit(f"only {len(chosen)} puzzles qualify, {size} needed")


def hard_set(bench_rows):
    return (take(bench_rows[:2000], is_hard, HARD_SIZE)
            + take(bench_rows[2000:4000], is_hard, HARD_SIZE))


def endgame_set(sample_rows, excluded_ids):
    rows = (row for row in sample_rows if row["PuzzleId"] not in excluded_ids)
    return take(rows, is_endgame, 2 * ENDGAME_SIZE)


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} puzzles -> {os.path.relpath(path, HERE)}")


def main():
    bench = read(BENCH)
    fields = list(bench[0])
    write(HARD, hard_set(bench), fields)
    if not os.path.exists(SAMPLE):
        raise SystemExit(f"{SAMPLE} missing: make puzzles")
    with open(SAMPLE, newline="", encoding="utf-8") as f:
        rows = endgame_set(csv.DictReader(f), {row["PuzzleId"] for row in bench})
    write(ENDGAME, rows, fields)


if __name__ == "__main__":
    main()
