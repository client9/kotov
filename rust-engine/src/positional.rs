use std::{borrow::Cow, collections::HashMap};

use serde::Deserialize;
use shakmaty::{
    Bitboard, Board, CastlingMode, CastlingSide, Chess, Color, EnPassantMode, File, FromSetup,
    Piece, Position, PositionError, Rank, Role, Square, attacks,
};

use crate::tactics::{material_value, recapture_gain, static_exchange_legal};

const MAX_PHASE: i32 = 24;

struct TermMetadata {
    term: Term,
    key: &'static str,
    label: &'static str,
    mg: f64,
    eg: f64,
}

macro_rules! define_terms {
    ($($term:ident, $key:literal, $label:literal, $mg:expr, $eg:expr;)*) => {
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
        pub enum Term {
            $($term,)*
        }

        const TERMS: &[TermMetadata] = &[
            $(TermMetadata { term: Term::$term, key: $key, label: $label, mg: $mg, eg: $eg },)*
        ];
    };
}

define_terms! {
    PassedPawns, "passed_pawns", "passed pawns", 10.0, 20.0;
    PassedAdvance, "passed_advance", "passed-pawn advancement (squares)", 5.0, 15.0;
    IsolatedPawns, "isolated_pawns", "isolated pawns", -10.0, -15.0;
    DoubledPawns, "doubled_pawns", "doubled pawns", -10.0, -20.0;
    CentralPawns, "central_pawns", "pawns in the centre", 15.0, 0.0;
    MobilityKnight, "mobility_knight", "knight mobility", 4.0, 4.0;
    MobilityBishop, "mobility_bishop", "bishop mobility", 5.0, 5.0;
    MobilityRook, "mobility_rook", "rook mobility", 2.0, 4.0;
    MobilityQueen, "mobility_queen", "queen mobility", 1.0, 2.0;
    BishopPair, "bishop_pair", "bishop pair", 30.0, 50.0;
    RookOpenFile, "rook_open_file", "rooks on open files", 20.0, 10.0;
    RookHalfOpenFile, "rook_half_open_file", "rooks on half-open files", 10.0, 5.0;
    RookSeventh, "rook_seventh", "rooks on the 7th rank", 20.0, 30.0;
    KnightOutpost, "knight_outpost", "knight outposts", 20.0, 10.0;
    UndevelopedMinors, "undeveloped_minors", "undeveloped minor pieces", -15.0, 0.0;
    KingShield, "king_shield", "king pawn shield", 10.0, 0.0;
    KingZoneAttacks, "king_zone_attacks", "attacks on the king zone", -8.0, 0.0;
    KingOpenFiles, "king_open_files", "open files near the king", -15.0, 0.0;
    KingCentreDistance, "king_centre_distance", "king distance from the centre", 0.0, -10.0;
    KingStuckCentre, "king_stuck_centre", "uncastled king stuck in the centre (castling lost)", -25.0, 0.0;
    Tempo, "tempo", "having the move", 10.0, 5.0;
    BadBishop, "bad_bishop", "fixed pawns on own bishop's colour", -4.0, -8.0;
    UnstoppablePassers, "unstoppable_passers", "unstoppable passed pawns (rule of the square)", 300.0, 500.0;
    KingPasserRace, "king_passer_race", "kings' distance to passed pawns", 0.0, 3.0;
    MaterialLead, "material_lead", "material lead as pieces come off", 0.0, 15.0;
    PromotionNext, "promotion_next", "pawn about to queen", 700.0, 700.0;
    ThreatByPawn, "threat_by_pawn", "pieces attacked by a pawn", 80.0, 45.0;
    ThreatByLesser, "threat_by_lesser", "pieces attacked by a lesser piece", 50.0, 25.0;
    Hanging, "hanging", "undefended pieces under attack", 35.0, 20.0;
    KingDanger, "king_danger", "king danger (attack on the king zone, squared)", 100.0, 0.0;
    RestrictedPieces, "restricted_pieces", "pieces with few safe squares (per missing square)", -10.0, -10.0;
}

pub const TERM_COUNT: usize = TERMS.len();

impl Term {
    pub fn name(self) -> &'static str {
        TERMS[self as usize].key
    }

    /// A term whose textbook weight also applies to fitted evaluations.
    pub fn is_fixed(self) -> bool {
        self == Self::PromotionNext
    }

    /// Every term, in the evaluation's order.
    pub fn all() -> impl Iterator<Item = Term> {
        TERMS.iter().map(|meta| meta.term)
    }

    /// The term with this key (e.g. "mobility_knight").
    pub fn from_key(key: &str) -> Option<Term> {
        TERMS
            .iter()
            .find(|meta| meta.key == key)
            .map(|meta| meta.term)
    }
}

#[derive(Clone, Debug)]
struct Weight {
    label: Cow<'static, str>,
    mg: f64,
    eg: f64,
}

#[derive(Clone, Debug)]
pub struct Weights {
    terms: [Weight; TERM_COUNT],
    pub scale: f64,
}

#[derive(Deserialize)]
struct Fit {
    #[serde(rename = "use", default)]
    enabled: bool,
    #[serde(default)]
    weights: HashMap<String, (String, f64, f64)>,
    heldout: Option<Heldout>,
}

#[derive(Deserialize)]
struct Heldout {
    fitted: Fitted,
}

#[derive(Deserialize)]
struct Fitted {
    scale: f64,
}

impl Weights {
    pub fn textbook() -> Self {
        Self {
            terms: std::array::from_fn(|index| Weight {
                label: Cow::Borrowed(TERMS[index].label),
                mg: TERMS[index].mg,
                eg: TERMS[index].eg,
            }),
            scale: 1.0,
        }
    }

    pub fn from_json(json: &str) -> Result<Self, serde_json::Error> {
        let mut fit: Fit = serde_json::from_str(json)?;
        let mut weights = Self::textbook();
        if !fit.enabled {
            return Ok(weights);
        }

        let Some(heldout) = fit.heldout else {
            return Err(serde::de::Error::missing_field("heldout"));
        };
        weights.scale = heldout.fitted.scale;
        for (metadata, weight) in TERMS.iter().zip(&mut weights.terms) {
            if metadata.term.is_fixed() {
                continue;
            }

            if let Some((label, mg, eg)) = fit.weights.remove(metadata.key) {
                *weight = Weight {
                    label: Cow::Owned(label),
                    mg,
                    eg,
                };
            } else {
                weight.mg = 0.0;
                weight.eg = 0.0;
            }
        }
        Ok(weights)
    }

    /// The bundled `fitted_weights.json`, or the file named by `HUMAN_CHESS_WEIGHTS` (for
    /// an A/B run of a candidate fit without rebuilding).
    pub fn fitted() -> Self {
        if let Some(path) = std::env::var("HUMAN_CHESS_WEIGHTS")
            .ok()
            .filter(|path| !path.is_empty())
        {
            let json = std::fs::read_to_string(&path)
                .unwrap_or_else(|error| panic!("HUMAN_CHESS_WEIGHTS={path}: {error}"));
            return Self::from_json(&json)
                .unwrap_or_else(|error| panic!("HUMAN_CHESS_WEIGHTS={path}: {error}"));
        }
        Self::from_json(include_str!("../../fitted_weights.json"))
            .expect("the checked-in fitted weights are valid")
    }

    pub fn label(&self, term: Term) -> &str {
        &self.terms[term as usize].label
    }

    /// The term's (middlegame, endgame) weight in centipawns per unit.
    pub fn weight(&self, term: Term) -> (f64, f64) {
        let weight = &self.terms[term as usize];
        (weight.mg, weight.eg)
    }

    /// The same weights with every term's weight multiplied by its factor in `scales`.
    pub fn scaled(&self, scales: &[f64; TERM_COUNT]) -> Self {
        let mut weights = self.clone();
        for (weight, scale) in weights.terms.iter_mut().zip(scales) {
            weight.mg *= scale;
            weight.eg *= scale;
        }
        weights
    }

    pub fn evaluate(&self, position: &Chess) -> i32 {
        self.breakdown(position, position.turn()).total()
    }

    /// The evaluation by term. The threat terms are counted only when one of them has a
    /// weight (they cost a fifth of the evaluation's time); [`Self::breakdown_all`]
    /// counts every term.
    pub fn breakdown(&self, position: &Chess, us: Color) -> Breakdown {
        let threats = THREAT_TERMS.iter().any(|&term| {
            let (mg, eg) = self.weight(term);
            mg != 0.0 || eg != 0.0
        });
        self.breakdown_with(position, us, threats)
    }

    /// [`Self::breakdown`] with every term counted, weighted or not (the weight fit's input).
    pub fn breakdown_all(&self, position: &Chess, us: Color) -> Breakdown {
        self.breakdown_with(position, us, true)
    }

    fn breakdown_with(&self, position: &Chess, us: Color, threats: bool) -> Breakdown {
        let phase = game_phase(position);
        let ours = side_counts(position, us, threats);
        let theirs = side_counts(position, !us, threats);
        let terms = std::array::from_fn(|index| {
            let term = TERMS[index].term;
            let weight = &self.terms[index];
            let blended = (weight.mg * f64::from(phase) + weight.eg * f64::from(MAX_PHASE - phase))
                / f64::from(MAX_PHASE);
            let cp = ((ours[index] - theirs[index]) * blended).round_ties_even() as i32;
            TermScore {
                term,
                ours: ours[index],
                theirs: theirs[index],
                cp,
            }
        });
        Breakdown {
            phase,
            material: material(position, us) - material(position, !us),
            terms,
        }
    }
}

#[derive(Debug)]
pub struct TermScore {
    pub term: Term,
    pub ours: f64,
    pub theirs: f64,
    pub cp: i32,
}

#[derive(Debug)]
pub struct Breakdown {
    pub phase: i32,
    pub material: i32,
    pub terms: [TermScore; TERM_COUNT],
}

impl Breakdown {
    pub fn positional(&self) -> i32 {
        self.terms.iter().map(|term| term.cp).sum()
    }

    pub fn total(&self) -> i32 {
        self.material + self.positional()
    }
}

pub fn material(position: &Chess, color: Color) -> i32 {
    let board = position.board();
    (board.by_color(color) & !board.kings())
        .into_iter()
        .map(|square| material_value(board.role_at(square).expect("occupied square")))
        .sum()
}

pub fn game_phase(position: &Chess) -> i32 {
    let board = position.board();
    let phase = board.knights().count()
        + board.bishops().count()
        + 2 * board.rooks().count()
        + 4 * board.queens().count();
    (phase as i32).min(MAX_PHASE)
}

/// The terms [`threats`] counts.
const THREAT_TERMS: [Term; 5] = [
    Term::ThreatByPawn,
    Term::ThreatByLesser,
    Term::Hanging,
    Term::KingDanger,
    Term::RestrictedPieces,
];

fn side_counts(position: &Chess, color: Color, threats_counted: bool) -> [f64; TERM_COUNT] {
    use Term::*;

    let board = position.board();
    let own = board.by_color(color);
    let pawns = board.pawns() & own;
    let enemy_pawns = board.pawns() & board.by_color(!color);
    let pawn_attacks = enemy_pawns
        .into_iter()
        .fold(Bitboard::EMPTY, |mask, square| {
            mask | attacks::pawn_attacks(!color, square)
        });
    let king = board.king_of(color).expect("standard chess king");
    let enemy_king = board.king_of(!color).expect("standard chess king");
    let step = if color == Color::White { 8 } else { -8 };
    let mut counts: [f64; TERM_COUNT] = [0.0; TERM_COUNT];
    let mut add = |term: Term, amount: i32| counts[term as usize] += f64::from(amount);

    let enemy_has_pieces = (board.by_color(!color) & !(board.kings() | board.pawns())).any();
    let enemy_first = if enemy_has_pieces {
        99
    } else {
        first_promotion_ply(position, !color)
    };

    for square in pawns {
        let file = Bitboard::from_file(square.file());
        let neighbours = adjacent_files(square.file());
        if (pawns & neighbours).is_empty() {
            add(IsolatedPawns, 1);
        }
        let forward = ranks_ahead(square, color);
        if (forward & (file | neighbours) & enemy_pawns).any() {
            continue;
        }
        let rank = relative_rank(square, color);
        add(PassedPawns, 1);
        add(PassedAdvance, rank - 1);
        if !enemy_has_pieces {
            let block = square.offset(step).expect("pawn off the back rank");
            add(
                KingPasserRace,
                (enemy_king.distance(block) as i32 - king.distance(block) as i32) * (rank - 1),
            );
            if (forward & file & board.occupied()).is_empty() {
                let promotion = Square::from_coords(square.file(), (!color).backrank());
                let king_moves =
                    enemy_king.distance(promotion) as i32 - i32::from(position.turn() != color);
                let pawn_moves = moves_to_promote(rank);
                if king_moves > pawn_moves
                    && promotion_ply(pawn_moves, position.turn() == color) < enemy_first
                {
                    add(UnstoppablePassers, 1);
                }
            }
        }
    }

    let doubled: usize = File::ALL
        .into_iter()
        .map(|file| {
            (pawns & Bitboard::from_file(file))
                .count()
                .saturating_sub(1)
        })
        .sum();
    add(DoubledPawns, doubled as i32);
    add(CentralPawns, (pawns & Bitboard::CENTER).count() as i32);

    for (role, term) in [
        (Role::Knight, MobilityKnight),
        (Role::Bishop, MobilityBishop),
        (Role::Rook, MobilityRook),
        (Role::Queen, MobilityQueen),
    ] {
        for square in own & board.by_role(role) {
            let mask = attacks::attacks(square, Piece { role, color }, board.occupied());
            add(term, (mask & !own & !pawn_attacks).count() as i32);
        }
    }
    add(BishopPair, i32::from((board.bishops() & own).count() >= 2));
    for square in board.rooks() & own {
        let file = Bitboard::from_file(square.file());
        if (file & pawns).is_empty() {
            let term = if (file & enemy_pawns).any() {
                RookHalfOpenFile
            } else {
                RookOpenFile
            };
            add(term, 1);
        }
        add(RookSeventh, i32::from(relative_rank(square, color) == 6));
    }

    for square in board.knights() & own {
        let defended = attacks::pawn_attacks(!color, square) & pawns;
        let chasers = ranks_ahead(square, color) & adjacent_files(square.file()) & enemy_pawns;
        if (3..=5).contains(&relative_rank(square, color)) && defended.any() && chasers.is_empty() {
            add(KnightOutpost, 1);
        }
    }
    let home =
        [File::B, File::C, File::F, File::G].map(|f| Square::from_coords(f, color.backrank()));
    let home: Bitboard = home.into_iter().collect();
    add(
        UndevelopedMinors,
        (home & own & (board.knights() | board.bishops())).count() as i32,
    );

    for file in king_files(board, color) {
        add(KingShield, i32::from(file.shield));
        add(KingOpenFiles, i32::from(!file.own_pawns));
    }
    let zone = attacks::king_attacks(king).with(king);
    let zone_attacks: usize = zone
        .into_iter()
        .map(|square| board.attacks_to(square, !color, board.occupied()).count())
        .sum();
    add(KingZoneAttacks, zone_attacks as i32);

    let file = king.file().to_u32() as i32;
    let rank = king.rank().to_u32() as i32;
    add(
        KingCentreDistance,
        (2 * file - 7).abs().max((2 * rank - 7).abs()) / 2,
    );
    if matches!(king.file(), File::D | File::E) && relative_rank(king, color) <= 1 {
        let rights = position.castles();
        add(
            KingStuckCentre,
            2 - i32::from(rights.has(color, CastlingSide::KingSide))
                - i32::from(rights.has(color, CastlingSide::QueenSide)),
        );
    }

    for bishop in board.bishops() & own {
        let mask = if Bitboard::DARK_SQUARES.contains(bishop) {
            Bitboard::DARK_SQUARES
        } else {
            Bitboard::LIGHT_SQUARES
        };
        for square in pawns & mask {
            if square
                .offset(step)
                .is_some_and(|target| enemy_pawns.contains(target))
            {
                add(BadBishop, 1);
            }
        }
    }

    if threats_counted {
        threats(board, color, &mut counts);
    }

    counts[Tempo as usize] = f64::from(position.turn() == color);
    let lead = material(position, color) - material(position, !color);
    counts[MaterialLead as usize] = f64::from(lead.max(0)) / 100.0;
    if position.turn() != color {
        counts[PromotionNext as usize] = f64::from(promotion_next(position));
    }
    counts
}

/// The squares each kind of piece of one side attacks.
struct AttackMap {
    pawns: Bitboard,
    minors: Bitboard,
    rooks: Bitboard,
    all: Bitboard,
}

fn attack_map(board: &Board, color: Color) -> AttackMap {
    let own = board.by_color(color);
    let occupied = board.occupied();
    let union = |role: Role| {
        (own & board.by_role(role))
            .into_iter()
            .fold(Bitboard::EMPTY, |mask, square| {
                mask | attacks::attacks(square, Piece { role, color }, occupied)
            })
    };
    let pawns = union(Role::Pawn);
    let minors = union(Role::Knight) | union(Role::Bishop);
    let rooks = union(Role::Rook);
    AttackMap {
        pawns,
        minors,
        rooks,
        all: pawns | minors | rooks | union(Role::Queen) | union(Role::King),
    }
}

/// Attack weight of a piece reaching the enemy king's zone, and the bonus for a safe check
/// by that kind of piece (Stockfish 11's king-danger units).
fn king_attack_units(role: Role) -> (i32, i32) {
    match role {
        Role::Knight => (81, 790),
        Role::Bishop => (52, 635),
        Role::Rook => (44, 1080),
        Role::Queen => (10, 780),
        _ => (0, 0),
    }
}

/// `color`'s threats: enemy pieces attacked by a pawn or by a lesser piece, undefended
/// pieces under attack; the danger to the enemy king (attackers on its zone, attacked zone
/// squares, safe checks; squared, in pawns); and `color`'s own pieces with few safe squares.
fn threats(board: &Board, color: Color, counts: &mut [f64; TERM_COUNT]) {
    use Term::*;

    let own = board.by_color(color);
    let enemy = board.by_color(!color);
    let ours = attack_map(board, color);
    let theirs = attack_map(board, !color);
    let pieces = enemy & !board.pawns() & !board.kings();
    counts[ThreatByPawn as usize] = (ours.pawns & pieces).count() as f64;
    let lesser = (ours.minors & enemy & (board.rooks() | board.queens()))
        | (ours.rooks & enemy & board.queens());
    counts[ThreatByLesser as usize] = lesser.count() as f64;
    counts[Hanging as usize] = (ours.all & pieces & !theirs.all).count() as f64;

    // King danger.
    let king = board.king_of(!color).expect("standard chess king");
    let zone = attacks::king_attacks(king).with(king);
    let occupied = board.occupied();
    let mut attackers = 0;
    let mut weight = 0;
    let mut zone_attacks = 0;
    let mut checks = 0;
    let safe = !theirs.all & !own;
    for role in [Role::Knight, Role::Bishop, Role::Rook, Role::Queen] {
        let (unit, check) = king_attack_units(role);
        let checking = attacks::attacks(
            king,
            Piece {
                role,
                color: !color,
            },
            occupied,
        );
        let mut reaches_safe_check = false;
        for square in own & board.by_role(role) {
            let reach = attacks::attacks(square, Piece { role, color }, occupied);
            if (reach & zone).any() {
                attackers += 1;
                weight += unit;
                zone_attacks += (reach & zone).count() as i32;
            }
            reaches_safe_check |= (reach & checking & safe).any();
        }
        if reaches_safe_check {
            checks += check;
        }
    }
    let weak = zone & ours.all & !theirs.pawns & !theirs.minors & !theirs.rooks;
    let has_queen = (own & board.queens()).any();
    let danger = if attackers >= 2 || (attackers >= 1 && has_queen) {
        attackers * weight / 2 + 69 * zone_attacks + 185 * weak.count() as i32 + checks
            - if has_queen { 0 } else { 873 }
    } else {
        0
    };
    counts[KingDanger as usize] = f64::from(danger.max(0)).powi(2) / 4096.0 / 100.0;

    // Pieces with few safe squares (not attacked by enemy pawns, not our own pieces).
    let mut missing = 0;
    for (role, needed) in [
        (Role::Knight, 3),
        (Role::Bishop, 3),
        (Role::Rook, 3),
        (Role::Queen, 4),
    ] {
        for square in own & board.by_role(role) {
            let reach = attacks::attacks(square, Piece { role, color }, occupied);
            let mobility = (reach & !own & !theirs.pawns).count() as i32;
            missing += (needed - mobility).max(0);
        }
    }
    counts[RestrictedPieces as usize] = f64::from(missing);
}

/// One of the files around a king: its own file and the ones beside it.
pub(crate) struct KingFile {
    pub file: File,
    /// The king's side has a pawn on this file one or two ranks in front of the king.
    pub shield: bool,
    pub own_pawns: bool,
    pub enemy_pawns: bool,
}

/// The files around `color`'s king (the evaluation's king terms and the position summary).
pub(crate) fn king_files(board: &Board, color: Color) -> impl Iterator<Item = KingFile> {
    let king = board.king_of(color).expect("standard chess king");
    let own = board.by_piece(color.pawn());
    let enemy = board.by_piece((!color).pawn());
    let forward = if color == Color::White { 1 } else { -1 };
    let shield_ranks = (1..=2)
        .filter_map(|n| king.rank().offset(n * forward))
        .map(Bitboard::from_rank)
        .fold(Bitboard::EMPTY, |mask, rank| mask | rank);
    (-1..=1)
        .filter_map(move |n| king.file().offset(n))
        .map(move |file| {
            let mask = Bitboard::from_file(file);
            KingFile {
                file,
                shield: (mask & shield_ranks & own).any(),
                own_pawns: (mask & own).any(),
                enemy_pawns: (mask & enemy).any(),
            }
        })
}

fn relative_rank(square: Square, color: Color) -> i32 {
    color.relative_rank(square.rank()).to_u32() as i32
}

fn ranks_ahead(square: Square, color: Color) -> Bitboard {
    Rank::ALL
        .into_iter()
        .filter(|&rank| color.relative_rank(rank) > color.relative_rank(square.rank()))
        .map(Bitboard::from_rank)
        .fold(Bitboard::EMPTY, |mask, rank| mask | rank)
}

fn adjacent_files(file: File) -> Bitboard {
    [-1, 1]
        .into_iter()
        .filter_map(|step| file.offset(step))
        .map(Bitboard::from_file)
        .fold(Bitboard::EMPTY, |mask, file| mask | file)
}

fn moves_to_promote(relative_rank: i32) -> i32 {
    7 - relative_rank - i32::from(relative_rank == 1)
}

fn promotion_ply(moves: i32, now: bool) -> i32 {
    2 * moves - i32::from(now)
}

fn first_promotion_ply(position: &Chess, color: Color) -> i32 {
    let board = position.board();
    board
        .by_piece(color.pawn())
        .into_iter()
        .filter(|&square| {
            (ranks_ahead(square, color) & Bitboard::from_file(square.file()) & board.occupied())
                .is_empty()
        })
        .map(|square| {
            promotion_ply(
                moves_to_promote(relative_rank(square, color)),
                position.turn() == color,
            )
        })
        .min()
        .unwrap_or(99)
}

fn promotion_next(position: &Chess) -> bool {
    let waiting = !position.turn();
    let seventh = waiting.relative_rank(Rank::Seventh);
    let pawns = position.board().by_piece(waiting.pawn()) & Bitboard::from_rank(seventh);
    if pawns.is_empty() {
        return false;
    }

    let promising = if position.is_check() {
        safe_promotion_while_in_check(position, pawns)
    } else {
        position
            .clone()
            .swap_turn()
            .is_ok_and(|next| safe_promotion(&next))
    };
    promising
        && position.legal_moves().into_iter().all(|mv| {
            let mut next = position.clone();
            next.play_unchecked(mv);
            next.is_check() || safe_promotion(&next)
        })
}

fn safe_promotion(position: &Chess) -> bool {
    position
        .promotion_moves()
        .into_iter()
        .any(|mv| mv.promotion() == Some(Role::Queen) && static_exchange_legal(position, mv) > 0)
}

fn safe_promotion_while_in_check(position: &Chess, pawns: Bitboard) -> bool {
    // The waiting side's pawn is probed even while the side to move is in check. Build the
    // resulting positions directly so the move generator sees a legal turn.
    let waiting = !position.turn();
    let board = position.board();
    for from in pawns {
        let forward = Square::from_coords(from.file(), (!waiting).backrank());
        let mut targets = attacks::pawn_attacks(waiting, from) & (position.us() & !board.kings());
        if !board.occupied().contains(forward) {
            targets.add(forward);
        }
        for to in targets {
            let mut setup = position.to_setup(EnPassantMode::Legal);
            setup.board.discard_piece_at(from);
            let captured = setup.board.remove_piece_at(to);
            setup.board.set_piece_at(to, waiting.queen());
            setup.castling_rights.discard(to);
            setup.ep_square = None;
            let result = Chess::from_setup(setup, CastlingMode::Standard)
                .or_else(PositionError::ignore_impossible_check);
            if let Ok(mut next) = result {
                let gain = material_value(Role::Queen) - material_value(Role::Pawn)
                    + captured.map_or(0, |piece| material_value(piece.role));
                if gain > recapture_gain(&mut next, to) {
                    return true;
                }
            }
        }
    }
    false
}
