//! A conventional alpha-beta search (switch `ALPHABETA`), as an alternative to the candidate
//! tree: every legal move is searched, and selectivity comes from move ordering and from
//! searching unlikely moves less deeply, not from leaving them out.
//!
//! Why: measured against Stockfish 11 on the game positions (2026-12-07,
//! `git show cc9485d:docs/experiments.md`), the candidate tree plays like Stockfish 11 at a quarter of our
//! node budget, and doesn't improve with depth; Stockfish 11 at our budget loses 36-45% less.
//!
//! Two passes:
//! 1. The decision: iterative deepening within a node budget (`AB_NODES`), principal
//!    variation search with a transposition table, killer and history move ordering,
//!    null-move pruning, late-move reductions, reverse futility pruning and a check
//!    extension. Line ends use the candidate tree's quiescence (captures, stand-pat escapes,
//!    a quiet mate at the end), so the evaluation and its named terms are the same.
//! 2. The explanation: the generator's first `AB_EXPLAIN` (9) alternatives (and any book moves)
//!    are searched again with full windows, so each rejected move gets an exact score and a
//!    complete main line, which `explain` compares with the chosen move's.
//!
//! The opponent's threat (its best move after a pass) is found by this search too, with a
//! quarter of the budget; each explained move gets its score against that threat.
//!
//! Main lines are complete: principal-variation nodes take no transposition-table cutoffs
//! and no pruning, so a line ends in the position whose evaluation is its score.

use std::{cmp::Reverse, collections::HashMap};

use shakmaty::{CastlingMode, Chess, EnPassantMode, Move, Position, zobrist::Zobrist64};

use super::{
    Analysis, Cancelled, Draw, Ending, Extras, INF, Line, Options, Ply, QNode, RankedMove, Root,
    SearchStats, Searcher, Window, book_entry, conclude, describe_threat, displayed_win,
    find_threat, is_mate_score, never, permitted, root_candidates,
};
use crate::{
    candidates::Reason,
    game::{Game, pass, sort_moves},
    positional::Weights,
    tactics::{captures_or_queens, material_value, static_exchange_legal},
};

/// No check extensions past this ply (keeps perpetual-check lines finite).
const MAX_EXTENSION_PLY: i32 = 40;
/// The transposition table's most entries (about 0.5 GB): when it is full, a search drops the
/// earlier searches' entries, or its own when there are too few of those (a search without
/// a node limit), rather than growing without bound.
const MAX_TABLE_ENTRIES: usize = 1 << 23;
/// A kept table larger than this at the start of a search loses the entries the last search
/// didn't use (about 0.1 GB; dropping them takes a few hundredths of a second).
const KEPT_TABLE_ENTRIES: usize = 1 << 21;
/// Kept history scores are divided by this before the next search, so that its own soon
/// count more. The factor hardly matters (1, 2 and 8 reach the same depth).
const KEPT_HISTORY: i32 = 8;
/// The least an alternative is searched when the clock ended the decision.
const MIN_ALTERNATIVE_NODES: u64 = 1_000;
#[derive(Clone, Copy, PartialEq, Eq)]
enum Bound {
    Exact,
    Lower,
    Upper,
}

#[derive(Clone, Copy)]
struct Entry {
    depth: i32,
    score: i32,
    bound: Bound,
    /// The last search that stored or used the entry (`Memory::search`).
    search: u8,
    mv: Option<Move>,
}

/// What a search learns that the next one can use (`Extras::memory`): the transposition table
/// and the move-ordering scores. Keep it for one game, one evaluation and one set of switches:
/// the table's scores depend on them.
#[derive(Default)]
pub struct Memory {
    table: HashMap<Zobrist64, Entry>,
    /// Quiet-move history by side to move, from-square and to-square.
    history: Vec<i32>,
    /// `AB_COUNTER`: the quiet move that last refuted each previous move (by its piece and
    /// destination), and the history of each quiet move after each previous move.
    counters: Vec<Option<Move>>,
    continuation: Vec<i32>,
    /// The current search's number (wrapping).
    search: u8,
}

impl Memory {
    /// Prepares for the next search.
    fn begin(&mut self, options: &Options) {
        if self.table.len() > KEPT_TABLE_ENTRIES {
            self.keep_current();
        }
        self.search = self.search.wrapping_add(1);
        self.history.resize(2 * 64 * 64, 0);
        if options.ab_counter {
            self.counters.resize(PIECE_TO, None);
            self.continuation.resize(PIECE_TO * PIECE_TO, 0);
        }
        for score in self.history.iter_mut().chain(&mut self.continuation) {
            *score /= KEPT_HISTORY;
        }
    }

    /// Drops the entries the current search neither stored nor used.
    fn keep_current(&mut self) {
        let current = self.search;
        self.table.retain(|_, entry| entry.search == current);
    }

    /// The entry of a position, marked as used by the current search.
    fn probe(&mut self, key: Zobrist64) -> Option<Entry> {
        let current = self.search;
        self.table.get_mut(&key).map(|entry| {
            entry.search = current;
            *entry
        })
    }

    fn store(&mut self, key: Zobrist64, entry: Entry) {
        if self.table.len() >= MAX_TABLE_ENTRIES && !self.table.contains_key(&key) {
            self.keep_current();
            if self.table.len() > MAX_TABLE_ENTRIES / 2 {
                self.table.clear();
            }
        }
        self.table.insert(key, entry);
    }
}

struct AlphaBeta<'a> {
    searcher: Searcher<'a>,
    options: Options,
    memory: &'a mut Memory,
    killers: Vec<[Option<Move>; 2]>,
    /// The positions on the current line from the root (`None` after a null move: a
    /// repetition can't reach across it).
    path: Vec<Option<Zobrist64>>,
    /// The search stops once `searcher.nodes` reaches this.
    limit: u64,
    /// The decision also stops once this returns true (`Extras::time_up`).
    time_up: &'a dyn Fn() -> bool,
    out_of_nodes: bool,
    /// The best root line of an iteration so far (kept when the budget runs out mid-way).
    partial: Option<Line>,
    /// `AB_SINGULAR`: the move the next `search` call leaves out (taken on entry).
    excluded: Option<Move>,
    /// `AB_IMPROVING`: each ply's static evaluation on the current line (`None` in check or
    /// at the root).
    evals: Vec<Option<i32>>,
    stats: SearchStats,
}

fn key(position: &Chess) -> Zobrist64 {
    position.zobrist_hash(EnPassantMode::Legal)
}

/// Mate scores are stored relative to the node, not the root.
fn to_table(score: i32, ply: i32) -> i32 {
    match score {
        s if is_mate_score(s) && s > 0 => s + ply,
        s if is_mate_score(s) => s - ply,
        s => s,
    }
}

fn from_table(score: i32, ply: i32) -> i32 {
    match score {
        s if is_mate_score(s) && s > 0 => s - ply,
        s if is_mate_score(s) => s + ply,
        s => s,
    }
}

/// Plies a late quiet move is reduced by.
fn reduction(depth: i32, index: usize) -> i32 {
    (0.75 + f64::from(depth).ln() * (index as f64).ln() / 2.25) as i32
}

/// `AB_LMR_SF`: Stockfish 11's reduction table (about 0.6 x ln(depth) x ln(move number);
/// `AB_LMR_BASE` 0.5, `AB_LMR_DIV` 1.65).
fn reduction_sf(options: &Options, depth: i32, index: usize) -> i32 {
    (options.ab_lmr_base + f64::from(depth).ln() * (index as f64).ln() / options.ab_lmr_div) as i32
}

/// A move's piece and destination, for the counter-move and continuation tables.
fn piece_to(position: &Chess, mv: Move) -> usize {
    (position.turn() as usize * 6 + mv.role() as usize - 1) * 64 + mv.to().to_usize()
}

const PIECE_TO: usize = 12 * 64;

fn has_pieces(position: &Chess) -> bool {
    let board = position.board();
    (position.us() & !board.pawns() & !board.kings()).any()
}

impl<'a> AlphaBeta<'a> {
    fn new(searcher: Searcher<'a>, options: Options, memory: &'a mut Memory) -> Self {
        memory.begin(&options);
        Self {
            searcher,
            options,
            memory,
            killers: vec![[None; 2]; 256],
            path: Vec::new(),
            limit: u64::MAX,
            time_up: &never,
            out_of_nodes: false,
            partial: None,
            excluded: None,
            evals: vec![None; 256],
            stats: SearchStats::default(),
        }
    }

    fn history_index(position: &Chess, mv: Move) -> usize {
        let from = mv.from().expect("standard chess move").to_usize();
        (position.turn() as usize * 64 + from) * 64 + mv.to().to_usize()
    }

    /// `AB_IMPROVING`: is this static evaluation at or above the one two plies earlier (four
    /// when that one was in check)? True when neither is known; false in check.
    fn improving(&self, ply: i32, stand: Option<i32>) -> bool {
        let Some(now) = stand else {
            return false;
        };
        let earlier = |back: i32| (ply >= back).then(|| self.evals[(ply - back) as usize]).flatten();
        earlier(2).or_else(|| earlier(4)).is_none_or(|before| now >= before)
    }

    fn is_killer(&self, ply: i32, mv: Move) -> bool {
        self.killers[ply as usize].contains(&Some(mv))
    }

    fn repeats(&self, key: Zobrist64, halfmoves: u32) -> bool {
        self.path
            .iter()
            .rev()
            .take(halfmoves as usize)
            .map_while(|entry| *entry)
            .any(|earlier| earlier == key)
    }

    fn order_key(
        &self,
        position: &Chess,
        mv: Move,
        best: Option<Move>,
        ply: i32,
        generated: &[Move],
        prev: Option<usize>,
    ) -> i32 {
        if Some(mv) == best {
            return 3_000_000;
        }
        if captures_or_queens(mv) {
            let gain = if mv.is_capture() {
                static_exchange_legal(position, mv)
            } else {
                0
            };
            let victim =
                mv.capture().map_or(0, material_value) + mv.promotion().map_or(0, material_value);
            return if gain >= 0 {
                2_000_000 + 10 * victim - material_value(mv.role()) / 10
            } else {
                -2_000_000 + victim
            };
        }
        let killers = &self.killers[ply as usize];
        if killers[0] == Some(mv) {
            return 1_500_000;
        }
        if killers[1] == Some(mv) {
            return 1_400_000;
        }
        if let Some(index) = generated.iter().position(|&candidate| candidate == mv) {
            return 1_200_000 - 1_000 * index as i32;
        }
        let history = self.memory.history[Self::history_index(position, mv)];
        let Some(prev) = prev.filter(|_| self.options.ab_counter) else {
            return history.clamp(-1_000_000, 1_000_000);
        };
        if self.memory.counters[prev] == Some(mv) {
            return 1_300_000;
        }
        let follow = self.memory.continuation[prev * PIECE_TO + piece_to(position, mv)];
        history.saturating_add(follow).clamp(-1_000_000, 1_000_000)
    }

    fn reward(
        &mut self,
        position: &Chess,
        ply: i32,
        depth: i32,
        mv: Move,
        tried: &[Move],
        prev: Option<usize>,
    ) {
        let killers = &mut self.killers[ply as usize];
        if killers[0] != Some(mv) {
            killers[1] = killers[0];
            killers[0] = Some(mv);
        }
        // Saturating: an hours-long search must not wrap a score round to the other end.
        let bonus = depth * depth;
        let add = |score: &mut i32, change: i32| *score = score.saturating_add(change);
        add(&mut self.memory.history[Self::history_index(position, mv)], bonus);
        for &other in tried {
            add(&mut self.memory.history[Self::history_index(position, other)], -bonus);
        }
        if let Some(prev) = prev.filter(|_| self.options.ab_counter) {
            self.memory.counters[prev] = Some(mv);
            add(&mut self.memory.continuation[prev * PIECE_TO + piece_to(position, mv)], bonus);
            for &other in tried {
                let index = prev * PIECE_TO + piece_to(position, other);
                add(&mut self.memory.continuation[index], -bonus);
            }
        }
    }

    /// Negamax with alpha-beta from the side to move; `pv`: a principal-variation node
    /// (full window, no cutoffs from the table, no pruning).
    fn search(
        &mut self,
        position: &Chess,
        depth: i32,
        ply: i32,
        mut window: Window,
        pv: bool,
        cut: bool,
        passed: bool,
        prev: Option<usize>,
    ) -> Result<Line, Cancelled> {
        // A singular-extension search: every move but this one, nothing stored in the table.
        let excluded = self.excluded.take();
        let legal = position.legal_moves();
        if let Some(terminal) = self.searcher.terminal(position, &legal, ply, passed) {
            self.searcher.nodes += 1;
            return Ok(terminal);
        }
        let key = key(position);
        if self.repeats(key, position.halfmoves()) {
            self.searcher.nodes += 1;
            return Ok(Line::leaf(0, Ending::Draw(Draw::Repetition)));
        }
        let in_check = position.is_check();
        let depth = if in_check && ply < MAX_EXTENSION_PLY {
            depth + 1
        } else {
            depth
        };
        if depth <= 0 {
            let node = QNode {
                ply,
                depth: 0,
                escapes: true,
                passed,
            };
            return self.searcher.quiescence_with(position, legal, window, node);
        }
        self.searcher.check_cancelled()?;
        self.searcher.nodes += 1;
        if self.searcher.nodes >= self.limit || (self.time_up)() {
            self.out_of_nodes = true;
            return Err(Cancelled);
        }
        self.stats.interior += 1;

        let entry = self.memory.probe(key);
        self.stats.table_probes += 1;
        self.stats.table_hits += u64::from(entry.is_some());
        if let Some(entry) = entry
            && !pv
            && excluded.is_none()
            && entry.depth >= depth
        {
            let score = from_table(entry.score, ply);
            let cutoff = match entry.bound {
                Bound::Exact => true,
                Bound::Lower => score >= window.beta,
                Bound::Upper => score <= window.alpha,
            };
            if cutoff {
                self.stats.table_cutoffs += 1;
                return Ok(Line::leaf(score, Ending::Evaluation));
            }
        }

        let quiet_node = !pv && !in_check && !is_mate_score(window.beta);
        let stand = (!in_check && (quiet_node || self.options.ab_improving))
            .then(|| self.searcher.evaluate(position).score);
        let static_eval = stand.filter(|_| quiet_node);
        let (improving, not_improving) = if self.options.ab_improving {
            self.evals[ply as usize] = stand;
            let improving = self.improving(ply, stand);
            self.stats.not_improving += u64::from(stand.is_some() && !improving);
            (improving, !improving)
        } else {
            (false, false)
        };
        if let Some(stand) = static_eval {
            let margin = (f64::from(self.options.ab_rfp_margin * (depth - i32::from(improving)))
                * self.options.ab_margin_scale) as i32;
            if self.options.ab_rfp
                && depth <= i32::from(self.options.ab_rfp_depth)
                && stand - margin >= window.beta
            {
                self.stats.futility_cutoffs += 1;
                return Ok(Line::leaf(stand, Ending::Evaluation));
            }
            let margin = (f64::from(self.options.ab_razor_margin * depth)
                * self.options.ab_margin_scale) as i32;
            if self.options.ab_razor
                && depth <= i32::from(self.options.ab_razor_depth)
                && stand + margin <= window.alpha
            {
                self.stats.razor_tries += 1;
                let node = QNode {
                    ply,
                    depth: 0,
                    escapes: true,
                    passed,
                };
                let line = self.searcher.quiescence_with(position, legal.clone(), window, node)?;
                if line.score <= window.alpha {
                    self.stats.razor_cutoffs += 1;
                    return Ok(line);
                }
            }
            let null_min_depth = if self.options.ab_null_sf { 2 } else { 3 };
            if self.options.ab_null
                && excluded.is_none()
                && depth >= null_min_depth
                && stand >= window.beta
                && self.path.last().is_some_and(Option::is_some)
                && has_pieces(position)
                && let Some(after) = pass(position)
            {
                let base = self.options.ab_null_base + depth / self.options.ab_null_div;
                let r = if self.options.ab_null_sf {
                    base + ((stand - window.beta) / self.options.ab_null_step).min(3)
                } else {
                    base
                };
                self.stats.null_tries += 1;
                self.path.push(Some(key));
                self.path.push(None);
                let null_window = Window {
                    alpha: -window.beta,
                    beta: -window.beta + 1,
                };
                let line = self.search(
                    &after,
                    depth - 1 - r,
                    ply + 1,
                    null_window,
                    false,
                    !cut,
                    true,
                    None,
                );
                self.path.truncate(self.path.len() - 2);
                let score = -line?.score;
                if score >= window.beta {
                    self.stats.null_cutoffs += 1;
                    let score = if is_mate_score(score) {
                        window.beta
                    } else {
                        score
                    };
                    return Ok(Line::leaf(score, Ending::Evaluation));
                }
            }
            if self.options.ab_probcut
                && depth >= i32::from(self.options.ab_probcut_depth)
                && let Some(score) =
                    self.probcut(position, &legal, depth, ply, window, stand, cut, passed, excluded)?
            {
                return Ok(Line::leaf(score, Ending::Evaluation));
            }
        }

        let generated: Vec<Move> = if ply < i32::from(self.options.ab_gen_plies) {
            self.searcher
                .candidates(position)
                .iter()
                .map(|candidate| candidate.mv)
                .collect()
        } else {
            Vec::new()
        };
        let best_move = entry.and_then(|entry| entry.mv);
        let depth = if self.options.ab_iir && best_move.is_none() && depth >= 4 {
            self.stats.iir += 1;
            depth - 1
        } else {
            depth
        };
        let mut moves: Vec<(i32, Move)> = legal
            .iter()
            .map(|&mv| {
                let order = self.order_key(position, mv, best_move, ply, &generated, prev);
                (order, mv)
            })
            .collect();
        moves.sort_by_key(|&(order, _)| Reverse(order));
        if excluded.is_some() {
            moves.retain(|&(_, mv)| Some(mv) != excluded);
        }

        // Singular extension: is the table's move much better than every other?
        let mut extended = None;
        if self.options.ab_singular
            && excluded.is_none()
            && ply < MAX_EXTENSION_PLY
            && depth >= i32::from(self.options.ab_se_depth)
            && let Some(entry) = entry
            && let Some(tt_move) = entry.mv
            && matches!(entry.bound, Bound::Lower | Bound::Exact)
            && entry.depth >= depth - 3
            && !is_mate_score(entry.score)
            && moves.first().is_some_and(|&(_, mv)| mv == tt_move)
        {
            let margin = (f64::from(self.options.ab_se_margin * depth)
                * self.options.ab_margin_scale) as i32;
            let singular_beta = from_table(entry.score, ply) - margin;
            self.stats.singular_tries += 1;
            self.excluded = Some(tt_move);
            let line = self.search(
                position,
                (depth - 1) / 2,
                ply,
                Window {
                    alpha: singular_beta - 1,
                    beta: singular_beta,
                },
                false,
                cut,
                passed,
                prev,
            )?;
            if line.score < singular_beta {
                self.stats.singular_extensions += 1;
                extended = Some(tt_move);
            } else if !pv && singular_beta >= window.beta {
                self.stats.multicuts += 1;
                return Ok(Line::leaf(singular_beta, Ending::Evaluation));
            }
        }

        self.path.push(Some(key));
        let (alpha, beta) = (window.alpha, window.beta);
        let mut best: Option<(Line, Move)> = None;
        let mut tried = Vec::new();
        for (index, &(_, mv)) in moves.iter().enumerate() {
            let quiet = !mv.is_capture() && !mv.is_promotion();
            // Near the leaves, off the main line, once a move has a score that isn't a
            // mate against us: skip moves that can't matter.
            let prunable = index > 0
                && depth <= i32::from(self.options.ab_prune_depth)
                && best
                    .as_ref()
                    .is_some_and(|(line, _)| !(is_mate_score(line.score) && line.score < 0));
            if let Some(stand) = static_eval.filter(|_| prunable) {
                if self.options.ab_see
                    && mv.is_capture()
                    && !mv.is_promotion()
                    && static_exchange_legal(position, mv) < -self.options.ab_see_slope * depth
                {
                    self.stats.see_pruned += 1;
                    continue;
                }
                if quiet && !self.is_killer(ply, mv) {
                    let mut next = position.clone();
                    next.play_unchecked(mv);
                    if !next.is_check() {
                        let count = (self.options.ab_lmp_base + depth * depth).max(0)
                            / (1 + i32::from(not_improving));
                        if self.options.ab_lmp && index >= count as usize {
                            self.stats.move_count_pruned += 1;
                            continue;
                        }
                        let margin = self.options.ab_fut_base + self.options.ab_fut_slope * depth;
                        if self.options.ab_futility
                            && depth <= i32::from(self.options.ab_fut_depth)
                            && stand + (f64::from(margin) * self.options.ab_margin_scale) as i32
                                <= window.alpha
                        {
                            self.stats.futility_pruned += 1;
                            continue;
                        }
                    }
                }
            }
            let mut next = position.clone();
            next.play_unchecked(mv);
            let follow = Some(piece_to(position, mv));
            let child_depth = depth - 1 + i32::from(Some(mv) == extended);
            let line = if index == 0 {
                self.search(
                    &next,
                    child_depth,
                    ply + 1,
                    window.reversed(),
                    pv,
                    !pv && !cut,
                    passed,
                    follow,
                )?
            } else {
                let mut r = 0;
                let first_reduced = if self.options.ab_lmr_sf && !pv { 1 } else { 3 };
                if self.options.ab_lmr
                    && depth >= i32::from(self.options.ab_lmr_min_depth)
                    && index >= first_reduced
                    && quiet
                    && !in_check
                    && !next.is_check()
                    && !self.is_killer(ply, mv)
                {
                    let table = if self.options.ab_lmr_sf {
                        reduction_sf(&self.options, depth, index)
                    } else {
                        reduction(depth, index)
                    };
                    let history = if self.options.ab_lmr_history > 0 {
                        let mut h = self.memory.history[Self::history_index(position, mv)];
                        if let Some(prev) = prev.filter(|_| self.options.ab_counter) {
                            h = h.saturating_add(
                                self.memory.continuation[prev * PIECE_TO + piece_to(position, mv)],
                            );
                        }
                        (h / self.options.ab_lmr_history).clamp(-2, 2)
                    } else {
                        0
                    };
                    let more = i32::from(not_improving)
                        + if cut { self.options.ab_cut_reduction } else { 0 }
                        + i32::from(
                            self.options.ab_lmr_tt_capture
                                && best_move.is_some_and(|tt| tt.is_capture()),
                        );
                    r = (table - i32::from(pv) - history + more).clamp(0, (depth - 2).max(0));
                }
                let zero = Window {
                    alpha: -window.alpha - 1,
                    beta: -window.alpha,
                };
                self.stats.reduced += u64::from(r > 0);
                // Stockfish's scheme: a reduced zero-window child is expected to fail high
                // (an expected cut node), a full-depth one alternates.
                let mut line = self.search(
                    &next,
                    child_depth - r,
                    ply + 1,
                    zero,
                    false,
                    r > 0 || !cut,
                    passed,
                    follow,
                )?;
                if r > 0 && -line.score > window.alpha {
                    self.stats.reduced_researched += 1;
                    line =
                        self.search(&next, child_depth, ply + 1, zero, false, !cut, passed, follow)?;
                }
                if pv && -line.score > window.alpha && -line.score < window.beta {
                    self.stats.pv_researches += 1;
                    line = self.search(
                        &next,
                        child_depth,
                        ply + 1,
                        window.reversed(),
                        true,
                        false,
                        passed,
                        follow,
                    )?;
                }
                line
            };
            let score = -line.score;
            if best.as_ref().is_none_or(|(best, _)| score > best.score) {
                best = Some((line.with_parent(Ply::Move(mv)), mv));
            }
            window.alpha = window.alpha.max(score);
            if window.alpha >= window.beta {
                self.stats.cutoffs += 1;
                self.stats.cutoffs_first += u64::from(index == 0);
                self.stats.cutoff_index_sum += index as u64;
                if quiet {
                    self.reward(position, ply, depth, mv, &tried, prev);
                }
                break;
            }
            if quiet {
                tried.push(mv);
            }
        }
        self.path.pop();
        let Some((line, mv)) = best else {
            // A singular-extension search with no other move: it fails low.
            debug_assert!(excluded.is_some());
            return Ok(Line::leaf(alpha, Ending::Evaluation));
        };
        self.stats.all_nodes += u64::from(line.score <= alpha);
        let bound = if line.score >= beta {
            Bound::Lower
        } else if line.score > alpha {
            Bound::Exact
        } else {
            Bound::Upper
        };
        if excluded.is_none() {
            let entry = Entry {
                depth,
                score: to_table(line.score, ply),
                bound,
                search: self.memory.search,
                mv: Some(mv),
            };
            self.memory.store(key, entry);
        }
        Ok(line)
    }

    /// ProbCut: a good capture that still beats beta by a margin when searched shallower
    /// (a capture search first, then `depth - ab_probcut_depth + 1` plies) cuts the node.
    /// The score to return, if one does.
    #[allow(clippy::too_many_arguments)]
    fn probcut(
        &mut self,
        position: &Chess,
        legal: &shakmaty::MoveList,
        depth: i32,
        ply: i32,
        window: Window,
        stand: i32,
        cut: bool,
        passed: bool,
        excluded: Option<Move>,
    ) -> Result<Option<i32>, Cancelled> {
        let raised = window.beta
            + (f64::from(self.options.ab_probcut_margin) * self.options.ab_margin_scale) as i32;
        if is_mate_score(raised) {
            return Ok(None);
        }
        let threshold = raised - stand;
        let mut captures: Vec<(i32, Move)> = legal
            .iter()
            .filter(|&&mv| mv.is_capture() && Some(mv) != excluded)
            .filter(|&&mv| static_exchange_legal(position, mv) >= threshold)
            .map(|&mv| {
                let victim = mv.capture().map_or(0, material_value);
                (10 * victim - material_value(mv.role()) / 10, mv)
            })
            .collect();
        captures.sort_by_key(|&(order, _)| Reverse(order));
        let key = key(position);
        let zero = Window {
            alpha: -raised,
            beta: -raised + 1,
        };
        let shallow = depth - i32::from(self.options.ab_probcut_depth) + 1;
        for &(_, mv) in captures.iter().take(3) {
            self.stats.probcut_tries += 1;
            let mut next = position.clone();
            next.play_unchecked(mv);
            let follow = Some(piece_to(position, mv));
            self.path.push(Some(key));
            let mut line = self.search(&next, 0, ply + 1, zero, false, !cut, passed, follow);
            if line.as_ref().is_ok_and(|line| -line.score >= raised) {
                line = self.search(&next, shallow, ply + 1, zero, false, !cut, passed, follow);
            }
            self.path.pop();
            let score = -line?.score;
            if score >= raised {
                self.stats.probcut_cutoffs += 1;
                return Ok(Some(if is_mate_score(score) { raised } else { score }));
            }
        }
        Ok(None)
    }

    /// One iteration over the root moves (best first; the new best moves to the front)
    /// within `window`: a score at or below its alpha is an upper bound, at or above its beta
    /// a lower bound (the iteration stops there).
    fn root(
        &mut self,
        position: &Chess,
        depth: i32,
        moves: &mut [Move],
        mut window: Window,
    ) -> Result<Line, Cancelled> {
        self.path.clear();
        let (alpha, beta) = (window.alpha, window.beta);
        let mut best: Option<(Line, usize)> = None;
        for index in 0..moves.len() {
            let mv = moves[index];
            let mut next = position.clone();
            next.play_unchecked(mv);
            self.path.clear();
            self.path.push(Some(key(position)));
            let follow = Some(piece_to(position, mv));
            let line = if index == 0 {
                self.search(&next, depth - 1, 1, window.reversed(), true, false, false, follow)?
            } else {
                let zero = Window {
                    alpha: -window.alpha - 1,
                    beta: -window.alpha,
                };
                let line = self.search(&next, depth - 1, 1, zero, false, true, false, follow)?;
                if -line.score > window.alpha {
                    self.stats.pv_researches += 1;
                    self.search(&next, depth - 1, 1, window.reversed(), true, false, false, follow)?
                } else {
                    line
                }
            };
            let score = -line.score;
            if best.as_ref().is_none_or(|(best, _)| score > best.score) {
                let line = line.with_parent(Ply::Move(mv));
                // If the budget runs out, an exact score is a decision, and so is a fail high:
                // its lower bound beats every exact score of this iteration, so the
                // aspiration re-search that follows must not fall back to an earlier move.
                if score > alpha {
                    self.partial = Some(line.clone());
                }
                best = Some((line, index));
                window.alpha = window.alpha.max(score);
            }
            if window.alpha >= beta {
                break;
            }
        }
        let (line, index) = best.expect("root moves");
        moves[..=index].rotate_right(1);
        Ok(line)
    }

    /// One iteration, first within an aspiration window around `previous` (the last
    /// iteration's score), widened until the score falls inside it.
    fn root_aspirated(
        &mut self,
        position: &Chess,
        depth: i32,
        moves: &mut [Move],
        previous: Option<i32>,
    ) -> Result<Line, Cancelled> {
        let full = Window {
            alpha: -INF,
            beta: INF,
        };
        let half = self.options.ab_aspiration;
        let Some(previous) =
            previous.filter(|&score| half > 0 && depth >= 4 && !is_mate_score(score))
        else {
            return self.root(position, depth, moves, full);
        };
        let mut delta = half;
        let mut window = Window {
            alpha: previous - delta,
            beta: previous + delta,
        };
        loop {
            let line = self.root(position, depth, moves, window)?;
            // After four failures the window opens fully on that side.
            let open = |delta: i32| delta > 8 * half;
            if line.score <= window.alpha {
                self.stats.aspiration_fails += 1;
                delta *= 2;
                window.alpha = if open(delta) {
                    -INF
                } else {
                    line.score - delta
                };
            } else if line.score >= window.beta {
                self.stats.aspiration_fails += 1;
                delta *= 2;
                window.beta = if open(delta) { INF } else { line.score + delta };
            } else {
                return Ok(line);
            }
            if window.alpha == -INF && window.beta == INF {
                return self.root(position, depth, moves, full);
            }
        }
    }

    /// The score for the side to move at the root after `mv` and then the opponent's
    /// threat `threat` (a move found after a pass at the root), searched to `depth`; `None`
    /// when the threat is no longer legal after `mv`.
    fn versus_threat(
        &mut self,
        position: &Chess,
        mv: Move,
        threat: Move,
        depth: i32,
        budget: u64,
    ) -> Result<Option<i32>, Cancelled> {
        let mut next = position.clone();
        next.play_unchecked(mv);
        let Ok(threat) = threat.to_uci(CastlingMode::Standard).to_move(&next) else {
            return Ok(None);
        };
        let mut after = next.clone();
        after.play_unchecked(threat);
        self.limit = self.searcher.nodes.saturating_add(budget);
        self.out_of_nodes = false;
        let mut result = None;
        for d in 1..=depth {
            self.path.clear();
            self.path.push(Some(key(position)));
            self.path.push(Some(key(&next)));
            let window = Window {
                alpha: -INF,
                beta: INF,
            };
            let follow = Some(piece_to(&next, threat));
            match self.search(&after, d - 1, 2, window, true, false, false, follow) {
                Ok(line) => result = Some(line.score),
                Err(Cancelled) if self.out_of_nodes => break,
                Err(cancelled) => return Err(cancelled),
            }
        }
        Ok(result)
    }

    /// One root move searched alone with a full window, iterating up to `depth`; the
    /// deepest completed line (the explanation pass).
    fn single(
        &mut self,
        position: &Chess,
        mv: Move,
        depth: i32,
        budget: u64,
    ) -> Result<Option<(Line, i32)>, Cancelled> {
        let mut next = position.clone();
        next.play_unchecked(mv);
        self.limit = self.searcher.nodes.saturating_add(budget);
        self.out_of_nodes = false;
        let mut result = None;
        for d in 1..=depth {
            self.path.clear();
            self.path.push(Some(key(position)));
            let window = Window {
                alpha: -INF,
                beta: INF,
            };
            let follow = Some(piece_to(position, mv));
            match self.search(&next, d - 1, 1, window, true, false, false, follow) {
                Ok(line) => result = Some((line.with_parent(Ply::Move(mv)), d)),
                Err(Cancelled) if self.out_of_nodes => break,
                Err(cancelled) => return Err(cancelled),
            }
        }
        Ok(result)
    }
}

fn row(position: &Chess, roots: &[Root], mv: Move, mut line: Line, scale: f64) -> RankedMove {
    line.reversed_pv.reverse();
    let index = roots.iter().position(|root| root.mv == mv);
    RankedMove {
        mv,
        san: crate::notation::san(position, mv),
        reasons: index.map_or_else(|| vec![Reason::Searched], |i| roots[i].reasons.clone()),
        candidate_index: index.unwrap_or(roots.len()),
        score: line.score,
        win: displayed_win(line.score, scale),
        pv: line.reversed_pv,
        ending: line.ending,
        vs_threat: None,
    }
}

pub(super) fn analyze(
    game: &Game,
    weights: &Weights,
    options: Options,
    extras: Extras<'_>,
) -> Result<Analysis, Cancelled> {
    let Extras {
        book,
        root_moves,
        cancelled,
        time_up,
        mut on_depth,
        memory,
    } = extras;
    let mut fresh = Memory::default();
    let memory = memory.filter(|_| options.ab_keep).unwrap_or(&mut fresh);
    let cancelled = cancelled.unwrap_or(&never);
    let position = game.position();
    let game_over = game.is_game_over();
    let scale = options.evaluation.scale(weights);
    let book_position = book_entry(book.as_ref(), position, root_moves, game_over);
    let roots = if game_over {
        Vec::new()
    } else {
        root_candidates(
            position,
            weights,
            &options,
            root_moves,
            book_position.as_ref(),
        )
    };
    let mut moves: Vec<Move> = roots.iter().map(|root| root.mv).collect();
    if !game_over {
        for mv in sort_moves(position, position.legal_moves()) {
            if permitted(root_moves, mv) && !moves.contains(&mv) {
                moves.push(mv);
            }
        }
    }

    let searcher = Searcher::new(game, weights, options, cancelled);
    let mut search = AlphaBeta::new(searcher, options, memory);
    search.searcher.check_cancelled()?;
    let mut threat = if options.threat && !game_over {
        find_threat(game, weights, options, cancelled)?
    } else {
        None
    };
    let budget = if options.ab_nodes == 0 {
        u64::MAX
    } else {
        options.ab_nodes as u64
    };
    search.limit = budget;
    let mut best_by_depth = Vec::new();
    let mut completed = 0u8;
    let mut decision: Option<Line> = None;
    // The depth the decision's line comes from: the last completed iteration, or the next
    // one when a move of the unfinished iteration is played.
    let mut decision_depth = 0u8;
    if !moves.is_empty() {
        for depth in 1..=options.ab_depth.max(1) {
            search.partial = None;
            let previous = decision.as_ref().map(|line| line.score);
            match search.root_aspirated(position, i32::from(depth), &mut moves, previous) {
                Ok(line) => {
                    completed = depth;
                    decision_depth = depth;
                    // From here there is a searched move to play.
                    search.time_up = time_up.unwrap_or(&never);
                    search.stats.iteration_nodes.push(search.searcher.nodes);
                    best_by_depth.push((depth, Some(moves[0])));
                    if let Some(on_depth) = &mut on_depth {
                        on_depth(
                            depth,
                            &[row(position, &roots, moves[0], line.clone(), scale)],
                        );
                    }
                    let decided = is_mate_score(line.score);
                    decision = Some(line);
                    if decided || moves.len() == 1 {
                        break;
                    }
                }
                Err(Cancelled) if search.out_of_nodes => {
                    // The budget ran out mid-iteration: a fully searched better move counts.
                    if let Some(line) = search.partial.take() {
                        // A different move from the unfinished iteration: the decision
                        // changed, which the stability check must see.
                        let mv = match line.reversed_pv.last() {
                            Some(Ply::Move(mv)) => Some(*mv),
                            _ => None,
                        };
                        if mv.is_some() && best_by_depth.last().is_some_and(|&(_, best)| best != mv)
                        {
                            best_by_depth.push((depth, mv));
                        }
                        decision = Some(line);
                        decision_depth = depth;
                    }
                    break;
                }
                Err(cancelled) => return Err(cancelled),
            }
        }
    }

    // The explanation pass has its own node budgets.
    search.time_up = &never;
    let mut stats = std::mem::take(&mut search.stats);
    stats.decision_nodes = search.searcher.nodes;
    stats.quiescence = search.searcher.qnodes;
    stats.quiescence_entries = search.searcher.qentries;
    stats.escape_moves = search.searcher.escape_moves;
    stats.mate_probes = search.searcher.mate_probes;
    stats.delta_pruned = search.searcher.delta_pruned;
    stats.evaluations = search.searcher.evaluations.get();
    stats.leaves = search.searcher.leaves.take();
    let mut ranked = Vec::new();
    if let Some(line) = decision {
        let best = match line.reversed_pv.last() {
            Some(Ply::Move(mv)) => *mv,
            _ => moves[0],
        };
        // The alternatives are searched to the decision's depth, so that their scores
        // compare with its score.
        let explain_depth = i32::from(decision_depth.max(1));
        // Each row, and whether it was searched to that depth.
        let mut rows = vec![(row(position, &roots, best, line, scale), true)];
        let mut alternatives: Vec<Move> = roots
            .iter()
            .map(|root| root.mv)
            .filter(|&mv| mv != best)
            .take(options.ab_explain)
            .collect();
        for root in &roots {
            let book_move = root
                .reasons
                .iter()
                .any(|reason| matches!(reason, Reason::Book { .. }));
            if book_move && root.mv != best && !alternatives.contains(&root.mv) {
                alternatives.push(root.mv);
            }
        }
        // Each alternative may use the decision's node budget. When the clock ended the
        // decision there is none: the alternatives (play mode's book moves) then share as
        // many nodes as the decision took.
        let each = if time_up.is_some() {
            (stats.decision_nodes / alternatives.len().max(1) as u64).max(MIN_ALTERNATIVE_NODES)
        } else {
            budget
        };
        for mv in alternatives {
            if let Some((line, depth)) = search.single(position, mv, explain_depth, each)? {
                rows.push((row(position, &roots, mv, line, scale), depth == explain_depth));
            }
        }
        // Best score first among the rows searched to the decision's depth; an alternative
        // its budget left shallower comes after them, since its score doesn't compare.
        // Stable: the decision stays first on a tie.
        rows.sort_by_key(|(row, full)| (Reverse(*full), Reverse(row.score)));
        ranked = rows.into_iter().map(|(row, _)| row).collect();
        if let Some(threat) = &threat {
            // Every row against the threat at one depth, a ply short of the last completed
            // iteration.
            let depth = (i32::from(completed) - 1).max(1);
            for row in &mut ranked {
                row.vs_threat = search
                    .versus_threat(position, row.mv, threat.mv, depth, budget / 4)?
                    .map(|score| displayed_win(score, scale));
            }
        }
    }
    if let Some(threat) = &mut threat
        && !ranked.is_empty()
    {
        describe_threat(threat, &mut ranked, options.threat_min);
    }

    let (stable, classification, verdict, book_result) = conclude(
        position,
        game_over,
        &options,
        &mut ranked,
        &best_by_depth,
        book_position,
        book,
    );
    Ok(Analysis {
        depth: completed,
        evaluation: options.evaluation,
        nodes: search.searcher.nodes,
        ranked,
        best_by_depth,
        stable,
        classification,
        verdict,
        threat,
        book: book_result,
        stats,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn memory_drops_what_the_last_search_did_not_use() {
        let entry = |memory: &Memory| Entry {
            depth: 1,
            score: 0,
            bound: Bound::Exact,
            search: memory.search,
            mv: None,
        };
        let options = Options::default().play_mode();
        let mut memory = Memory::default();
        memory.begin(&options);
        for key in 0..3 {
            memory.store(Zobrist64(key), entry(&memory));
        }
        memory.history[0] = 80;
        memory.begin(&options);
        assert_eq!(memory.history[0], 80 / KEPT_HISTORY);
        assert!(memory.probe(Zobrist64(1)).is_some());
        memory.store(Zobrist64(3), entry(&memory));
        memory.keep_current();
        let mut kept: Vec<u64> = memory.table.keys().map(|key| key.0).collect();
        kept.sort_unstable();
        assert_eq!(kept, [1, 3]);
    }
}
