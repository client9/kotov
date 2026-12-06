use std::{collections::HashSet, fmt, num::NonZeroU32};

use shakmaty::{
    CastlingMode, Chess, Color, EnPassantMode, FromSetup, Move, MoveList, Position, PositionError,
    PositionErrorKinds, Role,
    fen::{Epd, Fen, ParseFenError},
    san::San,
    uci::{IllegalUciMoveError, ParseUciMoveError, UciMove},
    zobrist::Zobrist64,
};

pub(crate) const FIFTY_MOVE_PLIES: u32 = 100;
pub(crate) const SEVENTY_FIVE_MOVE_PLIES: u32 = 150;

pub(crate) fn can_claim_fifty_moves(position: &Chess, legal: &[Move]) -> bool {
    position.halfmoves() >= FIFTY_MOVE_PLIES
        || (position.halfmoves() == FIFTY_MOVE_PLIES - 1 && legal.iter().any(|mv| !mv.is_zeroing()))
}

#[derive(Debug)]
pub enum GameError {
    Fen(ParseFenError),
    Position(PositionErrorKinds),
    Uci(ParseUciMoveError),
    IllegalMove(IllegalUciMoveError),
    San(String),
}

impl fmt::Display for GameError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Fen(error) => error.fmt(f),
            Self::Position(kinds) => write!(f, "invalid chess position ({kinds:?})"),
            Self::Uci(error) => error.fmt(f),
            Self::IllegalMove(error) => error.fmt(f),
            Self::San(san) => write!(f, "{san}: not a legal move in SAN"),
        }
    }
}

impl std::error::Error for GameError {}

/// A standard chess position and the prior positions used by the search's draw policy.
#[derive(Clone, Debug, Default)]
pub struct Game {
    position: Chess,
    prior_positions: HashSet<Zobrist64>,
    played_positions: Vec<Chess>,
}

impl Game {
    /// Starts a game from FEN with no prior moves.
    pub fn from_fen(fen: &str) -> Result<Self, GameError> {
        let fen: Fen = fen.parse().map_err(GameError::Fen)?;
        let position = fen
            .into_position(CastlingMode::Standard)
            .map_err(|error| GameError::Position(error.kinds()))?;
        Ok(Self {
            position,
            prior_positions: HashSet::new(),
            played_positions: Vec::new(),
        })
    }

    pub fn position(&self) -> &Chess {
        &self.position
    }

    pub fn is_game_over(&self) -> bool {
        self.position.halfmoves() >= SEVENTY_FIVE_MOVE_PLIES || self.position.is_game_over()
    }

    pub fn fen(&self) -> Fen {
        Fen::from_position(&self.position, EnPassantMode::Legal)
    }

    pub fn epd(&self) -> Epd {
        Epd::from_position(&self.position, EnPassantMode::Legal)
    }

    pub fn play_uci(&mut self, uci: &str) -> Result<Move, GameError> {
        let uci: UciMove = uci.parse().map_err(GameError::Uci)?;
        let mv = uci
            .to_move(&self.position)
            .map_err(GameError::IllegalMove)?;
        self.play(mv);
        Ok(mv)
    }

    /// Plays a move given in SAN ("Nf3", "exd5", "O-O", "e8=Q+").
    pub fn play_san(&mut self, san: &str) -> Result<Move, GameError> {
        let mv = san
            .parse::<San>()
            .ok()
            .and_then(|parsed| parsed.to_move(&self.position).ok())
            .ok_or_else(|| GameError::San(san.to_owned()))?;
        self.play(mv);
        Ok(mv)
    }

    /// The game after the SAN moves `moves` (space-separated) from the initial position.
    pub fn from_san_moves(moves: &str) -> Result<Self, GameError> {
        let mut game = Self::default();
        for san in moves.split_whitespace() {
            game.play_san(san)?;
        }
        Ok(game)
    }

    fn play(&mut self, mv: Move) {
        if self.position.is_irreversible(mv) {
            self.prior_positions.clear();
        } else {
            self.prior_positions.insert(repetition_key(&self.position));
        }
        self.played_positions.push(self.position.clone());
        self.position.play_unchecked(mv);
    }

    /// Checks the real game's reversible history before the current root.
    /// Search must skip this check on the root itself and on lines containing a pass.
    pub fn was_played_before_root(&self, position: &Chess) -> bool {
        !self.prior_positions.is_empty() && self.prior_positions.contains(&repetition_key(position))
    }

    pub(crate) fn positions_backwards(&self) -> impl Iterator<Item = &Chess> {
        std::iter::once(&self.position).chain(self.played_positions.iter().rev())
    }

    pub(crate) fn after_pass(&self) -> Option<Self> {
        let position = pass(self.position())?;
        let mut prior_positions = HashSet::new();
        if self.position.legal_ep_square().is_none() {
            prior_positions = self.prior_positions.clone();
            prior_positions.insert(repetition_key(&self.position));
        }
        Some(Self {
            position,
            prior_positions,
            played_positions: Vec::new(),
        })
    }
}

pub(crate) fn pass(position: &Chess) -> Option<Chess> {
    if position.is_check() {
        return None;
    }
    let mut setup = position.to_setup(EnPassantMode::Always);
    if setup.turn == Color::Black {
        setup.fullmoves = NonZeroU32::new(setup.fullmoves.get().saturating_add(1))
            .expect("fullmove count stays positive");
    }
    setup.swap_turn();
    Chess::from_setup(setup, position.castles().mode()).ok()
}

pub(crate) fn for_side(position: &Chess, side: Color) -> Option<Chess> {
    if position.turn() != side {
        return position.clone().swap_turn().ok();
    }
    let mut setup = position.to_setup(EnPassantMode::Legal);
    setup.ep_square = None;
    Chess::from_setup(setup, position.castles().mode())
        .or_else(PositionError::ignore_impossible_check)
        .ok()
}

fn repetition_key(position: &Chess) -> Zobrist64 {
    // Pseudo-legal en passant squares count (as in Polyglot hashing), even when the capture
    // would be illegal: the baselines were made this way.
    position.zobrist_hash(EnPassantMode::PseudoLegal)
}

/// Legal moves in a fixed order (king moves first in check, then pieces, castling, pawn
/// moves; higher squares first). The order decides ties between equal replies, mates and
/// main lines, so changing it changes results.
pub(crate) fn ordered_moves(position: &Chess) -> MoveList {
    sort_moves(position, position.legal_moves())
}

/// `moves`, the legal moves of `position`, in [`ordered_moves`]' order (for a caller that
/// already generated them).
pub(crate) fn sort_moves(position: &Chess, mut moves: MoveList) -> MoveList {
    let in_check = position.is_check();
    // Each move's key is computed once, then the (key, move) pairs are sorted: a key
    // function passed to sort_by_key runs on every comparison, and that made this sort 45%
    // of the search's time (sort_by_cached_key is slower here, as it sorts indices).
    let mut keyed: Vec<_> = moves
        .iter()
        .map(|&mv| (order_key(mv, in_check), mv))
        .collect();
    keyed.sort_unstable_by_key(|&(key, _)| key);
    moves.clear();
    moves.extend(keyed.into_iter().map(|(_, mv)| mv));
    moves
}

/// The move's place in [`ordered_moves`] as one number: its kind, then the higher
/// from-square, the higher to-square and the higher promotion first. Unique per move.
fn order_key(mv: Move, in_check: bool) -> u32 {
    let from = mv.from().expect("standard chess move").to_u32();
    let to = mv.to().to_u32();
    let kind = if in_check && mv.role() == Role::King {
        0
    } else if mv.is_castle() {
        2
    } else if mv.role() != Role::Pawn {
        1
    } else if mv.is_en_passant() {
        6
    } else if mv.is_capture() {
        3
    } else if from.abs_diff(to) == 16 {
        5
    } else {
        4
    };
    let promotion = mv.promotion().map_or(0, |role| role as u32);
    (kind << 15) | ((63 - from) << 9) | ((63 - to) << 3) | (7 - promotion)
}
