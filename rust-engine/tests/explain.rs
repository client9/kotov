//! Explanations: each candidate's main line is replayed and its end position described in
//! the evaluation's own terms, so the named features add up to the search score.

use human_chess::{
    explain::{Explanation, Feature, explain},
    game::Game,
    positional::Weights,
    search::{Analysis, Draw, Ending, Evaluation, Options, analyze, is_mate_score},
};

mod support;
use support::moves;

const SCHOLAR: &str = "e4 e5 Bc4 Nc6 Qh5";
/// Lichess 00LI0: ...Nxd5 counter-captures.
const COUNTER_CAPTURE: &str = "r2qk2r/pp1n1ppp/4pn2/3N2B1/1b1P4/4QN1P/PPb1BPP1/R4RK1 b kq - 0 12";

fn run(game: &Game, options: Options) -> (Analysis, Explanation) {
    let weights = Weights::fitted();
    let analysis = analyze(game, &weights, options);
    let explanation = explain(game, &analysis, &weights).expect("main lines replay");
    (analysis, explanation)
}

/// The candidate tree at `depth` with material only.
fn material_eval(depth: u8) -> Options {
    Options {
        depth,
        evaluation: Evaluation::Material,
        alphabeta: false,
        ..Options::default()
    }
}

/// The candidate tree with the default settings (tests that need the tree's ~10 explained
/// candidates, e.g. a particular move's line).
fn tree() -> Options {
    Options {
        alphabeta: false,
        ..Options::default()
    }
}

fn versus(analysis: &Analysis, explanation: &Explanation, san: &str) -> String {
    let index = analysis
        .ranked
        .iter()
        .position(|row| row.san == san)
        .unwrap();
    explanation.describe_versus(index).unwrap()
}

/// Faithfulness: the scored features at the end of every line add up to the search score
/// (or name the mate).
fn assert_faithful(analysis: &Analysis, explanation: &Explanation) {
    for (row, line) in analysis.ranked.iter().zip(&explanation.lines) {
        if is_mate_score(row.score) {
            assert_eq!(line.features.ending, Ending::Mate, "{}", row.san);
        } else {
            assert_eq!(line.features.total(), row.score, "{}", row.san);
        }
    }
}

#[test]
fn explanations_are_faithful_on_the_examples() {
    for start in ["e4 e5 Nf3 d5", SCHOLAR, "e4 d5 exd5 Qxd5 Nc3 Qe5+"] {
        for options in [material_eval(4), Options::default()] {
            let (analysis, explanation) = run(&moves(start), options);
            assert!(!analysis.ranked.is_empty(), "{start}");
            assert_faithful(&analysis, &explanation);
        }
    }
}

#[test]
fn the_counter_capture_achieves_material() {
    let game = Game::from_fen(COUNTER_CAPTURE).unwrap();
    let (analysis, explanation) = run(&game, material_eval(4));
    let best = &explanation.lines[0];
    assert_eq!(best.san, "Nxd5");
    // White's reply is a material tie (Bxd8 Nxe3 or Qc1 Qc7: Black +320 either way).
    assert_eq!(
        (best.pv[0].as_str(), analysis.ranked[0].score),
        ("Nxd5", 320)
    );
    let material = best
        .features
        .scored
        .iter()
        .find(|entry| entry.feature == Feature::Material)
        .unwrap();
    assert_eq!(material.cp, 320);
    assert_eq!(
        explanation.describe_achievement().unwrap(),
        "material (Nxd5 +320, now +0)"
    );
}

#[test]
fn a_mate_is_the_whole_reason() {
    let game = moves(SCHOLAR);
    let (analysis, explanation) = run(&game, material_eval(3));
    // ...Nf6?? Qxf7#
    assert_eq!(
        versus(&analysis, &explanation, "Nf6"),
        format!(
            "checkmate ({} no mate, Nf6 gets mated)",
            analysis.ranked[0].san
        )
    );
}

#[test]
fn ties_are_explained_by_unscored_context() {
    let (analysis, explanation) = run(&moves(SCHOLAR), material_eval(3));
    let tied: Vec<_> = (1..analysis.ranked.len())
        .filter(|&i| analysis.ranked[i].score == analysis.ranked[0].score)
        .collect();
    assert!(!tied.is_empty());
    assert!(
        tied.iter()
            .any(|&i| explanation.describe_versus(i).unwrap().contains("unscored"))
    );
}

#[test]
fn a_repetition_draw_is_named() {
    // Lichess 000jr after 33...Kg8: Qe6+ Kf8 Qf5+ returns to the position before the puzzle,
    // scored 0 (Qd5+ wins at depth 4).
    let mut game = Game::from_fen("5k2/1p4pp/p5n1/5Q2/3BpP2/1P2PP1K/P1q4P/7r b - - 1 33").unwrap();
    game.play_uci("f8g8").unwrap();
    let (analysis, explanation) = run(&game, tree());
    let draws: Vec<_> = explanation
        .lines
        .iter()
        .filter(|line| line.features.ending == Ending::Draw(Draw::Repetition))
        .collect();
    assert!(!draws.is_empty());
    assert!(draws.iter().all(|line| line.features.total() == 0));
    let draw = draws[0];
    assert!(
        draw.features
            .scored
            .iter()
            .all(|entry| entry.feature == Feature::Draw)
    );
    assert_eq!(
        versus(&analysis, &explanation, &draw.san),
        format!(
            "draw ({} no draw, {} repetition of an earlier position)",
            analysis.ranked[0].san, draw.san
        )
    );
}

#[test]
fn a_draw_by_insufficient_material_is_named() {
    // Lichess 00XCT: Rh5+ Kg7 Rg5+ Kh8 Rxg8+ Kxg8 leaves king against king.
    let game = Game::from_fen("6QK/8/2k5/3r4/8/8/8/8 b - - 6 82").unwrap();
    let (analysis, explanation) = run(&game, Options::default());
    let line = explanation
        .lines
        .iter()
        .find(|line| line.features.ending == Ending::Draw(Draw::InsufficientMaterial))
        .expect("a line ending in bare kings");
    assert_eq!(line.features.total(), 0);
    assert_faithful(&analysis, &explanation);
}

#[test]
fn a_piece_given_up_at_the_line_end_is_named() {
    // Lichess 0009B: lines that end with a piece en prise that has no better escape count
    // it as lost (stand-pat escapes); the explanation names it so the terms add up.
    let game =
        Game::from_fen("r2qr1k1/b1p2ppp/p5n1/P1p1p3/4P1n1/B2P2Pb/3NBP1P/RN1QR1K1 w - - 0 17")
            .unwrap();
    let (analysis, explanation) = run(&game, tree());
    let given_up: Vec<_> = explanation
        .lines
        .iter()
        .filter(|line| matches!(line.features.ending, Ending::SurrenderedPiece(_)))
        .collect();
    assert!(!given_up.is_empty());
    for line in given_up {
        assert!(
            line.features
                .scored
                .iter()
                .any(|entry| entry.feature == Feature::SurrenderedPiece && entry.cp != 0)
        );
    }
    assert_faithful(&analysis, &explanation);
}

#[test]
fn trapped_pieces_are_context() {
    // 6...g5 traps the knight on h4: White's trapped pieces, from White's side.
    let mut game =
        Game::from_fen("r1bqkb1r/ppp2ppp/2np1n2/8/2P1p2N/P1N1P3/1P1P1PPP/R1BQKB1R b KQkq - 1 6")
            .unwrap();
    game.play_san("g5").unwrap();
    let (_, explanation) = run(&game, material_eval(1));
    let value = |key| {
        explanation
            .start
            .context
            .iter()
            .find(|c| c.key == key)
            .unwrap()
            .value
    };
    assert_eq!((value("trapped_us"), value("trapped_them")), (320, 0));
}

#[test]
fn no_candidates_no_lines() {
    // The generator has no reasons in the start position; the book would supply moves.
    let (analysis, explanation) = run(&Game::default(), material_eval(1));
    assert!(analysis.ranked.is_empty() && explanation.lines.is_empty());
    assert!(explanation.describe_achievement().is_none());
}
