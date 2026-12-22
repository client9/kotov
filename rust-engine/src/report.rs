//! The text report for one position: opening, pawn structure and plans, the position
//! summary for both sides (framed from the side to move), the candidates the search ranked
//! with their scores and lines, and why the best move beats each other candidate.

use std::fmt::{self, Display, Formatter};

use shakmaty::{Chess, Color, Move, Position};

use crate::{
    book::BookPosition,
    explain::Explanation,
    features::{Loose, Side, Summary},
    game::Game,
    notation::{color_name, san},
    openings::NamedOpening,
    positional::Weights,
    search::{Analysis, Threat, mate_in, unproven_mate_in},
};

/// A search score: centipawns, or "#n" for a mate in n ("#-n" when getting mated), "#n?"
/// for a mate the candidates found but that was not checked against every defense.
pub fn score_text(score: i32) -> String {
    if let Some(moves) = mate_in(score) {
        format!("#{moves}")
    } else if let Some(moves) = unproven_mate_in(score) {
        format!("#{moves}?")
    } else {
        format!("{score:+}")
    }
}

/// Reasons for display: a discovered or double check replaces the plain "check".
pub fn reason_text(reasons: &[String]) -> String {
    let named = reasons
        .iter()
        .any(|r| r.starts_with("discovered check") || r.starts_with("double check"));
    reasons
        .iter()
        .filter(|r| !(named && r.as_str() == "check"))
        .cloned()
        .collect::<Vec<_>>()
        .join(", ")
}

pub fn report(
    game: &Game,
    analysis: &Analysis,
    explanation: &Explanation,
    summary: &Summary,
    opening: Option<NamedOpening<'_>>,
    weights: &Weights,
) -> String {
    Report {
        game,
        analysis,
        explanation,
        summary,
        opening,
        weights,
    }
    .to_string()
}

struct Report<'a> {
    game: &'a Game,
    analysis: &'a Analysis,
    explanation: &'a Explanation,
    summary: &'a Summary,
    opening: Option<NamedOpening<'a>>,
    weights: &'a Weights,
}

impl Display for Report<'_> {
    fn fmt(&self, f: &mut Formatter<'_>) -> fmt::Result {
        let Self {
            game,
            analysis,
            explanation,
            summary,
            weights,
            ..
        } = self;
        let position = game.position();
        let us = position.turn();
        writeln!(f, "FEN: {}", game.fen())?;
        match &self.opening {
            None => writeln!(f, "Opening: (no named line)")?,
            Some(found) => {
                write!(f, "Opening: {} ({})", found.opening.name, found.opening.eco)?;
                if found.plies_out > 0 {
                    write!(f, ", left the named lines {} plies ago", found.plies_out)?;
                }
                writeln!(f)?;
            }
        }
        writeln!(f, "Structure: {}", explanation.structure)?;
        if !explanation.plans.is_empty() {
            writeln!(
                f,
                "Plans for {}: {}",
                color_name(us),
                explanation.plans.join("; ")
            )?;
        }
        let material = &summary.material;
        writeln!(
            f,
            "Material: White {}, Black {} ({:+} for White)",
            material.white,
            material.black,
            material.white - material.black
        )?;
        writeln!(f)?;
        for color in [us, !us] {
            let side = match color {
                Color::White => &summary.sides.white,
                Color::Black => &summary.sides.black,
            };
            side_block(f, side, color, color == us)?;
            writeln!(f)?;
        }

        writeln!(
            f,
            "Search: depth {}, {} nodes. Verdict: {} ({}).",
            analysis.depth, analysis.nodes, analysis.verdict, analysis.classification.kind
        )?;
        if let Some(book) = &analysis.book {
            book_line(f, &book.position, &book.rejected, position)?;
        }
        if let Some(threat) = &analysis.threat {
            threat_line(f, threat, position)?;
        }
        if analysis.ranked.is_empty() {
            return writeln!(f, "  No candidates.");
        }
        for (index, (row, explained)) in analysis.ranked.iter().zip(&explanation.lines).enumerate()
        {
            let reasons: Vec<_> = row.reasons.iter().map(|r| r.text(weights)).collect();
            writeln!(
                f,
                "  {}. {:<8} {:5.1}%  ({:>6})  {}",
                index + 1,
                row.san,
                row.win,
                score_text(row.score),
                reason_text(&reasons)
            )?;
            writeln!(f, "       line: {}", explained.pv.join(" "))?;
        }
        let depths: Vec<_> = analysis
            .best_by_depth
            .iter()
            .map(|&(depth, mv)| {
                let mv = mv.map_or_else(|| "-".to_owned(), |mv| san(position, mv));
                format!("{depth}: {mv}")
            })
            .collect();
        let stability = if analysis.stable {
            "stable"
        } else {
            "UNSTABLE"
        };
        writeln!(
            f,
            "Best move by depth: {} ({stability})",
            depths.join(" -> ")
        )?;
        let classification = &analysis.classification;
        if let (Some(gap), Some(label)) = (classification.gap, classification.second_label) {
            writeln!(
                f,
                "Classification: {} (gap {gap} win%; second best is {label})",
                classification.kind
            )?;
        }
        writeln!(f)?;
        let best = &explanation.lines[0];
        writeln!(
            f,
            "Best: {} ({:.0}%), line {}",
            best.san,
            analysis.ranked[0].win,
            best.pv.join(" ")
        )?;
        if let Some(achieves) = explanation.describe_achievement() {
            writeln!(f, "  Achieves: {achieves}.")?;
        }
        if explanation.lines.len() > 1 {
            writeln!(
                f,
                "  (Each family's centipawns at the end of the two lines; after the colon the terms \
                 behind it, as the difference between the lines.)"
            )?;
        }
        for (index, (line, row)) in explanation
            .lines
            .iter()
            .zip(&analysis.ranked)
            .enumerate()
            .skip(1)
        {
            if let Some(versus) = explanation.describe_versus(index) {
                writeln!(f, "  vs {} ({:.0}%): {versus}.", line.san, row.win)?;
            }
        }
        Ok(())
    }
}

fn book_line(
    f: &mut Formatter<'_>,
    book: &BookPosition,
    rejected: &[(Move, f64)],
    position: &Chess,
) -> fmt::Result {
    let moves: Vec<_> = book
        .moves
        .iter()
        .map(|mv| format!("{} {:.0}%", mv.san, 100.0 * mv.share))
        .collect();
    write!(
        f,
        "Book: {} (of {} master games)",
        moves.join(", "),
        book.games
    )?;
    if !rejected.is_empty() {
        let rejected: Vec<_> = rejected
            .iter()
            .map(|&(mv, loss)| format!("{} (-{loss} win%)", san(position, mv)))
            .collect();
        write!(f, "; the search rejects {}", rejected.join(", "))?;
    }
    writeln!(f)
}

fn threat_line(f: &mut Formatter<'_>, threat: &Threat, position: &Chess) -> fmt::Result {
    let us = position.turn();
    let list = |moves: &[Move]| {
        if moves.is_empty() {
            "none".to_owned()
        } else {
            let moves: Vec<_> = moves.iter().map(|&mv| san(position, mv)).collect();
            moves.join(", ")
        }
    };
    let line = threat.pv_san(position).unwrap_or_default().join(" ");
    write!(
        f,
        "{}: if {} passed, {} would play {} ({line}): {:.0}% for {}",
        if threat.real {
            "Threat"
        } else {
            "No real threat"
        },
        color_name(us),
        color_name(!us),
        threat.san,
        threat.win,
        color_name(!us)
    )?;
    if let Some(size) = threat.size {
        write!(f, ", {size:+.0} over now")?;
    }
    write!(f, ".")?;
    if threat.real {
        write!(
            f,
            " Stopped by: {}; allowed by: {}.",
            list(&threat.stopped_by),
            list(&threat.allowed_by)
        )?;
    }
    writeln!(f)
}

/// One side's features, framed from the side to move: what it can do now, or what it
/// threatens if it were its move.
fn side_block(f: &mut Formatter<'_>, side: &Side, color: Color, to_move: bool) -> fmt::Result {
    let state = if to_move { "to move" } else { "waiting" };
    writeln!(f, "== {} ({state}) ==", color_name(color))?;
    if side.king.in_check {
        writeln!(f, "  !! IN CHECK - everything else is secondary")?;
    }
    if let Some(mates) = side.mates.as_ref().filter(|mates| !mates.is_empty()) {
        let label = if to_move {
            "Can mate now"
        } else {
            "THREATENS MATE (if it were its move)"
        };
        let moves: Vec<_> = mates.iter().map(|m| m.san.as_str()).collect();
        writeln!(f, "  !! {label}: {}", moves.join(", "))?;
    }
    let good: Vec<_> = side
        .captures
        .iter()
        .filter(|c| c.see > 0 || c.mates)
        .map(|c| {
            if c.mates {
                format!("{} (mate)", c.san)
            } else {
                format!("{} (+{})", c.san, c.see)
            }
        })
        .collect();
    if !good.is_empty() {
        let label = if to_move {
            "Can win now"
        } else {
            "Threatens to win (if it were its move)"
        };
        writeln!(f, "  {label}: {}", good.join(", "))?;
    }
    let even: Vec<_> = side
        .captures
        .iter()
        .filter(|c| c.see == 0 && !c.mates)
        .map(|c| c.san.as_str())
        .collect();
    if !even.is_empty() {
        writeln!(f, "  Even trades available: {}", even.join(", "))?;
    }
    let en_prise: Vec<_> = side
        .hanging
        .en_prise
        .iter()
        .map(|e| {
            if e.mates {
                format!("{} (capture mates)", e.piece)
            } else {
                format!("{} (-{})", e.piece, e.loses)
            }
        })
        .collect();
    if !en_prise.is_empty() {
        writeln!(f, "  En prise (can be lost): {}", en_prise.join(", "))?;
    }
    let trapped: Vec<_> = side
        .trapped
        .iter()
        .map(|t| {
            let pinned = if t.pinned { ", pinned" } else { "" };
            format!("{} (-{}{pinned})", t.piece, t.loses)
        })
        .collect();
    if !trapped.is_empty() {
        writeln!(
            f,
            "  !! Trapped (en prise, no safe square): {}",
            trapped.join(", ")
        )?;
    }
    let (attacked, not_attacked): (Vec<_>, Vec<_>) =
        side.hanging.loose.iter().partition(|l| l.attacked);
    let names = |loose: &[&Loose]| {
        loose
            .iter()
            .map(|l| l.piece.as_str())
            .collect::<Vec<_>>()
            .join(", ")
    };
    if !attacked.is_empty() {
        writeln!(f, "  Loose AND attacked: {}", names(&attacked))?;
    }
    if !not_attacked.is_empty() {
        writeln!(f, "  Loose, not yet attacked: {}", names(&not_attacked))?;
    }
    for attacked in &side.attacked {
        let defenders = if attacked.defenders.is_empty() {
            "none".to_owned()
        } else {
            attacked.defenders.join(", ")
        };
        writeln!(
            f,
            "  {} attacked by {}; defended by {defenders}",
            attacked.piece,
            attacked.attackers.join(", ")
        )?;
    }
    let king = &side.king;
    let mut safety = vec![
        format!("pawn shield {}", king.pawn_shield),
        format!("{} enemy attacks on king zone", king.king_zone_attacks),
    ];
    if !king.open_files.is_empty() {
        safety.push(format!("open files {}", king.open_files.join(",")));
    }
    if !king.half_open_files.is_empty() {
        safety.push(format!(
            "half-open files {}",
            king.half_open_files.join(",")
        ));
    }
    safety.push(match &king.enemy_checks {
        None => "opponent checks: n/a (side to move is in check)".to_owned(),
        Some(checks) if checks.is_empty() => "opponent checks available: none".to_owned(),
        Some(checks) => format!("opponent checks available: {}", checks.join(", ")),
    });
    writeln!(f, "  King {}: {}", king.king, safety.join("; "))
}
