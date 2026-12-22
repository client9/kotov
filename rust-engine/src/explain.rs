use std::cmp::Reverse;

use shakmaty::{Chess, Color, Position};

use crate::{
    game::{Game, for_side},
    notation::color_name,
    positional::{Family, Term, Weights, material},
    search::{Analysis, Draw, Ending, Evaluation, RankedMove, replay_pv},
    structures::classify,
    tactics::{en_prise, trapped},
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Feature {
    Mate,
    Draw,
    Material,
    SurrenderedPiece,
    Positional(Term),
}

impl Feature {
    /// The family that names this feature first; none for one that stands alone (a mate, a
    /// draw, a piece given up).
    pub fn family(self) -> Option<Family> {
        match self {
            Self::Material => Some(Family::Material),
            Self::Positional(term) => Some(term.family()),
            Self::Mate | Self::Draw | Self::SurrenderedPiece => None,
        }
    }
}

#[derive(Debug)]
pub struct Contribution {
    pub feature: Feature,
    pub label: String,
    pub cp: i32,
}

#[derive(Debug)]
pub struct Context {
    /// The feature's name from the explained side's point of view: "mate_threat_on_us",
    /// "trapped_them", ... (bench_explain.py reads them from the JSON).
    pub key: &'static str,
    pub label: String,
    pub value: i32,
    pub impact_per_unit: i32,
    alarm: bool,
}

#[derive(Debug)]
pub struct Features {
    pub scored: Vec<Contribution>,
    pub context: Vec<Context>,
    pub ending: Ending,
}

impl Features {
    pub fn total(&self) -> i32 {
        self.scored.iter().map(|entry| entry.cp).sum()
    }
}

/// One family's part of the score (or a feature that stands alone), with its terms.
#[derive(Debug)]
pub struct Group<'a> {
    pub family: Option<Family>,
    pub label: &'a str,
    pub cp: i32,
    pub terms: Vec<&'a Contribution>,
}

impl Features {
    /// The scored features grouped by family, in the evaluation's order. The groups' scores
    /// add up to [`Self::total`], as the features' do.
    pub fn groups(&self) -> Vec<Group<'_>> {
        let mut groups: Vec<Group<'_>> = Vec::new();
        for entry in &self.scored {
            let family = entry.feature.family();
            let known = family.and_then(|_| groups.iter_mut().find(|g| g.family == family));
            if let Some(group) = known {
                group.cp += entry.cp;
                group.terms.push(entry);
            } else {
                groups.push(Group {
                    family,
                    label: family.map_or(entry.label.as_str(), |family| family.label()),
                    cp: entry.cp,
                    terms: vec![entry],
                });
            }
        }
        groups
    }
}

#[derive(Debug)]
pub struct ExplainedLine {
    pub san: String,
    pub pv: Vec<String>,
    pub features: Features,
}

#[derive(Debug)]
pub struct Explanation {
    pub start: Features,
    pub lines: Vec<ExplainedLine>,
    pub structure: String,
    pub plans: Vec<String>,
}

impl Explanation {
    pub fn describe_versus(&self, alternative: usize) -> Option<String> {
        let best = self.lines.first()?;
        let other = self.lines.get(alternative)?;
        Some(describe_difference(
            &best.features,
            &other.features,
            &best.san,
            &other.san,
        ))
    }

    pub fn describe_achievement(&self) -> Option<String> {
        let best = self.lines.first()?;
        Some(describe_difference(
            &best.features,
            &self.start,
            &best.san,
            "now",
        ))
    }
}

/// Explain the existing analysis by replaying exactly the line used to score each candidate.
pub fn explain(game: &Game, analysis: &Analysis, weights: &Weights) -> Option<Explanation> {
    let position = game.position();
    let us = position.turn();
    let evaluation = analysis.evaluation;
    let start = features(position, us, evaluation, weights, Ending::Evaluation, 0);
    let lines = analysis
        .ranked
        .iter()
        .map(|row| explain_line(position, row, evaluation, weights))
        .collect::<Option<Vec<_>>>()?;
    let structures = classify(position);
    let structure = structures.first().map_or_else(
        || centre_type(position).to_owned(),
        |structure| format!("{} ({})", structure.name(), structure.description()),
    );
    let plans = structures
        .iter()
        .flat_map(|structure| structure.plans(us))
        .collect();
    Some(Explanation {
        start,
        lines,
        structure,
        plans,
    })
}

pub struct TopMoveExplanation {
    pub pv: Vec<String>,
    pub versus_next: Option<String>,
}

/// Formats the best line and compares it to the next candidate for UCI output.
pub fn explain_top_move(
    game: &Game,
    analysis: &Analysis,
    weights: &Weights,
) -> Option<TopMoveExplanation> {
    let best = analysis.ranked.first()?;
    let position = game.position();
    let Some(next) = analysis.ranked.get(1) else {
        return Some(TopMoveExplanation {
            pv: best.pv_san(position)?,
            versus_next: None,
        });
    };
    let best = explain_line(position, best, analysis.evaluation, weights)?;
    let next = explain_line(position, next, analysis.evaluation, weights)?;
    let versus = describe_difference(&best.features, &next.features, &best.san, &next.san);
    Some(TopMoveExplanation {
        pv: best.pv,
        versus_next: Some(versus),
    })
}

fn explain_line(
    position: &Chess,
    row: &RankedMove,
    evaluation: Evaluation,
    weights: &Weights,
) -> Option<ExplainedLine> {
    let (end, pv) = replay_pv(&row.pv, position.clone())?;
    Some(ExplainedLine {
        san: row.san.clone(),
        pv,
        features: features(
            &end,
            position.turn(),
            evaluation,
            weights,
            row.ending,
            row.score,
        ),
    })
}

fn features(
    position: &Chess,
    us: Color,
    evaluation: Evaluation,
    weights: &Weights,
    ending: Ending,
    score: i32,
) -> Features {
    let mut scored = Vec::new();
    let mut context = Vec::new();
    let mut add = |feature, label: &str, cp| {
        scored.push(Contribution {
            feature,
            label: label.into(),
            cp,
        })
    };
    match ending {
        Ending::Mate => add(Feature::Mate, "checkmate", score),
        Ending::UnprovenMate => add(
            Feature::Mate,
            "checkmate, not checked against every defense",
            score,
        ),
        Ending::Draw(draw) => add(Feature::Draw, draw_text(draw), 0),
        Ending::Evaluation | Ending::SurrenderedPiece(_) => {
            let breakdown = weights.breakdown(position, us);
            add(
                Feature::Material,
                "material",
                if evaluation == Evaluation::Material {
                    material(position, us) - material(position, !us)
                } else {
                    breakdown.material
                },
            );
            if evaluation != Evaluation::Material {
                for term in &breakdown.terms {
                    add(
                        Feature::Positional(term.term),
                        weights.label(term.term),
                        term.cp,
                    );
                }
            }
            if let Ending::SurrenderedPiece(loss) = ending {
                add(
                    Feature::SurrenderedPiece,
                    "piece given up at the end of the line",
                    if position.turn() == us { -loss } else { loss },
                );
            }
            context = line_context(position, us);
            if evaluation == Evaluation::Material {
                // These terms may carry no weight (then the breakdown doesn't count them).
                let breakdown = weights.breakdown_all(position, us);
                for (term, keys, ours, theirs, impact) in [
                    (
                        Term::KingShield,
                        ("shield_us", "shield_them"),
                        "our king pawn shield",
                        "their king pawn shield",
                        80,
                    ),
                    (
                        Term::KingZoneAttacks,
                        ("zone_attacks_us", "zone_attacks_them"),
                        "attacks on our king zone",
                        "attacks on their king zone",
                        -30,
                    ),
                    (
                        Term::KingOpenFiles,
                        ("open_files_us", "open_files_them"),
                        "open files near our king",
                        "open files near their king",
                        -60,
                    ),
                ] {
                    let value = &breakdown.terms[term as usize];
                    context.push(Context {
                        key: keys.0,
                        label: ours.into(),
                        value: value.ours as i32,
                        impact_per_unit: impact,
                        alarm: false,
                    });
                    context.push(Context {
                        key: keys.1,
                        label: theirs.into(),
                        value: value.theirs as i32,
                        impact_per_unit: -impact,
                        alarm: false,
                    });
                }
            }
        }
    }
    Features {
        scored,
        context,
        ending,
    }
}

fn line_context(position: &Chess, us: Color) -> Vec<Context> {
    let mut context = Vec::new();
    for side in [!us, us] {
        let name = color_name(side);
        let sign = if side == us { 1 } else { -1 };
        // `side`'s mate and material threats are on the other side; its trapped pieces are
        // its own.
        let (mate_key, threat_key, trapped_key) = if side == us {
            ("mate_threat_on_them", "threat_on_them", "trapped_us")
        } else {
            ("mate_threat_on_us", "threat_on_us", "trapped_them")
        };
        let mate = for_side(position, side).is_some_and(|attack| {
            attack.legal_moves().into_iter().any(|mv| {
                let mut after = attack.clone();
                after.play_unchecked(mv);
                after.is_checkmate()
            })
        });
        context.push(Context {
            key: mate_key,
            label: format!("{name} threatens mate"),
            value: i32::from(mate),
            impact_per_unit: sign * 4000,
            alarm: false,
        });
        let threat = en_prise(position, !side)
            .iter()
            .map(|piece| piece.loss)
            .max()
            .unwrap_or_default();
        context.push(Context {
            key: threat_key,
            label: format!("{name} threatens to win material"),
            value: threat,
            impact_per_unit: sign,
            alarm: false,
        });
        let trapped = trapped(position, side).iter().map(|piece| piece.loss).sum();
        context.push(Context {
            key: trapped_key,
            label: format!("{name}'s trapped pieces"),
            value: trapped,
            impact_per_unit: -sign * 2,
            alarm: true,
        });
    }
    context
}

fn draw_text(draw: Draw) -> &'static str {
    match draw {
        Draw::Repetition => "repetition of an earlier position",
        Draw::Stalemate => "stalemate",
        Draw::InsufficientMaterial => "insufficient material",
        Draw::FiftyMoves => "50-move rule",
        Draw::SeventyFiveMoves => "75-move rule",
    }
}

fn centre_type(position: &Chess) -> &'static str {
    use shakmaty::{Bitboard, File, Role};
    let board = position.board();
    let pawns = board.pawns() & (Bitboard::from_file(File::D) | Bitboard::from_file(File::E));
    if pawns.is_empty() {
        return "open centre (no d- or e-pawns)";
    }
    let locked = pawns
        .into_iter()
        .filter(|&square| {
            let color = board.color_at(square).expect("occupied square");
            let step = if color == Color::White { 8 } else { -8 };
            square
                .offset(step)
                .and_then(|front| board.piece_at(front))
                .is_some_and(|piece| piece.role == Role::Pawn && piece.color != color)
        })
        .count();
    if locked >= 2 {
        "closed centre (locked d/e pawns)"
    } else {
        "fluid centre"
    }
}

/// The families cited per comparison, and the terms named within each.
const MAX_FAMILIES: usize = 3;
const MAX_TERMS: usize = 2;

/// A family's score in each of two lines, and the terms that differ (first line minus second).
struct FamilyDifference<'a> {
    label: &'a str,
    best: i32,
    other: i32,
    terms: Vec<(&'a str, i32)>,
}

impl FamilyDifference<'_> {
    /// "king safety (Nf3 +12, d4 -30: attack on the king +37, pawn shelter +5)".
    fn text(&self, best_name: &str, other_name: &str) -> String {
        let terms = match self.terms.as_slice() {
            [(label, _)] if *label == self.label => String::new(),
            [(label, _)] => format!(": {label}"),
            terms => {
                let named: Vec<_> = terms
                    .iter()
                    .take(MAX_TERMS)
                    .map(|(label, cp)| format!("{label} {cp:+}"))
                    .collect();
                let mostly = if terms.len() > MAX_TERMS {
                    "mostly "
                } else {
                    ""
                };
                format!(": {mostly}{}", named.join(", "))
            }
        };
        format!(
            "{} ({best_name} {:+}, {other_name} {:+}{terms})",
            self.label, self.best, self.other
        )
    }
}

/// The families in which two lines differ, largest difference first. A family whose terms
/// differ but cancel is kept (last): the lines aren't the same. Having the move and draws
/// aren't cited.
fn family_differences<'a>(best: &'a Features, other: &'a Features) -> Vec<FamilyDifference<'a>> {
    let mut differences: Vec<(Option<Family>, FamilyDifference<'a>)> = Vec::new();
    let mut seen = Vec::new();
    let cp = |features: &Features, key| {
        features
            .scored
            .iter()
            .find(|entry| entry.feature == key)
            .map_or(0, |entry| entry.cp)
    };
    for entry in best.scored.iter().chain(&other.scored) {
        let family = entry.feature.family();
        if family == Some(Family::Tempo)
            || entry.feature == Feature::Draw
            || seen.contains(&entry.feature)
        {
            continue;
        }
        seen.push(entry.feature);
        let (a, b) = (cp(best, entry.feature), cp(other, entry.feature));
        let known = family.and_then(|_| differences.iter().position(|(f, _)| *f == family));
        let index = known.unwrap_or_else(|| {
            differences.push((
                family,
                FamilyDifference {
                    label: family.map_or(entry.label.as_str(), |family| family.label()),
                    best: 0,
                    other: 0,
                    terms: Vec::new(),
                },
            ));
            differences.len() - 1
        });
        let difference = &mut differences[index].1;
        difference.best += a;
        difference.other += b;
        if a != b {
            difference.terms.push((entry.label.as_str(), a - b));
        }
    }
    let mut differences: Vec<_> = differences
        .into_iter()
        .map(|(_, difference)| difference)
        .filter(|difference| !difference.terms.is_empty())
        .collect();
    for difference in &mut differences {
        difference.terms.sort_by_key(|(_, cp)| Reverse(cp.abs()));
    }
    differences.sort_by_key(|d| Reverse((d.best - d.other).abs()));
    differences
}

fn describe_difference(
    best: &Features,
    other: &Features,
    best_name: &str,
    other_name: &str,
) -> String {
    let mates =
        |features: &Features| matches!(features.ending, Ending::Mate | Ending::UnprovenMate);
    if mates(best) || mates(other) {
        let mate_text = |features: &Features| match features.ending {
            Ending::Mate if features.total() > 0 => "mates",
            Ending::Mate => "gets mated",
            Ending::UnprovenMate if features.total() > 0 => "likely mates",
            Ending::UnprovenMate => "likely gets mated",
            _ => "no mate",
        };
        return format!(
            "checkmate ({} {}, {} {})",
            best_name,
            mate_text(best),
            other_name,
            mate_text(other)
        );
    }
    if matches!(best.ending, Ending::Draw(_)) || matches!(other.ending, Ending::Draw(_)) {
        let draw = |features: &Features| match features.ending {
            Ending::Draw(draw) => draw_text(draw),
            _ => "no draw",
        };
        if draw(best) != draw(other) {
            return format!(
                "draw ({best_name} {}, {other_name} {})",
                draw(best),
                draw(other)
            );
        }
    }

    let mut explained: Vec<_> = family_differences(best, other)
        .iter()
        .take(MAX_FAMILIES)
        .map(|difference| difference.text(best_name, other_name))
        .collect();
    let mut context: Vec<_> = best
        .context
        .iter()
        .zip(&other.context)
        .filter(|(a, b)| a.value != b.value && (a.alarm || explained.is_empty()))
        .collect();
    context.sort_by_key(|(a, b)| {
        (
            !a.alarm,
            Reverse(((a.value - b.value) * a.impact_per_unit).abs()),
        )
    });
    explained.extend(context.into_iter().take(3).map(|(a, b)| {
        format!(
            "{} ({best_name} {}, {other_name} {}, unscored)",
            a.label, a.value, b.value
        )
    }));
    if explained.is_empty() {
        "same material and features at the end of both lines".to_owned()
    } else {
        explained.join(", ")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn features(material: i32, trapped: i32, attacks: i32) -> Features {
        let context = |key, value, alarm| Context {
            key,
            label: key.to_owned(),
            value,
            impact_per_unit: 1,
            alarm,
        };
        Features {
            scored: vec![Contribution {
                feature: Feature::Material,
                label: "material".to_owned(),
                cp: material,
            }],
            context: vec![
                context("trapped_them", trapped, true),
                context("threat_on_us", attacks, false),
            ],
            ending: Ending::Evaluation,
        }
    }

    #[test]
    fn alarms_are_cited_next_to_a_scored_difference_other_context_only_on_a_tie() {
        let text = describe_difference(&features(100, 320, 0), &features(0, 0, 50), "A", "B");
        assert_eq!(
            text,
            "material (A +100, B +0), trapped_them (A 320, B 0, unscored)"
        );
        let tie = describe_difference(&features(0, 0, 0), &features(0, 0, 50), "A", "B");
        assert_eq!(tie, "threat_on_us (A 0, B 50, unscored)");
        let same = describe_difference(&features(0, 0, 0), &features(0, 0, 0), "A", "B");
        assert_eq!(same, "same material and features at the end of both lines");
    }
    fn scored(terms: &[(Term, i32)]) -> Features {
        let mut features = features(0, 0, 0);
        features
            .scored
            .extend(terms.iter().map(|&(term, cp)| Contribution {
                feature: Feature::Positional(term),
                label: term.name().to_owned(),
                cp,
            }));
        features
    }

    #[test]
    fn differences_are_named_by_family_with_the_largest_terms() {
        let a = scored(&[
            (Term::KingAttack, 40),
            (Term::KnightMobility, -30),
            (Term::KingShelter, 5),
            (Term::PawnStorm, -2),
            (Term::Tempo, 28),
        ]);
        let b = scored(&[(Term::KnightMobility, 10), (Term::KingShelter, -10)]);
        // King safety: 43 against -10 (53 apart), ahead of mobility (40 apart). The move isn't cited.
        assert_eq!(
            describe_difference(&a, &b, "A", "B"),
            "king safety (A +43, B -10: mostly king_attack +40, king_shelter +15), \
             mobility (A -30, B +10: knight_mobility)"
        );
    }

    #[test]
    fn a_family_whose_terms_cancel_is_still_a_difference() {
        let a = scored(&[(Term::KingAttack, 10), (Term::KingShelter, -10)]);
        assert_eq!(
            describe_difference(&a, &features(0, 0, 50), "A", "B"),
            "king safety (A +0, B +0: king_attack +10, king_shelter -10)"
        );
    }

    #[test]
    fn groups_add_up_to_the_total() {
        let mut features = scored(&[
            (Term::KingAttack, 40),
            (Term::KnightMobility, -30),
            (Term::MaterialLead, 7),
            (Term::KingShelter, 5),
        ]);
        features.scored[0].cp = 100;
        let groups: Vec<_> = features.groups().iter().map(|g| (g.label, g.cp)).collect();
        assert_eq!(
            groups,
            [("material", 107), ("king safety", 45), ("mobility", -30)]
        );
        assert_eq!(groups.iter().map(|g| g.1).sum::<i32>(), features.total());
    }
}
