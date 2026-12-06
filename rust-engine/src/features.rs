//! The position summary (features.py's analyze()): for each side, its attacked pieces, loose
//! and en prise pieces, trapped pieces, captures, king safety and mate threats. The Vision's
//! step 1 ("extract important features"), before any search. Same data, order and labels as
//! the Python reference, so features.report() can print either.

use serde::Serialize;
use shakmaty::{
    Bitboard, CastlingMode, Chess, Color, Move, Position, Role, Square,
    attacks::{aligned, between, king_attacks},
    san::SanPlus,
    uci::UciMove,
};

use crate::{
    game::{for_side, ordered_moves},
    tactics::{en_prise, material_value, static_exchange_legal, trapped},
};

#[derive(Debug, Serialize)]
pub struct Summary {
    pub fen: String,
    /// True when White is to move.
    pub to_move: bool,
    pub material: Sides<i32>,
    pub sides: Sides<Side>,
}

#[derive(Debug, Serialize)]
pub struct Sides<T> {
    pub white: T,
    pub black: T,
}

#[derive(Debug, Serialize)]
pub struct Side {
    pub attacked: Vec<Attacked>,
    pub hanging: Hanging,
    pub trapped: Vec<Trapped>,
    pub captures: Vec<Capture>,
    pub king: KingSafety,
    /// Mates the side could give if it were its move; None when not computable (the other
    /// side is to move and in check).
    pub mates: Option<Vec<MateMove>>,
}

#[derive(Debug, Serialize)]
pub struct Attacked {
    pub piece: String,
    pub square: String,
    pub attackers: Vec<String>,
    pub defenders: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct Hanging {
    pub loose: Vec<Loose>,
    pub en_prise: Vec<EnPrise>,
}

#[derive(Debug, Serialize)]
pub struct Loose {
    pub piece: String,
    pub square: String,
    pub attacked: bool,
}

#[derive(Debug, Serialize)]
pub struct EnPrise {
    pub piece: String,
    pub square: String,
    pub loses: i32,
    pub mates: bool,
}

#[derive(Debug, Serialize)]
pub struct Trapped {
    pub piece: String,
    pub square: String,
    pub loses: i32,
    pub pinned: bool,
}

#[derive(Debug, Serialize)]
pub struct Capture {
    #[serde(rename = "move")]
    pub san: String,
    pub uci: String,
    pub see: i32,
    pub mates: bool,
}

#[derive(Debug, Serialize)]
pub struct KingSafety {
    pub king: String,
    pub in_check: bool,
    /// Own pawns in front of the king on its file and the adjacent ones: "2/3".
    pub pawn_shield: String,
    pub open_files: Vec<String>,
    pub half_open_files: Vec<String>,
    pub king_zone_attacks: u32,
    /// Checks the opponent could give if it were its move; None when not computable.
    pub enemy_checks: Option<Vec<String>>,
}

#[derive(Debug, Serialize)]
pub struct MateMove {
    #[serde(rename = "move")]
    pub san: String,
    pub uci: String,
}

pub fn analyze(position: &Chess, fen: String) -> Summary {
    let board = position.board();
    let material = |color| {
        (board.by_color(color) & !board.kings())
            .into_iter()
            .map(|square| material_value(board.role_at(square).expect("occupied")))
            .sum()
    };
    Summary {
        fen,
        to_move: position.turn() == Color::White,
        material: Sides {
            white: material(Color::White),
            black: material(Color::Black),
        },
        sides: Sides {
            white: side(position, Color::White),
            black: side(position, Color::Black),
        },
    }
}

fn side(position: &Chess, color: Color) -> Side {
    Side {
        attacked: attack_map(position, color),
        hanging: Hanging {
            loose: loose(position, color),
            en_prise: en_prise(position, color)
                .into_iter()
                .map(|piece| EnPrise {
                    piece: label(piece.role, piece.square),
                    square: piece.square.to_string(),
                    loses: piece.loss,
                    mates: piece.mates,
                })
                .collect(),
        },
        trapped: trapped(position, color)
            .into_iter()
            .map(|piece| Trapped {
                piece: label(piece.role, piece.square),
                square: piece.square.to_string(),
                loses: piece.loss,
                pinned: is_pinned(position, color, piece.square),
            })
            .collect(),
        captures: captures(position, color),
        king: king_safety(position, color),
        mates: mate_threats(position, color),
    }
}

fn label(role: Role, square: Square) -> String {
    let name = match role {
        Role::Pawn => "Pawn",
        Role::Knight => "Knight",
        Role::Bishop => "Bishop",
        Role::Rook => "Rook",
        Role::Queen => "Queen",
        Role::King => "King",
    };
    format!("{name} {square}")
}

fn label_at(position: &Chess, square: Square) -> String {
    label(position.board().role_at(square).expect("occupied"), square)
}

/// Pieces of `color` other than the king, highest square first (python-chess's piece_map).
fn pieces(position: &Chess, color: Color) -> impl Iterator<Item = Square> {
    let board = position.board();
    let mut squares: Vec<_> = (board.by_color(color) & !board.kings())
        .into_iter()
        .collect();
    squares.reverse();
    squares.into_iter()
}

fn attackers(position: &Chess, square: Square, color: Color) -> Bitboard {
    let board = position.board();
    board.attacks_to(square, color, board.occupied())
}

/// python-chess's is_pinned: the piece on `square` is the only piece between `color`'s
/// king and an enemy slider that moves along that line.
fn is_pinned(position: &Chess, color: Color, square: Square) -> bool {
    let board = position.board();
    let Some(king) = board.king_of(color) else {
        return false;
    };
    if square == king {
        return false;
    }
    let straight = king.file() == square.file() || king.rank() == square.rank();
    let diagonal = king.file().distance(square.file()) == king.rank().distance(square.rank());
    let sliders = if straight {
        board.rooks_and_queens()
    } else if diagonal {
        board.bishops_and_queens()
    } else {
        return false;
    } & board.by_color(!color);
    sliders.into_iter().any(|sniper| {
        aligned(king, square, sniper)
            && (between(sniper, king) & (board.occupied() | Bitboard::from(square)))
                == Bitboard::from(square)
    })
}

fn pin_note(position: &Chess, color: Color, square: Square) -> String {
    let note = if is_pinned(position, color, square) {
        " (pinned)"
    } else {
        ""
    };
    format!("{}{note}", label_at(position, square))
}

fn attack_map(position: &Chess, color: Color) -> Vec<Attacked> {
    pieces(position, color)
        .filter_map(|square| {
            let by = attackers(position, square, !color);
            if by.is_empty() {
                return None;
            }
            Some(Attacked {
                piece: label_at(position, square),
                square: square.to_string(),
                attackers: by
                    .into_iter()
                    .map(|a| pin_note(position, !color, a))
                    .collect(),
                defenders: attackers(position, square, color)
                    .into_iter()
                    .map(|d| pin_note(position, color, d))
                    .collect(),
            })
        })
        .collect()
}

fn loose(position: &Chess, color: Color) -> Vec<Loose> {
    pieces(position, color)
        .filter(|&square| {
            attackers(position, square, color)
                .into_iter()
                .all(|d| is_pinned(position, color, d))
        })
        .map(|square| Loose {
            piece: label_at(position, square),
            square: square.to_string(),
            attacked: attackers(position, square, !color).any(),
        })
        .collect()
}

fn san(position: &Chess, mv: Move) -> String {
    SanPlus::from_move(position.clone(), mv).to_string()
}

fn uci(mv: Move) -> String {
    UciMove::from_move(mv, CastlingMode::Standard).to_string()
}

fn gives_mate(position: &Chess, mv: Move) -> bool {
    let mut next = position.clone();
    next.play_unchecked(mv);
    next.is_checkmate()
}

fn captures(position: &Chess, color: Color) -> Vec<Capture> {
    let Some(side) = for_side(position, color) else {
        return Vec::new();
    };
    let mut out: Vec<_> = ordered_moves(&side)
        .into_iter()
        .filter(|mv| mv.is_capture())
        .filter_map(|mv| {
            let mates = gives_mate(&side, mv);
            if mv.promotion().is_some_and(|role| role != Role::Queen) && !mates {
                return None;
            }
            Some(Capture {
                san: san(&side, mv),
                uci: uci(mv),
                see: static_exchange_legal(&side, mv),
                mates,
            })
        })
        .collect();
    out.sort_by_key(|capture| (!capture.mates, -capture.see));
    out
}

fn king_safety(position: &Chess, color: Color) -> KingSafety {
    let board = position.board();
    let king = board.king_of(color).expect("a king on the board");
    let forward = if color == Color::White { 1 } else { -1 };
    let files: Vec<_> = [-1, 0, 1]
        .into_iter()
        .filter_map(|delta| king.file().offset(delta))
        .collect();
    let own = board.by_piece(color.pawn());
    let theirs = board.by_piece((!color).pawn());
    let shield = files
        .iter()
        .filter(|&&file| {
            [1, 2].into_iter().any(|step| {
                king.rank()
                    .offset(forward * step)
                    .is_some_and(|rank| own.contains(Square::from_coords(file, rank)))
            })
        })
        .count();
    let (mut open_files, mut half_open_files) = (Vec::new(), Vec::new());
    for &file in &files {
        let mask = Bitboard::from(file);
        match ((own & mask).any(), (theirs & mask).any()) {
            (false, false) => open_files.push(file.char().to_string()),
            (false, true) => half_open_files.push(file.char().to_string()),
            _ => {}
        }
    }
    let zone = king_attacks(king) | Bitboard::from(king);
    let king_zone_attacks = zone
        .into_iter()
        .map(|square| attackers(position, square, !color).count() as u32)
        .sum();
    let enemy_checks = for_side(position, !color).map(|enemy| {
        ordered_moves(&enemy)
            .into_iter()
            .filter(|&mv| {
                let mut next = enemy.clone();
                next.play_unchecked(mv);
                next.is_check()
            })
            .map(|mv| san(&enemy, mv))
            .collect()
    });
    KingSafety {
        king: king.to_string(),
        in_check: position.turn() == color && position.is_check(),
        pawn_shield: format!("{shield}/{}", files.len()),
        open_files,
        half_open_files,
        king_zone_attacks,
        enemy_checks,
    }
}

fn mate_threats(position: &Chess, color: Color) -> Option<Vec<MateMove>> {
    let side = for_side(position, color)?;
    Some(
        ordered_moves(&side)
            .into_iter()
            .filter(|&mv| gives_mate(&side, mv))
            .map(|mv| MateMove {
                san: san(&side, mv),
                uci: uci(mv),
            })
            .collect(),
    )
}
