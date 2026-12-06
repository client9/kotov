use std::collections::{HashMap, HashSet};

use shakmaty::{
    Chess, Move, Position, Role, Square,
    san::{SanPlus, Suffix},
};

use crate::{
    game::ordered_moves,
    positional::{Breakdown, Term, Weights},
    structures,
    tactics::{MATE, Reply, best_reply, exchange_after, move_gain},
};

const POSITIONAL_SUGGESTIONS: usize = 3;
const PLAN_SUGGESTIONS: usize = 2;
const MAX_PER_THREAT_ANSWER: usize = 2;
const THREAT_ORDER_CAP: i32 = 1000;

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Reason {
    EscapesCheck,
    Mates,
    Check,
    DiscoveredCheck(&'static str, Square),
    DoubleCheck(Vec<(&'static str, Square)>),
    Capture(&'static str, Square),
    Promotion(Role),
    Castles,
    Saves(&'static str, Square),
    MeetsThreat(String),
    StopsMateThreat(String),
    Threatens {
        san: String,
        mate: bool,
    },
    Stalemates,
    Positional(Term, i32),
    Plan(String),
    Traps(Role, Square),
    LegalFallback,
    AllowsThreat(String),
    StopsThreat(String),
    Book {
        share_thousandths: u16,
        games: u64,
        score_thousandths: u16,
    },
}

impl Reason {
    pub fn text(&self, weights: &Weights) -> String {
        match self {
            Self::EscapesCheck => "escapes check".into(),
            Self::Mates => "mates".into(),
            Self::Check => "check".into(),
            Self::DiscoveredCheck(piece, square) => format!("discovered check by {piece} {square}"),
            Self::DoubleCheck(pieces) => {
                let pieces: Vec<_> = pieces
                    .iter()
                    .map(|(role, square)| format!("{role} {square}"))
                    .collect();
                format!("double check ({})", pieces.join(" and "))
            }
            Self::Capture(piece, square) => format!("captures {piece} {square}"),
            Self::Promotion(role) => format!("promotes to {}", lowercase_piece(*role)),
            Self::Castles => "castles".into(),
            Self::Saves(piece, square) => format!("saves {piece} {square}"),
            Self::MeetsThreat(san) => format!("meets threat {san}"),
            Self::StopsMateThreat(san) => format!("stops mate threat {san}"),
            Self::Threatens { san, mate: true } => format!("threatens mate {san}"),
            Self::Threatens { san, mate: false } => format!("threatens {san}"),
            Self::Stalemates => "stalemates (draw)".into(),
            Self::Positional(term, cp) => format!("positional: {} {cp:+}", weights.label(*term)),
            Self::Plan(plan) => plan.clone(),
            Self::Traps(role, square) => format!("traps {} {square}", piece_name(*role)),
            Self::LegalFallback => "no candidate; legal move".into(),
            Self::AllowsThreat(san) => format!("allows {san}"),
            Self::StopsThreat(san) => format!("stops threat {san}"),
            Self::Book {
                share_thousandths,
                games,
                score_thousandths,
            } => format!(
                "book: {:.0}% of {games} master games, scores {:.0}%",
                f64::from(*share_thousandths) / 10.0,
                f64::from(*score_thousandths) / 10.0,
            ),
        }
    }

    fn priority(&self) -> u8 {
        match self {
            Self::Mates => 3,
            Self::Capture(..) | Self::Promotion(..) => 2,
            Self::Check | Self::Threatens { .. } => 1,
            _ => 0,
        }
    }

    fn is_threat_answer(&self) -> bool {
        matches!(
            self,
            Self::Saves(..) | Self::MeetsThreat(_) | Self::StopsMateThreat(_)
        )
    }
}

#[derive(Debug)]
pub struct Candidate {
    pub mv: Move,
    pub san: String,
    pub score: i32,
    pub gain: i32,
    pub reply: Reply,
    pub reasons: Vec<Reason>,
    pub positional: i32,
    pub threat_gain: i32,
    pub positional_reason: Option<(Term, i32)>,
}

impl Candidate {
    fn priority(&self) -> u8 {
        self.reasons.iter().map(Reason::priority).max().unwrap_or(0)
    }

    fn ordering_score(&self) -> i32 {
        2 * self.score + self.threat_gain.min(THREAT_ORDER_CAP)
    }
}

/// Generates all candidates that survive the per-idea limits, in search order.
/// Passing weights enables positional suggestions.
pub fn generate(position: &Chess, weights: Option<&Weights>, plans: bool) -> Vec<Candidate> {
    let moves = ordered_moves(position);
    if moves.is_empty() {
        return Vec::new();
    }

    let planned = if plans {
        structures::plan_moves(position, &moves)
    } else {
        HashMap::new()
    };
    let generator = Generator {
        position,
        positional: weights.map(|weights| (weights, weights.breakdown(position, position.turn()))),
        threats: position
            .clone()
            .swap_turn()
            .ok()
            .map(|enemy| Threats::find(&enemy)),
        already: best_reply(position).level(),
        in_check: position.is_check(),
    };
    let mut offers: Vec<_> = moves
        .into_iter()
        .filter_map(|mv| generator.assess(mv, planned.get(&mv).map(String::as_str)))
        .collect();
    offers.sort_by(|left, right| {
        let lhs = &left.candidate;
        let rhs = &right.candidate;
        rhs.ordering_score()
            .cmp(&lhs.ordering_score())
            .then_with(|| rhs.priority().cmp(&lhs.priority()))
            .then_with(|| lhs.san.cmp(&rhs.san))
    });
    apply_quotas(offers)
}

struct Generator<'a> {
    position: &'a Chess,
    positional: Option<(&'a Weights, Breakdown)>,
    threats: Option<Threats>,
    already: i32,
    in_check: bool,
}

enum Admission {
    NamedReason,
    QuietPositional,
    QuietPlan,
}

struct Offer {
    candidate: Candidate,
    admission: Admission,
}

impl Generator<'_> {
    fn assess(&self, mv: Move, plan: Option<&str>) -> Option<Offer> {
        let mut next = self.position.clone();
        let san = SanPlus::from_move_and_play_unchecked(&mut next, mv);
        let mates = san.suffix == Some(Suffix::Checkmate);
        let mut reasons = immediate_reasons(&next, mv, san.suffix, self.in_check);

        let gain = move_gain(mv);
        let reply = if mates {
            Reply::default()
        } else {
            best_reply(&next)
        };
        let (positional, positional_reason) =
            self.positional
                .as_ref()
                .map_or((0, None), |(weights, before)| {
                    let after = weights.breakdown(&next, self.position.turn());
                    positional_delta(before, &after)
                });

        if let Some(answer) = self
            .threats
            .as_ref()
            .and_then(|threats| threats.answer_to(mv, reply))
        {
            reasons.push(answer);
        }
        let threat_gain = if let Some((reason, gain)) = self.new_threat(&next, reply, san.suffix) {
            reasons.push(reason);
            gain
        } else {
            0
        };
        if san.suffix.is_none() && next.is_stalemate() {
            reasons.push(Reason::Stalemates);
        }

        let quiet_positional = positional_reason.filter(|_| positional > 0);
        let admission = admit(
            &mut reasons,
            !reply.mates && gain >= reply.loss,
            quiet_positional,
            plan,
        )?;
        let score = if mates {
            MATE
        } else if reply.mates {
            -MATE
        } else {
            gain - reply.loss + positional
        };
        Some(Offer {
            candidate: Candidate {
                mv,
                san: san.to_string(),
                score,
                gain,
                reply,
                reasons,
                positional,
                threat_gain,
                positional_reason,
            },
            admission,
        })
    }

    fn new_threat(
        &self,
        after: &Chess,
        reply: Reply,
        suffix: Option<Suffix>,
    ) -> Option<(Reason, i32)> {
        if suffix.is_some() {
            return None;
        }
        let again = after.clone().swap_turn().ok()?;
        let threat = best_reply(&again);
        if threat.level() <= self.already {
            return None;
        }
        let mv = threat.mv?;
        let captured_threat = reply.mv.is_some_and(|reply| Some(reply.to()) == mv.from());
        let gain = if captured_threat {
            0
        } else {
            threat.level() - self.already
        };
        let reason = Reason::Threatens {
            san: SanPlus::from_move(again, mv).to_string(),
            mate: threat.mates,
        };
        Some((reason, gain))
    }
}

fn immediate_reasons(
    after: &Chess,
    mv: Move,
    suffix: Option<Suffix>,
    escaped_check: bool,
) -> Vec<Reason> {
    let mut reasons = Vec::new();
    if escaped_check {
        reasons.push(Reason::EscapesCheck);
    }
    if let Some(suffix) = suffix {
        reasons.push(match suffix {
            Suffix::Check => Reason::Check,
            Suffix::Checkmate => Reason::Mates,
        });
        if let Some(reason) = discovered_check(after, mv) {
            reasons.push(reason);
        }
    }
    if let Some(role) = mv.capture() {
        let square = match mv {
            Move::EnPassant { from, to } => Square::from_coords(to.file(), from.rank()),
            _ => mv.to(),
        };
        reasons.push(Reason::Capture(piece_name(role), square));
    }
    if let Some(promotion) = mv.promotion() {
        reasons.push(Reason::Promotion(promotion));
    }
    if mv.is_castle() {
        reasons.push(Reason::Castles);
    }
    reasons
}

fn admit(
    reasons: &mut Vec<Reason>,
    safe: bool,
    positional: Option<(Term, i32)>,
    plan: Option<&str>,
) -> Option<Admission> {
    let admission = if !reasons.is_empty() {
        Admission::NamedReason
    } else if !safe {
        return None;
    } else if let Some((term, cp)) = positional {
        reasons.push(Reason::Positional(term, cp));
        Admission::QuietPositional
    } else if plan.is_some() {
        Admission::QuietPlan
    } else {
        return None;
    };
    if let Some(plan) = plan {
        reasons.push(Reason::Plan(plan.to_owned()));
    }
    Some(admission)
}

fn apply_quotas(offers: Vec<Offer>) -> Vec<Candidate> {
    let mut positional_remaining = POSITIONAL_SUGGESTIONS;
    let mut plan_remaining = PLAN_SUGGESTIONS;
    let mut answer_count = HashMap::new();
    let mut kept = Vec::new();
    for Offer {
        candidate,
        admission,
    } in offers
    {
        let remaining = match admission {
            Admission::NamedReason => None,
            Admission::QuietPositional => Some(&mut positional_remaining),
            Admission::QuietPlan => Some(&mut plan_remaining),
        };
        if let Some(remaining) = remaining {
            if *remaining == 0 {
                continue;
            }
            *remaining -= 1;
        }
        if candidate.priority() == 0
            && let Some(answer) = candidate.reasons.iter().find(|r| r.is_threat_answer())
        {
            let count = answer_count.entry(answer.clone()).or_insert(0);
            *count += 1;
            if *count > MAX_PER_THREAT_ANSWER {
                continue;
            }
        }
        kept.push(candidate);
    }
    kept
}

struct Threats {
    level: i32,
    answer: Option<Reason>,
    en_prise: HashSet<Square>,
}

impl Threats {
    fn find(enemy: &Chess) -> Self {
        let mut threats = Self {
            level: 0,
            answer: None,
            en_prise: HashSet::new(),
        };
        let mut mate = None;
        let mut material = None;
        for mv in ordered_moves(enemy) {
            let mut next = enemy.clone();
            next.play_unchecked(mv);
            let mates = next.is_checkmate();
            if mates && mate.is_none() {
                mate = Some(mv);
            }
            if !mv.is_capture() || mv.is_en_passant() {
                continue;
            }
            if mates {
                threats.en_prise.insert(mv.to());
            }
            if !mv.is_promotion() || mv.promotion() == Some(Role::Queen) {
                let gain = exchange_after(&mut next, mv);
                if gain > 0 {
                    threats.en_prise.insert(mv.to());
                    if gain > threats.level {
                        threats.level = gain;
                        material = Some(mv);
                    }
                }
            }
        }

        if let Some(mv) = mate {
            threats.level = MATE;
            threats.answer = Some(Reason::StopsMateThreat(
                SanPlus::from_move(enemy.clone(), mv).to_string(),
            ));
        } else if let Some(mv) = material {
            threats.answer = Some(Reason::MeetsThreat(
                SanPlus::from_move(enemy.clone(), mv).to_string(),
            ));
        }
        threats
    }

    fn answer_to(&self, mv: Move, reply: Reply) -> Option<Reason> {
        if reply.level() >= self.level {
            return None;
        }
        let answer = self.answer.as_ref()?;
        let from = mv.from().expect("standard chess move");
        Some(if self.en_prise.contains(&from) {
            Reason::Saves(piece_name(mv.role()), from)
        } else {
            answer.clone()
        })
    }
}

fn positional_delta(before: &Breakdown, after: &Breakdown) -> (i32, Option<(Term, i32)>) {
    let mut delta = 0;
    let mut best = None;
    for (before, after) in before.terms.iter().zip(&after.terms) {
        if after.term == Term::Tempo {
            continue;
        }
        let cp = after.cp - before.cp;
        delta += cp;
        if cp > 0 && best.is_none_or(|(_, score)| cp > score) {
            best = Some((after.term, cp));
        }
    }
    (delta, best)
}

fn discovered_check(after: &Chess, mv: Move) -> Option<Reason> {
    if mv.is_castle() {
        return None;
    }
    let checkers = after.checkers();
    let others = checkers.without(mv.to());
    let mut parts = others.into_iter().map(|square| {
        (
            piece_name(after.board().role_at(square).expect("checking piece")),
            square,
        )
    });
    let first = parts.next()?;
    if checkers.contains(mv.to()) || parts.len() > 0 {
        let moved = checkers.contains(mv.to()).then(|| {
            (
                piece_name(after.board().role_at(mv.to()).expect("moved checker")),
                mv.to(),
            )
        });
        Some(Reason::DoubleCheck(
            moved.into_iter().chain([first]).chain(parts).collect(),
        ))
    } else {
        Some(Reason::DiscoveredCheck(first.0, first.1))
    }
}

fn piece_name(role: Role) -> &'static str {
    match role {
        Role::Pawn => "Pawn",
        Role::Knight => "Knight",
        Role::Bishop => "Bishop",
        Role::Rook => "Rook",
        Role::Queen => "Queen",
        Role::King => "King",
    }
}

fn lowercase_piece(role: Role) -> &'static str {
    match role {
        Role::Pawn => "pawn",
        Role::Knight => "knight",
        Role::Bishop => "bishop",
        Role::Rook => "rook",
        Role::Queen => "queen",
        Role::King => "king",
    }
}
