use std::cmp::Reverse;

use shakmaty::{Bitboard, Chess, Color, Move, Piece, Position, Role, Square, attacks};

use crate::game::{for_side, ordered_moves};

pub const MATE: i32 = 100_000;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Reply {
    pub mv: Option<Move>,
    pub loss: i32,
    pub mates: bool,
}

impl Reply {
    pub fn level(self) -> i32 {
        if self.mates { MATE } else { self.loss }
    }
}

/// Best immediate reply. Mate takes precedence over winning material.
pub fn best_reply(position: &Chess) -> Reply {
    best_reply_among(position, &ordered_moves(position))
}

/// [`best_reply`] for a caller that already has the position's legal moves, in
/// `ordered_moves`' order (the order decides between equal replies).
pub(crate) fn best_reply_among(position: &Chess, moves: &[Move]) -> Reply {
    let mut best = Reply::default();
    for &mv in moves {
        let mut next = position.clone();
        next.play_unchecked(mv);
        if next.is_checkmate() {
            return Reply {
                mv: Some(mv),
                loss: 0,
                mates: true,
            };
        }
        if captures_or_queens(mv) {
            let loss = exchange_after(&mut next, mv);
            if loss > best.loss {
                best = Reply {
                    mv: Some(mv),
                    loss,
                    mates: false,
                };
            }
        }
    }
    best
}

#[derive(Clone, Copy, Debug)]
pub(crate) struct AttackedPiece {
    pub square: Square,
    pub role: Role,
    pub loss: i32,
    pub mates: bool,
}

pub(crate) fn en_prise(position: &Chess, victim: Color) -> Vec<AttackedPiece> {
    let Some(enemy) = for_side(position, !victim) else {
        return Vec::new();
    };
    let mut losses = [None; 64];
    for mv in enemy.capture_moves() {
        if mv.is_en_passant() {
            continue;
        }
        let square = mv.to();
        let role = mv.capture().expect("captured piece");
        let mut next = enemy.clone();
        next.play_unchecked(mv);
        let mates = next.is_checkmate();
        let gain = if !is_underpromotion(mv) {
            Some(exchange_after(&mut next, mv))
        } else {
            None
        };
        let (best, old_mates, _) = losses[square.to_usize()].unwrap_or((None, false, role));
        losses[square.to_usize()] = Some((best.max(gain), old_mates || mates, role));
    }
    let mut pieces: Vec<_> = Square::ALL
        .into_iter()
        .rev()
        .filter_map(|square| {
            let (loss, mates, role) = losses[square.to_usize()]?;
            let loss = loss.unwrap_or(0);
            (mates || loss > 0).then_some(AttackedPiece {
                square,
                role,
                loss,
                mates,
            })
        })
        .collect();
    pieces.sort_by_key(|piece| (!piece.mates, Reverse(piece.loss)));
    pieces
}

pub(crate) fn trapped(position: &Chess, victim: Color) -> Vec<AttackedPiece> {
    let Some(defence) = for_side(position, victim) else {
        return Vec::new();
    };
    let moves = defence.legal_moves();
    en_prise(position, victim)
        .into_iter()
        .filter(|piece| {
            piece.role != Role::Pawn
                && (piece.loss >= 100 || piece.mates)
                && !moves.iter().any(|&mv| {
                    mv.from() == Some(piece.square) && static_exchange_legal(&defence, mv) >= 0
                })
        })
        .collect()
}

/// Whether `mv` (legal in `position`) gives check, without playing it: the moved piece
/// attacks the enemy king from its new square, or one of our sliders does through the
/// squares the move vacates. Castling is played out.
pub fn gives_check(position: &Chess, mv: Move) -> bool {
    let board = position.board();
    let us = position.turn();
    let Some(king) = board.king_of(us.other()) else {
        return false;
    };
    let (role, from, to, vacated) = match mv {
        Move::Normal {
            role,
            from,
            to,
            promotion,
            ..
        } => (
            promotion.unwrap_or(role),
            from,
            to,
            Bitboard::from_square(from),
        ),
        Move::EnPassant { from, to } => {
            let captured = Square::from_coords(to.file(), from.rank());
            (
                Role::Pawn,
                from,
                to,
                Bitboard::from_square(from) | Bitboard::from_square(captured),
            )
        }
        Move::Castle { .. } | Move::Put { .. } => {
            let mut next = position.clone();
            next.play_unchecked(mv);
            return next.is_check();
        }
    };
    let occupied = (board.occupied() & !vacated) | Bitboard::from_square(to);
    let piece = Piece { color: us, role };
    if attacks::attacks(to, piece, occupied).contains(king) {
        return true;
    }
    let sliders = board.by_color(us) & !Bitboard::from_square(from);
    let discovered = (attacks::rook_attacks(king, occupied) & board.rooks_and_queens())
        | (attacks::bishop_attacks(king, occupied) & board.bishops_and_queens());
    (sliders & discovered).any()
}

/// A promotion to anything but a queen.
pub(crate) fn is_underpromotion(mv: Move) -> bool {
    mv.promotion().is_some_and(|role| role != Role::Queen)
}

/// A capture or a promotion, except underpromotions: the moves that can win material.
pub(crate) fn captures_or_queens(mv: Move) -> bool {
    (mv.is_capture() || mv.is_promotion()) && !is_underpromotion(mv)
}

pub const fn material_value(role: Role) -> i32 {
    match role {
        Role::Pawn => 100,
        Role::Knight => 320,
        Role::Bishop => 330,
        Role::Rook => 500,
        Role::Queen => 900,
        Role::King => 20_000,
    }
}

/// Net material from the exchange after the forced first move, or `None` for an illegal move.
/// Either side can decline a subsequent recapture.
pub fn static_exchange(position: &Chess, mv: Move) -> Option<i32> {
    let mut next = position.clone().play(mv).ok()?;
    Some(exchange_after(&mut next, mv))
}

/// The caller must obtain `mv` from the legal moves of `position`.
pub(crate) fn static_exchange_legal(position: &Chess, mv: Move) -> i32 {
    debug_assert!(position.is_legal(mv));
    let mut next = position.clone();
    next.play_unchecked(mv);
    exchange_after(&mut next, mv)
}

/// `position` is the board immediately after `mv`. Recaptures consume this scratch position.
pub(crate) fn exchange_after(position: &mut Chess, mv: Move) -> i32 {
    if mv.is_castle() {
        return 0;
    }
    move_gain(mv) - recapture_gain(position, mv.to())
}

pub(crate) fn move_gain(mv: Move) -> i32 {
    let captured = mv.capture().map_or(0, material_value);
    let promotion = mv
        .promotion()
        .map_or(0, |role| material_value(role) - material_value(Role::Pawn));
    captured + promotion
}

pub(crate) fn recapture_gain(position: &mut Chess, target: Square) -> i32 {
    let Some(mv) = least_valuable_recapture(position, target) else {
        return 0;
    };

    position.play_unchecked(mv);
    (move_gain(mv) - recapture_gain(position, target)).max(0)
}

fn least_valuable_recapture(position: &Chess, target: Square) -> Option<Move> {
    let board = position.board();
    let captured = board.role_at(target)?;
    let attackers = board.attacks_to(target, position.turn(), board.occupied());

    // Role::ALL is in ascending value order. Equal pieces recapture from the higher
    // square first (the order the golden fixtures and baselines were made with); the
    // order can expose a different x-ray.
    for role in Role::ALL {
        let promotion = (role == Role::Pawn && target.rank() == (!position.turn()).backrank())
            .then_some(Role::Queen);
        for from in (attackers & board.by_role(role)).into_iter().rev() {
            let mv = Move::Normal {
                role,
                from,
                capture: Some(captured),
                to: target,
                promotion,
            };
            if position.is_legal(mv) {
                return Some(mv);
            }
        }
    }

    None
}
