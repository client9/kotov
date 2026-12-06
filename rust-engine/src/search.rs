use std::{
    cmp::Reverse,
    collections::{HashMap, HashSet},
    rc::Rc,
};

use serde::{Deserialize, Serialize};
use shakmaty::{CastlingMode, Chess, Move, Position, Role, Square, san::SanPlus, uci::UciMove};

use crate::{
    book::{BookOptions, BookPosition},
    candidates::{Reason, generate},
    game::{Game, ordered_moves, pass},
    positional::{Weights, material},
    tactics::{MATE, material_value, recapture_gain, static_exchange_legal, trapped},
};

pub const DEFAULT_DEPTH: u8 = 4;
pub const EXTENSIONS: u8 = 4;
const INF: i32 = 10 * MATE;
const QSEARCH_MAX: u8 = 8;
const THREAT_MIN: f64 = 5.0;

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
        }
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
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ending {
    Evaluation,
    SurrenderedPiece(i32),
    Mate,
    Draw(Draw),
}

#[derive(Debug)]
struct Line {
    score: i32,
    reversed_pv: Vec<Ply>,
    ending: Ending,
}

impl Line {
    fn leaf(score: i32, ending: Ending) -> Self {
        Self {
            score,
            reversed_pv: Vec::new(),
            ending,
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
}

#[derive(Debug)]
pub struct BookResult {
    pub position: BookPosition,
    pub chosen: Option<Move>,
    pub rejected: Vec<(Move, f64)>,
}

#[derive(Debug)]
pub struct Classification {
    pub kind: &'static str,
    pub gap: Option<f64>,
    pub second_label: Option<&'static str>,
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

fn round_win(value: f64) -> f64 {
    // Decimal formatting rounds the exact binary value, as Python round(x, 1) does.
    format!("{value:.1}")
        .parse()
        .expect("finite win percentage")
}

fn classify(rows: &[RankedMove]) -> Classification {
    let (kind, gap, second_label) = match rows {
        [] => ("no candidates", None, None),
        [_] => ("only candidate", None, None),
        [best, second, ..] => {
            let gap = best.win - second.win;
            let kind = if gap < 5.0 {
                "several equal moves"
            } else if gap < 20.0 {
                "best of several good moves"
            } else {
                "only move"
            };
            let label = if gap < 10.0 {
                "fine"
            } else if gap < 20.0 {
                "inaccurate"
            } else if gap < 30.0 {
                "mistake"
            } else {
                "losing"
            };
            (kind, Some(round_win(gap)), Some(label))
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

pub fn analyze(game: &Game, weights: &Weights, options: Options) -> Analysis {
    analyze_with_control(game, weights, options, &|| false, &mut |_, _| {})
        .expect("uninterruptible search")
}

pub fn analyze_with_control(
    game: &Game,
    weights: &Weights,
    options: Options,
    cancelled: &dyn Fn() -> bool,
    on_depth: &mut dyn FnMut(u8, &[RankedMove]),
) -> Result<Analysis, Cancelled> {
    analyze_with_book(game, weights, options, None, cancelled, on_depth)
}

pub fn analyze_with_book(
    game: &Game,
    weights: &Weights,
    options: Options,
    book: Option<BookOptions<'_>>,
    cancelled: &dyn Fn() -> bool,
    on_depth: &mut dyn FnMut(u8, &[RankedMove]),
) -> Result<Analysis, Cancelled> {
    analyze_with_root_moves(game, weights, options, book, None, cancelled, on_depth)
}

/// Searches only the specified legal root moves when a restriction is supplied.
/// The opponent's replies and all deeper plies use the normal move selection.
pub fn analyze_with_root_moves(
    game: &Game,
    weights: &Weights,
    options: Options,
    book: Option<BookOptions<'_>>,
    root_moves: Option<&[Move]>,
    cancelled: &dyn Fn() -> bool,
    on_depth: &mut dyn FnMut(u8, &[RankedMove]),
) -> Result<Analysis, Cancelled> {
    let depth = options.depth.max(1);
    let position = game.position();
    let mut search = Searcher {
        game,
        weights,
        options,
        cancelled,
        nodes: 0,
        threat: None,
        threat_score: None,
        cache: HashMap::new(),
    };
    search.check_cancelled()?;
    let mut threat = if options.threat && depth >= 2 && !position.is_game_over() {
        find_threat(game, weights, options, cancelled)?
    } else {
        None
    };
    search.threat = threat
        .as_ref()
        .map(|threat| UciMove::from_move(threat.mv, CastlingMode::Standard));
    let scale = options.evaluation.scale(weights);
    let root_weights = options.evaluation.positional_weights(weights);
    let permitted = |mv| root_moves.is_none_or(|moves| moves.contains(&mv));
    let mut roots: Vec<_> = generate(
        position,
        root_weights,
        options.evaluation == Evaluation::Plans,
    )
    .into_iter()
    .enumerate()
    .filter_map(|(index, candidate)| {
        (permitted(candidate.mv)
            && (root_moves.is_some()
                || index < options.root_width
                || is_check_reason(&candidate.reasons)))
        .then_some((candidate.mv, candidate.san, candidate.reasons))
    })
    .collect();
    if root_moves.is_some() || (roots.is_empty() && options.fallback_all) {
        for mv in ordered_moves(position) {
            if !permitted(mv) || roots.iter().any(|(root, _, _)| *root == mv) {
                continue;
            }
            roots.push((
                mv,
                SanPlus::from_move(position.clone(), mv).to_string(),
                vec![Reason::LegalFallback],
            ));
        }
    }
    if !roots.is_empty() {
        let them = !position.turn();
        let existing: HashSet<_> = trapped(position, them)
            .into_iter()
            .map(|trap| trap.square)
            .collect();
        for (mv, _, reasons) in &mut roots {
            let mut next = position.clone();
            next.play_unchecked(*mv);
            reasons.extend(trapped(&next, them).into_iter().filter_map(|trap| {
                (!existing.contains(&trap.square)).then_some(Reason::Traps(trap.role, trap.square))
            }));
        }
    }
    let book_position = book.as_ref().and_then(|book| {
        let mut entry = book.book.lookup(position)?;
        entry.moves.retain(|candidate| permitted(candidate.mv));
        (!entry.moves.is_empty()).then_some(entry)
    });
    if let Some(entry) = &book_position {
        for candidate in &entry.moves {
            let reason = Reason::Book {
                share_thousandths: (candidate.share * 1000.0).round() as u16,
                games: entry.games,
                score_thousandths: (candidate.score * 1000.0).round() as u16,
            };
            if let Some((_, _, reasons)) = roots.iter_mut().find(|(mv, _, _)| *mv == candidate.mv) {
                reasons.push(reason);
            } else {
                roots.push((candidate.mv, candidate.san.clone(), vec![reason]));
            }
        }
    }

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
        for (index, (mv, san, reasons)) in roots.iter().enumerate() {
            let mut next = position.clone();
            next.play_unchecked(*mv);
            let spent = u8::from(options.extensions > 0 && extends(&next, reasons));
            search.threat_score = None;
            let node = Node {
                depth: d - 1 + spent,
                ply: 1,
                extensions: options.extensions - spent,
                allow_pass: true,
                passed: false,
            };
            let mut line = search
                .negamax(
                    &next,
                    Window {
                        alpha: -INF,
                        beta: INF,
                    },
                    node,
                )?
                .with_parent(Ply::Move(*mv));
            line.reversed_pv.reverse();
            ranked.push(RankedMove {
                mv: *mv,
                san: san.clone(),
                reasons: reasons.clone(),
                candidate_index: index,
                score: line.score,
                win: round_win(win_probability(line.score, scale)),
                pv: line.reversed_pv,
                ending: line.ending,
                vs_threat: search
                    .threat_score
                    .map(|score| round_win(win_probability(-score, scale))),
            });
        }
        ranked.sort_by_key(|row| Reverse(row.score));
        best_by_depth.push((d, ranked.first().map(|row| row.mv)));
        on_depth(d, &ranked);
    }
    if let Some(threat) = &mut threat
        && !ranked.is_empty()
    {
        describe_threat(threat, &mut ranked);
    }
    let stable = best_by_depth.len() < 2
        || best_by_depth[best_by_depth.len() - 2].1 == best_by_depth[best_by_depth.len() - 1].1;
    let classification = classify(&ranked);
    let gap = classification.gap.unwrap_or_default();
    let mut verdict = match ranked.as_slice() {
        [_, _, ..] if gap < 5.0 || (!stable && gap < 10.0) => "roughly equal".to_owned(),
        [best, ..] => format!("prefer {}", best.san),
        [] => "no candidates".to_owned(),
    };
    let book_result = book_position.map(|position| {
        let draw = book.and_then(|book| book.draw);
        apply_book(position, &mut ranked, draw)
    });
    if book_result
        .as_ref()
        .is_some_and(|result| result.chosen.is_some())
    {
        verdict = format!("book move {}", ranked[0].san);
    }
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
    })
}

fn apply_book(
    position: BookPosition,
    ranked: &mut [RankedMove],
    draw: Option<&dyn Fn(u64) -> u64>,
) -> BookResult {
    let best = ranked[0].win;
    let mut accepted = Vec::new();
    let mut rejected = Vec::new();
    for candidate in &position.moves {
        let row = ranked
            .iter()
            .find(|row| row.mv == candidate.mv)
            .expect("searched book move");
        let loss = best - row.win;
        if loss <= 10.0 {
            accepted.push((candidate.mv, candidate.games));
        } else {
            rejected.push((candidate.mv, round_win(loss)));
        }
    }
    let total = accepted.iter().map(|(_, games)| games).sum::<u64>();
    if total > 0
        && let Some(draw) = draw
    {
        let mut ticket = draw(total).min(total - 1);
        if let Some(index) = accepted.iter().position(|(_, games)| {
            if ticket < *games {
                true
            } else {
                ticket -= games;
                false
            }
        }) {
            let selected = accepted.remove(index);
            accepted.insert(0, selected);
        }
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
    let options = Options {
        depth: 2,
        evaluation: parent.evaluation,
        extensions: parent.extensions,
        reply_width: parent.reply_width,
        iterative: false,
        threat: false,
        ..Options::default()
    };
    let analysis = analyze_with_control(&passed, weights, options, cancelled, &mut |_, _| {})?;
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

fn describe_threat(threat: &mut Threat, rows: &mut [RankedMove]) {
    let ours_if_passed = 100.0 - threat.win;
    let size = round_win(threat.win - (100.0 - rows[0].win));
    threat.size = Some(size);
    let allows = |row: &RankedMove| {
        row.vs_threat
            .is_some_and(|win| win < ours_if_passed + THREAT_MIN)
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
    threat.real = size >= THREAT_MIN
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

fn extends(after: &Chess, reasons: &[Reason]) -> bool {
    after.is_check()
        || reasons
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

struct Searcher<'a> {
    game: &'a Game,
    weights: &'a Weights,
    options: Options,
    cancelled: &'a dyn Fn() -> bool,
    nodes: u64,
    threat: Option<UciMove>,
    threat_score: Option<i32>,
    cache: HashMap<Chess, Rc<[SearchMove]>>,
}

impl Searcher<'_> {
    fn check_cancelled(&self) -> Result<(), Cancelled> {
        if (self.cancelled)() {
            Err(Cancelled)
        } else {
            Ok(())
        }
    }

    fn evaluate(&self, position: &Chess) -> Line {
        Line::leaf(
            self.options.evaluation.score(position, self.weights),
            Ending::Evaluation,
        )
    }

    fn candidates(&mut self, position: &Chess) -> Rc<[SearchMove]> {
        if let Some(moves) = self.cache.get(position) {
            return Rc::clone(moves);
        }
        let weights = self.options.evaluation.positional_weights(self.weights);
        let moves: Rc<[SearchMove]> = generate(position, weights, false)
            .into_iter()
            .enumerate()
            .filter(|(index, candidate)| {
                *index < self.options.reply_width || is_check_reason(&candidate.reasons)
            })
            .map(|(_, candidate)| SearchMove {
                mv: candidate.mv,
                mate_threat: candidate
                    .reasons
                    .iter()
                    .any(|r| matches!(r, Reason::Threatens { mate: true, .. })),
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
        if position.is_checkmate() {
            return Ok(Line::leaf(-(MATE - node.ply), Ending::Mate));
        }
        if position.is_stalemate() {
            return Ok(Line::leaf(0, Ending::Draw(Draw::Stalemate)));
        }
        if position.is_insufficient_material() {
            return Ok(Line::leaf(0, Ending::Draw(Draw::InsufficientMaterial)));
        }
        if !node.passed && self.game.was_played_before_root(position) {
            return Ok(Line::leaf(0, Ending::Draw(Draw::Repetition)));
        }
        if node.depth == 0 {
            return self.quiescence(position, window, node.ply, 0, true);
        }

        let moves = self.candidates(position);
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
        let mut best = Line::leaf(-INF, Ending::Evaluation);
        if node.allow_pass
            && let Some(passed) = pass(position)
        {
            let child = Node {
                depth: node.depth - 1,
                ply: node.ply + 1,
                allow_pass: false,
                passed: true,
                ..node
            };
            best = self
                .negamax(&passed, window.reversed(), child)?
                .with_parent(Ply::Pass);
            window.alpha = window.alpha.max(best.score);
        }
        for candidate in forced_moves.chain(candidates) {
            if window.alpha >= window.beta {
                break;
            }
            let mut next = position.clone();
            next.play_unchecked(candidate.mv);
            let spent = u8::from(node.extensions > 0 && (next.is_check() || candidate.mate_threat));
            let child = Node {
                depth: node.depth - 1 + spent,
                ply: node.ply + 1,
                extensions: node.extensions - spent,
                allow_pass: true,
                ..node
            };
            let line = self.negamax(&next, window.reversed(), child)?;
            if forced == Some(candidate.mv) {
                self.threat_score = Some(-line.score);
            }
            if -line.score > best.score {
                best = line.with_parent(Ply::Move(candidate.mv));
            }
            window.alpha = window.alpha.max(best.score);
        }
        Ok(if best.score == -INF {
            self.evaluate(position)
        } else {
            best
        })
    }

    fn quiescence(
        &mut self,
        position: &Chess,
        mut window: Window,
        ply: i32,
        depth: u8,
        escapes: bool,
    ) -> Result<Line, Cancelled> {
        self.check_cancelled()?;
        self.nodes += 1;
        let in_check = position.is_check();
        let mut moves = ordered_moves(position);
        if moves.is_empty() {
            return Ok(if in_check {
                Line::leaf(-(MATE - ply), Ending::Mate)
            } else {
                Line::leaf(0, Ending::Draw(Draw::Stalemate))
            });
        }
        if position.is_insufficient_material() {
            return Ok(Line::leaf(0, Ending::Draw(Draw::InsufficientMaterial)));
        }
        let mut best = if in_check {
            Line::leaf(-INF, Ending::Evaluation)
        } else {
            if depth == 0 || !escapes {
                for mv in &moves {
                    let mut next = position.clone();
                    next.play_unchecked(*mv);
                    if next.is_checkmate() {
                        return Ok(
                            Line::leaf(-(MATE - ply - 1), Ending::Mate).with_parent(Ply::Move(*mv))
                        );
                    }
                }
            }
            let evaluation = self.evaluate(position);
            let stand = if depth == 0 && escapes {
                self.stand_pat(position, evaluation, window, ply)?
            } else {
                evaluation
            };
            if stand.score >= window.beta || depth >= QSEARCH_MAX {
                return Ok(stand);
            }
            window.alpha = window.alpha.max(stand.score);
            moves.retain(|mv| {
                mv.promotion().is_none_or(|role| role == Role::Queen)
                    && (mv.is_capture() || mv.is_promotion())
            });
            moves.sort_by_key(|mv| {
                Reverse(
                    10 * mv.capture().map_or(0, material_value) - material_value(mv.role()) / 10,
                )
            });
            stand
        };
        if depth >= QSEARCH_MAX {
            return Ok(self.evaluate(position));
        }
        for mv in moves {
            if !in_check && mv.is_capture() && static_exchange_legal(position, mv) < 0 {
                continue;
            }
            let mut next = position.clone();
            next.play_unchecked(mv);
            let line = self.quiescence(&next, window.reversed(), ply + 1, depth + 1, true)?;
            if -line.score > best.score {
                best = line.with_parent(Ply::Move(mv));
            }
            window.alpha = window.alpha.max(best.score);
            if window.alpha >= window.beta {
                break;
            }
        }
        Ok(best)
    }

    fn stand_pat(
        &mut self,
        position: &Chess,
        evaluation: Line,
        mut window: Window,
        ply: i32,
    ) -> Result<Line, Cancelled> {
        let losses = en_prise_losses(position);
        let Some(&(_, largest)) = losses.first() else {
            return Ok(evaluation);
        };
        let mut best = Line::leaf(
            evaluation.score - largest,
            Ending::SurrenderedPiece(largest),
        );
        if best.score >= window.beta {
            return Ok(best);
        }
        window.alpha = window.alpha.max(best.score);
        let moves = ordered_moves(position);
        for (square, _) in losses {
            for mv in moves
                .iter()
                .copied()
                .filter(|mv| mv.from() == Some(square) && !mv.is_capture())
            {
                let mut next = position.clone();
                next.play_unchecked(mv);
                let line = self.quiescence(&next, window.reversed(), ply + 1, 1, false)?;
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
    fn quiescence_scores_terminal_draws_as_zero() {
        let weights = Weights::fitted();
        for (fen, expected) in [
            ("1Q3K2/5Q2/8/8/8/8/8/k7 b - - 0 2", Draw::Stalemate),
            ("8/5K2/8/8/5k2/8/8/8 w - - 0 3", Draw::InsufficientMaterial),
        ] {
            let game = Game::from_fen(fen).unwrap();
            assert_ne!(weights.evaluate(game.position()), 0);
            let mut search = Searcher {
                game: &game,
                weights: &weights,
                options: Options::default(),
                cancelled: &|| false,
                nodes: 0,
                threat: None,
                threat_score: None,
                cache: HashMap::new(),
            };
            let line = search
                .quiescence(
                    game.position(),
                    Window {
                        alpha: -INF,
                        beta: INF,
                    },
                    3,
                    1,
                    true,
                )
                .unwrap();
            assert_eq!(line.score, 0);
            assert_eq!(line.ending, Ending::Draw(expected));
            assert!(line.reversed_pv.is_empty());
        }
    }
}
