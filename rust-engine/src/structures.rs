use std::collections::HashMap;

use shakmaty::{Bitboard, Chess, Color, File, Move, Position, Role, Square};

use crate::tactics::{material_value, static_exchange_legal};

mod rules;

struct PawnRule {
    has: &'static [Square],
    has_any: &'static [&'static [Square]],
    no_file: &'static [File],
    not_on: &'static [Square],
}

impl PawnRule {
    const EMPTY: Self = Self {
        has: &[],
        has_any: &[],
        no_file: &[],
        not_on: &[],
    };

    fn matches(&self, pawns: Bitboard) -> bool {
        self.has.iter().all(|&square| pawns.contains(square))
            && self
                .has_any
                .iter()
                .all(|group| group.iter().any(|&square| pawns.contains(square)))
            && self
                .no_file
                .iter()
                .all(|&file| (pawns & Bitboard::from_file(file)).is_empty())
            && self.not_on.iter().all(|&square| !pawns.contains(square))
    }
}

struct Rule {
    key: &'static str,
    name: &'static str,
    description: &'static str,
    sides: [PawnRule; 2],
    plans: [&'static [Plan]; 2],
}

struct Plan {
    label: &'static str,
    generators: &'static [Generator],
}

enum Generator {
    To(Role, Square),
    File(File),
    Trade,
}

impl Generator {
    fn matches(&self, position: &Chess, mv: Move, owner: Color) -> bool {
        match *self {
            Self::To(role, target) => {
                let target = if owner == Color::White {
                    target
                } else {
                    target.flip_vertical()
                };
                mv.role() == role && mv.to() == target
            }
            Self::File(file) => {
                mv.role() == Role::Rook
                    && mv.to().file() == file
                    && mv.from().is_some_and(|from| from.file() != file)
            }
            Self::Trade => mv.capture().is_some_and(|victim| {
                victim != Role::Pawn
                    && !matches!(mv.role(), Role::Pawn | Role::King)
                    && (material_value(victim) - material_value(mv.role())).abs() <= 30
                    && static_exchange_legal(position, mv) >= 0
            }),
        }
    }
}

pub struct Structure {
    rule: &'static Rule,
    pub owner: Color,
}

impl Structure {
    pub fn key(&self) -> &'static str {
        self.rule.key
    }

    pub fn name(&self) -> &'static str {
        self.rule.name
    }

    pub fn description(&self) -> String {
        let text = if self.owner == Color::White {
            self.rule.description.to_owned()
        } else {
            let without_black_prefix = self.rule.description.replace("...", "");
            render_squares(&without_black_prefix, self.owner, None)
        };
        let (a, b) = if self.owner == Color::White {
            ("White", "Black")
        } else {
            ("Black", "White")
        };
        text.replace("{a}", a).replace("{b}", b)
    }

    pub fn plans(&self, mover: Color) -> impl Iterator<Item = String> + '_ {
        self.plans_for(mover)
            .iter()
            .map(move |plan| render_squares(plan.label, self.owner, Some(mover)))
    }

    fn plans_for(&self, mover: Color) -> &'static [Plan] {
        self.rule.plans[usize::from(self.owner != mover)]
    }
}

pub fn classify(position: &Chess) -> Vec<Structure> {
    let board = position.board();
    let white = board.by_piece(Color::White.pawn());
    let black = board.by_piece(Color::Black.pawn());
    rules::RULES
        .iter()
        .filter_map(|rule| {
            [Color::White, Color::Black]
                .into_iter()
                .find(|&owner| {
                    let (a, b) = if owner == Color::White {
                        (white, black)
                    } else {
                        (black.flip_vertical(), white.flip_vertical())
                    };
                    rule.sides[0].matches(a) && rule.sides[1].matches(b)
                })
                .map(|owner| Structure { rule, owner })
        })
        .collect()
}

pub(crate) fn plan_moves(position: &Chess, moves: &[Move]) -> HashMap<Move, String> {
    let mover = position.turn();
    let mut suggestions = HashMap::new();
    for structure in classify(position) {
        for plan in structure.plans_for(mover) {
            let label = render_squares(plan.label, structure.owner, Some(mover));
            for &mv in moves {
                if mv.promotion().is_some_and(|role| role != Role::Queen) {
                    continue;
                }
                if plan
                    .generators
                    .iter()
                    .any(|generator| generator.matches(position, mv, structure.owner))
                {
                    suggestions
                        .entry(mv)
                        .or_insert_with(|| format!("plan ({}): {label}", structure.name()));
                }
            }
        }
    }
    suggestions
}

fn square_at(text: &[u8], index: usize) -> bool {
    matches!(text.get(index..index + 2), Some([b'a'..=b'h', b'1'..=b'8']))
}

fn word_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_'
}

/// Render the coordinate tokens in the ASCII rule table in the game's orientation.
fn render_squares(text: &str, owner: Color, mover: Option<Color>) -> String {
    let bytes = text.as_bytes();
    let mut result = String::with_capacity(text.len());
    let mut index = 0;
    while index < bytes.len() {
        let prefix = usize::from(bytes[index..].starts_with(b"...")) * 3;
        let first = index + prefix;
        if square_at(bytes, first)
            && bytes.get(first + 2) == Some(&b'-')
            && square_at(bytes, first + 3)
        {
            if mover == Some(Color::Black) {
                result.push_str("...");
            }
            index = first;
            loop {
                push_square(&mut result, bytes, index, owner);
                index += 2;
                if bytes.get(index) != Some(&b'-') || !square_at(bytes, index + 1) {
                    break;
                }
                result.push('-');
                index += 1;
            }
        } else if square_at(bytes, index)
            && (index == 0 || !word_byte(bytes[index - 1]))
            && !bytes.get(index + 2).is_some_and(|&byte| word_byte(byte))
        {
            push_square(&mut result, bytes, index, owner);
            index += 2;
        } else {
            result.push(char::from(bytes[index]));
            index += 1;
        }
    }
    result
}

fn push_square(result: &mut String, bytes: &[u8], index: usize, owner: Color) {
    result.push(char::from(bytes[index]));
    let rank = bytes[index + 1];
    result.push(char::from(if owner == Color::White {
        rank
    } else {
        b'9' - (rank - b'0')
    }));
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::Game;
    use shakmaty::{CastlingMode, uci::UciMove};

    const QGD_EXCHANGE: &str =
        "d4 d5 c4 e6 Nc3 Nf6 cxd5 exd5 Bg5 c6 e3 Be7 Bd3 O-O Qc2 Nbd7 Nf3 Re8";
    const KID_CLASSICAL: &str = "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O Be2 e5 O-O Nc6 d5 Ne7";
    const NAJDORF_E5: &str = "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be2 e5 Nb3 Be7";
    const TARRASCH: &str = "d4 d5 c4 e6 Nc3 c5 cxd5 exd5 Nf3 Nc6 g3 cxd4 Nxd4";

    /// Plan suggestions by UCI move for the side to move.
    fn suggestions(game: &Game) -> HashMap<String, String> {
        let position = game.position();
        let moves: Vec<_> = position.legal_moves().into_iter().collect();
        plan_moves(position, &moves)
            .into_iter()
            .map(|(mv, label)| {
                (
                    UciMove::from_move(mv, CastlingMode::Standard).to_string(),
                    label,
                )
            })
            .collect()
    }

    #[test]
    fn plan_text_mirrors_squares_and_marks_black_moves() {
        let render = render_squares;
        assert_eq!(
            render("minority attack b4-b5", Color::White, Some(Color::White)),
            "minority attack b4-b5"
        );
        assert_eq!(
            render("minority attack b4-b5", Color::Black, Some(Color::Black)),
            "minority attack ...b5-b4"
        );
        assert_eq!(
            render("knight to the e4 outpost", Color::Black, Some(Color::White)),
            "knight to the e5 outpost"
        );
        assert_eq!(
            render(
                "...c7-c5 break at the base",
                Color::White,
                Some(Color::Black)
            ),
            "...c7-c5 break at the base"
        );
    }

    #[test]
    fn plan_moves_follow_the_structure() {
        let plans = suggestions(&Game::from_san_moves(QGD_EXCHANGE).unwrap()); // White to move
        assert_eq!(plans["b2b4"], "plan (Carlsbad): minority attack b4-b5");
        assert!(plans.contains_key("e3e4"));
        let plans = suggestions(&Game::from_san_moves(KID_CLASSICAL).unwrap());
        assert!(plans.contains_key("c4c5") && plans.contains_key("b2b4"));
        // Najdorf with ...e5, White to move: Nd5 into the hole.
        let plans = suggestions(&Game::from_san_moves(NAJDORF_E5).unwrap());
        assert!(plans["c3d5"].ends_with("knight to the d5 hole"));
    }

    #[test]
    fn the_trade_generator_suggests_only_even_piece_trades() {
        // White's plans against Black's isolated queen's pawn.
        let mut game = Game::from_san_moves(TARRASCH).unwrap();
        game.play_san("Nf6").unwrap();
        let position = game.position();
        let moves: Vec<_> = position.legal_moves().into_iter().collect();
        let plans = plan_moves(position, &moves);
        assert!(!plans.is_empty());
        for (mv, label) in plans {
            if label.contains("trade pieces") {
                assert!(
                    mv.capture().is_some_and(|victim| victim != Role::Pawn),
                    "{label}"
                );
            }
        }
    }
}
