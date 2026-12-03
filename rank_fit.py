"""
Fit which named features predict Stockfish's preference between our candidate moves,
and measure it on a held-out set of positions (rank_data.py builds the sets).

Pairs: two candidates of the same position whose Stockfish win% differ by at least
--min-diff. Model: pairwise logistic regression on the feature differences (no
intercept, ridge penalty, standardized features), each position weighted equally.
Its score for a move = Σ weight × feature: a readable evaluation of the move.

Reported on the test set, for each model:
  pairs   share of pairs ordered as Stockfish orders them
  near    the same, only pairs of moves both within --near win% of the best candidate
          (the hard choices; most pairs include a blunder and are easy)
  loss    mean Stockfish loss (win%) of the model's top candidate, vs Stockfish's best
  top3    the same, the model choosing only among the search's top 3
  z       sign test against the search's own pick: positions whose loss changed by > 2

Models: "search" = our engine's own ranking (its search win%); "features" = fitted
features only; "search+features" = our search score plus the fitted features (what the
features add to the search); and feature groups alone (m_ move, a_ after move, e_ end).

Usage:
    python rank_fit.py --train data/cache/rank_a.json --test data/cache/rank_b.json [--min-diff 5]
"""

import argparse
import hashlib
import json
import os
from multiprocessing import Pool

import chess
import numpy as np

from move_features import candidate_features


def _code_hash():
    h = hashlib.sha1()
    for f in ("move_features.py", "features.py", "positional.py", "fitted_weights.json"):
        h.update(open(f, "rb").read())
    return h.hexdigest()[:12]


def _pos_features(p):
    board = chess.Board(p["fen"])
    return [candidate_features(board, c["uci"], c["pv"]) for c in p["cands"]]


def load(path, jobs):
    """Positions with each candidate's features (cached next to the dataset)."""
    rows = json.load(open(path))
    cache = path.replace(".json", f".feats-{_code_hash()}.json")
    if os.path.exists(cache):
        feats = json.load(open(cache))
    else:
        with Pool(jobs) as pool:
            feats = pool.map(_pos_features, rows, chunksize=4)
        json.dump(feats, open(cache, "w"))
    for p, fs in zip(rows, feats):
        for c, f in zip(p["cands"], fs):
            f["s_win"] = c["win"]
            c["f"] = f
    return [p for p in rows if len(p["cands"]) >= 2]


def matrix(rows, names):
    """Per position: X (candidates x features), Stockfish win%."""
    out = []
    for p in rows:
        X = np.array([[c["f"].get(n, 0.0) for n in names] for c in p["cands"]], dtype=float)
        sf = np.array([c["sf_win"] for c in p["cands"]])
        out.append((X, sf, p["sf_best_win"]))
    return out


def _pair_index(sf, min_diff, near=None):
    """(i, j) with Stockfish preferring i by >= min_diff; near: only candidates within
    `near` win% of the position's best candidate (the hard choices, not the blunders)."""
    ok = [i for i in range(len(sf)) if near is None or sf.max() - sf[i] <= near]
    return [(i, j) for i in ok for j in ok if sf[i] - sf[j] >= min_diff]


def pairs(data, min_diff, near=None):
    Xs, ys, ws = [], [], []
    for X, sf, _ in data:
        idx = _pair_index(sf, min_diff, near)
        if not idx:
            continue
        w = 1.0 / len(idx)
        for i, j in idx:          # both orientations: symmetric, no intercept
            Xs += [X[i] - X[j], X[j] - X[i]]
            ys += [1.0, 0.0]
            ws += [w, w]
    return np.array(Xs), np.array(ys), np.array(ws)


def fit(D, y, w, l2):
    """Ridge logistic regression by Newton's method; D already standardized."""
    beta = np.zeros(D.shape[1])
    lam = l2 * w.sum()
    for _ in range(50):
        p = 1 / (1 + np.exp(-np.clip(D @ beta, -30, 30)))
        g = D.T @ (w * (p - y)) + lam * beta
        H = (D * (w * p * (1 - p))[:, None]).T @ D + lam * np.eye(len(beta))
        step = np.linalg.solve(H, g)
        beta -= step
        if np.abs(step).max() < 1e-7:
            break
    return beta


def _agree(data, score_fn, min_diff, near):
    agree = total = 0.0
    for X, sf, _ in data:
        s = score_fn(X)
        for i, j in _pair_index(sf, min_diff, near):
            total += 1
            agree += 1.0 if s[i] > s[j] else 0.5 if s[i] == s[j] else 0.0
    return agree / max(total, 1), int(total)


def pick_losses(data, score_fn, si, among=None):
    """Stockfish loss of the model's top candidate per position. among=k: the model
    chooses only among the search's top k (the search filters tactics, the model
    chooses among what survives)."""
    out = []
    for X, sf, best in data:
        s = score_fn(X)
        allowed = np.arange(len(sf))
        if among:
            allowed = np.argsort(-X[:, si], kind="stable")[:among]
        k = allowed[int(np.argmax(s[allowed]))]
        out.append(max(0.0, best - sf[k]))
    return np.array(out)


def sign_z(old, new, change=2.0):
    better = int(np.sum(old - new > change))
    worse = int(np.sum(new - old > change))
    return better, worse, (better - worse) / max(1, (better + worse)) ** 0.5


def train(train_data, names, cols, min_diff, l2, near=None):
    Xp, y, w = pairs([(X[:, cols], sf, b) for X, sf, b in train_data], min_diff, near)
    sd = Xp.std(axis=0)
    sd[sd == 0] = 1
    beta = fit(Xp / sd, y, w, l2)
    return beta / sd              # raw units


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train", default="data/cache/rank_a.json")
    ap.add_argument("--test", default="data/cache/rank_b.json")
    ap.add_argument("--min-diff", type=float, default=5.0)
    ap.add_argument("--l2", type=float, default=1e-3)
    ap.add_argument("--near", type=float, default=15.0,
                    help="'near' pairs: both moves within this many win%% of the best candidate")
    ap.add_argument("--train-near", type=float, help="fit on near pairs only (default: all pairs)")
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--top", type=int, default=25, help="weights to print")
    ap.add_argument("--save", help="write the fitted search+features weights (JSON)")
    args = ap.parse_args(argv)

    tr, te = load(args.train, args.jobs), load(args.test, args.jobs)
    names = sorted({k for p in tr + te for c in p["cands"] for k in c["f"]})
    dtr, dte = matrix(tr, names), matrix(te, names)
    print(f"train {args.train}: {len(tr)} positions; test {args.test}: {len(te)} positions; "
          f"{len(names)} features; pairs differ by >= {args.min_diff} win%\n")

    si = names.index("s_win")
    groups = {
        "search": None,
        "features": [i for i, n in enumerate(names) if n != "s_win"],
        "search+features": list(range(len(names))),
        "move (m_)": [i for i, n in enumerate(names) if n.startswith("m_")],
        "after move (a_)": [i for i, n in enumerate(names) if n.startswith("a_")],
        "end of line (e_)": [i for i, n in enumerate(names) if n.startswith("e_")],
        "search+move": [si] + [i for i, n in enumerate(names) if n.startswith("m_")],
        "search+end": [si] + [i for i, n in enumerate(names) if n.startswith("e_")],
    }
    print(f"{'model':22s} {'pairs':>6s} {'near':>6s} {'loss':>6s} {'top3':>6s}   "
          f"vs search: better/worse z (any move | among top 3)")
    fitted = {}
    search_fn = lambda X: X[:, si]
    base = pick_losses(dte, search_fn, si)
    for name, cols in groups.items():
        if cols is None:
            fn = search_fn
        else:
            beta = train(dtr, names, cols, args.min_diff, args.l2, args.train_near)
            fitted[name] = (cols, beta)
            fn = (lambda c, b: (lambda X: X[:, c] @ b))(cols, beta)
        pa, _ = _agree(dte, fn, args.min_diff, None)
        pn, _ = _agree(dte, fn, args.min_diff, args.near)
        l_all, l_top3 = pick_losses(dte, fn, si), pick_losses(dte, fn, si, among=3)
        za, zt = sign_z(base, l_all), sign_z(base, l_top3)
        print(f"{name:22s} {pa:6.1%} {pn:6.1%} {l_all.mean():6.2f} {l_top3.mean():6.2f}   "
              f"{za[0]}/{za[1]} z={za[2]:+.1f} | {zt[0]}/{zt[1]} z={zt[2]:+.1f}")
    best_loss = np.mean([max(0.0, b - sf.max()) for _, sf, b in dte])
    print(f"{'(best candidate)':22s} {'':6s} {'':6s} {best_loss:6.2f}")
    print(f"\ntest pairs: {_agree(dte, search_fn, args.min_diff, None)[1]} all, "
          f"{_agree(dte, search_fn, args.min_diff, args.near)[1]} near (within {args.near:g} of the best)")

    for label in ("features", "search+features"):
        cols, beta = fitted[label]
        sd = np.array([np.std(np.concatenate([X[:, c] for X, _, _ in dtr])) for c in cols])
        imp = np.abs(beta) * sd
        print(f"\nLargest weights, {label} (weight per unit; × typical spread = impact):")
        for k in np.argsort(-imp)[:args.top]:
            print(f"  {names[cols[k]]:26s} {beta[k]:+9.4f}   impact {imp[k]:.3f}")
    if args.save:
        cols, beta = fitted["search+features"]
        json.dump({names[c]: float(b) for c, b in zip(cols, beta)}, open(args.save, "w"), indent=1)


if __name__ == "__main__":
    main()
