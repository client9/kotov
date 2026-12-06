//! Pawn-structure classification and plans (ported from tests/test_structures.py).

use human_chess::{
    candidates::generate,
    game::Game,
    positional::Weights,
    structures::{Structure, classify},
};
use shakmaty::Color;

const QGD_EXCHANGE: &str = "d4 d5 c4 e6 Nc3 Nf6 cxd5 exd5 Bg5 c6 e3 Be7 Bd3 O-O Qc2 Nbd7 Nf3 Re8";
const CARO_EXCHANGE: &str = "e4 c6 d4 d5 exd5 cxd5 Bd3 Nc6 c3 Nf6";
const FRENCH_ADVANCE: &str = "e4 e6 d4 d5 e5 c5 c3 Nc6 Nf3 Qb6";
const KID_CLASSICAL: &str = "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O Be2 e5 O-O Nc6 d5 Ne7";
const NAJDORF_E5: &str = "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be2 e5 Nb3 Be7";
const TARRASCH: &str = "d4 d5 c4 e6 Nc3 c5 cxd5 exd5 Nf3 Nc6 g3 cxd4 Nxd4";

fn game(moves: &str) -> Game {
    Game::from_san_moves(moves).unwrap()
}

fn primary(moves: &str) -> Structure {
    classify(game(moves).position())
        .into_iter()
        .next()
        .unwrap_or_else(|| panic!("no structure after {moves}"))
}

#[test]
fn known_openings_classify() {
    assert_eq!(primary(QGD_EXCHANGE).key(), "carlsbad");
    assert_eq!(primary(FRENCH_ADVANCE).key(), "french");
    assert_eq!(primary(KID_CLASSICAL).key(), "kid");
    assert_eq!(primary(NAJDORF_E5).key(), "boleslavsky");
}

#[test]
fn the_owner_is_found_with_colours_reversed() {
    assert_eq!(primary(QGD_EXCHANGE).owner, Color::White);
    // Caro-Kann Exchange: the same structure with colours reversed.
    let caro = primary(CARO_EXCHANGE);
    assert_eq!((caro.key(), caro.owner), ("carlsbad", Color::Black));
    let iqp = primary(TARRASCH);
    assert_eq!((iqp.key(), iqp.owner), ("iqp", Color::Black));
    assert!(classify(Game::default().position()).is_empty());
}

#[test]
fn plans_depend_on_the_role() {
    let caro = primary(CARO_EXCHANGE); // Black holds the Carlsbad
    let white: Vec<_> = caro.plans(Color::White).collect();
    let black: Vec<_> = caro.plans(Color::Black).collect();
    assert!(white.contains(&"knight to the e5 outpost".to_owned()));
    assert!(black.contains(&"minority attack ...b5-b4".to_owned()));
}

#[test]
fn every_classified_structure_has_plans_for_both_sides() {
    for moves in [
        QGD_EXCHANGE,
        CARO_EXCHANGE,
        FRENCH_ADVANCE,
        KID_CLASSICAL,
        NAJDORF_E5,
        TARRASCH,
    ] {
        for structure in classify(game(moves).position()) {
            for side in [Color::White, Color::Black] {
                assert!(
                    structure.plans(side).next().is_some(),
                    "{}",
                    structure.key()
                );
            }
        }
    }
}

#[test]
fn candidates_include_safe_plan_moves() {
    let weights = Weights::fitted();
    let position = game(QGD_EXCHANGE).position().clone();
    let text = |reason: &human_chess::candidates::Reason| reason.text(&weights);
    let planned: Vec<_> = generate(&position, Some(&weights), true)
        .into_iter()
        .filter(|c| c.reasons.iter().any(|r| text(r).starts_with("plan (")))
        .collect();
    assert!(!planned.is_empty());
    for c in planned.iter().filter(|c| c.reasons.len() == 1) {
        assert!(c.gain - c.reply.loss >= 0, "{}", c.san); // quiet, plan-only suggestion
    }
    let without = generate(&position, Some(&weights), false);
    assert!(
        !without
            .iter()
            .flat_map(|c| &c.reasons)
            .any(|r| text(r).starts_with("plan ("))
    );
}
