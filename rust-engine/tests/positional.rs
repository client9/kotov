use human_chess::{
    game::Game,
    positional::{Term, Weights},
};
use serde::Deserialize;
use shakmaty::{Color, Position};

#[derive(Deserialize)]
struct Fixture {
    fen: String,
    phase: i32,
    material: i32,
    fitted_total: i32,
    textbook_total: i32,
    terms: Vec<(String, f64, f64, i32, i32)>,
}

#[test]
fn every_term_matches_the_python_reference() {
    let fitted = Weights::fitted();
    let textbook = Weights::textbook();
    assert_eq!(fitted.scale, 0.5);
    for line in include_str!("fixtures/positional-5a2d85e.jsonl").lines() {
        let case: Fixture = serde_json::from_str(line).unwrap();
        let game = Game::from_fen(&case.fen).unwrap_or_else(|err| panic!("{}: {err}", case.fen));
        let position = game.position();
        let actual = fitted.breakdown(position, position.turn());
        let conventional = textbook.breakdown(position, position.turn());
        assert_eq!(actual.phase, case.phase, "{}", case.fen);
        assert_eq!(actual.material, case.material, "{}", case.fen);
        assert_eq!(actual.terms.len(), case.terms.len());
        for (((name, ours, theirs, fitted_cp, textbook_cp), term), textbook_term) in case
            .terms
            .into_iter()
            .zip(actual.terms.iter())
            .zip(conventional.terms.iter())
        {
            assert_eq!(term.term.name(), name, "{}", case.fen);
            assert_eq!(
                (term.ours, term.theirs, term.cp, textbook_term.cp),
                (ours, theirs, fitted_cp, textbook_cp),
                "{name} in {}",
                case.fen
            );
        }
        assert_eq!(actual.total(), case.fitted_total, "{}", case.fen);
        assert_eq!(conventional.total(), case.textbook_total, "{}", case.fen);
        assert_eq!(
            fitted.breakdown(position, !position.turn()).total(),
            -actual.total()
        );
    }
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
    // promotion (the Python reference counted the king capture until this port found it).
    assert_eq!(
        promotion_next(
            "6k1/5p2/4p3/P1B5/2P1P2P/5n2/Rb2r1p1/5K2 w - - 1 35",
            Color::Black
        ),
        0.0
    );
}
