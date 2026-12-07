"""
Fit positional weights to Stockfish evaluations, keeping every choice explainable.

Data: the Lichess evaluation database (FEN -> Stockfish cp, White's view).
    make evals   (streams the first 200k positions into data/evals/)

Rules, in order:
1. Quiet positions only: side to move not in check and has no capture that wins
   material by SEE; |cp| <= 1000; mate scores skipped. Otherwise the target
   mostly measures tactics, which the search handles.
2. Model: our_cp = material + sum over terms of k_t * textbook_cp_t.
   Each term keeps its textbook middlegame/endgame *shape*; the data only sets
   its *size* k_t ("passed pawns are worth 1.4x the textbook value").
   Engine terms marked fixed keep their textbook weight throughout the fit.
   Material stays at our piece values (P=100 ...); one scale `a` converts our
   centipawns to Stockfish's: stockfish_cp ~ a * our_cp.
3. Fit in win-probability space (Texel tuning): minimise the squared error
   between win%(a * our_cp) and win%(stockfish_cp), using Lichess's win% curve,
   which the engine also uses. A 100 cp error matters less when one side is
   already +800, and the engine's decisions are made in win%.
4. Sign rule: k_t >= 0, so each term keeps the direction chess principle gives
   it (enforced by projected gradient descent). An explanation must never cite
   a reason backwards. Terms that end at k_t = 0 are reported as dropped.
5. Use the fitted weights only if they beat both the textbook weights (all
   k_t = 1) and the weights currently in fitted_weights.json ("previous") on
   held-out positions (every 5th), measured by the rule-3 error. The error is
   also reported on held-out positions with a named pawn structure, where the
   structure-specific terms can matter.

History (kept because it explains the rules): a first version fitted separate
middlegame and endgame weights by least squares in cp: 40 free numbers, many
implausible, and it lost to the textbook weights on held-out data. A second
version fitted one multiplier per term by least squares in cp; it still lost
(MAE 107.1 vs 104.7), because squared cp error is dominated by lopsided
positions. Fitting in win% (rule 3) is what the engine needs.

Writes fitted_weights.json, which the engine uses when "use" is true (bundled at build
time: the next `make rust` or engine make target includes it).

Usage:
    python fit_weights.py data/evals/evals_sample.jsonl [--limit 200000] [--jobs 10]
    The term values and the textbook weights come from the engine (its "evaluate" and
    "terms" requests).
"""

import argparse
import json
from functools import cache
from multiprocessing import Pool

import chess
import numpy as np

import rust_client

OUT = "fitted_weights.json"
WIN_K = 0.00368208          # Lichess's win% curve, as the engine's win_probability
MAX_PHASE = 24


MAX_CP = 1000   # positions Stockfish rates beyond this are left out (--max-cp)
MATE_CP = 3000  # --mates: a forced mate counts as this (win% 99.998)


def features(board):
    """(game phase, material and term values from White's side, quiet, has a named
    structure), from the engine's evaluate request."""
    e = rust_client.evaluate(board.fen())
    return e["phase"], e["material"], e["terms"], e["quiet"], e["structured"]


@cache
def term_specs():
    return {term["term"]: term for term in rust_client.terms()}


@cache
def textbook():
    """{term: (label, middlegame cp, endgame cp)} in the evaluation's order (the engine's
    textbook weights)."""
    whole = lambda x: int(x) if x == int(x) else x
    return {name: (term["label"], whole(term["mg"]), whole(term["eg"]))
            for name, term in term_specs().items()}


def fit_parameters(previous, only):
    """Initial multipliers and the mask of terms the optimizer may update."""
    free = []
    initial = []
    for name, term in term_specs().items():
        update = not term["fixed"] and (not only or name in only)
        free.append(update)
        initial.append(1.0 if term["fixed"] or update else previous.get(name, 0.0))
    return initial, free


def _row(line, max_cp=None, mate_max_phase=None):
    max_cp = MAX_CP if max_cp is None else max_cp
    d = json.loads(line)
    ev = max(d["evals"], key=lambda e: e.get("depth", 0))
    pv = ev["pvs"][0]
    board = chess.Board(d["fen"] + " 0 1")
    try:
        game_ph, mat, v, quiet, structured = features(board)
    except ValueError:      # impossible positions in the database (e.g. three bishops and 8 pawns)
        return None
    if "cp" in pv:
        if abs(pv["cp"]) > max_cp:
            return None
        cp = pv["cp"]
    elif mate_max_phase is not None and pv.get("mate") and game_ph <= mate_max_phase:
        cp = MATE_CP if pv["mate"] > 0 else -MATE_CP
    else:
        return None
    if not quiet:
        return None
    phase = game_ph / MAX_PHASE
    # Textbook cp for each term, middlegame part then endgame part (summed unless --split).
    x = ([mat] + [v[t] * mg * phase for t, (_, mg, eg) in textbook().items()]
         + [v[t] * eg * (1 - phase) for t, (_, mg, eg) in textbook().items()])
    return x, cp, structured, game_ph


def load(path, limit, jobs, max_cp=MAX_CP, mate_max_phase=None):
    with open(path) as f:
        lines = [l for _, l in zip(range(limit), f)]
    with Pool(jobs) as pool:
        rows = [r for r in pool.starmap(_row, ((l, max_cp, mate_max_phase) for l in lines), chunksize=500) if r]
    X = np.array([r[0] for r in rows], dtype=float)
    y = np.array([r[1] for r in rows], dtype=float)
    structured = np.array([r[2] for r in rows], dtype=bool)
    phase = np.array([r[3] for r in rows], dtype=int)
    return X, y, structured, phase, len(lines)


def collapse(X):
    """One column per term (its middlegame and endgame parts summed)."""
    n = (X.shape[1] - 1) // 2
    return np.hstack([X[:, :1], X[:, 1:n + 1] + X[:, n + 1:]])


def win(cp):
    return 50 + 50 * (2 / (1 + np.exp(-WIN_K * cp)) - 1)


def our_cp(X, k):
    return X @ np.concatenate([[1.0], k])


def win_error(X, y, k, a):
    """Mean squared error in win-% points."""
    return float(np.mean((win(a * our_cp(X, k)) - win(y)) ** 2))


def fit_scale(X, y, k, grid=np.linspace(0.3, 2.0, 171)):
    """Best scale `a` for fixed multipliers (grid search; one number, so this is cheap)."""
    return float(min(grid, key=lambda a: win_error(X, y, k, a)))


def fit(X, y, steps=3000, lr=0.02, k0=None, free=None, scale=None):
    """Projected Adam on (log a, k >= 0) minimising win-% squared error.

    k0 / free: start from multipliers k0 and update only the terms where free is True
    (--only: add terms without rescaling the others). scale: hold `a` at this value
    (--scale) instead of fitting it.
    """
    n_terms = X.shape[1] - 1
    k = np.ones(n_terms) if k0 is None else np.array(k0, dtype=float)
    free = np.ones(n_terms, dtype=bool) if free is None else np.asarray(free)
    la = np.log(scale if scale is not None else fit_scale(X, y, k))
    params = np.concatenate([[la], k])
    m = np.zeros_like(params)
    v = np.zeros_like(params)
    target = win(y)
    for step in range(1, steps + 1):
        a, k = np.exp(params[0]), params[1:]
        z = our_cp(X, k)
        p = win(a * z)
        # d win / d cp = 100 * WIN_K * s * (1 - s), s = sigmoid(WIN_K * cp)
        s = 1 / (1 + np.exp(-WIN_K * a * z))
        dwin = 100 * WIN_K * s * (1 - s)
        r = 2 * (p - target) * dwin / len(y)
        g_la = 0.0 if scale is not None else float(r @ (a * z))
        g_k = a * (X[:, 1:].T @ r) * free
        g = np.concatenate([[g_la], g_k])
        m = 0.9 * m + 0.1 * g
        v = 0.999 * v + 0.001 * g * g
        mh, vh = m / (1 - 0.9 ** step), v / (1 - 0.999 ** step)
        params -= lr * mh / (np.sqrt(vh) + 1e-12)
        params[1:] = np.maximum(params[1:], 0.0)       # rule 4: k >= 0
    return params[1:], float(np.exp(params[0]))


def weights_for(k):
    """k: one multiplier per term, or (--split) the middlegame ones then the endgame ones."""
    n = len(textbook())
    k_mg, k_eg = (k[:n], k[n:]) if len(k) == 2 * n else (k, k)
    return {t: (textbook()[t][0], round(k_mg[i] * textbook()[t][1], 1),
                round(k_eg[i] * textbook()[t][2], 1)) for i, t in enumerate(textbook())}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--limit", type=int, default=200_000)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--only", nargs="+", metavar="TERM",
                    help="fit only these terms; the others keep their multipliers from "
                         "the existing fitted_weights.json")
    ap.add_argument("--max-cp", type=int, default=MAX_CP,
                    help="leave out positions Stockfish rates beyond this (default %(default)s; "
                         "decided endgames, such as an unstoppable passer, are often beyond it)")
    ap.add_argument("--mates", action="store_true",
                    help="with --max-phase: also use mate-scored positions with phase <= N "
                         "(as win%% 100/0); decided endgames are mostly mate-scored")
    ap.add_argument("--max-phase", type=int, metavar="N",
                    help="fit (with --only) on positions with game phase <= N only, e.g. 4 = "
                         "at most a rook each; the scale is still fitted on all positions, and "
                         "rule 5 is checked on both the subset and all positions")
    ap.add_argument("--scale", type=float,
                    help="hold the scale a at this value (1.0: our cp on Stockfish's own win%% curve, "
                         "so material keeps its full worth) and fit only the multipliers")
    ap.add_argument("--split", action="store_true",
                    help="fit a middlegame and an endgame multiplier per term (each keeps its "
                         "textbook weight's sign; a term with no endgame weight still has none)")
    ap.add_argument("--out", default=OUT,
                    help="write here (default %(default)s); another path is written whatever rule 5 "
                         "decides, for an A/B build")
    args = ap.parse_args(argv)
    rust_client.check_binary()
    if args.max_phase is not None and not args.only:
        raise SystemExit("--max-phase needs --only (the other terms must keep their all-position fit)")

    if args.mates and args.max_phase is None:
        raise SystemExit("--mates needs --max-phase")
    X, y, structured, phase, n_read = load(args.path, args.limit, args.jobs, args.max_cp,
                                           args.max_phase if args.mates else None)
    if not args.split:
        X = collapse(X)
    n_terms = len(textbook())
    prev_split = None
    try:
        with open(OUT) as f:
            previous_fit = json.load(f)
            prev = (previous_fit["multipliers"] if previous_fit.get("use", True)
                    else dict.fromkeys(textbook(), 1.0))
            if previous_fit.get("use", True):
                prev_split = previous_fit.get("multipliers_split")
    except (OSError, KeyError):
        prev = None
    if args.only:
        unfittable = set(args.only) - {name for name, term in term_specs().items() if not term["fixed"]}
        if unfittable or prev is None:
            raise SystemExit(f"--only needs tunable terms and an existing fit ({sorted(unfittable)})")
    test = np.arange(len(y)) % 5 == 0
    Xtr, ytr, Xte, yte = X[~test], y[~test], X[test], y[test]
    ste = structured[test]
    sub = phase <= args.max_phase if args.max_phase is not None else np.ones(len(y), dtype=bool)
    sub_tr, sub_te = sub[~test], sub[test]
    print(f"Read {n_read} positions; {len(y)} quiet ({len(y) / n_read:.0%}); "
          f"train {len(ytr)}, held out {len(yte)} ({int(ste.sum())} with a named structure).\n")

    k0, free = fit_parameters(prev, args.only)
    previous = None
    if prev is not None:
        previous = [1.0 if term["fixed"] else prev.get(name, 0.0) for name, term in term_specs().items()]
    if args.split:
        if prev_split:
            k0 = [1.0 if term["fixed"] else prev_split.get(name, (k0[i], k0[i]))[j]
                  for j in (0, 1) for i, (name, term) in enumerate(term_specs().items())]
            previous = k0 if not args.only else previous + previous
        else:
            k0 = k0 + k0
            previous = previous + previous if previous else None
        free = free + free
    width = X.shape[1] - 1
    k_fit, _ = fit(Xtr[sub_tr], ytr[sub_tr], k0=k0, free=free, scale=args.scale)
    models = {"material only": np.zeros(width), "textbook": np.ones(width), "fitted": k_fit}
    if previous is not None:
        models["previous"] = np.array(previous)
    scores = {}
    # The scale converts our cp to Stockfish's for win%; fit it on cp-scored positions only
    # (with --mates the mate-scored ones would shift it and the win% labels with it).
    cp_tr = np.abs(ytr) < MATE_CP
    for name, k in models.items():
        a = args.scale if name == "fitted" and args.scale else fit_scale(Xtr[cp_tr], ytr[cp_tr], k)
        pred = a * our_cp(Xte, k)
        scores[name] = {"win_rmse": float(np.sqrt(win_error(Xte, yte, k, a))),
                        "win_rmse_structured": float(np.sqrt(win_error(Xte[ste], yte[ste], k, a))),
                        "cp_mae": float(np.mean(np.abs(pred - yte))), "scale": a}
        if args.max_phase is not None:
            scores[name]["win_rmse_subset"] = float(np.sqrt(win_error(Xte[sub_te], yte[sub_te], k, a)))

    fitted = weights_for(k_fit)
    k_mg, k_eg = (k_fit[:n_terms], k_fit[n_terms:]) if args.split else (k_fit, k_fit)
    print(f"  {'term':<24} {'textbook mg/eg':>14}  {'k mg/eg':>11}  {'fitted mg/eg':>14}")
    for i, t in enumerate(textbook()):
        tb, ft = textbook()[t], fitted[t]
        mark = "  dropped (k = 0)" if k_mg[i] == 0 and k_eg[i] == 0 else ""
        print(f"  {t:<24} {tb[1]:>6} {tb[2]:>6}  {k_mg[i]:5.2f} {k_eg[i]:5.2f}  {ft[1]:>6} {ft[2]:>6}{mark}")
    print("\nHeld-out error (each model gets its best scale a):")
    sub_head = f" {f'(phase<={args.max_phase})':>12}" if args.max_phase is not None else ""
    print(f"  {'model':<14} {'win% RMSE':>9} {'(structured)':>12}{sub_head} {'cp MAE':>7} {'scale':>6}")
    for name, sc in scores.items():
        sub_col = f" {sc['win_rmse_subset']:12.3f}" if args.max_phase is not None else ""
        print(f"  {name:<14} {sc['win_rmse']:9.3f} {sc['win_rmse_structured']:12.3f}{sub_col} "
              f"{sc['cp_mae']:7.1f} {sc['scale']:6.2f}")
    if args.max_phase is not None:
        print(f"  (fitted on {int(sub_tr.sum())} positions with phase <= {args.max_phase}; "
              f"{int(sub_te.sum())} held out)")

    rivals = [n for n in ("textbook", "previous") if n in scores]
    if args.max_phase is None:
        use = all(scores["fitted"]["win_rmse"] < scores[n]["win_rmse"] for n in rivals)
        rule = f"must beat {' and '.join(rivals)} on held-out win% error"
    else:
        f, prev_sc = scores["fitted"], scores.get("previous")
        use = (all(f["win_rmse_subset"] < scores[n]["win_rmse_subset"] for n in rivals)
               and (prev_sc is None or f["win_rmse"] <= prev_sc["win_rmse"]))
        rule = (f"must beat {' and '.join(rivals)} on held-out positions with phase <= "
                f"{args.max_phase}, and not be worse than previous on all positions")
    print(f"\nDecision: {'use the new fit' if use else 'keep the existing weights'} (rule 5: {rule}).")
    if not use and args.out == OUT:
        print("Not writing fitted_weights.json.")
        return
    with open(args.out, "w") as f:
        json.dump({"use": use,
                   "weights": {t: list(fitted[t]) for t in textbook()},
                   "multipliers": {t: round(float((k_mg[i] + k_eg[i]) / 2), 3)
                                   for i, t in enumerate(textbook())},
                   **({"multipliers_split": {t: [round(float(k_mg[i]), 3), round(float(k_eg[i]), 3)]
                                             for i, t in enumerate(textbook())}} if args.split else {}),
                   "dropped": [t for i, t in enumerate(textbook()) if k_mg[i] == 0 and k_eg[i] == 0],
                   "heldout": scores, "quiet_positions": int(len(y))}, f, indent=1)
    print(f"Wrote {args.out}.")


if __name__ == "__main__":
    main()
