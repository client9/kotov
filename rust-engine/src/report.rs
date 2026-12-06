//! The text report for one position: opening, pawn structure and plans, the position
//! summary for both sides (framed from the side to move), the candidates the search ranked
//! with their scores and lines, and why the best move beats each other candidate.

use std::fmt::Write;

use shakmaty::{Color, Position};

use crate::{
    book::BookPosition,
    explain::Explanation,
    features::{Side, Summary},
    game::Game,
    openings::NamedOpening,
    positional::Weights,
    search::{Analysis, Threat, is_mate_score},
    tactics::MATE,
};

fn name(color: Color) -> &'static str {
    if color == Color::White {
        "White"
    } else {
        "Black"
    }
}

/// A search score: centipawns, or "#n" for a mate in n.
pub fn score_text(score: i32) -> String {
    if is_mate_score(score) {
        let n = (MATE - score.abs() + 1) / 2;
        if score > 0 {
            format!("#{n}")
        } else {
            format!("#-{n}")
        }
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
    let position = game.position();
    let us = position.turn();
    let mut out = String::new();
    let mut line = |text: String| {
        out.push_str(&text);
        out.push('\n');
    };
    line(format!("FEN: {}", game.fen()));
    line(match opening {
        None => "Opening: (no named line)".to_owned(),
        Some(found) if found.plies_out == 0 => {
            format!("Opening: {} ({})", found.opening.name, found.opening.eco)
        }
        Some(found) => format!(
            "Opening: {} ({}), left the named lines {} plies ago",
            found.opening.name, found.opening.eco, found.plies_out
        ),
    });
    line(format!("Structure: {}", explanation.structure));
    if !explanation.plans.is_empty() {
        line(format!(
            "Plans for {}: {}",
            name(us),
            explanation.plans.join("; ")
        ));
    }
    let material = &summary.material;
    let diff = material.white - material.black;
    line(format!(
        "Material: White {}, Black {} ({diff:+} for White)",
        material.white, material.black
    ));
    line(String::new());
    for color in [us, !us] {
        let side = if color == Color::White {
            &summary.sides.white
        } else {
            &summary.sides.black
        };
        for text in side_block(side, color, color == us) {
            line(text);
        }
        line(String::new());
    }

    line(format!(
        "Search: depth {}, {} nodes. Verdict: {} ({}).",
        analysis.depth, analysis.nodes, analysis.verdict, analysis.classification.kind
    ));
    if let Some(book) = &analysis.book {
        line(book_text(&book.position, &book.rejected, position));
    }
    if let Some(threat) = &analysis.threat {
        line(threat_text(threat, game, us));
    }
    if analysis.ranked.is_empty() {
        line("  No candidates.".to_owned());
        return out;
    }
    for (index, (row, explained)) in analysis.ranked.iter().zip(&explanation.lines).enumerate() {
        let reasons: Vec<_> = row.reasons.iter().map(|r| r.text(weights)).collect();
        line(format!(
            "  {}. {:<8} {:5.1}%  ({:>6})  {}",
            index + 1,
            row.san,
            row.win,
            score_text(row.score),
            reason_text(&reasons)
        ));
        line(format!("       line: {}", explained.pv.join(" ")));
    }
    let depths: Vec<_> = analysis
        .best_by_depth
        .iter()
        .map(|&(depth, mv)| {
            let san = mv.map_or("-".to_owned(), |mv| {
                shakmaty::san::SanPlus::from_move(position.clone(), mv).to_string()
            });
            format!("{depth}: {san}")
        })
        .collect();
    line(format!(
        "Best move by depth: {} ({})",
        depths.join(" -> "),
        if analysis.stable {
            "stable"
        } else {
            "UNSTABLE"
        }
    ));
    let classification = &analysis.classification;
    if let (Some(gap), Some(label)) = (classification.gap, classification.second_label) {
        line(format!(
            "Classification: {} (gap {gap} win%; second best is {label})",
            classification.kind
        ));
    }
    line(String::new());
    let best = &explanation.lines[0];
    line(format!(
        "Best: {} ({:.0}%), line {}",
        best.san,
        analysis.ranked[0].win,
        best.pv.join(" ")
    ));
    if let Some(achieves) = explanation.describe_achievement() {
        line(format!("  Achieves: {achieves}."));
    }
    for index in 1..explanation.lines.len() {
        if let Some(versus) = explanation.describe_versus(index) {
            line(format!(
                "  vs {} ({:.0}%): {versus}.",
                explanation.lines[index].san, analysis.ranked[index].win
            ));
        }
    }
    out
}

fn book_text(
    book: &BookPosition,
    rejected: &[(shakmaty::Move, f64)],
    position: &shakmaty::Chess,
) -> String {
    let moves: Vec<_> = book
        .moves
        .iter()
        .map(|mv| format!("{} {:.0}%", mv.san, 100.0 * mv.share))
        .collect();
    let mut text = format!(
        "Book: {} (of {} master games)",
        moves.join(", "),
        book.games
    );
    if !rejected.is_empty() {
        let rejected: Vec<_> = rejected
            .iter()
            .map(|&(mv, loss)| {
                let san = shakmaty::san::SanPlus::from_move(position.clone(), mv);
                format!("{san} (-{loss} win%)")
            })
            .collect();
        let _ = write!(text, "; the search rejects {}", rejected.join(", "));
    }
    text
}

fn threat_text(threat: &Threat, game: &Game, us: Color) -> String {
    let position = game.position();
    let san = |mv| shakmaty::san::SanPlus::from_move(position.clone(), mv).to_string();
    let list = |moves: &[shakmaty::Move]| {
        if moves.is_empty() {
            "none".to_owned()
        } else {
            moves
                .iter()
                .map(|&mv| san(mv))
                .collect::<Vec<_>>()
                .join(", ")
        }
    };
    let line = threat.pv_san(position).unwrap_or_default().join(" ");
    let mut text = format!(
        "{}: if {} passed, {} would play {} ({line}): {:.0}% for {}",
        if threat.real {
            "Threat"
        } else {
            "No real threat"
        },
        name(us),
        name(!us),
        threat.san,
        threat.win,
        name(!us)
    );
    if let Some(size) = threat.size {
        let _ = write!(text, ", {size:+.0} over now");
    }
    text.push('.');
    if threat.real {
        let _ = write!(
            text,
            " Stopped by: {}; allowed by: {}.",
            list(&threat.stopped_by),
            list(&threat.allowed_by)
        );
    }
    text
}

/// One side's features, framed from the side to move: what it can do now, or what it
/// threatens if it were its move.
fn side_block(side: &Side, color: Color, to_move: bool) -> Vec<String> {
    let mut lines = vec![format!(
        "== {} ({}) ==",
        name(color),
        if to_move { "to move" } else { "waiting" }
    )];
    if side.king.in_check {
        lines.push("  !! IN CHECK - everything else is secondary".to_owned());
    }
    if let Some(mates) = side.mates.as_ref().filter(|mates| !mates.is_empty()) {
        let label = if to_move {
            "Can mate now"
        } else {
            "THREATENS MATE (if it were its move)"
        };
        let moves: Vec<_> = mates.iter().map(|m| m.san.as_str()).collect();
        lines.push(format!("  !! {label}: {}", moves.join(", ")));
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
        lines.push(format!("  {label}: {}", good.join(", ")));
    }
    let even: Vec<_> = side
        .captures
        .iter()
        .filter(|c| c.see == 0 && !c.mates)
        .map(|c| c.san.as_str())
        .collect();
    if !even.is_empty() {
        lines.push(format!("  Even trades available: {}", even.join(", ")));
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
        lines.push(format!("  En prise (can be lost): {}", en_prise.join(", ")));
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
        lines.push(format!(
            "  !! Trapped (en prise, no safe square): {}",
            trapped.join(", ")
        ));
    }
    let loose = |attacked: bool| {
        side.hanging
            .loose
            .iter()
            .filter(|l| l.attacked == attacked)
            .map(|l| l.piece.as_str())
            .collect::<Vec<_>>()
    };
    if !loose(true).is_empty() {
        lines.push(format!("  Loose AND attacked: {}", loose(true).join(", ")));
    }
    if !loose(false).is_empty() {
        lines.push(format!(
            "  Loose, not yet attacked: {}",
            loose(false).join(", ")
        ));
    }
    for attacked in &side.attacked {
        let defenders = if attacked.defenders.is_empty() {
            "none".to_owned()
        } else {
            attacked.defenders.join(", ")
        };
        lines.push(format!(
            "  {} attacked by {}; defended by {defenders}",
            attacked.piece,
            attacked.attackers.join(", ")
        ));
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
    lines.push(format!("  King {}: {}", king.king, safety.join("; ")));
    lines
}
