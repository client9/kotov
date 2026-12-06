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
