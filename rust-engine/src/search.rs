use std::{
    borrow::Cow,
    cmp::Reverse,
    collections::{HashMap, HashSet},
    fmt,
    rc::Rc,
};

use serde::{Deserialize, Serialize};
use shakmaty::{
    Bitboard, CastlingMode, Chess, Color, EnPassantMode, Move, MoveList, Position, Role, Square,
    attacks, san::SanPlus, uci::UciMove, zobrist::Zobrist64,
};

use crate::{
    book::{BookOptions, BookPosition},
    candidates::{Reason, Settings, generate_with},
    game::{
        FIFTY_MOVE_PLIES, Game, SEVENTY_FIVE_MOVE_PLIES, can_claim_fifty_moves, ordered_moves,
        pass, sort_moves,
    },
    notation::san,
    positional::{TERM_COUNT, Term, Weights, material},
    tactics::{
        MATE, captures_or_queens, gives_check, material_value, recapture_gain,
        static_exchange_legal, trapped,
    },
};

mod alphabeta;
pub use alphabeta::Memory;

pub const DEFAULT_DEPTH: u8 = 4;
pub const EXTENSIONS: u8 = 4;
const INF: i32 = 10 * MATE;
const MATE_PROOF_NODES: u32 = 4096;
/// Delta pruning: a capture is skipped when the stand-pat plus the captured piece plus
/// this can't reach alpha.
const DELTA_MARGIN: i32 = 200;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Evaluation {
    Material,
    Positional,
    #[default]
    Plans,
}

impl Evaluation {
    fn positional_weights(self, weights: &Weights) -> Option<&Weights> {
        (self != Self::Material).then_some(weights)
    }

    pub fn scale(self, weights: &Weights) -> f64 {
        self.positional_weights(weights)
            .map_or(1.0, |weights| weights.scale)
    }

    fn score(self, position: &Chess, weights: &Weights) -> i32 {
        match self.positional_weights(weights) {
            Some(weights) => weights.evaluate(position),
            None => material(position, position.turn()) - material(position, !position.turn()),
        }
    }
}

/// Search settings. Most can be changed at run time by name with [`Options::set`], for A/B
/// runs (`--set NAME=VALUE` in the benchmarks); the names are listed in `SWITCHES`.
#[derive(Clone, Copy, Debug)]
pub struct Options {
    pub depth: u8,
    pub root_width: usize,
    pub reply_width: usize,
    pub extensions: u8,
    pub evaluation: Evaluation,
    pub iterative: bool,
    pub threat: bool,
    pub fallback_all: bool,
    /// A piece en prise at a line's end must escape or is counted as lost.
    pub stand_pat_escapes: bool,
    /// A quiet mate for the side to move at a line's end scores as mate.
    pub leaf_mate: bool,
    /// ... also after a stand-pat escape.
    pub leaf_mate_escapes: bool,
    /// Search every check at the root, not only the top `root_width`.
    pub root_all_checks: bool,
    /// ... and at every full-generation ply, not only the top `reply_width`.
    pub all_checks_full: bool,
    /// A check uses an extension.
    pub extend_checks: bool,
    /// A move threatening mate uses an extension.
    pub extend_threats: bool,
    /// A position played earlier in the game is a draw.
    pub repetition_draw: bool,
    pub qsearch_max: u8,
    /// Depth of the threat search (the opponent's best move after a pass).
    pub threat_depth: u8,
    /// Win% for a threat to count as real (and for a move to stop it).
    pub threat_min: f64,
    /// Win% gaps for "several equal moves" and "only move".
    pub equal_gap: f64,
    pub only_move_gap: f64,
    /// Book moves within this many win% of the search's best are played.
    pub book_max_loss: f64,
    /// The generator judges a quiet move's safety relative to what already hangs
    /// ([`Settings::relative_safety`]).
    pub relative_safety: bool,
    /// Choose the move with a conventional alpha-beta search over every legal move
    /// ([`alphabeta`]) instead of the candidate tree; explanations come from a second pass
    /// that re-searches the generator's top alternatives with full windows.
    pub alphabeta: bool,
    /// Alpha-beta: node budget of the decision search (0 = none; then `ab_depth` stops it).
    pub ab_nodes: usize,
    /// Alpha-beta: deepest iteration.
    pub ab_depth: u8,
    /// Alpha-beta: alternatives re-searched for the explanation (the generator's first ones;
    /// 9 = the tree's root width less the chosen move).
    pub ab_explain: usize,
    /// Alpha-beta: null-move pruning, late-move reductions, reverse futility pruning.
    pub ab_null: bool,
    pub ab_lmr: bool,
    pub ab_rfp: bool,
    /// Alpha-beta, near the leaves (off the main line): skip quiet non-checking moves that
    /// can't reach alpha (futility), late quiet moves (move count), captures that lose
    /// material by static exchange. Move count (late-move pruning) is on since 2026-12-07
    /// (set C z +3.1, A + B z +1.76, decided by the user); the other two are on in play
    /// mode only ([`Options::play_mode`]).
    pub ab_futility: bool,
    pub ab_lmp: bool,
    pub ab_see: bool,
    /// Alpha-beta: a factor on the (reverse) futility margins (our centipawns are about
    /// twice Stockfish's: EVAL_SCALE 0.5).
    pub ab_margin_scale: f64,
    /// Training data for the evaluation fit: record the FEN of about one in this many
    /// positions the decision search evaluates (chosen by Zobrist hash, so the sample is
    /// deterministic), returned in `stats.leaves`. 0: off.
    pub leaf_sample: usize,
    /// Quiescence: skip a capture that can't reach alpha even if the captured piece is
    /// won (delta pruning).
    pub qs_delta: bool,
    /// Alpha-beta: order quiet moves also by a counter-move table and a continuation
    /// history (the previous move's piece and destination).
    pub ab_counter: bool,
    /// Quiescence: a piece en prise escapes only to squares where it isn't lost by static
    /// exchange.
    pub qs_safe_escapes: bool,
    /// Quiescence: at a line's end with a piece en prise, search the captures before the
    /// escape moves, and the escapes to safe squares first (same values, fewer nodes).
    pub qs_order: bool,
    /// Alpha-beta: order quiet moves by the candidate generator in the first N plies.
    pub ab_gen_plies: u8,
    /// Alpha-beta: late-move reductions as in Stockfish 11: from the second move at
    /// non-PV nodes (the fourth at PV nodes, as before), ln(depth) x ln(index) / 1.65.
    pub ab_lmr_sf: bool,
    /// Alpha-beta: reverse futility pruning up to this depth.
    pub ab_rfp_depth: u8,
    /// Alpha-beta: null move from depth 2, reduced by a further ply per 370 cp (Stockfish
    /// 11's 185 in our centipawns) the static evaluation is above beta, at most 3.
    pub ab_null_sf: bool,
    /// Alpha-beta's tunable constants (centipawns, plies, move counts). Reverse futility:
    /// skip a node whose static evaluation is `ab_rfp_margin` per ply above beta.
    pub ab_rfp_margin: i32,
    /// Futility pruning up to `ab_fut_depth`: a quiet move is skipped when the static
    /// evaluation plus `ab_fut_base + ab_fut_slope x depth` can't reach alpha.
    pub ab_fut_base: i32,
    pub ab_fut_slope: i32,
    pub ab_fut_depth: u8,
    /// Move-count, futility and SEE pruning apply up to this depth.
    pub ab_prune_depth: u8,
    /// Move-count pruning: quiet moves after `ab_lmp_base + depth²` are skipped.
    pub ab_lmp_base: i32,
    /// SEE pruning: captures losing more than `ab_see_slope x depth` are skipped.
    pub ab_see_slope: i32,
    /// `AB_LMR_SF`'s reductions: `ab_lmr_base + ln(depth) x ln(index) / ab_lmr_div`, from
    /// `ab_lmr_min_depth`.
    pub ab_lmr_base: f64,
    pub ab_lmr_div: f64,
    pub ab_lmr_min_depth: u8,
    /// Null move: reduced by `ab_null_base + depth / ab_null_div` (and with `AB_NULL_SF` a
    /// ply per `ab_null_step` above beta, at most 3).
    pub ab_null_base: i32,
    pub ab_null_div: i32,
    pub ab_null_step: i32,
    /// Aspiration windows: from depth 4 each iteration first searches this half-width
    /// around the previous score (doubled on each failure); 0 = off (a full window).
    pub ab_aspiration: i32,
    /// Internal iterative reduction: a node at depth 4+ without a best move from the
    /// transposition table is searched a ply shallower.
    pub ab_iir: bool,
    /// History in the reductions: a late quiet move is reduced `history / ab_lmr_history`
    /// plies less (at most 2 either way); 0 = off.
    pub ab_lmr_history: i32,
    /// ProbCut: at a non-PV node of depth `ab_probcut_depth`+ (not in check), up to three
    /// captures whose static exchange reaches `ab_probcut_margin` above beta are searched
    /// `ab_probcut_depth - 1` plies shallower (after a capture search agrees) against that
    /// raised beta; one that holds cuts the node.
    pub ab_probcut: bool,
    pub ab_probcut_margin: i32,
    pub ab_probcut_depth: u8,
    /// Use `Extras::memory`, when the caller has one: the search starts from what the game's
    /// earlier searches learned. Its result then depends on them. Off in both modes: it searches
    /// deeper, but didn't play clearly better (docs/status.md, 2026-12-28).
    pub ab_keep: bool,
    /// Singular extensions: from depth `ab_se_depth`, when the table's move has a lower bound
    /// searched at least depth - 3, the other moves are searched at half depth against that
    /// score less `ab_se_margin` per ply. If none reaches it, the table's move is extended a
    /// ply; if that reduced bound is itself at or above beta, a non-PV node returns it
    /// (multicut).
    pub ab_singular: bool,
    pub ab_se_margin: i32,
    pub ab_se_depth: u8,
    /// Improving: whether the static evaluation is above the one two plies earlier (the
    /// same side to move; four plies earlier when that one was in check; true when neither
    /// is known). When not improving, late quiet moves are reduced a ply more and move-count
    /// pruning starts at half the count; when improving, reverse futility's margin is a ply
    /// smaller (`ab_rfp_margin x (depth - 1)`).
    pub ab_improving: bool,
    /// Razoring: at a non-PV node of depth up to `ab_razor_depth`, not in check, whose
    /// static evaluation is `ab_razor_margin` per ply below alpha, a capture search that
    /// stays at or below alpha ends the node with its score.
    pub ab_razor: bool,
    pub ab_razor_margin: i32,
    pub ab_razor_depth: u8,
    /// Expected cut nodes (a zero-window child expected to fail high, as in Stockfish's
    /// cutNode): late quiet moves there are reduced this many plies more; 0 = off.
    pub ab_cut_reduction: i32,
    /// Late quiet moves are reduced a ply more when the table's move is a capture.
    pub ab_lmr_tt_capture: bool,
    /// A factor on each evaluation term's weight (`TERM_<key>=factor`, for weight tuning by
    /// search results); 1 = as fitted.
    pub term_scales: [f64; TERM_COUNT],
}

impl Default for Options {
    fn default() -> Self {
        Self {
            depth: DEFAULT_DEPTH,
            root_width: 10,
            reply_width: 5,
            extensions: EXTENSIONS,
            evaluation: Evaluation::default(),
            iterative: true,
            threat: true,
            fallback_all: false,
            stand_pat_escapes: true,
            leaf_mate: true,
            leaf_mate_escapes: true,
            root_all_checks: true,
            all_checks_full: true,
            extend_checks: true,
            extend_threats: true,
            repetition_draw: true,
            qsearch_max: 8,
            threat_depth: 2,
            threat_min: 5.0,
            equal_gap: 5.0,
            only_move_gap: 20.0,
            book_max_loss: 10.0,
            relative_safety: true,
            alphabeta: true,
            ab_nodes: 50_000,
            ab_depth: 64,
            ab_explain: 9,
            ab_null: true,
            ab_lmr: true,
            ab_rfp: true,
            ab_futility: false,
            ab_lmp: true,
            ab_see: false,
            ab_margin_scale: 1.0,
            leaf_sample: 0,
            qs_delta: false,
            ab_counter: false,
            qs_safe_escapes: false,
            qs_order: false,
            ab_gen_plies: 0,
            ab_lmr_sf: false,
            ab_rfp_depth: 3,
            ab_null_sf: false,
            ab_rfp_margin: 120,
            ab_fut_base: 100,
            ab_fut_slope: 150,
            ab_fut_depth: 2,
            ab_prune_depth: 3,
            ab_lmp_base: 5,
            ab_see_slope: 100,
            ab_lmr_base: 0.5,
            ab_lmr_div: 1.65,
            ab_lmr_min_depth: 3,
            ab_null_base: 3,
            ab_null_div: 4,
            ab_null_step: 370,
            ab_aspiration: 0,
            ab_iir: false,
            ab_lmr_history: 0,
            ab_probcut: false,
            ab_probcut_margin: 100,
            ab_probcut_depth: 5,
            ab_keep: false,
            ab_singular: false,
            ab_se_margin: 2,
            ab_se_depth: 6,
            ab_improving: false,
            ab_razor: false,
            ab_razor_margin: 200,
            ab_razor_depth: 2,
            ab_cut_reduction: 0,
            ab_lmr_tt_capture: false,
            term_scales: [1.0; TERM_COUNT],
        }
    }
}

/// Defines the run-time switches: each name with the field it sets and how its JSON value
/// is read. `SWITCHES`, [`Options::set`] and [`Options::switches`] all come from this one
/// list, so they can't disagree.
macro_rules! switches {
    ($($name:literal => $field:ident: $read:ident,)*) => {
        /// Names of the switches [`Options::set`] accepts.
        pub const SWITCHES: &[&str] = &[$($name),*];

        impl Options {
            /// Sets the switch `name` (e.g. "LEAF_MATE") to `value`; `TERM_<key>` scales
            /// one evaluation term's weight.
            pub fn set(&mut self, name: &str, value: &serde_json::Value) -> Result<(), String> {
                if let Some(key) = name.strip_prefix("TERM_") {
                    let term = Term::from_key(key).ok_or_else(|| format!("{name}: no term {key}"))?;
                    self.term_scales[term as usize] = read::number(value)
                        .ok_or_else(|| format!("{name}: unsupported value {value}"))?;
                    return Ok(());
                }
                match name {
                    $($name => {
                        self.$field = read::$read(value)
                            .ok_or_else(|| format!("{name}: unsupported value {value}"))?;
                    })*
                    _ => {
                        return Err(format!(
                            "{name}: not a switch (known: {})",
                            SWITCHES.join(", ")
                        ));
                    }
                }
                Ok(())
            }

            /// Every switch's current value by name (the inverse of [`Options::set`]).
            pub fn switches(&self) -> serde_json::Map<String, serde_json::Value> {
                serde_json::Map::from_iter([
                    $(($name.to_owned(), serde_json::json!(self.$field)),)*
                ])
            }
        }
    };
}

switches! {
    "DEFAULT_DEPTH" => depth: small,
    "ROOT_WIDTH" => root_width: width,
    "REPLY_WIDTH" => reply_width: width,
    "EXTENSIONS" => extensions: small,
    "DEFAULT_EVAL" => evaluation: evaluation,
    "THREAT_SEARCH" => threat: flag,
    "STAND_PAT_ESCAPES" => stand_pat_escapes: flag,
    "LEAF_MATE" => leaf_mate: flag,
    "LEAF_MATE_ESCAPES" => leaf_mate_escapes: flag,
    "ROOT_ALL_CHECKS" => root_all_checks: flag,
    "ALL_CHECKS_FULL" => all_checks_full: flag,
    "EXTEND_CHECKS" => extend_checks: flag,
    "EXTEND_THREATS" => extend_threats: flag,
    "REPETITION_DRAW" => repetition_draw: flag,
    "QSEARCH_MAX" => qsearch_max: small,
    "THREAT_DEPTH" => threat_depth: small,
    "THREAT_MIN" => threat_min: number,
    "EQUAL_GAP" => equal_gap: number,
    "ONLY_MOVE_GAP" => only_move_gap: number,
    "BOOK_MAX_LOSS" => book_max_loss: number,
    "RELATIVE_SAFETY" => relative_safety: flag,
    "ALPHABETA" => alphabeta: flag,
    "AB_NODES" => ab_nodes: width,
    "AB_DEPTH" => ab_depth: small,
    "AB_EXPLAIN" => ab_explain: width,
    "AB_NULL" => ab_null: flag,
    "AB_LMR" => ab_lmr: flag,
    "AB_RFP" => ab_rfp: flag,
    "AB_FUTILITY" => ab_futility: flag,
    "AB_LMP" => ab_lmp: flag,
    "AB_SEE" => ab_see: flag,
    "AB_MARGIN_SCALE" => ab_margin_scale: number,
    "LEAF_SAMPLE" => leaf_sample: width,
    "QS_DELTA" => qs_delta: flag,
    "AB_COUNTER" => ab_counter: flag,
    "QS_SAFE_ESCAPES" => qs_safe_escapes: flag,
    "QS_ORDER" => qs_order: flag,
    "AB_GEN_PLIES" => ab_gen_plies: small,
    "AB_LMR_SF" => ab_lmr_sf: flag,
    "AB_RFP_DEPTH" => ab_rfp_depth: small,
    "AB_NULL_SF" => ab_null_sf: flag,
    "AB_RFP_MARGIN" => ab_rfp_margin: int,
    "AB_FUT_BASE" => ab_fut_base: int,
    "AB_FUT_SLOPE" => ab_fut_slope: int,
    "AB_FUT_DEPTH" => ab_fut_depth: small,
    "AB_PRUNE_DEPTH" => ab_prune_depth: small,
    "AB_LMP_BASE" => ab_lmp_base: int,
    "AB_SEE_SLOPE" => ab_see_slope: int,
    "AB_LMR_BASE" => ab_lmr_base: number,
    "AB_LMR_DIV" => ab_lmr_div: number,
    "AB_LMR_MIN_DEPTH" => ab_lmr_min_depth: small,
    "AB_NULL_BASE" => ab_null_base: int,
    "AB_NULL_DIV" => ab_null_div: positive,
    "AB_NULL_STEP" => ab_null_step: positive,
    "AB_ASPIRATION" => ab_aspiration: int,
    "AB_IIR" => ab_iir: flag,
    "AB_LMR_HISTORY" => ab_lmr_history: int,
    "AB_PROBCUT" => ab_probcut: flag,
    "AB_PROBCUT_MARGIN" => ab_probcut_margin: int,
    "AB_PROBCUT_DEPTH" => ab_probcut_depth: small,
    "AB_KEEP" => ab_keep: flag,
    "AB_SINGULAR" => ab_singular: flag,
    "AB_SE_MARGIN" => ab_se_margin: int,
    "AB_SE_DEPTH" => ab_se_depth: small,
    "AB_IMPROVING" => ab_improving: flag,
    "AB_RAZOR" => ab_razor: flag,
    "AB_RAZOR_MARGIN" => ab_razor_margin: int,
    "AB_RAZOR_DEPTH" => ab_razor_depth: small,
    "AB_CUT_REDUCTION" => ab_cut_reduction: int,
    "AB_LMR_TT_CAPTURE" => ab_lmr_tt_capture: flag,
}

/// Readers for switch values: `None` for a value of the wrong type or out of range.
mod read {
    use serde::Deserialize;
    use serde_json::Value;

    use super::Evaluation;

    pub fn flag(value: &Value) -> Option<bool> {
        value.as_bool()
    }

    pub fn small(value: &Value) -> Option<u8> {
        value.as_u64().and_then(|n| u8::try_from(n).ok())
    }

    pub fn int(value: &Value) -> Option<i32> {
        value.as_i64().and_then(|n| i32::try_from(n).ok())
    }

    /// A divisor: an integer of at least 1.
    pub fn positive(value: &Value) -> Option<i32> {
        int(value).filter(|&n| n >= 1)
    }

    pub fn width(value: &Value) -> Option<usize> {
        value.as_u64().and_then(|n| usize::try_from(n).ok())
    }

    pub fn number(value: &Value) -> Option<f64> {
        value.as_f64()
    }

    pub fn evaluation(value: &Value) -> Option<Evaluation> {
        Evaluation::deserialize(value).ok()
    }
}

impl Options {
    /// These settings in play mode: the UCI engine with `Explain` off, and `PLAY_MODE=True`
    /// in the benchmarks. The whole time goes to the decision (no threat search, no explained
    /// alternatives), and the search prunes more: a plain capture search at the line ends,
    /// Stockfish 11's reductions, SEE and futility pruning (together, at 144k nodes, set D
    /// z +3.4 and set E z +2.8, 2026-12-12). Explained mode keeps the stand-pat escapes, so
    /// that no line it shows ends with a piece silently left en prise; the two modes can
    /// therefore choose different moves (decided by the user, 2026-12-12).
    ///
    /// Since 2026-12-16 also counter-move history, aspiration windows (±30), delta pruning in
    /// the capture search, and search constants tuned by SPSA in self-play (together +61 Elo
    /// in self-play at equal time; at 141,450 nodes set D paired t +3.4, set G t +2.5).
    pub fn play_mode(self) -> Self {
        Self {
            threat: false,
            ab_explain: 0,
            stand_pat_escapes: false,
            ab_lmr_sf: true,
            ab_see: true,
            ab_futility: true,
            ab_counter: true,
            ab_aspiration: 30,
            qs_delta: true,
            ab_rfp_margin: 108,
            ab_fut_base: 94,
            ab_fut_slope: 146,
            ab_see_slope: 99,
            ab_lmr_base: 0.5581,
            ab_lmr_div: 1.5868,
            ab_null_base: 2,
            // ProbCut kept on 2026-12-21 on games: +29 Elo against Stockfish 11 at fixed
            // nodes, paired over 1,000 games (set F alone didn't confirm it).
            ab_probcut: true,
            ab_probcut_margin: 30,
            ..self
        }
    }

    /// Sets several switches by name. `PLAY_MODE` (true: [`Options::play_mode`]) comes first
    /// whatever the order, so the other switches can change single settings of play mode.
    pub fn set_all(
        &mut self,
        switches: &serde_json::Map<String, serde_json::Value>,
    ) -> Result<(), String> {
        if let Some(value) = switches.get("PLAY_MODE") {
            let play =
                read::flag(value).ok_or_else(|| format!("PLAY_MODE: unsupported value {value}"))?;
            if play {
                *self = self.play_mode();
            }
        }
        for (name, value) in switches.iter().filter(|(name, _)| *name != "PLAY_MODE") {
            self.set(name, value)?;
        }
        Ok(())
    }

    fn extends(&self, after: &Chess, mate_threat: bool) -> bool {
        (self.extend_checks && after.is_check()) || (self.extend_threats && mate_threat)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ply {
    Move(Move),
    Pass,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Draw {
    Repetition,
    Stalemate,
    InsufficientMaterial,
    FiftyMoves,
    SeventyFiveMoves,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ending {
    Evaluation,
    SurrenderedPiece(i32),
    Mate,
    /// The searched candidates end in mate, but not every legal defense was shown to lose.
    UnprovenMate,
    Draw(Draw),
}

#[derive(Clone, Debug)]
struct Line {
    score: i32,
    reversed_pv: Vec<Ply>,
    ending: Ending,
    /// Set by the node right after a root move: the score (for the side to move there) of
    /// playing the threat found at the root, when it was searched.
    threat_reply: Option<i32>,
}

impl Line {
    fn leaf(score: i32, ending: Ending) -> Self {
        Self {
            score,
            reversed_pv: Vec::new(),
            ending,
            threat_reply: None,
        }
    }

    fn with_parent(mut self, ply: Ply) -> Self {
        self.score = -self.score;
        self.reversed_pv.push(ply);
        self
    }
}

#[derive(Debug)]
pub struct RankedMove {
    pub mv: Move,
    pub san: String,
    pub reasons: Vec<Reason>,
    pub candidate_index: usize,
    pub score: i32,
    pub win: f64,
    pub pv: Vec<Ply>,
    pub ending: Ending,
    pub vs_threat: Option<f64>,
}

impl RankedMove {
    /// Returns SAN for this line, or `None` if it cannot be played from `root`.
    pub fn pv_san(&self, root: &Chess) -> Option<Vec<String>> {
        replay_pv(&self.pv, root.clone()).map(|(_, san)| san)
    }
}

#[derive(Debug)]
pub struct Threat {
    pub mv: Move,
    pub san: String,
    pub pv: Vec<Ply>,
    pub win: f64,
    pub reasons: Vec<Reason>,
    pub size: Option<f64>,
    pub real: bool,
    pub stopped_by: Vec<Move>,
    pub allowed_by: Vec<Move>,
}

impl Threat {
    /// Returns SAN for the threat after a legal pass from `root`.
    pub fn pv_san(&self, root: &Chess) -> Option<Vec<String>> {
        replay_pv(&self.pv, pass(root)?).map(|(_, san)| san)
    }
}

pub(crate) fn replay_pv(pv: &[Ply], mut position: Chess) -> Option<(Chess, Vec<String>)> {
    let mut san = Vec::with_capacity(pv.len());
    for &ply in pv {
        san.push(match ply {
            Ply::Pass => {
                position = pass(&position)?;
                "(quiet)".to_owned()
            }
            Ply::Move(mv) if position.is_legal(mv) => {
                SanPlus::from_move_and_play_unchecked(&mut position, mv).to_string()
            }
            Ply::Move(_) => return None,
        });
    }
    Some((position, san))
}

#[derive(Debug)]
pub struct Analysis {
    pub depth: u8,
    pub evaluation: Evaluation,
    pub nodes: u64,
    pub ranked: Vec<RankedMove>,
    pub best_by_depth: Vec<(u8, Option<Move>)>,
    pub stable: bool,
    pub classification: Classification,
    pub verdict: String,
    pub threat: Option<Threat>,
    pub book: Option<BookResult>,
    /// Where the decision search's nodes went (alpha-beta only; zero for the tree).
    pub stats: SearchStats,
}

/// Counters for the alpha-beta decision search (not the explanation pass), to study its
/// efficiency: interior vs quiescence nodes, cutoff quality, pruning.
#[derive(Debug, Default, Clone, Serialize)]
pub struct SearchStats {
    /// Nodes when each completed iteration ended (cumulative).
    pub iteration_nodes: Vec<u64>,
    pub decision_nodes: u64,
    /// Interior alpha-beta nodes (past the table and the budget check).
    pub interior: u64,
    /// Quiescence nodes, and of those the line ends entered from the main search.
    pub quiescence: u64,
    pub quiescence_entries: u64,
    /// Quiet moves searched for a piece en prise at a line's end (stand-pat escapes).
    pub escape_moves: u64,
    /// Checking moves played to look for a quiet mate at a line's end (not nodes).
    pub mate_probes: u64,
    /// Captures skipped in quiescence by delta pruning.
    pub delta_pruned: u64,
    pub evaluations: u64,
    /// `LEAF_SAMPLE`: FENs of a sample of the evaluated positions.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub leaves: Vec<String>,
    pub table_probes: u64,
    pub table_hits: u64,
    pub table_cutoffs: u64,
    pub futility_cutoffs: u64,
    /// Moves skipped near the leaves: futility, move count, losing captures.
    pub futility_pruned: u64,
    /// Internal iterative reductions, and aspiration windows that failed.
    pub iir: u64,
    pub aspiration_fails: u64,
    pub move_count_pruned: u64,
    pub see_pruned: u64,
    pub null_tries: u64,
    pub null_cutoffs: u64,
    pub reduced: u64,
    pub reduced_researched: u64,
    /// Zero-window searches that failed high and were searched again with a full window.
    pub pv_researches: u64,
    /// Beta cutoffs, those on the first move tried, and the sum of the cutoff moves' indexes.
    pub cutoffs: u64,
    pub cutoffs_first: u64,
    pub cutoff_index_sum: u64,
    /// Interior nodes that searched every move without a cutoff (all-nodes).
    pub all_nodes: u64,
    /// ProbCut captures tried and the cutoffs they gave.
    pub probcut_tries: u64,
    pub probcut_cutoffs: u64,
    /// Singular-extension searches, the extensions they gave, and multicut returns.
    pub singular_tries: u64,
    pub singular_extensions: u64,
    pub multicuts: u64,
    /// Razoring's capture searches and the nodes they ended.
    pub razor_tries: u64,
    pub razor_cutoffs: u64,
    /// Interior nodes (not in check) whose static evaluation is not improving.
    pub not_improving: u64,
}

#[derive(Debug)]
pub struct BookResult {
    pub position: BookPosition,
    pub chosen: Option<Move>,
    pub rejected: Vec<(Move, f64)>,
}

#[derive(Debug)]
pub struct Classification {
    pub kind: MoveKind,
    /// The win% gap between the best and the second move.
    pub gap: Option<f64>,
    pub second_label: Option<SecondLabel>,
}

/// What kind of decision the position is, by the gap to the second-best move.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MoveKind {
    NoCandidates,
    OnlyCandidate,
    SeveralEqualMoves,
    BestOfSeveralGoodMoves,
    OnlyMove,
}

impl MoveKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::NoCandidates => "no candidates",
            Self::OnlyCandidate => "only candidate",
            Self::SeveralEqualMoves => "several equal moves",
            Self::BestOfSeveralGoodMoves => "best of several good moves",
            Self::OnlyMove => "only move",
        }
    }
}

impl fmt::Display for MoveKind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// The second-best move, judged by how much win% it gives up.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SecondLabel {
    Fine,
    Inaccurate,
    Mistake,
    Losing,
}

/// Win% the second move may give up and still be "fine" (Lichess's inaccuracy threshold).
const FINE_GAP: f64 = 10.0;

impl SecondLabel {
    fn from_gap(gap: f64) -> Self {
        if gap < FINE_GAP {
            Self::Fine
        } else if gap < 20.0 {
            Self::Inaccurate
        } else if gap < 30.0 {
            Self::Mistake
        } else {
            Self::Losing
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Fine => "fine",
            Self::Inaccurate => "inaccurate",
            Self::Mistake => "mistake",
            Self::Losing => "losing",
        }
    }
}

impl fmt::Display for SecondLabel {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

pub fn win_probability(cp: i32, scale: f64) -> f64 {
    if is_mate_score(cp) {
        return if cp > 0 { 100.0 } else { 0.0 };
    }
    50.0 + 50.0 * (2.0 / (1.0 + (-0.00368208 * scale * f64::from(cp)).exp()) - 1.0)
}

pub fn is_mate_score(score: i32) -> bool {
    score.unsigned_abs() >= (MATE - 1000) as u32
}

/// The score of a mate the candidates found but that failed the check against every legal
/// defense: just below the mate range, decisive, with shorter mates still ahead of longer ones.
fn unproven_mate(score: i32) -> i32 {
    debug_assert!(is_mate_score(score));
    score.signum() * (score.abs() - UNPROVEN_MATE_OFFSET)
}

const UNPROVEN_MATE_OFFSET: i32 = 1001;

/// [`mate_in`] for a score from [`unproven_mate`]; `None` for any other score.
pub fn unproven_mate_in(score: i32) -> Option<i32> {
    let mate = score.signum() * (score.abs() + UNPROVEN_MATE_OFFSET);
    (!is_mate_score(score) && is_mate_score(mate) && mate.abs() < MATE)
        .then(|| mate_in(mate))
        .flatten()
}

/// Moves to mate for a mate score: positive when the side to move mates, negative when it
/// gets mated; `None` for any other score.
pub fn mate_in(score: i32) -> Option<i32> {
    is_mate_score(score).then(|| score.signum() * ((MATE - score.abs() + 1) / 2))
}

fn round_win(value: f64) -> f64 {
    // Decimal formatting rounds the exact binary value (half-way cases follow the binary
    // value, not the decimal one); the baselines were made with this rounding.
    format!("{value:.1}")
        .parse()
        .expect("finite win percentage")
}

fn displayed_win(score: i32, scale: f64) -> f64 {
    let win = round_win(win_probability(score, scale));
    if is_mate_score(score) {
        win
    } else {
        // Keep 0% and 100% for proven mates even in reports that round to whole percentages.
        win.clamp(0.6, 99.4)
    }
}

fn classify(rows: &[RankedMove], options: &Options) -> Classification {
    let (kind, gap, second_label) = match rows {
        [] => (MoveKind::NoCandidates, None, None),
        [_] => (MoveKind::OnlyCandidate, None, None),
        [best, second, ..] => {
            let gap = best.win - second.win;
            let kind = if gap < options.equal_gap {
                MoveKind::SeveralEqualMoves
            } else if gap < options.only_move_gap {
                MoveKind::BestOfSeveralGoodMoves
            } else {
                MoveKind::OnlyMove
            };
            (kind, Some(round_win(gap)), Some(SecondLabel::from_gap(gap)))
        }
    };
    Classification {
        kind,
        gap,
        second_label,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Cancelled;

/// The optional parts of a search (all off by default).
#[derive(Default)]
pub struct Extras<'a> {
    /// The opening book: book moves join the root candidates and are played when the
    /// search doesn't find them more than `book_max_loss` win% worse.
    pub book: Option<BookOptions<'a>>,
    /// Search only these legal root moves (UCI `searchmoves`); replies are unrestricted.
    pub root_moves: Option<&'a [Move]>,
    /// Checked at every node; the search stops with [`Cancelled`] once it returns true.
    pub cancelled: Option<&'a dyn Fn() -> bool>,
    /// Alpha-beta: checked at every node of the decision after depth 1; once it returns true the decision
    /// ends as if its node budget had run out (a better move already found in the unfinished
    /// iteration counts), unlike `cancelled`, which abandons the search.
    pub time_up: Option<&'a dyn Fn() -> bool>,
    /// Called with the ranked moves after each completed depth.
    pub on_depth: Option<&'a mut OnDepth<'a>>,
    /// Alpha-beta with `ab_keep`: what earlier searches of the same game learned, updated by
    /// this one (also when it is cancelled). Without it a search starts from nothing.
    pub memory: Option<&'a mut Memory>,
}

/// A callback with the depth just completed and the moves ranked at that depth.
pub type OnDepth<'a> = dyn FnMut(u8, &[RankedMove]) + 'a;

fn never() -> bool {
    false
}

impl Options {
    /// `base` with the term factors applied. The caller applies them once per request (the
    /// factors multiply) and passes the result to the search and the explanation alike.
    pub fn weights<'a>(&self, base: &'a Weights) -> Cow<'a, Weights> {
        if self.term_scales.iter().all(|&scale| scale == 1.0) {
            Cow::Borrowed(base)
        } else {
            Cow::Owned(base.scaled(&self.term_scales))
        }
    }

    /// The candidate generator's settings.
    pub fn generation(&self) -> Settings {
        Settings {
            relative_safety: self.relative_safety,
        }
    }
}

pub fn analyze(game: &Game, weights: &Weights, options: Options) -> Analysis {
    analyze_with(game, weights, options, Extras::default())
        .expect("a search without a cancellation check finishes")
}

pub fn analyze_with(
    game: &Game,
    weights: &Weights,
    options: Options,
    extras: Extras<'_>,
) -> Result<Analysis, Cancelled> {
    if options.alphabeta {
        return alphabeta::analyze(game, weights, options, extras);
    }
    let Extras {
        book,
        root_moves,
        cancelled,
        time_up: _,
        mut on_depth,
        memory: _,
    } = extras;
    let cancelled = cancelled.unwrap_or(&never);
    let depth = options.depth.max(1);
    let position = game.position();
    let mut search = Searcher::new(game, weights, options, cancelled);
    search.check_cancelled()?;
    let game_over = game.is_game_over();
    let mut threat = if options.threat && depth >= 2 && !game_over {
        find_threat(game, weights, options, cancelled)?
    } else {
        None
    };
    search.threat = threat
        .as_ref()
        .map(|threat| threat.mv.to_uci(CastlingMode::Standard));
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

    let first = if options.iterative {
        2 - depth % 2
    } else {
        depth
    };
    let mut ranked = Vec::new();
    let mut best_by_depth = Vec::new();
    for d in (first..=depth).step_by(2) {
        search.check_cancelled()?;
        ranked.clear();
        for (index, root) in roots.iter().enumerate() {
            let mut next = position.clone();
            next.play_unchecked(root.mv);
            let spent = u8::from(
                options.extensions > 0 && options.extends(&next, has_mate_threat(&root.reasons)),
            );
            let node = Node {
                depth: d - 1 + spent,
                ply: 1,
                extensions: options.extensions - spent,
                allow_pass: true,
                passed: false,
            };
            let mut line = search
                .root_line(&next, node)?
                .with_parent(Ply::Move(root.mv));
            if position.halfmoves() >= FIFTY_MOVE_PLIES - 1
                && !root.mv.is_zeroing()
                && line.score < 0
            {
                line =
                    Line::leaf(0, Ending::Draw(Draw::FiftyMoves)).with_parent(Ply::Move(root.mv));
            }
            line.reversed_pv.reverse();
            ranked.push(RankedMove {
                mv: root.mv,
                san: root.san.clone(),
                reasons: root.reasons.clone(),
                candidate_index: index,
                score: line.score,
                win: displayed_win(line.score, scale),
                pv: line.reversed_pv,
                ending: line.ending,
                vs_threat: line.threat_reply.map(|score| displayed_win(-score, scale)),
            });
        }
        ranked.sort_by_key(|row| Reverse(row.score));
        best_by_depth.push((d, ranked.first().map(|row| row.mv)));
        if let Some(on_depth) = &mut on_depth {
            on_depth(d, &ranked);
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
        depth,
        evaluation: options.evaluation,
        nodes: search.nodes,
        ranked,
        best_by_depth,
        stable,
        classification,
        verdict,
        threat,
        book: book_result,
        stats: SearchStats::default(),
    })
}

/// The book's entry for the position, restricted to the permitted root moves.
fn book_entry(
    book: Option<&BookOptions<'_>>,
    position: &Chess,
    root_moves: Option<&[Move]>,
    game_over: bool,
) -> Option<BookPosition> {
    book.filter(|_| !game_over).and_then(|book| {
        let mut entry = book.book.lookup(position)?;
        entry
            .moves
            .retain(|candidate| permitted(root_moves, candidate.mv));
        (!entry.moves.is_empty()).then_some(entry)
    })
}

/// The end of an analysis, shared by both searches: stability across depths, the
/// classification, the verdict and the book's choice (which may reorder `ranked`).
fn conclude(
    position: &Chess,
    game_over: bool,
    options: &Options,
    ranked: &mut [RankedMove],
    best_by_depth: &[(u8, Option<Move>)],
    book_position: Option<BookPosition>,
    book: Option<BookOptions<'_>>,
) -> (bool, Classification, String, Option<BookResult>) {
    let stable = best_by_depth.len() < 2
        || best_by_depth[best_by_depth.len() - 2].1 == best_by_depth[best_by_depth.len() - 1].1;
    let classification = classify(ranked, options);
    let gap = classification.gap.unwrap_or_default();
    let claim_draw = !game_over
        && position.halfmoves() >= FIFTY_MOVE_PLIES - 1
        && ranked.first().is_none_or(|row| row.score <= 0)
        && can_claim_fifty_moves(position, &position.legal_moves());
    let mut verdict = match &*ranked {
        _ if claim_draw => "claim a draw by the 50-move rule".to_owned(),
        [_, _, ..] if gap < options.equal_gap || (!stable && gap < FINE_GAP) => {
            "roughly equal".to_owned()
        }
        [best, ..] => format!("prefer {}", best.san),
        [] if position.halfmoves() >= SEVENTY_FIVE_MOVE_PLIES && !position.is_checkmate() => {
            "draw by the 75-move rule".to_owned()
        }
        [] => "no candidates".to_owned(),
    };
    let book_result = book_position.filter(|_| !claim_draw).map(|position| {
        let draw = book.and_then(|book| book.draw);
        apply_book(position, ranked, draw, options.book_max_loss)
    });
    if book_result
        .as_ref()
        .is_some_and(|result| result.chosen.is_some())
    {
        verdict = format!("book move {}", ranked[0].san);
    }
    (stable, classification, verdict, book_result)
}

/// A root move to search, with the reasons it was chosen.
struct Root {
    mv: Move,
    san: String,
    reasons: Vec<Reason>,
}

fn permitted(root_moves: Option<&[Move]>, mv: Move) -> bool {
    root_moves.is_none_or(|moves| moves.contains(&mv))
}

/// The root moves: the generator's first `root_width` (and every check, with
/// `root_all_checks`); every legal move when the root moves are restricted, or when nothing
/// was generated and `fallback_all` is set; then the opponent's pieces each move traps, and
/// the book moves.
fn root_candidates(
    position: &Chess,
    weights: &Weights,
    options: &Options,
    root_moves: Option<&[Move]>,
    book: Option<&BookPosition>,
) -> Vec<Root> {
    let mut roots: Vec<_> = generate_with(
        position,
        options.evaluation.positional_weights(weights),
        options.evaluation == Evaluation::Plans,
        options.generation(),
    )
    .into_iter()
    .enumerate()
    .filter(|(index, candidate)| {
        permitted(root_moves, candidate.mv)
            && (root_moves.is_some()
                || *index < options.root_width
                || (options.root_all_checks && is_check_reason(&candidate.reasons)))
    })
    .map(|(_, candidate)| Root {
        mv: candidate.mv,
        san: candidate.san,
        reasons: candidate.reasons,
    })
    .collect();
    if root_moves.is_some()
        || position.halfmoves() == SEVENTY_FIVE_MOVE_PLIES - 1
        || (roots.is_empty() && options.fallback_all)
    {
        for mv in ordered_moves(position) {
            if permitted(root_moves, mv) && !roots.iter().any(|root| root.mv == mv) {
                roots.push(Root {
                    mv,
                    san: san(position, mv),
                    reasons: vec![Reason::LegalFallback],
                });
            }
        }
    }
    let them = !position.turn();
    let existing: HashSet<_> = trapped(position, them)
        .into_iter()
        .map(|trap| trap.square)
        .collect();
    for root in &mut roots {
        let mut next = position.clone();
        next.play_unchecked(root.mv);
        root.reasons.extend(
            trapped(&next, them)
                .into_iter()
                .filter(|trap| !existing.contains(&trap.square))
                .map(|trap| Reason::Traps(trap.role, trap.square)),
        );
    }
    let Some(book) = book else {
        return roots;
    };
    for candidate in &book.moves {
        let reason = Reason::Book {
            share_thousandths: (candidate.share * 1000.0).round() as u16,
            games: book.games,
            score_thousandths: (candidate.score * 1000.0).round() as u16,
        };
        match roots.iter_mut().find(|root| root.mv == candidate.mv) {
            Some(root) => root.reasons.push(reason),
            None => roots.push(Root {
                mv: candidate.mv,
                san: candidate.san.clone(),
                reasons: vec![reason],
            }),
        }
    }
    roots
}

fn apply_book(
    position: BookPosition,
    ranked: &mut [RankedMove],
    draw: Option<&dyn Fn(u64) -> u64>,
    max_loss: f64,
) -> BookResult {
    // No searched move (the budget ran out within depth 1): nothing to choose by.
    let Some(best) = ranked.first().map(|row| row.win) else {
        return BookResult {
            position,
            chosen: None,
            rejected: Vec::new(),
        };
    };
    let mut accepted = Vec::new();
    let mut rejected = Vec::new();
    for candidate in &position.moves {
        // A book move the clock left no time to search is neither accepted nor rejected.
        let Some(row) = ranked.iter().find(|row| row.mv == candidate.mv) else {
            continue;
        };
        let loss = best - row.win;
        if loss <= max_loss {
            accepted.push((candidate.mv, candidate.games));
        } else {
            rejected.push((candidate.mv, round_win(loss)));
        }
    }
    let total = accepted.iter().map(|(_, games)| games).sum::<u64>();
    if total > 0
        && let Some(draw) = draw
    {
        // Book moves own consecutive ranges of tickets, by their games.
        let ticket = draw(total).min(total - 1);
        let index = accepted
            .iter()
            .scan(0, |sum, &(_, games)| {
                *sum += games;
                Some(*sum)
            })
            .position(|sum| ticket < sum)
            .expect("a ticket below the total");
        accepted[..=index].rotate_right(1);
    }
    let chosen = accepted.first().map(|&(mv, _)| mv);
    if chosen.is_some() {
        ranked.sort_by_key(|row| {
            accepted
                .iter()
                .position(|&(mv, _)| mv == row.mv)
                .unwrap_or(usize::MAX)
        });
    }
    BookResult {
        position,
        chosen,
        rejected,
    }
}

fn find_threat(
    game: &Game,
    weights: &Weights,
    parent: Options,
    cancelled: &dyn Fn() -> bool,
) -> Result<Option<Threat>, Cancelled> {
    let Some(passed) = game.after_pass() else {
        return Ok(None);
    };
    // The parent's switches, except the root settings find_threat leaves at their defaults.
    let defaults = Options::default();
    let options = Options {
        depth: parent.threat_depth,
        root_width: defaults.root_width,
        iterative: false,
        threat: false,
        fallback_all: defaults.fallback_all,
        // Alpha-beta: a quarter of the budget (of the default one when the parent has none,
        // as in an infinite search), no explanation pass.
        // At least one node: 0 would mean no limit.
        ab_nodes: (if parent.ab_nodes == 0 {
            defaults.ab_nodes
        } else {
            parent.ab_nodes
        } / 4)
            .max(1),
        ab_explain: 0,
        ..parent
    };
    let extras = Extras {
        cancelled: Some(cancelled),
        ..Extras::default()
    };
    let analysis = analyze_with(&passed, weights, options, extras)?;
    Ok(analysis.ranked.into_iter().next().map(|best| Threat {
        mv: best.mv,
        san: best.san,
        pv: best.pv,
        win: best.win,
        reasons: best.reasons,
        size: None,
        real: false,
        stopped_by: Vec::new(),
        allowed_by: Vec::new(),
    }))
}

fn describe_threat(threat: &mut Threat, rows: &mut [RankedMove], threat_min: f64) {
    let ours_if_passed = 100.0 - threat.win;
    let size = round_win(threat.win - (100.0 - rows[0].win));
    threat.size = Some(size);
    let allows = |row: &RankedMove| {
        row.vs_threat
            .is_some_and(|win| win < ours_if_passed + threat_min)
    };
    for row in rows.iter() {
        if allows(row) {
            threat.allowed_by.push(row.mv);
        } else {
            threat.stopped_by.push(row.mv);
        }
    }
    let pointed = threat.reasons.iter().any(|reason| {
        matches!(
            reason,
            Reason::Capture(..) | Reason::Check | Reason::Threatens { .. } | Reason::Mates
        )
    });
    threat.real = size >= threat_min
        || (pointed && !threat.allowed_by.is_empty() && !threat.stopped_by.is_empty());
    if threat.real {
        for row in rows {
            row.reasons.push(if allows(row) {
                Reason::AllowsThreat(threat.san.clone())
            } else {
                Reason::StopsThreat(threat.san.clone())
            });
        }
    }
}

fn is_check_reason(reasons: &[Reason]) -> bool {
    reasons
        .iter()
        .any(|reason| matches!(reason, Reason::Check | Reason::Mates))
}

fn has_mate_threat(reasons: &[Reason]) -> bool {
    reasons
        .iter()
        .any(|reason| matches!(reason, Reason::Threatens { mate: true, .. }))
}

#[derive(Clone, Copy)]
struct SearchMove {
    mv: Move,
    mate_threat: bool,
}

#[derive(Clone, Copy)]
struct Window {
    alpha: i32,
    beta: i32,
}

impl Window {
    fn reversed(self) -> Self {
        Self {
            alpha: -self.beta,
            beta: -self.alpha,
        }
    }
}

#[derive(Clone, Copy)]
struct Node {
    depth: u8,
    ply: i32,
    extensions: u8,
    allow_pass: bool,
    passed: bool,
}

#[derive(Clone, Copy)]
struct QNode {
    ply: i32,
    depth: u8,
    escapes: bool,
    passed: bool,
}

struct MateProof {
    attacker: Color,
    last_ply: i32,
    remaining_nodes: u32,
    path: Vec<Zobrist64>,
}

struct Searcher<'a> {
    game: &'a Game,
    weights: &'a Weights,
    options: Options,
    cancelled: &'a dyn Fn() -> bool,
    nodes: u64,
    /// Efficiency counters (alpha-beta's [`SearchStats`]).
    qnodes: u64,
    qentries: u64,
    escape_moves: u64,
    mate_probes: u64,
    delta_pruned: u64,
    evaluations: std::cell::Cell<u64>,
    /// `LEAF_SAMPLE`: the sampled evaluated positions (FEN).
    leaves: std::cell::RefCell<Vec<String>>,
    /// The threat found at the root, searched first right after each root move.
    threat: Option<UciMove>,
    cache: HashMap<Chess, Rc<[SearchMove]>>,
}

impl<'a> Searcher<'a> {
    fn new(
        game: &'a Game,
        weights: &'a Weights,
        options: Options,
        cancelled: &'a dyn Fn() -> bool,
    ) -> Self {
        Self {
            game,
            weights,
            options,
            cancelled,
            nodes: 0,
            qnodes: 0,
            qentries: 0,
            escape_moves: 0,
            mate_probes: 0,
            delta_pruned: 0,
            evaluations: std::cell::Cell::new(0),
            leaves: std::cell::RefCell::new(Vec::new()),
            threat: None,
            cache: HashMap::new(),
        }
    }

    fn check_cancelled(&self) -> Result<(), Cancelled> {
        if (self.cancelled)() {
            Err(Cancelled)
        } else {
            Ok(())
        }
    }

    fn evaluate(&self, position: &Chess) -> Line {
        self.evaluations.set(self.evaluations.get() + 1);
        let rate = self.options.leaf_sample as u64;
        if rate > 0 && position.zobrist_hash::<Zobrist64>(EnPassantMode::Legal).0 % rate == 0 {
            self.leaves.borrow_mut().push(
                shakmaty::fen::Fen::from_position(position, EnPassantMode::Legal).to_string(),
            );
        }
        Line::leaf(
            self.options.evaluation.score(position, self.weights),
            Ending::Evaluation,
        )
    }

    fn terminal(&self, position: &Chess, legal: &[Move], ply: i32, passed: bool) -> Option<Line> {
        if legal.is_empty() {
            return Some(if position.is_check() {
                Line::leaf(-(MATE - ply), Ending::Mate)
            } else {
                Line::leaf(0, Ending::Draw(Draw::Stalemate))
            });
        }
        if position.is_insufficient_material() {
            return Some(Line::leaf(0, Ending::Draw(Draw::InsufficientMaterial)));
        }
        if position.halfmoves() >= SEVENTY_FIVE_MOVE_PLIES {
            return Some(Line::leaf(0, Ending::Draw(Draw::SeventyFiveMoves)));
        }
        if !passed && self.options.repetition_draw && self.game.was_played_before_root(position) {
            return Some(Line::leaf(0, Ending::Draw(Draw::Repetition)));
        }
        None
    }

    fn root_line(&mut self, position: &Chess, node: Node) -> Result<Line, Cancelled> {
        let window = Window {
            alpha: -INF,
            beta: INF,
        };
        let mut line = self.negamax(position, window, node)?;
        if is_mate_score(line.score) && !line.reversed_pv.is_empty() {
            let hint: Vec<_> = line.reversed_pv.iter().rev().copied().collect();
            if let Some(mut verified) = self.confirm_mate(position, line.score, node.ply, &hint)? {
                verified.threat_reply = line.threat_reply;
                line = verified;
            } else {
                // The candidates found a mate, but some legal defense escapes it (or the proof
                // ran out of nodes). Keep the line, scored as decisive but not as mate.
                line.score = unproven_mate(line.score);
                line.ending = Ending::UnprovenMate;
            }
        }
        if let Some(score) = line.threat_reply.filter(|&score| is_mate_score(score))
            && let Some(mv) = self.threat.and_then(|uci| uci.to_move(position).ok())
        {
            let mut next = position.clone();
            next.play_unchecked(mv);
            line.threat_reply =
                Some(match self.confirm_mate(&next, -score, node.ply + 1, &[])? {
                    Some(proven) => -proven.score,
                    None => unproven_mate(score),
                });
        }
        Ok(line)
    }

    fn confirm_mate(
        &mut self,
        position: &Chess,
        score: i32,
        ply: i32,
        hint: &[Ply],
    ) -> Result<Option<Line>, Cancelled> {
        let attacker = if score > 0 {
            position.turn()
        } else {
            !position.turn()
        };
        let mut proof = MateProof {
            attacker,
            last_ply: MATE - score.abs(),
            remaining_nodes: MATE_PROOF_NODES,
            path: Vec::new(),
        };
        self.prove_mate(position, ply, hint, &mut proof)
    }

    /// The attacker needs one legal continuation. Every legal defense must still lose.
    /// A speculative pass may suggest a mate, but it cannot serve as proof.
    fn prove_mate(
        &mut self,
        position: &Chess,
        ply: i32,
        hint: &[Ply],
        proof: &mut MateProof,
    ) -> Result<Option<Line>, Cancelled> {
        self.check_cancelled()?;
        if proof.remaining_nodes == 0 {
            return Ok(None);
        }
        proof.remaining_nodes -= 1;
        self.nodes += 1;
        if ply == proof.last_ply && !position.is_check() {
            return Ok(None);
        }
        let mut legal = position.legal_moves();
        let attacking = position.turn() == proof.attacker;
        if let Some(terminal) = self.terminal(position, &legal, ply, false) {
            return Ok((!attacking && terminal.ending == Ending::Mate).then_some(terminal));
        }
        if ply >= proof.last_ply || (!attacking && can_claim_fifty_moves(position, &legal)) {
            return Ok(None);
        }
        let key = position.zobrist_hash(EnPassantMode::Legal);
        if proof.path.contains(&key)
            || (!self.options.repetition_draw
                && self
                    .game
                    .positions_backwards()
                    .take(position.halfmoves() as usize)
                    .filter(|&previous| previous == position)
                    .nth(1)
                    .is_some())
        {
            return Ok(None);
        }
        let preferred = match hint.first() {
            Some(Ply::Move(mv)) => Some(*mv),
            _ => None,
        };
        if attacking && proof.last_ply - ply > 1 {
            legal.sort_by_cached_key(|&mv| {
                let mut next = position.clone();
                next.play_unchecked(mv);
                (Some(mv) != preferred, !next.is_check())
            });
        } else if let Some(index) = legal.iter().position(|&mv| Some(mv) == preferred) {
            legal.swap(0, index);
        }
        let mut longest: Option<Line> = None;
        for mv in legal {
            let mut next = position.clone();
            next.play_unchecked(mv);
            let child_hint = if Some(mv) == preferred {
                &hint[1..]
            } else {
                &[]
            };
            proof.path.push(key);
            let child = self.prove_mate(&next, ply + 1, child_hint, proof)?;
            proof.path.pop();
            if let Some(child) = child {
                let line = child.with_parent(Ply::Move(mv));
                if attacking {
                    return Ok(Some(line));
                }
                if longest.as_ref().is_none_or(|best| line.score > best.score) {
                    longest = Some(line);
                }
            } else if !attacking || proof.remaining_nodes == 0 {
                return Ok(None);
            }
        }
        Ok(longest)
    }

    fn candidates(&mut self, position: &Chess) -> Rc<[SearchMove]> {
        if let Some(moves) = self.cache.get(position) {
            return Rc::clone(moves);
        }
        let weights = self.options.evaluation.positional_weights(self.weights);
        let moves: Rc<[SearchMove]> =
            generate_with(position, weights, false, self.options.generation())
                .into_iter()
                .enumerate()
                .filter(|(index, candidate)| {
                    *index < self.options.reply_width
                        || (self.options.all_checks_full && is_check_reason(&candidate.reasons))
                })
                .map(|(_, candidate)| SearchMove {
                    mv: candidate.mv,
                    mate_threat: has_mate_threat(&candidate.reasons),
                })
                .collect();
        self.cache.insert(position.clone(), Rc::clone(&moves));
        moves
    }

    fn negamax(
        &mut self,
        position: &Chess,
        mut window: Window,
        node: Node,
    ) -> Result<Line, Cancelled> {
        self.check_cancelled()?;
        self.nodes += 1;
        // Generated once: they decide mate and stalemate, and a line's end searches them.
        let legal = position.legal_moves();
        if let Some(terminal) = self.terminal(position, &legal, node.ply, node.passed) {
            return Ok(terminal);
        }
        if node.depth == 0 {
            return self.quiescence_with(
                position,
                legal,
                window,
                QNode {
                    ply: node.ply,
                    depth: 0,
                    escapes: true,
                    passed: node.passed,
                },
            );
        }

        let moves = if position.halfmoves() == SEVENTY_FIVE_MOVE_PLIES - 1 {
            sort_moves(position, legal.clone())
                .into_iter()
                .map(|mv| SearchMove {
                    mv,
                    mate_threat: false,
                })
                .collect()
        } else {
            self.candidates(position)
        };
        let forced = self
            .threat
            .filter(|_| node.ply == 1)
            .and_then(|uci| uci.to_move(position).ok());
        let forced_moves = forced.into_iter().map(|mv| SearchMove {
            mv,
            mate_threat: false,
        });
        let candidates = moves
            .iter()
            .copied()
            .filter(|candidate| Some(candidate.mv) != forced);
        let mut best = if can_claim_fifty_moves(position, &legal) {
            Line::leaf(0, Ending::Draw(Draw::FiftyMoves))
        } else {
            Line::leaf(-INF, Ending::Evaluation)
        };
        window.alpha = window.alpha.max(best.score);
        let mut threat_reply = None;
        if node.allow_pass
            && position.halfmoves() < FIFTY_MOVE_PLIES - 1
            && window.alpha < window.beta
            && let Some(passed) = pass(position)
        {
            let child = Node {
                depth: node.depth - 1,
                ply: node.ply + 1,
                allow_pass: false,
                passed: true,
                ..node
            };
            let quiet = self
                .negamax(&passed, window.reversed(), child)?
                .with_parent(Ply::Pass);
            if quiet.score > best.score {
                best = quiet;
            }
            window.alpha = window.alpha.max(best.score);
        }
        for candidate in forced_moves.chain(candidates) {
            if window.alpha >= window.beta {
                break;
            }
            let mut next = position.clone();
            next.play_unchecked(candidate.mv);
            let spent =
                u8::from(node.extensions > 0 && self.options.extends(&next, candidate.mate_threat));
            let child = Node {
                depth: node.depth - 1 + spent,
                ply: node.ply + 1,
                extensions: node.extensions - spent,
                allow_pass: true,
                ..node
            };
            let line = self.negamax(&next, window.reversed(), child)?;
            if forced == Some(candidate.mv) {
                threat_reply = Some(-line.score);
            }
            if -line.score > best.score {
                best = line.with_parent(Ply::Move(candidate.mv));
            }
            window.alpha = window.alpha.max(best.score);
        }
        let mut result = if best.score == -INF {
            self.evaluate(position)
        } else {
            best
        };
        result.threat_reply = threat_reply;
        Ok(result)
    }

    fn quiescence(
        &mut self,
        position: &Chess,
        window: Window,
        node: QNode,
    ) -> Result<Line, Cancelled> {
        let legal = position.legal_moves();
        if let Some(terminal) = self.terminal(position, &legal, node.ply, node.passed) {
            self.check_cancelled()?;
            self.nodes += 1;
            return Ok(terminal);
        }
        self.quiescence_with(position, legal, window, node)
    }

    /// [`Self::quiescence`] with the position's legal moves already generated.
    fn quiescence_with(
        &mut self,
        position: &Chess,
        legal: MoveList,
        mut window: Window,
        node: QNode,
    ) -> Result<Line, Cancelled> {
        self.check_cancelled()?;
        self.nodes += 1;
        self.qnodes += 1;
        if node.depth == 0 {
            self.qentries += 1;
        }
        let QNode {
            ply,
            depth,
            escapes,
            passed,
        } = node;
        let claim = can_claim_fifty_moves(position, &legal)
            .then(|| Line::leaf(0, Ending::Draw(Draw::FiftyMoves)));
        let in_check = position.is_check();
        let search_all = position.halfmoves() == SEVENTY_FIVE_MOVE_PLIES - 1;
        // Every move is searched only in check (or at the 75-move limit); otherwise each step
        // sorts just the moves it uses (checks, escapes, captures). The sort's keys are
        // unique, so a sorted subset is in the same order as in the sorted whole.
        let mut moves = if in_check || search_all {
            sort_moves(position, legal)
        } else {
            legal
        };
        let mut pending_escapes = None;
        let mut best = if search_all {
            claim.expect("a live position at 149 halfmoves can claim a draw")
        } else if in_check {
            claim.unwrap_or_else(|| Line::leaf(-INF, Ending::Evaluation))
        } else {
            if self.options.leaf_mate
                && (depth == 0 || (self.options.leaf_mate_escapes && !escapes))
            {
                // Only a check can mate: the others aren't played.
                let mut checks = MoveList::new();
                checks.extend(
                    moves
                        .iter()
                        .copied()
                        .filter(|&mv| gives_check(position, mv)),
                );
                for mv in &sort_moves(position, checks) {
                    self.mate_probes += 1;
                    let mut next = position.clone();
                    next.play_unchecked(*mv);
                    if !king_can_step_out(&next) && next.is_checkmate() {
                        return Ok(
                            Line::leaf(-(MATE - ply - 1), Ending::Mate).with_parent(Ply::Move(*mv))
                        );
                    }
                }
            }
            let evaluation = self.evaluate(position);
            let escape_node = depth == 0 && escapes && self.options.stand_pat_escapes;
            let stand = if escape_node && self.options.qs_order && depth < self.options.qsearch_max
            {
                // The piece given up is the stand-pat score for now; the escapes come
                // after the captures (a capture often settles the position first).
                let losses = en_prise_losses(position);
                match losses.first() {
                    Some(&(_, largest)) => {
                        let given_up = Line::leaf(
                            evaluation.score - largest,
                            Ending::SurrenderedPiece(largest),
                        );
                        pending_escapes = Some((losses, moves.clone()));
                        given_up
                    }
                    None => evaluation,
                }
            } else if escape_node {
                self.stand_pat(position, &moves, evaluation, window, node)?
            } else {
                evaluation
            };
            let stand = claim
                .filter(|draw| draw.score >= stand.score)
                .unwrap_or(stand);
            if stand.score >= window.beta || depth >= self.options.qsearch_max {
                return Ok(stand);
            }
            window.alpha = window.alpha.max(stand.score);
            moves.retain(|mv| captures_or_queens(*mv));
            moves = sort_moves(position, moves);
            moves.sort_by_key(|mv| {
                Reverse(
                    10 * mv.capture().map_or(0, material_value) - material_value(mv.role()) / 10,
                )
            });
            stand
        };
        if depth >= self.options.qsearch_max && !search_all {
            let evaluation = self.evaluate(position);
            if best.ending == Ending::Draw(Draw::FiftyMoves) && evaluation.score <= 0 {
                return Ok(best);
            }
            return Ok(evaluation);
        }
        window.alpha = window.alpha.max(best.score);
        if window.alpha >= window.beta {
            return Ok(best);
        }
        for mv in moves {
            if !search_all
                && !in_check
                && mv.is_capture()
                && static_exchange_legal(position, mv) < 0
            {
                continue;
            }
            if self.options.qs_delta
                && !search_all
                && !in_check
                && !mv.is_promotion()
                && mv.capture().is_some_and(|captured| {
                    best.score + material_value(captured) + DELTA_MARGIN <= window.alpha
                })
            {
                self.delta_pruned += 1;
                continue;
            }
            let mut next = position.clone();
            next.play_unchecked(mv);
            let child = QNode {
                ply: ply + 1,
                depth: depth.saturating_add(1),
                escapes: true,
                passed,
            };
            let line = self.quiescence(&next, window.reversed(), child)?;
            if -line.score > best.score {
                best = line.with_parent(Ply::Move(mv));
            }
            window.alpha = window.alpha.max(best.score);
            if window.alpha >= window.beta {
                break;
            }
        }
        if let Some((losses, all_moves)) = pending_escapes
            && window.alpha < window.beta
        {
            best = self.escapes(position, &all_moves, &losses, best, window, node)?;
        }
        Ok(best)
    }

    /// `moves`: the position's legal moves, in `ordered_moves`' order.
    fn stand_pat(
        &mut self,
        position: &Chess,
        moves: &[Move],
        evaluation: Line,
        mut window: Window,
        node: QNode,
    ) -> Result<Line, Cancelled> {
        let losses = en_prise_losses(position);
        let Some(&(_, largest)) = losses.first() else {
            return Ok(evaluation);
        };
        let best = Line::leaf(
            evaluation.score - largest,
            Ending::SurrenderedPiece(largest),
        );
        if best.score >= window.beta {
            return Ok(best);
        }
        window.alpha = window.alpha.max(best.score);
        self.escapes(position, moves, &losses, best, window, node)
    }

    /// The quiet moves of the pieces en prise (`losses`, largest first), from `best`
    /// (the score with the piece given up, or better); `window.alpha` is at least
    /// `best.score`.
    fn escapes(
        &mut self,
        position: &Chess,
        moves: &[Move],
        losses: &[(Square, i32)],
        mut best: Line,
        mut window: Window,
        node: QNode,
    ) -> Result<Line, Cancelled> {
        for &(square, _) in losses {
            let mut piece_moves = MoveList::new();
            piece_moves.extend(
                moves
                    .iter()
                    .copied()
                    .filter(|mv| mv.from() == Some(square) && !mv.is_capture()),
            );
            let mut escapes = sort_moves(position, piece_moves);
            if self.options.qs_order {
                // Safe squares first (stable: equal ones keep the move order).
                escapes.sort_by_cached_key(|&mv| Reverse(static_exchange_legal(position, mv)));
            }
            for mv in escapes {
                if self.options.qs_safe_escapes && static_exchange_legal(position, mv) < 0 {
                    continue;
                }
                self.escape_moves += 1;
                let mut next = position.clone();
                next.play_unchecked(mv);
                let child = QNode {
                    ply: node.ply + 1,
                    depth: 1,
                    escapes: false,
                    ..node
                };
                let line = self.quiescence(&next, window.reversed(), child)?;
                if -line.score > best.score {
                    best = line.with_parent(Ply::Move(mv));
                }
                window.alpha = window.alpha.max(best.score);
                if window.alpha >= window.beta {
                    return Ok(best);
                }
            }
        }
        Ok(best)
    }
}

/// Whether the side to move's king has a legal step: a neighbouring square without its own
/// piece that no enemy piece attacks (with the king off its square, so a checking slider
/// also covers the square behind it). Exact for king steps, so `true` rules out
/// checkmate without generating the other legal moves.
fn king_can_step_out(position: &Chess) -> bool {
    let board = position.board();
    let us = position.turn();
    let Some(king) = board.king_of(us) else {
        return false;
    };
    let occupied = board.occupied() ^ Bitboard::from_square(king);
    (attacks::king_attacks(king) & !board.by_color(us))
        .into_iter()
        .any(|square| board.attacks_to(square, !us, occupied).is_empty())
}

fn en_prise_losses(position: &Chess) -> Vec<(Square, i32)> {
    let Some(enemy) = pass(position) else {
        return Vec::new();
    };
    let mut losses = Vec::new();
    for role in [Role::Queen, Role::Rook, Role::Bishop, Role::Knight] {
        for square in position.our(role) {
            let mut next = enemy.clone();
            let loss = recapture_gain(&mut next, square);
            if loss > 0 {
                losses.push((square, loss));
            }
        }
    }
    losses.sort_by_key(|&(_, loss)| Reverse(loss));
    losses
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_book_chooses_nothing_without_a_searched_move() {
        // A budget that ran out within depth 1 leaves no ranked move to measure the book by.
        let position = crate::book::Book::bundled()
            .lookup(Game::default().position())
            .expect("the start is in the book");
        let result = apply_book(position, &mut [], None, 5.0);
        assert!(result.chosen.is_none() && result.rejected.is_empty());
    }

    /// Quiescence from the root of a line (ply 0, depth 0, escapes allowed).
    fn root_quiescence(game: &Game, options: Options) -> Line {
        let weights = Weights::fitted();
        let mut search = Searcher::new(game, &weights, options, &never);
        let window = Window {
            alpha: -INF,
            beta: INF,
        };
        search
            .quiescence(
                game.position(),
                window,
                QNode {
                    ply: 0,
                    depth: 0,
                    escapes: true,
                    passed: false,
                },
            )
            .unwrap()
    }

    fn first_move(line: &Line) -> Option<String> {
        match line.reversed_pv.last()? {
            Ply::Move(mv) => Some(mv.to_uci(CastlingMode::Standard).to_string()),
            Ply::Pass => Some("0000".to_owned()),
        }
    }

    fn game(fen: &str) -> Game {
        Game::from_fen(fen).unwrap()
    }

    fn material_options() -> Options {
        Options {
            evaluation: Evaluation::Material,
            ..Options::default()
        }
    }

    #[test]
    fn quiescence_resolves_exchanges() {
        // After 1.e4 e5 2.Nf3 d5 3.Nxe5, Black to move: ...dxe4 wins the pawn back.
        let start = Game::from_san_moves("e4 e5 Nf3 d5 Nxe5").unwrap();
        let line = root_quiescence(&start, material_options());
        assert_eq!(line.score, 0);
        assert_eq!(first_move(&line).as_deref(), Some("d5e4"));
    }

    #[test]
    fn quiescence_sees_a_quiet_mate_at_the_line_end() {
        // Ra8# is not a capture: without leaf_mate quiescence stood pat on the static score.
        let start = game("7k/8/6K1/8/8/8/8/R7 w - - 0 1");
        let line = root_quiescence(&start, material_options());
        assert_eq!(line.score, MATE - 1);
        assert_eq!(first_move(&line).as_deref(), Some("a1a8"));
        let without = Options {
            leaf_mate: false,
            ..material_options()
        };
        assert!(root_quiescence(&start, without).score < MATE - 1000);
    }

    fn rows(wins: &[f64]) -> Vec<RankedMove> {
        let game = Game::default();
        let mv = game.position().legal_moves()[0];
        wins.iter()
            .map(|&win| RankedMove {
                mv,
                san: String::new(),
                reasons: Vec::new(),
                candidate_index: 0,
                score: 0,
                win,
                pv: Vec::new(),
                ending: Ending::Evaluation,
                vs_threat: None,
            })
            .collect()
    }

    #[test]
    fn classification_by_the_gap_to_the_second_move() {
        let options = Options::default();
        let kind = |wins: &[f64]| classify(&rows(wins), &options);
        assert_eq!(kind(&[]).kind, MoveKind::NoCandidates);
        assert_eq!(kind(&[60.0]).kind, MoveKind::OnlyCandidate);
        assert_eq!(kind(&[52.0, 50.0]).kind, MoveKind::SeveralEqualMoves);
        let c = kind(&[65.0, 50.0]);
        assert_eq!(
            (c.kind, c.second_label),
            (
                MoveKind::BestOfSeveralGoodMoves,
                Some(SecondLabel::Inaccurate)
            )
        );
        let c = kind(&[100.0, 40.0]);
        assert_eq!(
            (c.kind, c.second_label),
            (MoveKind::OnlyMove, Some(SecondLabel::Losing))
        );
        assert_eq!(kind(&[58.0, 50.0]).second_label, Some(SecondLabel::Fine));
    }

    #[test]
    fn quiescence_sees_mate_after_a_stand_pat_escape() {
        // Puzzle 00dRh line: the attacked Bb7 escapes to c8, but then White mates with Qe8#.
        // Without leaf_mate_escapes the escape stood on the static score.
        let start = game("7k/1b2Q1pp/pb3p2/1p6/1P2P2K/PB6/6q1/3RR3 b - - 3 28");
        let line = root_quiescence(&start, Options::default());
        assert_ne!(first_move(&line).as_deref(), Some("b7c8"));
        let old = Options {
            leaf_mate_escapes: false,
            ..Options::default()
        };
        assert_eq!(
            first_move(&root_quiescence(&start, old)).as_deref(),
            Some("b7c8")
        );
    }

    #[test]
    fn a_king_step_out_rules_out_mate() {
        // king_can_step_out must never be true in a checkmate: positions after every move
        // of pseudo-random games, plus the mates the probe exists for.
        let mut seed: u64 = 0x2545_F491_4F6C_DD1D;
        let mut mates = 0;
        for _ in 0..200 {
            let mut position = Chess::default();
            for _ in 0..150 {
                let moves = position.legal_moves();
                if moves.is_empty() {
                    break;
                }
                for &mv in &moves {
                    let mut next = position.clone();
                    next.play_unchecked(mv);
                    if next.is_checkmate() {
                        mates += 1;
                        assert!(!king_can_step_out(&next), "{mv:?}");
                    }
                }
                seed ^= seed << 13;
                seed ^= seed >> 7;
                seed ^= seed << 17;
                position.play_unchecked(moves[(seed % moves.len() as u64) as usize]);
            }
        }
        for fen in [
            "R5k1/5ppp/8/8/8/8/8/6K1 b - - 0 1",
            "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3",
        ] {
            let position = game(fen).position().clone();
            assert!(
                position.is_checkmate() && !king_can_step_out(&position),
                "{fen}"
            );
        }
        assert!(mates > 50, "{mates}");
    }

    #[test]
    fn quiescence_order_keeps_the_score() {
        // QS_ORDER only reorders (captures before escapes, safe escapes first): with a full
        // window the score must not change. Positions from pseudo-random games.
        let mut seed: u64 = 0x9E37_79B9_7F4A_7C15;
        let mut checked = 0;
        for _ in 0..30 {
            let mut position = Chess::default();
            for ply in 0..80 {
                let moves = position.legal_moves();
                if moves.is_empty() {
                    break;
                }
                seed ^= seed << 13;
                seed ^= seed >> 7;
                seed ^= seed << 17;
                position.play_unchecked(moves[(seed % moves.len() as u64) as usize]);
                if ply % 16 != 15 || position.is_game_over() {
                    continue;
                }
                let fen =
                    shakmaty::fen::Fen::from_position(&position, EnPassantMode::Legal).to_string();
                let start = game(&fen);
                let plain = root_quiescence(&start, Options::default());
                let ordered = root_quiescence(
                    &start,
                    Options {
                        qs_order: true,
                        ..Options::default()
                    },
                );
                assert_eq!(plain.score, ordered.score, "{fen}");
                checked += 1;
            }
        }
        assert!(checked > 100, "{checked}");
    }

    #[test]
    fn quiescence_does_not_win_a_pawn_by_stalemating() {
        // Found by the Rust port (the old Python engine scored it as a pawn won). After ...Bxc4+
        // Ka1 White has only Ka1 (no squares) and g4: ...hxg4 stalemates.
        let start = game("7k/7p/8/7p/1pb3P1/p7/3n4/K7 b - - 1 58");
        assert_ne!(
            first_move(&root_quiescence(&start, Options::default())).as_deref(),
            Some("h5g4")
        );
        let mut stalemate = game("7k/7p/8/7p/1pb3P1/p7/3n4/K7 b - - 1 58");
        stalemate.play_uci("h5g4").unwrap();
        let line = root_quiescence(&stalemate, Options::default());
        assert_eq!(
            (line.score, line.ending),
            (0, Ending::Draw(Draw::Stalemate))
        );
        // ...Nf5 Nxf5 leaves K+N vs K: a draw, not a knight up.
        let line = root_quiescence(&game("6k1/8/8/5N2/8/7K/8/8 b - - 0 99"), Options::default());
        assert_eq!(
            (line.score, line.ending),
            (0, Ending::Draw(Draw::InsufficientMaterial))
        );
    }

    #[test]
    fn quiescence_scores_terminal_draws_as_zero() {
        let weights = Weights::fitted();
        for (fen, expected) in [
            ("1Q3K2/5Q2/8/8/8/8/8/k7 b - - 0 2", Draw::Stalemate),
            ("8/5K2/8/8/5k2/8/8/8 w - - 0 3", Draw::InsufficientMaterial),
        ] {
            let game = Game::from_fen(fen).unwrap();
            assert_ne!(weights.evaluate(game.position()), 0);
            let mut search = Searcher::new(&game, &weights, Options::default(), &never);
            let line = search
                .quiescence(
                    game.position(),
                    Window {
                        alpha: -INF,
                        beta: INF,
                    },
                    QNode {
                        ply: 3,
                        depth: 1,
                        escapes: true,
                        passed: false,
                    },
                )
                .unwrap();
            assert_eq!(line.score, 0);
            assert_eq!(line.ending, Ending::Draw(expected));
            assert!(line.reversed_pv.is_empty());
        }
    }
}
