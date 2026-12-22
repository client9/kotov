use std::{borrow::Cow, collections::HashMap};

use serde::Deserialize;
use shakmaty::{
    Bitboard, Board, CastlingMode, CastlingSide, Chess, Color, EnPassantMode, File, FromSetup,
    Piece, Position, PositionError, Rank, Role, Square, attacks,
};

use crate::tactics::{material_value, recapture_gain, static_exchange_legal};

const MAX_PHASE: i32 = 24;

/// A family of evaluation terms: what an explanation names first ("king safety"), with the
/// terms behind it as detail. Every term belongs to one, so the families' scores add up to
/// the evaluation. `loss_causes.py` reads them too.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Family {
    Material,
    Imbalance,
    Mobility,
    Placement,
    Pieces,
    Pawns,
    Passed,
    KingSafety,
    Threats,
    Space,
    Tempo,
    Scaling,
}

impl Family {
    pub fn name(self) -> &'static str {
        match self {
            Self::Material => "material",
            Self::Imbalance => "imbalance",
            Self::Mobility => "mobility",
            Self::Placement => "placement",
            Self::Pieces => "pieces",
            Self::Pawns => "pawns",
            Self::Passed => "passed",
            Self::KingSafety => "king_safety",
            Self::Threats => "threats",
            Self::Space => "space",
            Self::Tempo => "tempo",
            Self::Scaling => "scaling",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Material => "material",
            Self::Imbalance => "piece balance",
            Self::Mobility => "mobility",
            Self::Placement => "centralisation",
            Self::Pieces => "piece activity",
            Self::Pawns => "pawn structure",
            Self::Passed => "passed pawns",
            Self::KingSafety => "king safety",
            Self::Threats => "threats",
            Self::Space => "space",
            Self::Tempo => "having the move",
            Self::Scaling => "endgame scaling",
        }
    }
}

/// A named evaluation term: the unit explanations show ("rook mobility"). A term has one or
/// more fitted parameters, each a (middlegame, endgame) weight per unit of a count: one for a
/// simple count, one per entry for a table (mobility by number of squares).
struct TermMetadata {
    term: Term,
    family: Family,
    key: &'static str,
    label: &'static str,
    /// Textbook weights of the first parameter (the old fit's starting point).
    mg: f64,
    eg: f64,
    params: usize,
}

macro_rules! define_terms {
    ($($term:ident, $family:ident, $key:literal, $label:literal, $mg:expr, $eg:expr $(, $params:expr)?;)*) => {
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
        pub enum Term {
            $($term,)*
        }

        const TERMS: &[TermMetadata] = &[
            $(TermMetadata {
                term: Term::$term, family: Family::$family, key: $key, label: $label, mg: $mg, eg: $eg,
                params: 1 $(- 1 + $params)?,
            },)*
        ];
    };
}

define_terms! {
    PassedPawns, Passed, "passed_pawns", "passed pawns", 10.0, 20.0;
    PassedAdvance, Passed, "passed_advance", "passed-pawn advancement (squares)", 5.0, 15.0;
    IsolatedPawns, Pawns, "isolated_pawns", "isolated pawns", -10.0, -15.0;
    DoubledPawns, Pawns, "doubled_pawns", "doubled pawns", -10.0, -20.0;
    CentralPawns, Pawns, "central_pawns", "pawns in the centre", 15.0, 0.0;
    MobilityKnight, Mobility, "mobility_knight", "knight mobility", 4.0, 4.0;
    MobilityBishop, Mobility, "mobility_bishop", "bishop mobility", 5.0, 5.0;
    MobilityRook, Mobility, "mobility_rook", "rook mobility", 2.0, 4.0;
    MobilityQueen, Mobility, "mobility_queen", "queen mobility", 1.0, 2.0;
    BishopPair, Imbalance, "bishop_pair", "bishop pair", 30.0, 50.0;
    RookOpenFile, Pieces, "rook_open_file", "rooks on open files", 20.0, 10.0;
    RookHalfOpenFile, Pieces, "rook_half_open_file", "rooks on half-open files", 10.0, 5.0;
    RookSeventh, Pieces, "rook_seventh", "rooks on the 7th rank", 20.0, 30.0;
    KnightOutpost, Pieces, "knight_outpost", "knight outposts", 20.0, 10.0;
    UndevelopedMinors, Pieces, "undeveloped_minors", "undeveloped minor pieces", -15.0, 0.0;
    KingShield, KingSafety, "king_shield", "king pawn shield", 10.0, 0.0;
    KingZoneAttacks, KingSafety, "king_zone_attacks", "attacks on the king zone", -8.0, 0.0;
    KingOpenFiles, KingSafety, "king_open_files", "open files near the king", -15.0, 0.0;
    KingCentreDistance, Placement, "king_centre_distance", "king distance from the centre", 0.0, -10.0;
    KingStuckCentre, KingSafety, "king_stuck_centre", "uncastled king stuck in the centre", -25.0, 0.0;
    Tempo, Tempo, "tempo", "having the move", 10.0, 5.0;
    BadBishop, Pieces, "bad_bishop", "fixed pawns on own bishop's colour", -4.0, -8.0;
    UnstoppablePassers, Passed, "unstoppable_passers", "unstoppable passed pawns", 300.0, 500.0;
    KingPasserRace, Passed, "king_passer_race", "kings' distance to passed pawns", 0.0, 3.0;
    MaterialLead, Material, "material_lead", "material lead as pieces come off", 0.0, 15.0;
    PromotionNext, Passed, "promotion_next", "pawn about to queen", 700.0, 700.0;
    ThreatByPawn, Threats, "threat_by_pawn", "pieces attacked by a pawn", 80.0, 45.0;
    ThreatByLesser, Threats, "threat_by_lesser", "pieces attacked by a lesser piece", 50.0, 25.0;
    Hanging, Threats, "hanging", "undefended pieces under attack", 35.0, 20.0;
    KingDanger, KingSafety, "king_danger", "king danger (attack on the king zone, squared)", 100.0, 0.0;
    RestrictedPieces, Mobility, "restricted_pieces", "pieces with few safe squares (per missing square)", -10.0, -10.0;
    // The rebuilt evaluation (docs/plan-eval-rebuild.md). Textbook weight 0: they count only
    // when a weights file (version 2) gives them a weight.
    // Material, fitted (replaces the fixed piece values when any is weighted).
    MaterialPawn, Material, "material_pawn", "pawns", 0.0, 0.0;
    MaterialKnight, Material, "material_knight", "knights", 0.0, 0.0;
    MaterialBishop, Material, "material_bishop", "bishops", 0.0, 0.0;
    MaterialRook, Material, "material_rook", "rooks", 0.0, 0.0;
    MaterialQueen, Material, "material_queen", "queens", 0.0, 0.0;
    // Imbalance: piece values that depend on the rest of the material (knights and rooks per
    // piece and own pawn over five; the second rook).
    KnightPawns, Imbalance, "knight_pawns", "knights with many pawns", 0.0, 0.0;
    RookPawns, Imbalance, "rook_pawns", "rooks with many pawns", 0.0, 0.0;
    RookPair, Imbalance, "rook_pair", "redundant second rook", 0.0, 0.0;
    // Mobility by number of safe squares (not attacked by enemy pawns, not own pieces), one
    // entry per count; the display is the total of squares.
    KnightMobility, Mobility, "knight_mobility", "knight mobility", 0.0, 0.0, 9;
    BishopMobility, Mobility, "bishop_mobility", "bishop mobility", 0.0, 0.0, 14;
    RookMobility, Mobility, "rook_mobility", "rook mobility", 0.0, 0.0, 15;
    QueenMobility, Mobility, "queen_mobility", "queen mobility", 0.0, 0.0, 28;
    // Piece placement by named rules (centralised: rings from the edge; the king on the back two
    // ranks).
    KnightCentre, Placement, "knight_centre", "centralised knights", 0.0, 0.0;
    KnightRim, Placement, "knight_rim", "knights on the rim", 0.0, 0.0;
    BishopCentre, Placement, "bishop_centre", "centralised bishops", 0.0, 0.0;
    BishopLongDiagonal, Placement, "bishop_long_diagonal", "bishops on a long diagonal", 0.0, 0.0;
    KingCorner, KingSafety, "king_corner", "king tucked on a wing", 0.0, 0.0;
    // Pawns by how far they have advanced (relative ranks 3 to 7), centre files (c-f) or
    // wings (a, b, g, h).
    PawnAdvanceCentre, Pawns, "pawn_advance_centre", "advanced centre pawns", 0.0, 0.0, 5;
    PawnAdvanceWing, Pawns, "pawn_advance_wing", "advanced wing pawns", 0.0, 0.0, 5;
    // King safety. The attack on the enemy king is summed in danger units (each parameter's
    // middlegame weight is units per count) and squared (KING_ATTACK_DIVISOR); its endgame
    // weights are linear. Entries: KING_ATTACK_ENTRIES.
    KingAttack, KingSafety, "king_attack", "attack on the king", 0.0, 0.0, 17;
    // The nearest own pawn in front of the king on its file (entries 0-3) and on each file
    // beside it (4-7): one, two, three or more ranks ahead, or none.
    KingShelter, KingSafety, "king_shelter", "pawn shelter", 0.0, 0.0, 8;
    // The nearest enemy pawn in front of the king on those files: two, three, four or more
    // ranks ahead (entries 0-2), the same when our pawn blocks it (3-5).
    PawnStorm, KingSafety, "pawn_storm", "enemy pawn storm", 0.0, 0.0, 6;
    // Threats: enemy pieces attacked, by attacker (pawn, minor, rook, queen; entries 4 apart)
    // and target (knight, bishop, rook, queen).
    Threats, Threats, "threats", "enemy pieces attacked", 0.0, 0.0, 16;
    ThreatPawnPush, Threats, "threat_pawn_push", "pawn pushes that attack a piece", 0.0, 0.0;
    // Passed pawns, each by its relative rank (2nd to 7th: entries 0-5).
    PassedRank, Passed, "passed_rank", "passed pawns by rank", 0.0, 0.0, 6;
    PassedFree, Passed, "passed_free", "passed pawns with a free path", 0.0, 0.0, 6;
    PassedSafeAdvance, Passed, "passed_safe_advance", "passed pawns that can advance safely", 0.0, 0.0, 6;
    PassedKingDistance, Passed, "passed_king_distance", "kings' distance to passed pawns, by rank", 0.0, 0.0, 6;
    PassedBlockaded, Passed, "passed_blockaded", "blockaded passed pawns", 0.0, 0.0;
    PassedSupported, Passed, "passed_supported", "passed pawns defended by a pawn", 0.0, 0.0;
    // Pawn structure.
    BackwardPawns, Pawns, "backward_pawns", "backward pawns", 0.0, 0.0;
    BackwardOpen, Pawns, "backward_open", "backward pawns on a half-open file", 0.0, 0.0;
    ConnectedPawns, Pawns, "connected_pawns", "connected pawns", 0.0, 0.0, 6;
    PawnIslands, Pawns, "pawn_islands", "pawn islands", 0.0, 0.0;
    Holes, Pawns, "holes", "holes in the own camp", 0.0, 0.0;
    // Pieces.
    BishopOutpost, Pieces, "bishop_outpost", "bishop outposts", 0.0, 0.0;
    RookBehindPasser, Pieces, "rook_behind_passer", "rooks behind own passed pawns", 0.0, 0.0;
    MinorBehindPawn, Pieces, "minor_behind_pawn", "minor pieces shielded by a pawn", 0.0, 0.0;
    TrappedRook, Pieces, "trapped_rook", "rooks trapped by their own king", 0.0, 0.0;
    // Space: safe central squares in the own half, weighted by the pieces that can use them.
    Space, Space, "space", "space", 0.0, 0.0;
    // Endgame scaling: the endgame part of the score is multiplied by f = 1 - sum of the
    // weights (middlegame slot) of the drawish features of the side that is ahead,
    // clamped to [0, 1] (SCALING_ENTRIES). Its score is the change (scaled minus unscaled).
    EndgameScaling, Scaling, "endgame_scaling", "drawish ending", 0.0, 0.0, 6;
}

pub const TERM_COUNT: usize = TERMS.len();

const fn param_offsets() -> [usize; TERM_COUNT + 1] {
    let mut offsets = [0; TERM_COUNT + 1];
    let mut index = 0;
    while index < TERM_COUNT {
        offsets[index + 1] = offsets[index] + TERMS[index].params;
        index += 1;
    }
    offsets
}

/// Where each term's parameters start in the parameter list; the last entry is the total.
const PARAM_OFFSETS: [usize; TERM_COUNT + 1] = param_offsets();
/// The number of fitted parameters over all terms.
pub const PARAM_COUNT: usize = PARAM_OFFSETS[TERM_COUNT];

impl Term {
    pub fn name(self) -> &'static str {
        TERMS[self as usize].key
    }

    pub fn family(self) -> Family {
        TERMS[self as usize].family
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
pub struct Weights {
    labels: [Cow<'static, str>; TERM_COUNT],
    /// Each parameter's (middlegame, endgame) weight in centipawns per unit of its count.
    params: Vec<(f64, f64)>,
    /// Terms with a non-zero parameter; [`Self::breakdown`] counts only these where counting
    /// costs time (the threat terms).
    weighted: [bool; TERM_COUNT],
    /// Material comes from the fitted material terms (any weighted), not the fixed values.
    fitted_material: bool,
    pub scale: f64,
}

/// The first fit's file (version 1): one (middlegame, endgame) weight per term.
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

/// Version 2: every parameter of every term (`fit_eval.py`). Terms left out weigh nothing,
/// except fixed terms, which keep their textbook weight.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FitV2 {
    version: u32,
    scale: f64,
    terms: HashMap<String, TermFit>,
    #[serde(default, rename = "fit")]
    _fit: serde_json::Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TermFit {
    label: Option<String>,
    params: Vec<(f64, f64)>,
}

fn param_range(term: Term) -> std::ops::Range<usize> {
    PARAM_OFFSETS[term as usize]..PARAM_OFFSETS[term as usize + 1]
}

impl Weights {
    pub fn textbook() -> Self {
        let mut params = vec![(0.0, 0.0); PARAM_COUNT];
        for meta in TERMS {
            params[PARAM_OFFSETS[meta.term as usize]] = (meta.mg, meta.eg);
        }
        Self::new(
            std::array::from_fn(|index| Cow::Borrowed(TERMS[index].label)),
            params,
            1.0,
        )
    }

    fn new(labels: [Cow<'static, str>; TERM_COUNT], params: Vec<(f64, f64)>, scale: f64) -> Self {
        let weighted = std::array::from_fn(|index| {
            params[param_range(TERMS[index].term)]
                .iter()
                .any(|&(mg, eg)| mg != 0.0 || eg != 0.0)
        });
        let fitted_material = MATERIAL_TERMS
            .iter()
            .any(|&(term, _)| weighted[term as usize]);
        Self {
            labels,
            params,
            weighted,
            fitted_material,
            scale,
        }
    }

    pub fn from_json(json: &str) -> Result<Self, serde_json::Error> {
        let value: serde_json::Value = serde_json::from_str(json)?;
        if value.get("version").is_some() {
            return Self::from_v2(serde_json::from_value(value)?);
        }
        let mut fit: Fit = serde_json::from_value(value)?;
        let mut weights = Self::textbook();
        if !fit.enabled {
            return Ok(weights);
        }

        let Some(heldout) = fit.heldout else {
            return Err(serde::de::Error::missing_field("heldout"));
        };
        let mut labels = weights.labels.clone();
        for meta in TERMS {
            if meta.term.is_fixed() {
                continue;
            }
            let first = PARAM_OFFSETS[meta.term as usize];
            if let Some((label, mg, eg)) = fit.weights.remove(meta.key) {
                labels[meta.term as usize] = Cow::Owned(label);
                weights.params[first] = (mg, eg);
            } else {
                weights.params[first] = (0.0, 0.0);
            }
        }
        weights = Self::new(labels, weights.params, heldout.fitted.scale);
        Ok(weights)
    }

    fn from_v2(mut fit: FitV2) -> Result<Self, serde_json::Error> {
        use serde::de::Error;
        if fit.version != 2 {
            return Err(Error::custom(format!("weights version {}", fit.version)));
        }
        let textbook = Self::textbook();
        let mut labels = textbook.labels.clone();
        let mut params = vec![(0.0, 0.0); PARAM_COUNT];
        for meta in TERMS {
            let range = param_range(meta.term);
            if meta.term.is_fixed() {
                params[range.clone()].copy_from_slice(&textbook.params[range]);
                continue;
            }
            if let Some(term) = fit.terms.remove(meta.key) {
                if term.params.len() != meta.params {
                    return Err(Error::custom(format!(
                        "{}: {} parameters, the engine has {}",
                        meta.key,
                        term.params.len(),
                        meta.params
                    )));
                }
                params[range].copy_from_slice(&term.params);
                if let Some(label) = term.label {
                    labels[meta.term as usize] = Cow::Owned(label);
                }
            }
        }
        if let Some(key) = fit.terms.keys().next() {
            return Err(Error::custom(format!("no term {key}")));
        }
        Ok(Self::new(labels, params, fit.scale))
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
        &self.labels[term as usize]
    }

    /// The term's first (middlegame, endgame) weight in centipawns per unit.
    pub fn weight(&self, term: Term) -> (f64, f64) {
        self.params[PARAM_OFFSETS[term as usize]]
    }

    /// The same weights with every term's parameters multiplied by its factor in `scales`.
    pub fn scaled(&self, scales: &[f64; TERM_COUNT]) -> Self {
        let mut params = self.params.clone();
        for meta in TERMS {
            for param in &mut params[param_range(meta.term)] {
                param.0 *= scales[meta.term as usize];
                param.1 *= scales[meta.term as usize];
            }
        }
        Self::new(self.labels.clone(), params, self.scale)
    }

    pub fn evaluate(&self, position: &Chess) -> i32 {
        self.breakdown(position, position.turn()).total()
    }

    /// The evaluation by term. The threat terms are counted only when one of them has a
    /// weight (they cost a fifth of the evaluation's time); [`Self::breakdown_all`]
    /// counts every term.
    pub fn breakdown(&self, position: &Chess, us: Color) -> Breakdown {
        self.breakdown_with(position, us, &self.weighted)
    }

    /// [`Self::breakdown`] with every term counted, weighted or not (the weight fit's input).
    pub fn breakdown_all(&self, position: &Chess, us: Color) -> Breakdown {
        self.breakdown_with(position, us, &[true; TERM_COUNT])
    }

    fn breakdown_with(&self, position: &Chess, us: Color, count: &[bool; TERM_COUNT]) -> Breakdown {
        let phase = game_phase(position);
        let maps = needs_maps(count).then(|| attack_maps(position.board()));
        let ours = side_counts(position, us, count, maps.as_ref());
        let theirs = side_counts(position, !us, count, maps.as_ref());
        // The endgame part of the score, for endgame scaling.
        let endgame_share = f64::from(MAX_PHASE - phase) / f64::from(MAX_PHASE);
        let mut endgame_total = 0.0;
        let mut terms: [TermScore; TERM_COUNT] = std::array::from_fn(|index| {
            let term = TERMS[index].term;
            let mut value = 0.0;
            if term == Term::EndgameScaling {
                // Scored below, from the other terms' endgame part.
            } else if is_danger(term) {
                // Middlegame: each side's summed units through the curve; endgame: linear.
                let (mut units_ours, mut units_theirs, mut endgame) = (0.0, 0.0, 0.0);
                for param in param_range(term) {
                    let (mg, eg) = self.params[param];
                    units_ours += ours.params[param] * mg;
                    units_theirs += theirs.params[param] * mg;
                    endgame += (ours.params[param] - theirs.params[param]) * eg;
                }
                let middlegame = danger_curve(units_ours) - danger_curve(units_theirs);
                value = (middlegame * f64::from(phase) + endgame * f64::from(MAX_PHASE - phase))
                    / f64::from(MAX_PHASE);
                endgame_total += endgame * endgame_share;
            } else {
                for param in param_range(term) {
                    let (mg, eg) = self.params[param];
                    let blended = (mg * f64::from(phase) + eg * f64::from(MAX_PHASE - phase))
                        / f64::from(MAX_PHASE);
                    value += (ours.params[param] - theirs.params[param]) * blended;
                    endgame_total +=
                        (ours.params[param] - theirs.params[param]) * eg * endgame_share;
                }
            }
            TermScore {
                term,
                ours: ours.display[index],
                theirs: theirs.display[index],
                cp: value.round_ties_even() as i32,
            }
        });
        let scaling = Term::EndgameScaling as usize;
        if self.weighted[scaling] && count[scaling] {
            if !self.fitted_material {
                endgame_total +=
                    f64::from(material(position, us) - material(position, !us)) * endgame_share;
            }
            let ahead = if endgame_total >= 0.0 { &ours } else { &theirs };
            let reduction: f64 = param_range(Term::EndgameScaling)
                .map(|param| self.params[param].0 * ahead.params[param])
                .sum();
            let factor = (1.0 - reduction).clamp(0.0, 1.0);
            terms[scaling].cp = (endgame_total * (factor - 1.0)).round_ties_even() as i32;
            // One factor for the whole score: shown on both sides.
            terms[scaling].ours = factor;
            terms[scaling].theirs = factor;
        }
        // Fitted material is reported as material, not among the terms.
        let material = if self.fitted_material {
            MATERIAL_TERMS
                .iter()
                .map(|&(term, _)| std::mem::replace(&mut terms[term as usize].cp, 0))
                .sum()
        } else {
            material(position, us) - material(position, !us)
        };
        Breakdown {
            phase,
            material,
            terms,
        }
    }
}

/// Every parameter's count for both sides (`color` first), with the game phase: what the
/// fit (`fit_eval.py`) needs from a position.
pub fn param_counts(position: &Chess, color: Color) -> (i32, ParamCounts, ParamCounts) {
    let all = [true; TERM_COUNT];
    let maps = attack_maps(position.board());
    (
        game_phase(position),
        side_counts(position, color, &all, Some(&maps)).params,
        side_counts(position, !color, &all, Some(&maps)).params,
    )
}

pub type ParamCounts = [f64; PARAM_COUNT];

/// Each term's parameters in order: (term key, parameter index within the term).
pub fn param_names() -> impl Iterator<Item = (&'static str, usize)> {
    TERMS
        .iter()
        .flat_map(|meta| (0..meta.params).map(move |index| (meta.key, index)))
}

/// One side's counts: per parameter (what the weights multiply), and per term the value an
/// explanation shows ("12 squares").
struct Counts {
    params: ParamCounts,
    display: [f64; TERM_COUNT],
}

impl Counts {
    fn new() -> Self {
        Self {
            params: [0.0; PARAM_COUNT],
            display: [0.0; TERM_COUNT],
        }
    }

    /// Adds to a single-parameter term.
    fn add(&mut self, term: Term, amount: f64) {
        self.params[PARAM_OFFSETS[term as usize]] += amount;
        self.display[term as usize] += amount;
    }

    fn set(&mut self, term: Term, amount: f64) {
        self.params[PARAM_OFFSETS[term as usize]] = amount;
        self.display[term as usize] = amount;
    }

    /// Adds `amount` to a table term's entry `index`, and `shown` to the term's display.
    fn add_at(&mut self, term: Term, index: usize, amount: f64, shown: f64) {
        let range = param_range(term);
        let param = (range.start + index).min(range.end - 1);
        self.params[param] += amount;
        self.display[term as usize] += shown;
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

/// What each of [`Term::KingAttack`]'s parameters counts (for `fit_eval.py` and the report).
pub const KING_ATTACK_ENTRIES: [&str; 17] = [
    "knights attacking the zone",
    "bishops attacking the zone",
    "rooks attacking the zone",
    "queens attacking the zone",
    "zone squares attacked by knights",
    "zone squares attacked by bishops",
    "zone squares attacked by rooks",
    "zone squares attacked by queens",
    "safe knight checks",
    "safe bishop checks",
    "safe rook checks",
    "safe queen checks",
    "unsafe checks",
    "weak zone squares",
    "no queen",
    "defending minor pieces",
    "constant",
];

/// What each of [`Term::EndgameScaling`]'s parameters counts, for the side that is ahead.
pub const SCALING_ENTRIES: [&str; 6] = [
    "opposite-coloured bishops, only pawns besides",
    "opposite-coloured bishops, with other pieces",
    "no pawns, ahead by less than a rook",
    "all pawns on one wing",
    "rook ending",
    "few pawns (4 minus pawns, quarters)",
];

/// `color`'s drawish features if it were the side ahead, in [`SCALING_ENTRIES`] order.
fn scaling_features(board: &Board, color: Color, counts: &mut Counts) {
    let own = board.by_color(color);
    let pawns = board.pawns() & own;
    let bishops = board.bishops();
    let white_bishops = bishops & board.white();
    let black_bishops = bishops & board.black();
    let opposite = white_bishops.count() == 1
        && black_bishops.count() == 1
        && Bitboard::DARK_SQUARES.contains(white_bishops.first().expect("one bishop"))
            != Bitboard::DARK_SQUARES.contains(black_bishops.first().expect("one bishop"));
    let others = (board.knights() | board.rooks() | board.queens()).any();
    let queenside = (pawns
        & (Bitboard::from_file(File::A)
            | Bitboard::from_file(File::B)
            | Bitboard::from_file(File::C)
            | Bitboard::from_file(File::D)))
    .count();
    let one_wing = pawns.any() && (queenside == 0 || queenside == pawns.count());
    // No pawns: drawish only when the material lead is small (K+Q v K is no draw; a rook
    // against three pawns can be). Unrestricted, it made promoting lower the score.
    let pieces_value = |side: Bitboard| -> i32 {
        [
            Role::Pawn,
            Role::Knight,
            Role::Bishop,
            Role::Rook,
            Role::Queen,
        ]
        .into_iter()
        .map(|role| (board.by_role(role) & side).count() as i32 * material_value(role))
        .sum()
    };
    let small_lead =
        pieces_value(own) - pieces_value(board.by_color(!color)) < material_value(Role::Rook);
    let rook_ending = (board.rooks() & board.white()).count() == 1
        && (board.rooks() & board.black()).count() == 1
        && (board.knights() | board.bishops() | board.queens()).is_empty();
    let features = [
        f64::from(opposite && !others),
        f64::from(opposite && others),
        f64::from(pawns.is_empty() && small_lead),
        f64::from(one_wing),
        f64::from(rook_ending),
        f64::from((4 - pawns.count() as i32).max(0)) / 4.0,
    ];
    for (index, value) in features.into_iter().enumerate() {
        counts.add_at(Term::EndgameScaling, index, value, 0.0);
    }
}

/// Danger units squared and divided by this give centipawns (middlegame).
pub const KING_ATTACK_DIVISOR: f64 = 1000.0;

/// Terms whose middlegame part is a curve of their summed units, not a sum of counts.
fn is_danger(term: Term) -> bool {
    term == Term::KingAttack
}

fn danger_curve(units: f64) -> f64 {
    units.max(0.0).powi(2) / KING_ATTACK_DIVISOR
}

/// `color`'s attack on the enemy king, in [`KING_ATTACK_ENTRIES`] order.
fn king_attack(
    board: &Board,
    color: Color,
    ours: &AttackMap,
    theirs: &AttackMap,
    counts: &mut Counts,
) {
    let own = board.by_color(color);
    let king = board.king_of(!color).expect("standard chess king");
    let zone = attacks::king_attacks(king).with(king);
    let occupied = board.occupied();
    let safe = !theirs.all & !own;
    let mut entry = [0.0; 17];
    let mut attackers = 0.0;
    for (index, role) in [Role::Knight, Role::Bishop, Role::Rook, Role::Queen]
        .into_iter()
        .enumerate()
    {
        let checking = attacks::attacks(
            king,
            Piece {
                role,
                color: !color,
            },
            occupied,
        );
        for square in own & board.by_role(role) {
            let reach = attacks::attacks(square, Piece { role, color }, occupied);
            if (reach & zone).any() {
                entry[index] += 1.0;
                attackers += 1.0;
                entry[4 + index] += (reach & zone).count() as f64;
            }
            entry[8 + index] += (reach & checking & safe).count() as f64;
            entry[12] += (reach & checking & !safe & !own).count() as f64;
        }
    }
    entry[13] = (zone & ours.all & !theirs.pawns & !theirs.minors & !theirs.rooks).count() as f64;
    entry[14] = f64::from((own & board.queens()).is_empty());
    let defenders = board.by_color(!color) & (board.knights() | board.bishops());
    entry[15] = defenders
        .into_iter()
        .filter(|&square| {
            let role = board.role_at(square).expect("occupied square");
            (attacks::attacks(
                square,
                Piece {
                    role,
                    color: !color,
                },
                occupied,
            ) & zone)
                .any()
        })
        .count() as f64;
    entry[16] = 1.0;
    for (index, &value) in entry.iter().enumerate() {
        counts.add_at(Term::KingAttack, index, value, 0.0);
    }
    counts.display[Term::KingAttack as usize] = attackers;
}

/// `color`'s own king: the pawn shelter and the enemy pawn storm in front of it.
fn king_shelter(board: &Board, color: Color, counts: &mut Counts) {
    let king = board.king_of(color).expect("standard chess king");
    let king_rank = relative_rank(king, color);
    let own_pawns = board.pawns() & board.by_color(color);
    let enemy_pawns = board.pawns() & board.by_color(!color);
    for step in -1..=1 {
        let Some(file) = king.file().offset(step) else {
            continue;
        };
        let ahead = |pawns: Bitboard| {
            (pawns & Bitboard::from_file(file))
                .into_iter()
                .map(|square| relative_rank(square, color) - king_rank)
                .filter(|&distance| distance >= 1)
                .min()
        };
        let base = if step == 0 { 0 } else { 4 };
        let shelter = ahead(own_pawns);
        let index = shelter.map_or(3, |distance| (distance.min(3) - 1) as usize);
        counts.add_at(
            Term::KingShelter,
            base + index,
            1.0,
            f64::from(shelter.is_some()),
        );
        if let Some(distance) = ahead(enemy_pawns) {
            let blocked = shelter.is_some_and(|own| own < distance);
            let index = (distance.clamp(2, 4) - 2) as usize + if blocked { 3 } else { 0 };
            counts.add_at(Term::PawnStorm, index, 1.0, 1.0);
        }
    }
}

/// A pawn of `color` on `square` is passed: no enemy pawn ahead on its file or beside it.
fn is_passed(square: Square, color: Color, enemy_pawns: Bitboard) -> bool {
    let ahead = ranks_ahead(square, color);
    (ahead & (Bitboard::from_file(square.file()) | adjacent_files(square.file())) & enemy_pawns)
        .is_empty()
}

/// Threats, passed pawns, pawn structure, pieces and space (the rebuild's steps 4 and 5).
fn structure_terms(
    position: &Chess,
    color: Color,
    ours: &AttackMap,
    theirs: &AttackMap,
    counts: &mut Counts,
) {
    use Term::*;

    let board = position.board();
    let own = board.by_color(color);
    let enemy = board.by_color(!color);
    let occupied = board.occupied();
    let pawns = board.pawns() & own;
    let enemy_pawns = board.pawns() & enemy;
    let step = if color == Color::White { 8 } else { -8 };
    let own_king = board.king_of(color).expect("standard chess king");
    let enemy_king = board.king_of(!color).expect("standard chess king");

    // Threats.
    let targets = [Role::Knight, Role::Bishop, Role::Rook, Role::Queen];
    for (attacker, reach) in [ours.pawns, ours.minors, ours.rooks, ours.queens]
        .into_iter()
        .enumerate()
    {
        for (target, role) in targets.into_iter().enumerate() {
            let attacked = (reach & enemy & board.by_role(role)).count();
            counts.add_at(
                Threats,
                4 * attacker + target,
                attacked as f64,
                attacked as f64,
            );
        }
    }
    let pieces = enemy & !board.pawns() & !board.kings();
    let pushes = pawns
        .into_iter()
        .filter_map(|square| square.offset(step))
        .filter(|&to| {
            !occupied.contains(to) && (!theirs.pawns.contains(to) || ours.pawns.contains(to))
        })
        .filter(|&to| !theirs.all.contains(to) || ours.all.contains(to))
        .fold(Bitboard::EMPTY, |mask, to| {
            mask | attacks::pawn_attacks(color, to)
        });
    counts.add(ThreatPawnPush, (pushes & pieces).count() as f64);

    // Passed pawns and pawn structure.
    let defended_by_pawn = ours.pawns;
    for square in pawns {
        let rank = relative_rank(square, color);
        let file = Bitboard::from_file(square.file());
        let neighbours = adjacent_files(square.file());
        let index = (rank - 1).clamp(0, 5) as usize;
        if is_passed(square, color, enemy_pawns) {
            counts.add_at(PassedRank, index, 1.0, 1.0);
            let ahead = ranks_ahead(square, color) & file;
            if (ahead & occupied).is_empty() {
                counts.add_at(PassedFree, index, 1.0, 1.0);
            }
            if let Some(next) = square.offset(step) {
                if (enemy & !board.pawns()).contains(next) {
                    counts.add(PassedBlockaded, 1.0);
                }
                if !occupied.contains(next)
                    && (!theirs.all.contains(next) || ours.all.contains(next))
                {
                    counts.add_at(PassedSafeAdvance, index, 1.0, 1.0);
                }
                let distance = enemy_king.distance(next) as i32 - own_king.distance(next) as i32;
                counts.add_at(
                    PassedKingDistance,
                    index,
                    f64::from(distance),
                    f64::from(distance),
                );
            }
            if defended_by_pawn.contains(square) {
                counts.add(PassedSupported, 1.0);
            }
            for rook in board.rooks() & own & file {
                if relative_rank(rook, color) < rank {
                    counts.add(RookBehindPasser, 1.0);
                }
            }
        }
        let side_by_side = (pawns & neighbours & Bitboard::from_rank(square.rank())).any();
        if side_by_side || defended_by_pawn.contains(square) {
            counts.add_at(ConnectedPawns, index, 1.0, 1.0);
        }
        // Backward: no own pawn beside it on its rank or behind, and its next square is
        // attacked by an enemy pawn.
        let supporters = (pawns & neighbours)
            .into_iter()
            .any(|other| relative_rank(other, color) <= rank);
        if !supporters
            && square
                .offset(step)
                .is_some_and(|next| theirs.pawns.contains(next))
        {
            counts.add(BackwardPawns, 1.0);
            if (ranks_ahead(square, color) & file & enemy_pawns).is_empty() {
                counts.add(BackwardOpen, 1.0);
            }
        }
    }
    // Files with pawns as bits (file a = bit 0); an island starts at a file whose left
    // neighbour has none.
    let file_bits = (0..8u32).fold(0u32, |bits, index| {
        bits | (u32::from((pawns & Bitboard::from_file(File::new(index))).any()) << index)
    });
    let islands = (file_bits & !(file_bits << 1)).count_ones();
    counts.add(PawnIslands, f64::from(islands));
    // Holes: centre squares on our 3rd and 4th ranks that no own pawn can ever guard (none on
    // the files beside them at or behind their rank).
    let mut holes = 0;
    for file in [File::C, File::D, File::E, File::F] {
        let beside = pawns & adjacent_files(file);
        // The most backward pawn beside the file, in relative ranks (8 if none).
        let lowest = beside
            .into_iter()
            .map(|pawn| relative_rank(pawn, color))
            .min()
            .unwrap_or(8);
        holes += (lowest >= 2) as i32 + (lowest >= 3) as i32;
    }
    counts.add(Holes, f64::from(holes));

    // Pieces.
    for square in board.bishops() & own {
        let defended = attacks::pawn_attacks(!color, square) & pawns;
        let chasers = ranks_ahead(square, color) & adjacent_files(square.file()) & enemy_pawns;
        if (3..=5).contains(&relative_rank(square, color)) && defended.any() && chasers.is_empty() {
            counts.add(BishopOutpost, 1.0);
        }
    }
    for square in (board.knights() | board.bishops()) & own {
        if square
            .offset(step)
            .is_some_and(|front| pawns.contains(front))
        {
            counts.add(MinorBehindPawn, 1.0);
        }
    }
    for rook in board.rooks() & own {
        let mobility = (attacks::rook_attacks(rook, occupied) & !own).count();
        let king_side = own_king.file() >= File::E;
        let trapped_side = if king_side {
            rook.file() > own_king.file()
        } else {
            rook.file() < own_king.file()
        };
        if mobility <= 3
            && relative_rank(rook, color) == 0
            && relative_rank(own_king, color) == 0
            && trapped_side
        {
            counts.add(TrappedRook, 1.0);
        }
    }

    // Space.
    let centre_files = [File::C, File::D, File::E, File::F]
        .into_iter()
        .fold(Bitboard::EMPTY, |mask, file| {
            mask | Bitboard::from_file(file)
        });
    let own_half = [1, 2, 3].into_iter().fold(Bitboard::EMPTY, |mask, rank| {
        mask | Bitboard::from_rank(color.relative_rank(Rank::new(rank)))
    });
    let safe = centre_files & own_half & !pawns & !theirs.pawns;
    let behind = pawns.into_iter().fold(Bitboard::EMPTY, |mask, pawn| {
        mask | (Bitboard::from_file(pawn.file())
            & !ranks_ahead(pawn, color)
            & !Bitboard::from_square(pawn))
    });
    let pieces = (own & !board.pawns() & !board.kings()).count();
    let weighted = (safe.count() + (safe & behind).count()) * pieces;
    counts.add(Space, weighted as f64 / 8.0);
}

/// The fitted material terms, in piece order.
const MATERIAL_TERMS: [(Term, Role); 5] = [
    (Term::MaterialPawn, Role::Pawn),
    (Term::MaterialKnight, Role::Knight),
    (Term::MaterialBishop, Role::Bishop),
    (Term::MaterialRook, Role::Rook),
    (Term::MaterialQueen, Role::Queen),
];

/// Rings from the edge: 0 on the edge, 3 on the four centre squares.
fn centrality(square: Square) -> i32 {
    let file = square.file().to_u32() as i32;
    let rank = square.rank().to_u32() as i32;
    3 - (2 * file - 7).abs().max((2 * rank - 7).abs()) / 2
}

fn rebuilt_terms(position: &Chess, color: Color, count: &[bool; TERM_COUNT], counts: &mut Counts) {
    use Term::*;

    let board = position.board();
    let own = board.by_color(color);
    let pawns = board.pawns() & own;
    let enemy_pawns = board.pawns() & board.by_color(!color);
    let own_pawn_count = pawns.count() as i32;

    if MATERIAL_TERMS.iter().any(|&(term, _)| count[term as usize]) {
        for (term, role) in MATERIAL_TERMS {
            counts.add(term, (own & board.by_role(role)).count() as f64);
        }
    }
    let knights = (own & board.knights()).count() as i32;
    let rooks = (own & board.rooks()).count() as i32;
    counts.add(KnightPawns, f64::from(knights * (own_pawn_count - 5)));
    counts.add(RookPawns, f64::from(rooks * (own_pawn_count - 5)));
    counts.add(RookPair, f64::from(rooks >= 2));

    let pawn_attacks = enemy_pawns
        .into_iter()
        .fold(Bitboard::EMPTY, |mask, square| {
            mask | attacks::pawn_attacks(!color, square)
        });
    for (role, term) in [
        (Role::Knight, KnightMobility),
        (Role::Bishop, BishopMobility),
        (Role::Rook, RookMobility),
        (Role::Queen, QueenMobility),
    ] {
        if !count[term as usize] {
            continue;
        }
        for square in own & board.by_role(role) {
            let mask = attacks::attacks(square, Piece { role, color }, board.occupied());
            let squares = (mask & !own & !pawn_attacks).count();
            counts.add_at(term, squares, 1.0, squares as f64);
        }
    }

    for square in own & board.knights() {
        counts.add(KnightCentre, f64::from(centrality(square)));
        counts.add(KnightRim, f64::from(centrality(square) == 0));
    }
    for square in own & board.bishops() {
        counts.add(BishopCentre, f64::from(centrality(square)));
        let (file, rank) = (square.file().to_u32(), square.rank().to_u32());
        counts.add(
            BishopLongDiagonal,
            f64::from(file == rank || file + rank == 7),
        );
    }
    let king = board.king_of(color).expect("standard chess king");
    counts.add(
        KingCorner,
        f64::from(!matches!(king.file(), File::D | File::E) && relative_rank(king, color) <= 1),
    );
    for square in pawns {
        let rank = relative_rank(square, color);
        if rank >= 2 {
            let term = if matches!(square.file(), File::C | File::D | File::E | File::F) {
                PawnAdvanceCentre
            } else {
                PawnAdvanceWing
            };
            counts.add_at(term, (rank - 2) as usize, 1.0, 1.0);
        }
    }
}

/// The terms [`threats`] counts.
const THREAT_TERMS: [Term; 5] = [
    Term::ThreatByPawn,
    Term::ThreatByLesser,
    Term::Hanging,
    Term::KingDanger,
    Term::RestrictedPieces,
];

/// Both sides' attack maps (White, Black), built once per evaluation for the terms that use
/// them (threats, king attack).
type Maps = [AttackMap; 2];

fn needs_maps(count: &[bool; TERM_COUNT]) -> bool {
    count[Term::KingAttack as usize]
        || THREAT_TERMS.iter().any(|&term| count[term as usize])
        || structure_counted(count)
}

fn structure_counted(count: &[bool; TERM_COUNT]) -> bool {
    (Term::Threats as usize..=Term::Space as usize).any(|index| count[index])
}

fn attack_maps(board: &Board) -> Maps {
    [
        attack_map(board, Color::White),
        attack_map(board, Color::Black),
    ]
}

fn maps_of(maps: &Maps, color: Color) -> (&AttackMap, &AttackMap) {
    match color {
        Color::White => (&maps[0], &maps[1]),
        Color::Black => (&maps[1], &maps[0]),
    }
}

fn side_counts(
    position: &Chess,
    color: Color,
    count: &[bool; TERM_COUNT],
    maps: Option<&Maps>,
) -> Counts {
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
    let mut counts = Counts::new();
    let mut add = |term: Term, amount: i32| counts.add(term, f64::from(amount));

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
        if !count[term as usize] {
            continue;
        }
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
    if count[KingZoneAttacks as usize] {
        let zone = attacks::king_attacks(king).with(king);
        let zone_attacks: usize = zone
            .into_iter()
            .map(|square| board.attacks_to(square, !color, board.occupied()).count())
            .sum();
        add(KingZoneAttacks, zone_attacks as i32);
    }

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

    if THREAT_TERMS.iter().any(|&term| count[term as usize]) {
        let (ours, theirs) = maps_of(maps.expect("attack maps"), color);
        threats(board, color, ours, theirs, &mut counts);
    }

    if (Term::MaterialPawn as usize..=Term::PawnAdvanceWing as usize).any(|index| count[index]) {
        rebuilt_terms(position, color, count, &mut counts);
    }
    if count[KingAttack as usize] {
        let (ours, theirs) = maps_of(maps.expect("attack maps"), color);
        king_attack(board, color, ours, theirs, &mut counts);
    }
    if count[KingShelter as usize] || count[PawnStorm as usize] {
        king_shelter(board, color, &mut counts);
    }
    if structure_counted(count) {
        let (ours, theirs) = maps_of(maps.expect("attack maps"), color);
        structure_terms(position, color, ours, theirs, &mut counts);
    }
    if count[EndgameScaling as usize] {
        scaling_features(board, color, &mut counts);
    }

    counts.set(Tempo, f64::from(position.turn() == color));
    let lead = material(position, color) - material(position, !color);
    counts.set(MaterialLead, f64::from(lead.max(0)) / 100.0);
    if position.turn() != color {
        counts.set(PromotionNext, f64::from(promotion_next(position)));
    }
    counts
}

/// The squares each kind of piece of one side attacks.
struct AttackMap {
    pawns: Bitboard,
    minors: Bitboard,
    rooks: Bitboard,
    queens: Bitboard,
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
    let queens = union(Role::Queen);
    AttackMap {
        pawns,
        minors,
        rooks,
        queens,
        all: pawns | minors | rooks | queens | union(Role::King),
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
fn threats(board: &Board, color: Color, ours: &AttackMap, theirs: &AttackMap, counts: &mut Counts) {
    use Term::*;

    let own = board.by_color(color);
    let enemy = board.by_color(!color);
    let pieces = enemy & !board.pawns() & !board.kings();
    counts.set(ThreatByPawn, (ours.pawns & pieces).count() as f64);
    let lesser = (ours.minors & enemy & (board.rooks() | board.queens()))
        | (ours.rooks & enemy & board.queens());
    counts.set(ThreatByLesser, lesser.count() as f64);
    counts.set(Hanging, (ours.all & pieces & !theirs.all).count() as f64);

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
    counts.set(
        KingDanger,
        f64::from(danger.max(0)).powi(2) / 4096.0 / 100.0,
    );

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
    counts.set(RestrictedPieces, f64::from(missing));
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
