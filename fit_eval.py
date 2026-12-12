"""
Fit every evaluation parameter jointly to Stockfish's evaluations
(docs/plan-eval-rebuild.md; replaces fit_weights.py once the rebuild is kept).

Data: corpora of positions (eval_corpus.py) with their Stockfish labels
(data/cache/labels.sqlite). The engine counts every parameter of every term for both sides
(`human-chess-analyze --export-params`); the counts are cached in data/cache/fit/.

Model, for the side to move:
    cp = material + sum over terms of round(sum over the term's parameters p of
                                            (ours_p - theirs_p) * taper(mg_p, eg_p))
    taper(mg, eg) = (mg * phase + eg * (24 - phase)) / 24
and the loss is the squared error in win% between win%(scale * cp) and Stockfish's win%,
on Lichess's curve, as the engine converts scores (scale fixed at the current 0.5: our
centipawns stay about twice Stockfish's, so the search's hand-set margins keep their
meaning). Rounding is left out of the fit.

Constraints (each explanation must cite a reason in its chess direction):
  sign      each parameter keeps the sign chess gives the term (SPEC; the textbook sign)
  monotone  table entries never fall (or never rise) along the table
  fixed     terms whose weight is not fitted (promotion_next)
enforced by projection after each step (Adam).

Hold-out: every position whose FEN hashes to 0 mod 5 (positions of one game share no FEN,
but are correlated: corpora from games carry a "group" to split by instead).

Usage:
    python fit_eval.py export CORPUS... [--jobs 8] [--engine PATH]
    python fit_eval.py fit CORPUS... [--init fitted_weights.json] [--out fitted_eval.json]
    python fit_eval.py score CORPUS... --weights FILE...   (held-out error of weight files)
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import time
from multiprocessing import Pool

import numpy as np

import eval_corpus

FIT_DIR = os.path.join("data", "cache", "fit")
ENGINE = os.path.join("rust-engine", "target", "release", "human-chess-analyze")
WIN_K = 0.00368208
# win% = Lichess's curve at SCALE * our cp. 1.6 puts the fitted piece values near the
# textbook ones (pawn 100, knight 320, ...) that the search's capture code (delta pruning, a
# piece left en prise) and the candidate generator use; at 0.5 they came out 2.5x larger.
SCALE = 1.6
MAX_CP = 1000
MAX_PHASE = 24

# Term constraints. sign: +1 good for the side that has it, -1 bad, 0 free. Terms not listed
# take the sign of their textbook weight (the engine's "terms" request).
# phase: "mg" or "eg" fits only that part (the other stays 0); terms not listed take the
# shape of their textbook weights (a term whose textbook endgame weight is 0 is "mg").
# monotone: "up" (table entries never fall). init: the starting (mg, eg) of every parameter.
SPEC = {
    "promotion_next": {"fixed": True},
    "tempo": {"sign": 1},
    "material_pawn": {"sign": 1, "init": (100, 100)},
    "material_knight": {"sign": 1, "init": (320, 320)},
    "material_bishop": {"sign": 1, "init": (330, 330)},
    "material_rook": {"sign": 1, "init": (500, 500)},
    "material_queen": {"sign": 1, "init": (900, 900)},
    "knight_pawns": {"sign": 1},
    "rook_pawns": {"sign": -1},
    "rook_pair": {"sign": -1},
    "knight_mobility": {"sign": 0, "monotone": "up"},
    "bishop_mobility": {"sign": 0, "monotone": "up"},
    "rook_mobility": {"sign": 0, "monotone": "up"},
    "queen_mobility": {"sign": 0, "monotone": "up"},
    "knight_centre": {"sign": 1},
    "knight_rim": {"sign": -1},
    "bishop_centre": {"sign": 1},
    "bishop_long_diagonal": {"sign": 1},
    "king_corner": {"sign": 1, "phase": "mg"},
    "king_centre_distance": {"sign": -1, "phase": "eg"},
    "pawn_advance_centre": {"sign": 0},
    "pawn_advance_wing": {"sign": 0},
    # King safety. king_attack: danger units (middlegame weights) through the curve
    # max(u, 0)^2 / DANGER_DIVISOR; entries as positional.rs KING_ATTACK_ENTRIES: 14 that
    # raise the danger, then no queen, defending minors and a constant that lower it.
    "king_attack": {"shape": "danger", "signs": [1] * 14 + [-1, -1, -1],
                    "init": [(30, 0)] * 4 + [(10, 0)] * 4 + [(40, 0)] * 4 + [(10, 0), (15, 0), (-60, 0),
                                                                            (-20, 0), (-40, 0)]},
    "king_shelter": {"sign": 0, "phase": "mg"},
    "pawn_storm": {"sign": -1, "phase": "mg"},
    # Step 4.
    "threats": {"sign": 1},
    "threat_pawn_push": {"sign": 1},
    "hanging": {"sign": 1},
    "passed_rank": {"sign": 1, "monotone": "up"},
    "passed_free": {"sign": 1},
    "passed_safe_advance": {"sign": 1},
    "passed_king_distance": {"sign": 1, "phase": "eg"},
    "passed_blockaded": {"sign": -1},
    "passed_supported": {"sign": 1},
    "backward_pawns": {"sign": -1},
    "backward_open": {"sign": -1},
    "connected_pawns": {"sign": 1},
    "pawn_islands": {"sign": -1},
    "holes": {"sign": -1, "phase": "mg"},
    "bishop_outpost": {"sign": 1},
    "rook_behind_passer": {"sign": 1},
    "minor_behind_pawn": {"sign": 1, "phase": "mg"},
    "trapped_rook": {"sign": -1},
    # Step 5.
    "space": {"sign": 1, "phase": "mg"},
    # endgame_scaling: f = clip(1 - sum(weight * feature of the side ahead), 0, 1) multiplies
    # the endgame part; the weights sit in the middlegame slot (positional.rs SCALING_ENTRIES).
    "endgame_scaling": {"shape": "scale", "sign": 1, "phase": "mg", "init": (0.05, 0), "lr": 0.002},
}
DANGER_DIVISOR = 1000.0     # positional.rs KING_ATTACK_DIVISOR

# Terms the rebuilt evaluation replaces (kept at 0 in its fits): the linear mobility counts
# and restricted pieces (the mobility tables).
MATERIAL = ["material_pawn", "material_knight", "material_bishop", "material_rook", "material_queen"]
# The terms of each step's evaluation (docs/plan-eval-rebuild.md, "Steps"); --step N fits them.
V1 = ["passed_pawns", "passed_advance", "isolated_pawns", "doubled_pawns", "central_pawns",
      "mobility_knight", "mobility_bishop", "mobility_rook", "mobility_queen", "bishop_pair",
      "rook_open_file", "rook_half_open_file", "rook_seventh", "knight_outpost", "undeveloped_minors",
      "king_shield", "king_zone_attacks", "king_open_files", "king_centre_distance", "king_stuck_centre",
      "tempo", "bad_bishop", "unstoppable_passers", "king_passer_race", "material_lead"]

STEPS = {}
REPLACED = ["mobility_knight", "mobility_bishop", "mobility_rook", "mobility_queen", "restricted_pieces",
            # the king terms the king attack, shelter and storm replace (step 3)
            "king_shield", "king_zone_attacks", "king_open_files", "king_danger",
            # step 4: the passed-pawn tables and the threat table
            "passed_pawns", "passed_advance", "threat_by_pawn", "threat_by_lesser"]

_S2 = ["material_pawn", "material_knight", "material_bishop", "material_rook", "material_queen",
       "knight_pawns", "rook_pawns", "rook_pair", "knight_mobility", "bishop_mobility", "rook_mobility",
       "queen_mobility", "knight_centre", "knight_rim", "bishop_centre", "bishop_long_diagonal",
       "king_corner", "pawn_advance_centre", "pawn_advance_wing"]
_S3 = ["king_attack", "king_shelter", "pawn_storm"]
_S4 = ["threats", "threat_pawn_push", "hanging", "passed_rank", "passed_free", "passed_safe_advance",
       "passed_king_distance", "passed_blockaded", "passed_supported", "backward_pawns", "backward_open",
       "connected_pawns", "pawn_islands", "holes", "bishop_outpost", "rook_behind_passer",
       "minor_behind_pawn", "trapped_rook"]
_S5 = ["space", "endgame_scaling"]


def _step(terms, drop):
    return [t for t in terms if t not in drop]


STEPS[1] = V1
STEPS[2] = _step(V1, REPLACED[:5]) + _S2
STEPS[3] = _step(STEPS[2], REPLACED[:9]) + _S3
STEPS[4] = _step(STEPS[3], REPLACED) + _S4
STEPS[5] = STEPS[4] + _S5


# --- export -----------------------------------------------------------------------------

def _export_chunk(args):
    engine, fens, prefix = args
    subprocess.run([engine, "--export-params", prefix], input="\n".join(fens) + "\n",
                   text=True, check=True)
    return prefix


def export(name, engine, jobs):
    """Counts for every position of a corpus, in data/cache/fit/<name>.*.npy."""
    rows = eval_corpus.read_corpus(name)
    fens = [r["fen"] for r in rows]
    os.makedirs(FIT_DIR, exist_ok=True)
    chunk = (len(fens) + jobs - 1) // jobs
    parts = [(engine, fens[i:i + chunk], os.path.join(FIT_DIR, f"{name}.part{i // chunk}"))
             for i in range(0, len(fens), chunk)]
    start = time.time()
    with Pool(jobs) as pool:
        prefixes = pool.map(_export_chunk, parts)
    arrays = {k: [] for k in ("valid", "phase", "material", "row", "col", "ours", "theirs")}
    offset, meta = 0, None
    for prefix in prefixes:
        meta = json.load(open(prefix + ".json"))
        for key, dtype in (("valid", np.uint8), ("phase", np.uint8), ("material", np.int16),
                           ("row", np.uint32), ("col", np.uint16), ("ours", np.float32),
                           ("theirs", np.float32)):
            ext = {"valid": "u8", "phase": "u8", "material": "i16", "row": "u32", "col": "u16",
                   "ours": "f32", "theirs": "f32"}[key]
            a = np.fromfile(f"{prefix}.{key}.{ext}", dtype)
            if key == "row":
                a = a + offset
            arrays[key].append(a)
            os.remove(f"{prefix}.{key}.{ext}")
        offset += meta["positions"]
        os.remove(prefix + ".json")
    out = os.path.join(FIT_DIR, name)
    np.savez(out, fens=np.array(fens), params=np.array(meta["params"], dtype=object),
             **{k: np.concatenate(v) for k, v in arrays.items()})
    print(f"{name}: {offset} positions, {sum(len(a) for a in arrays['row'])} entries, "
          f"{time.time() - start:.0f} s -> {out}.npz")


# --- data -------------------------------------------------------------------------------

class Data:
    """Counts and labels of one or more corpora, the labelled, usable positions only."""

    def __init__(self, names, nodes=50_000, all_labels=False):
        labels = eval_corpus.load_labels(nodes)
        parts, offset = [], 0
        self.params = None
        for spec in names:
            # NAME:N uses the corpus's first N positions only (a fixed set while labelling runs).
            name, _, cap = spec.partition(":")
            z = np.load(os.path.join(FIT_DIR, name + ".npz"), allow_pickle=True)
            params = [tuple(p) for p in z["params"]]
            if self.params is None:
                self.params = params
            elif params != self.params:
                raise ValueError(f"{name}: exported by a different engine (parameters differ)")
            fens = z["fens"]
            groups = {}
            for r in eval_corpus.read_corpus(name):
                groups[r["fen"]] = r.get("group", r["fen"])
            y = np.full(len(fens), np.nan)
            cp = np.full(len(fens), np.nan)
            for i, fen in enumerate(fens):
                lab = labels.get(fen)
                if not lab:
                    continue
                if lab[0] is not None and abs(lab[0]) <= MAX_CP:
                    cp[i] = lab[0]
                    y[i] = lab[2]
                elif all_labels:
                    # Mates and scores beyond MAX_CP: their win% (100 or 0 for a mate). Without
                    # them the fit never sees a won ending (K+Q v K is a mate for Stockfish)
                    # and scaled such endings down (2026-12-11).
                    cp[i] = MAX_CP if lab[2] >= 50 else -MAX_CP
                    y[i] = lab[2]
            keep = (z["valid"] == 1) & ~np.isnan(y)
            if cap:
                keep &= np.arange(len(fens)) < int(cap)
            heldout = np.array([int(hashlib.md5(groups[f].encode()).hexdigest(), 16) % 5 == 0 for f in fens])
            parts.append(dict(fens=fens, y=y, cp=cp, keep=keep, heldout=heldout, phase=z["phase"],
                              material=z["material"], row=z["row"], col=z["col"], ours=z["ours"],
                              theirs=z["theirs"], offset=offset))
            offset += len(fens)
        self.n_params = len(self.params)
        self.parts = parts
        self.fitted_material = False      # set by the caller: material from the material terms

    def split(self, heldout):
        """(Set of arrays) for the training or the held-out positions."""
        rows, cols, d, o, t, ph, mat, y = [], [], [], [], [], [], [], []
        base = 0
        for p in self.parts:
            sel = p["keep"] & (p["heldout"] == heldout)
            index = np.full(len(sel), -1, dtype=np.int64)
            index[sel] = np.arange(sel.sum()) + base
            m = sel[p["row"]]
            rows.append(index[p["row"][m]])
            cols.append(p["col"][m].astype(np.int64))
            o.append(p["ours"][m].astype(np.float64))
            t.append(p["theirs"][m].astype(np.float64))
            ph.append(p["phase"][sel].astype(np.float64))
            mat.append(p["material"][sel].astype(np.float64))
            y.append(p["y"][sel])
            base += sel.sum()
        material = np.concatenate(mat) * (0.0 if self.fitted_material else 1.0)
        shape = [SPEC.get(k, {}).get("shape") for k, _ in self.params]
        danger = np.array([sh == "danger" for sh in shape])
        scale = np.array([sh == "scale" for sh in shape])
        return Split(np.concatenate(rows), np.concatenate(cols), np.concatenate(o), np.concatenate(t),
                     np.concatenate(ph), material, np.concatenate(y), self.n_params, danger, scale)


class Split:
    """Entries of linear terms contribute d * taper(mg, eg); entries of danger terms
    contribute d * eg in the endgame and, through each side's summed units u = sum(mg * count),
    curve(u_ours) - curve(u_theirs) in the middlegame."""

    def __init__(self, row, col, ours, theirs, phase, material, y, n_params, danger, scale):
        sc = scale[col]                          # entries of the scaling term: kept apart
        self.s_row, self.s_col = row[sc], col[sc]
        self.s_ours, self.s_theirs = ours[sc], theirs[sc]
        row, col, ours, theirs = row[~sc], col[~sc], ours[~sc], theirs[~sc]
        self.row, self.col, self.ours, self.theirs = row, col, ours, theirs
        self.d = ours - theirs
        self.a_row = phase / MAX_PHASE
        self.a = self.a_row[row]                 # middlegame share of each entry
        self.material, self.y, self.n, self.P = material, y, len(y), n_params
        self.dz = danger[col]                    # entries of danger terms
        self.lin = ~self.dz

    def _parts(self, mg, eg):
        a = np.where(self.lin, self.a, 0.0)      # danger entries: no linear middlegame part
        middle = self.material * self.a_row + np.bincount(self.row, weights=self.d * mg[self.col] * a,
                                                          minlength=self.n)
        end = self.material * (1 - self.a_row) + np.bincount(
            self.row, weights=self.d * eg[self.col] * (1 - self.a), minlength=self.n)
        u_o = u_t = None
        if self.dz.any():
            r, w = self.row[self.dz], mg[self.col[self.dz]]
            u_o = np.bincount(r, weights=w * self.ours[self.dz], minlength=self.n)
            u_t = np.bincount(r, weights=w * self.theirs[self.dz], minlength=self.n)
            curve = lambda u: np.maximum(u, 0) ** 2 / DANGER_DIVISOR
            middle = middle + self.a_row * (curve(u_o) - curve(u_t))
        factor, inside, ahead_x = np.ones(self.n), None, None
        if len(self.s_row):
            ahead = end >= 0                      # the side ahead in the endgame part
            ahead_x = np.where(ahead[self.s_row], self.s_ours, self.s_theirs)
            reduction = np.bincount(self.s_row, weights=mg[self.s_col] * ahead_x, minlength=self.n)
            raw = 1 - reduction
            factor = np.clip(raw, 0, 1)
            inside = raw > 0       # raw <= 1 always (weights and features are >= 0)
        return middle + end * factor, u_o, u_t, end, factor, inside, ahead_x

    def cp(self, mg, eg):
        return self._parts(mg, eg)[0]

    def loss_grad(self, mg, eg):
        cp, u_o, u_t, end, factor, inside, ahead_x = self._parts(mg, eg)
        s = 1 / (1 + np.exp(-WIN_K * SCALE * cp))
        w = 100 * s
        err = w - self.y
        loss = np.mean(err ** 2)
        g_cp = 2 * err * 100 * s * (1 - s) * WIN_K * SCALE / self.n
        ge = g_cp[self.row] * self.d
        g_mg = np.bincount(self.col, weights=np.where(self.lin, ge * self.a, 0.0), minlength=self.P)
        g_eg = np.bincount(self.col, weights=ge * (1 - self.a) * factor[self.row], minlength=self.P)
        if ahead_x is not None:
            gs = (g_cp * -end * inside)[self.s_row] * ahead_x
            g_mg += np.bincount(self.s_col, weights=gs, minlength=self.P)
        if u_o is not None:
            slope = lambda u: 2 * np.maximum(u, 0) / DANGER_DIVISOR
            r = self.row[self.dz]
            gd = (g_cp * self.a_row)[r] * (slope(u_o)[r] * self.ours[self.dz] - slope(u_t)[r] * self.theirs[self.dz])
            g_mg += np.bincount(self.col[self.dz], weights=gd, minlength=self.P)
        return loss, g_mg, g_eg

    def rmse(self, mg, eg):
        w = 100 / (1 + np.exp(-WIN_K * SCALE * self.cp(mg, eg)))
        return float(np.sqrt(np.mean((w - self.y) ** 2)))


# --- weights files ----------------------------------------------------------------------

def textbook_terms():
    import rust_client
    return {t["term"]: t for t in rust_client.terms()}


def read_weights(path, params):
    """(mg, eg) arrays in export order, from a version 1 or 2 weights file."""
    w = json.load(open(path))
    mg, eg = np.zeros(len(params)), np.zeros(len(params))
    book = textbook_terms()
    for i, (key, j) in enumerate(params):
        if SPEC.get(key, {}).get("fixed"):
            if j == 0:
                mg[i], eg[i] = book[key]["mg"], book[key]["eg"]
            continue
        if w.get("version") == 2:
            t = w["terms"].get(key)
            if t:
                mg[i], eg[i] = t["params"][j]
        elif key in w.get("weights", {}) and j == 0:
            mg[i], eg[i] = w["weights"][key][1], w["weights"][key][2]
    return mg, eg


def write_weights(path, params, mg, eg, info):
    terms = {}
    book = textbook_terms()
    for i, (key, j) in enumerate(params):
        if SPEC.get(key, {}).get("fixed"):
            continue
        t = terms.setdefault(key, {"label": book[key]["label"], "params": []})
        t["params"].append([round(float(mg[i]), 2), round(float(eg[i]), 2)])
    terms = {k: v for k, v in terms.items() if any(a or b for a, b in v["params"])}
    json.dump({"version": 2, "scale": SCALE, "terms": terms, "fit": info}, open(path, "w"), indent=1)
    print(f"wrote {path}")


# --- constraints ------------------------------------------------------------------------

def constraints(params, active):
    """Per parameter: sign (+1 / -1 / 0), and which of mg / eg are held fixed; per term: its
    parameters' indices, monotone. Terms outside `active` are held at their start (0)."""
    book = textbook_terms()
    sign = np.zeros(len(params))
    fixed_mg = np.zeros(len(params), dtype=bool)
    fixed_eg = np.zeros(len(params), dtype=bool)
    terms = {}
    for i, (key, j) in enumerate(params):
        spec = SPEC.get(key, {})
        b = book[key]
        terms.setdefault(key, []).append(i)
        phase = spec.get("phase") or ("mg" if b["mg"] and not b["eg"] else "eg" if b["eg"] and not b["mg"] else None)
        held = spec.get("fixed", False) or key not in active
        fixed_mg[i] = held or phase == "eg"
        fixed_eg[i] = held or phase == "mg"
        if "signs" in spec:
            sign[i] = spec["signs"][j]
        elif "sign" in spec:
            sign[i] = spec["sign"]
        else:
            sign[i] = np.sign(b["mg"] if b["mg"] else b["eg"])
    monotone = {k: SPEC[k]["monotone"] for k in terms if SPEC.get(k, {}).get("monotone") and k in active}
    return sign, (fixed_mg, fixed_eg), terms, monotone


# Each piece counts in exactly one entry of its mobility table, so a constant moves freely
# between the table and the piece's material value without changing any score. Anchoring the
# table at 0 for a typical mobility keeps the material term the piece's value (2026-12-11:
# unanchored, the endgame bishop came out at 45).
ANCHORS = {"knight_mobility": ("material_knight", 4), "bishop_mobility": ("material_bishop", 6),
           "rook_mobility": ("material_rook", 7), "queen_mobility": ("material_queen", 13)}
# Promotion must not lower the score: a 7th-rank passed pawn's bonuses stay below a queen.
# Win% saturates in won positions, so the fit alone doesn't see it (2026-12-11: a pawn on a7
# was worth more than a queen, and the engine didn't promote). (term, entry, count): entry
# None = a single-parameter term; count = how often it can apply (king distance: up to 5).
PASSER_BONUSES = [("passed_rank", 5, 1), ("passed_free", 5, 1), ("passed_safe_advance", 5, 1),
                  ("passed_king_distance", 5, 5), ("passed_supported", None, 1),
                  ("connected_pawns", 5, 1), ("unstoppable_passers", None, 1),
                  ("pawn_advance_centre", -1, 1), ("pawn_advance_wing", -1, 1)]
PROMOTION_MARGIN = 100


def project(x, sign, monotone, terms):
    x = np.where(sign > 0, np.maximum(x, 0), np.where(sign < 0, np.minimum(x, 0), x))
    for key, direction in monotone.items():
        idx = terms[key]
        v = x[idx]
        x[idx] = np.maximum.accumulate(v) if direction == "up" else np.minimum.accumulate(v)
    for table, (material, entry) in ANCHORS.items():
        if table in terms and material in terms:
            idx = terms[table]
            shift = x[idx[min(entry, len(idx) - 1)]]
            x[idx] -= shift
            x[terms[material][0]] += shift
    if "material_queen" in terms and "material_pawn" in terms:
        slots = [(terms[k][0 if e is None else e], n) for k, e, n in PASSER_BONUSES
                 if k in terms and len(terms[k]) > (0 if e is None else e if e >= 0 else 0)]
        bonus = sum(max(x[i], 0) * n for i, n in slots)
        room = x[terms["material_queen"][0]] - x[terms["material_pawn"][0]] - PROMOTION_MARGIN
        if bonus > max(room, 0):
            factor = max(room, 0) / bonus
            for i, _ in slots:
                if x[i] > 0:
                    x[i] *= factor
    return x


# --- fit --------------------------------------------------------------------------------

def fit(train, test, mg, eg, sign, fixed, terms, monotone, steps, lr, log_every=100, rates=None):
    """Adam with projection; `fixed` = (mg held, eg held) per parameter; `rates`: a step
    size per parameter (default `lr` for all)."""
    lr = lr if rates is None else rates
    m = [np.zeros_like(mg), np.zeros_like(eg)]
    v = [np.zeros_like(mg), np.zeros_like(eg)]
    b1, b2, eps = 0.9, 0.999, 1e-8
    x = [mg.copy(), eg.copy()]
    for step in range(1, steps + 1):
        loss, g_mg, g_eg = train.loss_grad(x[0], x[1])
        for k, g in enumerate((g_mg, g_eg)):
            g = np.where(fixed[k], 0, g)
            m[k] = b1 * m[k] + (1 - b1) * g
            v[k] = b2 * v[k] + (1 - b2) * g * g
            mh, vh = m[k] / (1 - b1 ** step), v[k] / (1 - b2 ** step)
            x[k] = x[k] - lr * mh / (np.sqrt(vh) + eps)
            x[k] = np.where(fixed[k], (mg, eg)[k], project(x[k], sign, monotone, terms))
        if step % log_every == 0 or step == steps:
            print(f"  step {step}: train RMSE {math.sqrt(loss):.3f}, held-out {test.rmse(x[0], x[1]):.3f}",
                  flush=True)
    return x[0], x[1]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("export")
    p.add_argument("names", nargs="+")
    p.add_argument("--engine", default=ENGINE)
    p.add_argument("--jobs", type=int, default=8)
    p = sub.add_parser("fit")
    p.add_argument("names", nargs="+")
    p.add_argument("--init", default="fitted_weights.json")
    p.add_argument("--out", default="fitted_eval.json")
    p.add_argument("--steps", type=int, default=2000)
    p.add_argument("--terms", nargs="+", help="fit only these terms (default: every term but REPLACED)")
    p.add_argument("--step", type=int, choices=sorted(STEPS), help="fit the terms of this step's evaluation")
    p.add_argument("--exclude", nargs="*", default=[], help="also hold these terms at 0")
    p.add_argument("--engine", help="the engine build that exported the counts (default: the repo's)")
    p.add_argument("--lr", type=float, default=0.5)
    p.add_argument("--all-labels", action="store_true",
                   help="also mates and scores beyond MAX_CP (as their win%%)")
    p = sub.add_parser("score")
    p.add_argument("names", nargs="+")
    p.add_argument("--weights", nargs="+", required=True)
    p.add_argument("--all-labels", action="store_true")
    p.add_argument("--engine", help="the engine build that exported the counts (default: the repo's)")
    args = ap.parse_args(argv)
    if args.cmd != "export" and args.engine:
        import rust_client
        rust_client.use_engine(args.engine)

    if args.cmd == "export":
        for name in args.names:
            export(name, args.engine, args.jobs)
        return
    data = Data(args.names, all_labels=args.all_labels)
    print(f"{data.n_params} parameters", flush=True)
    if args.cmd == "score":
        for path in args.weights:
            mg, eg = read_weights(path, data.params)
            data.fitted_material = any(mg[i] or eg[i] for i, (k, _) in enumerate(data.params)
                                       if k in MATERIAL)
            train, test = data.split(False), data.split(True)
            print(f"  {path}: held-out RMSE {test.rmse(mg, eg):.3f} win% (training {train.rmse(mg, eg):.3f})")
        return
    keys = list(dict.fromkeys(k for k, _ in data.params))
    chosen = STEPS[args.step] if args.step else args.terms
    active = set(chosen or [k for k in keys if k not in REPLACED]) - set(args.exclude)
    data.fitted_material = any(k in MATERIAL for k in active)
    train, test = data.split(False), data.split(True)
    sign, fixed, terms, monotone = constraints(data.params, active)
    mg, eg = read_weights(args.init, data.params)
    for i, (key, j) in enumerate(data.params):
        if key not in active and not SPEC.get(key, {}).get("fixed"):
            mg[i] = eg[i] = 0.0
        elif "init" in SPEC.get(key, {}) and mg[i] == 0 and eg[i] == 0:
            init = SPEC[key]["init"]
            mg[i], eg[i] = init[j] if isinstance(init, list) else init
    mg = np.where(fixed[0], mg, project(mg, sign, monotone, terms))
    eg = np.where(fixed[1], eg, project(eg, sign, monotone, terms))
    print(f"{train.n} training positions, {test.n} held-out; fitting {len(active)} terms; "
          f"material {'fitted' if data.fitted_material else 'fixed'}", flush=True)
    print(f"start ({args.init}): held-out RMSE {test.rmse(mg, eg):.3f}")
    rates = np.array([SPEC.get(k, {}).get("lr", args.lr) for k, _ in data.params])
    mg, eg = fit(train, test, mg, eg, sign, fixed, terms, monotone, args.steps, args.lr, rates=rates)
    info = {"corpora": args.names, "step": args.step, "exclude": args.exclude,
            "all_labels": args.all_labels, "scale": SCALE, "terms": sorted(active), "train": train.n, "heldout": test.n,
            "heldout_rmse": round(test.rmse(mg, eg), 4), "init": args.init, "steps": args.steps}
    write_weights(args.out, data.params, mg, eg, info)


if __name__ == "__main__":
    main()
