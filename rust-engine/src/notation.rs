//! Names for display: pieces, sides and moves.

use shakmaty::{CastlingMode, Chess, Color, Move, Role, san::SanPlus};

/// "Knight", "Queen", ...
pub fn piece_name(role: Role) -> &'static str {
    match role {
        Role::Pawn => "Pawn",
        Role::Knight => "Knight",
        Role::Bishop => "Bishop",
        Role::Rook => "Rook",
        Role::Queen => "Queen",
        Role::King => "King",
    }
}

/// "White" or "Black".
pub fn color_name(color: Color) -> &'static str {
    match color {
        Color::White => "White",
        Color::Black => "Black",
    }
}

/// The move in UCI notation ("e2e4", "e7e8q", castling as king to its destination).
pub fn uci(mv: Move) -> String {
    mv.to_uci(CastlingMode::Standard).to_string()
}

/// The move in SAN with its check or mate suffix ("Nf3", "Qxf7#"). `mv` must be legal.
pub fn san(position: &Chess, mv: Move) -> String {
    SanPlus::from_move(position.clone(), mv).to_string()
}
