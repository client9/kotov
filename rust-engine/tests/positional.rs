use human_chess::{
    candidates::generate,
    game::Game,
    positional::{Term, Weights, game_phase},
    search::win_probability,
};
use serde::{Deserialize, Serialize};
use shakmaty::{Color, Position};

mod support;
use support::moves;

#[derive(Deserialize, Serialize)]
struct Fixture {
    fen: String,
    phase: i32,
    material: i32,
    fitted_total: i32,
    textbook_total: i32,
    /// (term, ours, theirs, cp with the fitted weights, cp with the textbook weights)
    terms: Vec<(String, f64, f64, i32, i32)>,
}

#[test]
fn every_term_matches_the_golden_fixture() {
    let fitted = Weights::fitted();
    let textbook = Weights::textbook();
    assert_eq!(fitted.scale, 1.6);
    let mut golden = support::Golden::open("positional.jsonl");
    for case in golden.cases::<Fixture>() {
        let game = Game::from_fen(&case.fen).unwrap_or_else(|err| panic!("{}: {err}", case.fen));
        let position = game.position();
        let actual = fitted.breakdown(position, position.turn());
        let conventional = textbook.breakdown(position, position.turn());
        assert_eq!(
            fitted.breakdown(position, !position.turn()).total(),
            -actual.total()
        );
        let found = Fixture {
            fen: case.fen.clone(),
            phase: actual.phase,
            material: actual.material,
            fitted_total: actual.total(),
            textbook_total: conventional.total(),
            terms: actual
                .terms
                .iter()
                .zip(&conventional.terms)
                .map(|(term, textbook)| {
                    (
                        term.term.name().to_owned(),
                        term.ours,
                        term.theirs,
                        term.cp,
                        textbook.cp,
                    )
                })
                .collect(),
        };
        if golden.updating() {
            golden.record(&found);
            continue;
        }
        assert_eq!(
            (found.phase, found.material),
            (case.phase, case.material),
            "{}",
            case.fen
        );
        // The fixture pins the terms it records; terms added since (the rebuilt evaluation's,
        // unweighted in the bundled file) must score nothing.
        assert!(found.terms.len() >= case.terms.len());
        for (found, expected) in found.terms.iter().zip(&case.terms) {
            assert_eq!(found, expected, "{}", case.fen);
        }
        for extra in &found.terms[case.terms.len()..] {
            assert_eq!((extra.3, extra.4), (0, 0), "{}: {}", case.fen, extra.0);
        }
        assert_eq!(
            (found.fitted_total, found.textbook_total),
            (case.fitted_total, case.textbook_total),
            "{}",
            case.fen
        );
    }
    golden.finish();
}

#[test]
fn fitted_weights_handle_disabled_missing_and_fixed_terms() {
    let disabled = Weights::from_json(r#"{"use":false}"#).unwrap();
    assert_eq!(disabled.evaluate(Game::default().position()), 10);

    let weights = Weights::from_json(
        r#"{
        "use":true, "heldout":{"fitted":{"scale":0.75}},
        "weights":{"promotion_next":["bad weight",0,0]}
    }"#,
    )
    .unwrap();
    assert_eq!(weights.scale, 0.75);
    assert_eq!(weights.evaluate(Game::default().position()), 0);
    let promotes = Game::from_fen("8/P7/7k/8/8/8/8/K7 b - - 0 1").unwrap();
    assert_eq!(weights.label(Term::PromotionNext), "pawn about to queen");
    assert_eq!(weights.evaluate(promotes.position()), -800);
}

/// positional.promotion_next(board, color): `color`'s pawns that queen next move whatever
/// the opponent (to move) plays quietly.
fn promotion_next(fen: &str, color: Color) -> f64 {
    let game = Game::from_fen(fen).unwrap();
    let breakdown = Weights::fitted().breakdown(game.position(), color);
    breakdown
        .terms
        .iter()
        .find(|term| term.term == Term::PromotionNext)
        .unwrap()
        .ours
}

#[test]
fn promotion_next_counts_a_pawn_no_quiet_reply_stops() {
    // White's a7 pawn queens next move and nothing Black plays stops it.
    assert_eq!(
        promotion_next("8/P7/7k/8/8/8/8/K7 b - - 0 1", Color::White),
        1.0
    );
    // A quiet reply stops it: ...Rb8 (or ...Ra2) guards the queening square.
    assert_eq!(
        promotion_next("8/P7/7k/8/8/8/1r6/7K b - - 0 1", Color::White),
        0.0
    );
    // Only checks stop it (...Nb6+ or ...Nf6+ against Kd5): checks only delay it (00EUu).
    assert_eq!(
        promotion_next("8/P2n4/7k/3K4/8/8/8/8 b - - 0 1", Color::White),
        1.0
    );
    // No pawn on the 7th, or the queening square is guarded now.
    assert_eq!(
        promotion_next("8/8/P6k/8/8/8/8/K7 b - - 0 1", Color::White),
        0.0
    );
    assert_eq!(
        promotion_next("r7/P7/7k/8/8/8/8/K7 b - - 0 1", Color::White),
        0.0
    );
    // After ...g2+ (Kf1), g1=Q is lost to Bxg1, and gxf1=Q would take the king: no
    // promotion (the old Python engine counted the king capture until the Rust port found it).
    assert_eq!(
        promotion_next(
            "6k1/5p2/4p3/P1B5/2P1P2P/5n2/Rb2r1p1/5K2 w - - 1 35",
            Color::Black
        ),
        0.0
    );
}

// Term counts and the evaluation.

/// `color`'s count of `term`.
fn count_in(game: &Game, color: Color, term: Term) -> f64 {
    let breakdown = Weights::fitted().breakdown_all(game.position(), color);
    breakdown.terms[term as usize].ours
}

fn count(fen: &str, term: Term) -> f64 {
    count_in(&Game::from_fen(fen).unwrap(), Color::White, term)
}

#[test]
fn the_start_position_is_symmetric() {
    let game = Game::default();
    let breakdown = Weights::fitted().breakdown(game.position(), Color::White);
    for term in &breakdown.terms {
        if term.term == Term::Tempo {
            assert_eq!((term.ours, term.theirs), (1.0, 0.0)); // White has the move
        } else {
            assert_eq!(term.ours, term.theirs, "{}", term.term.name());
        }
    }
    assert_eq!(game_phase(game.position()), 24);
    assert_eq!(count_in(&game, Color::White, Term::UndevelopedMinors), 4.0);
    assert_eq!(count_in(&game, Color::White, Term::KingShield), 3.0);
}

#[test]
fn passed_isolated_and_doubled_pawns() {
    // White pawns a2, c4, c5, e5; Black pawn d7.
    let fen = "4k3/3p4/8/2P1P3/2P5/8/P7/4K3 w - - 0 1";
    assert_eq!(count(fen, Term::DoubledPawns), 1.0); // the two c-pawns
    assert_eq!(count(fen, Term::IsolatedPawns), 4.0); // no White pawns on b, d or f
    // Only a2 is passed: d7 is ahead on a file next to c4/c5 and e5.
    assert_eq!(count(fen, Term::PassedPawns), 1.0);
    assert_eq!(count(fen, Term::PassedAdvance), 0.0); // a2 is on its starting rank
}

#[test]
fn passed_pawn_advancement() {
    let fen = "4k3/8/1P6/8/8/8/8/4K3 w - - 0 1";
    assert_eq!(count(fen, Term::PassedPawns), 1.0);
    assert_eq!(count(fen, Term::PassedAdvance), 4.0); // b6: rank 6 -> 4 squares
    let black = Game::from_fen("4k3/8/8/8/8/1p6/8/4K3 b - - 0 1").unwrap();
    assert_eq!(count_in(&black, Color::Black, Term::PassedAdvance), 4.0); // b3, mirrored
}

#[test]
fn rooks_on_files_and_the_seventh() {
    // White rooks on d1 and e7: both files have no pawns (open); e7 is the 7th rank.
    let fen = "7k/4R3/8/8/8/8/P7/3RK3 w - - 0 1";
    assert_eq!(count(fen, Term::RookOpenFile), 2.0);
    assert_eq!(count(fen, Term::RookSeventh), 1.0);
    let fen = "4k3/4p3/8/8/8/8/8/4RK2 w - - 0 1";
    assert_eq!(count(fen, Term::RookHalfOpenFile), 1.0);
    assert_eq!(count(fen, Term::RookOpenFile), 0.0);
}

#[test]
fn knight_outpost() {
    // Nd5 defended by e4, no black c/e pawns that can attack it.
    assert_eq!(
        count("4k3/8/8/3N4/4P3/8/8/4K3 w - - 0 1", Term::KnightOutpost),
        1.0
    );
    // A black e7 pawn could play ...e6: not an outpost.
    assert_eq!(
        count("4k3/4p3/8/3N4/4P3/8/8/4K3 w - - 0 1", Term::KnightOutpost),
        0.0
    );
}

#[test]
fn mobility_excludes_squares_hit_by_enemy_pawns() {
    // ...d7 covers c6 and e6, two knight squares.
    assert_eq!(
        count("4k3/8/8/8/3N4/8/8/4K3 w - - 0 1", Term::MobilityKnight),
        8.0
    );
    assert_eq!(
        count("4k3/3p4/8/8/3N4/8/8/4K3 w - - 0 1", Term::MobilityKnight),
        6.0
    );
}

#[test]
fn bishop_pair() {
    assert_eq!(
        count("4k3/8/8/8/8/8/8/2B1KB2 w - - 0 1", Term::BishopPair),
        1.0
    );
    assert_eq!(
        count("4k3/8/8/8/8/8/8/2B1K3 w - - 0 1", Term::BishopPair),
        0.0
    );
}

#[test]
fn bad_bishop_counts_fixed_pawns_on_its_colour() {
    // White Bc1 (dark squares); pawns d4 (dark) and e3 (dark). Black d5 fixes d4; e3 is free.
    assert_eq!(
        count("4k3/8/8/3p4/3P4/4P3/8/2B1K3 w - - 0 1", Term::BadBishop),
        1.0
    );
    // The same pawns with a light-squared bishop: none count.
    assert_eq!(
        count("4k3/8/8/3p4/3P4/4P3/8/4KB2 w - - 0 1", Term::BadBishop),
        0.0
    );
}

#[test]
fn the_breakdown_adds_up_and_is_antisymmetric() {
    let game = moves("e4 e5 Nf3 Nc6 Bc4 Nf6");
    let weights = Weights::fitted();
    let white = weights.breakdown(game.position(), Color::White);
    let black = weights.breakdown(game.position(), Color::Black);
    let sum: i32 = white.terms.iter().map(|term| term.cp).sum();
    assert_eq!(white.total(), white.material + sum);
    // Every term flips sign with the point of view (tempo too).
    assert_eq!(white.total(), -black.total());
    assert_eq!(weights.evaluate(game.position()), white.total()); // White to move
}

#[test]
fn the_phase_blends_the_weights() {
    // Bare kings + pawns: phase 0, so endgame weights (no king shelter term).
    let game = Game::from_fen("4k3/pppppppp/8/8/8/8/PPPPPPPP/4K3 w - - 0 1").unwrap();
    assert_eq!(game_phase(game.position()), 0);
    let breakdown = Weights::fitted().breakdown(game.position(), Color::White);
    assert_eq!(breakdown.terms[Term::KingShield as usize].cp, 0);
}

#[test]
fn fitted_weights_keep_the_textbook_signs() {
    let (fitted, textbook) = (Weights::fitted(), Weights::textbook());
    for term in Term::all() {
        let ((mg, eg), (tmg, teg)) = (fitted.weight(term), textbook.weight(term));
        assert!(mg * tmg >= 0.0 && eg * teg >= 0.0, "{}", term.name()); // never reversed
    }
}

#[test]
fn win_probability_uses_the_scale() {
    assert!((win_probability(200, 0.5) - win_probability(100, 1.0)).abs() < 1e-9);
}

#[test]
fn the_start_position_gets_positional_candidates() {
    let weights = Weights::fitted();
    let position = Game::default().position().clone();
    let rows = generate(&position, Some(&weights), false);
    assert!((1..=3).contains(&rows.len()));
    assert!(
        rows.iter()
            .all(|row| row.reasons[0].text(&weights).starts_with("positional: "))
    );
    assert!(
        rows.iter()
            .any(|row| ["e4", "d4", "Nf3", "Nc3"].contains(&row.san.as_str()))
    );
    assert!(generate(&position, None, false).is_empty());
}

#[test]
fn positional_suggestions_are_safe() {
    // A quiet move is never suggested on positional grounds if it loses more than the
    // position already does: here Nxe4 already wins White's e-pawn, so moves that leave it
    // are allowed, moves that hang more are not.
    let weights = Weights::fitted();
    let game = moves("e4 e5 Nf3 Nc6 Bc4 Nf6");
    let exposed = game
        .position()
        .clone()
        .swap_turn()
        .map(|enemy| human_chess::tactics::best_reply(&enemy).loss)
        .unwrap();
    assert_eq!(exposed, 100);
    for row in generate(game.position(), Some(&weights), false) {
        if row.reasons[0].text(&weights).starts_with("positional: ") {
            assert!(row.gain + exposed - row.reply.loss >= 0, "{}", row.san);
        }
    }
}

// Endgame perception

#[test]
fn rule_of_the_square() {
    for (fen, unstoppable) in [
        ("7k/8/8/P7/8/8/8/K7 w - - 0 1", 1.0), // king far outside the square
        ("8/8/8/P3k3/8/8/8/K7 w - - 0 1", 1.0), // e5 is just outside the a5 square
        ("8/8/8/P3k3/8/8/8/K7 b - - 0 1", 0.0), // ...but with Black to move it steps in
        ("8/8/8/P2k4/8/8/8/K7 w - - 0 1", 0.0), // d5 is inside the square
        ("8/8/8/4k3/8/8/P7/K7 w - - 0 1", 0.0), // a2: the double step counts (square of a3)
        ("7k/8/8/P7/8/8/8/K5n1 w - - 0 1", 0.0), // an enemy knight may stop it
        ("k7/8/8/8/8/8/7P/K7 w - - 0 1", 1.0), // h2 vs Ka8, White to move
    ] {
        assert_eq!(count(fen, Term::UnstoppablePassers), unstoppable, "{fen}");
    }
}

#[test]
fn the_king_passer_race_rewards_the_king_near_the_passer() {
    // Same pawn on d6; Black's king near it (bad for White) vs far away (good).
    let near = count("8/3k4/3P4/8/8/8/8/K7 w - - 0 1", Term::KingPasserRace);
    let far = count("7k/8/3P4/3K4/8/8/8/8 w - - 0 1", Term::KingPasserRace);
    assert!(near < 0.0 && 0.0 < far);
}

#[test]
fn material_lead_counts_only_the_leader() {
    let game = Game::from_fen("4k3/pp6/8/8/8/8/PPP5/4K3 w - - 0 1").unwrap();
    assert_eq!(count_in(&game, Color::White, Term::MaterialLead), 1.0);
    assert_eq!(count_in(&game, Color::Black, Term::MaterialLead), 0.0);
}

#[test]
fn an_uncatchable_passer_does_not_count_if_the_enemy_queens_first() {
    // Black's g4 pawn can't be caught, but White's g7 pawn queens first.
    let game = Game::from_fen("6k1/6P1/6KP/8/6p1/8/8/8 w - - 0 1").unwrap();
    assert_eq!(count_in(&game, Color::Black, Term::UnstoppablePassers), 0.0);
}

// King stuck in the centre (castling lost)

fn stuck(game: &Game, color: Color) -> f64 {
    count_in(game, color, Term::KingStuckCentre)
}

#[test]
fn king_stuck_centre_counts_the_castling_sides_lost() {
    assert_eq!(stuck(&moves("e4 e5"), Color::White), 0.0); // both rights: not stuck yet
    assert_eq!(stuck(&moves("e4 e5 Ke2"), Color::White), 2.0); // king moved: both gone
    assert_eq!(stuck(&moves("h4 e5 Rh3"), Color::White), 1.0); // rook left h1: no O-O
}

#[test]
fn king_stuck_centre_ignores_castled_and_far_kings() {
    let castled = moves("e4 e5 Nf3 Nc6 Bc4 Bc5 O-O");
    assert_eq!(stuck(&castled, Color::White), 0.0); // g1 is not the centre
    let long = moves("d4 d5 Nc3 Nc6 Bf4 Bf5 Qd2 Qd7 O-O-O");
    assert_eq!(stuck(&long, Color::White), 0.0); // c1 is not the centre
    let pulled = moves("e4 e5 Nf3 Nc6 Bc4 Bc5 O-O Nf6 d3 Bxf2+ Kxf2");
    assert_eq!(stuck(&pulled, Color::White), 0.0); // castled, then pulled to f2
    let ending = Game::from_fen("8/8/4k3/8/8/4K3/8/8 w - - 0 1").unwrap();
    assert_eq!(stuck(&ending, Color::White), 0.0); // king off its first two ranks
}

#[test]
fn bf6_rg8_costs_black_kingside_castling() {
    // The concession 10. Bf6! forces.
    let game = moves("e4 Nc6 Nf3 d6 d4 Nf6 Nc3 g6 Be3 Bd7 h3 e6 e5 Nd5 Nxd5 exd5 Bg5 Qb8 Bf6 Rg8");
    assert_eq!(stuck(&game, Color::Black), 1.0);
    assert_eq!(stuck(&game, Color::White), 0.0);
}
