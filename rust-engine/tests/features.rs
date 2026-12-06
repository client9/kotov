use human_chess::{features::analyze, game::Game};
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
struct Fixture {
    fen: String,
    expected: Value,
}

#[test]
fn position_summary_matches_python() {
    // features.py's analyze(): attacked, loose, en prise and trapped pieces, captures, king
    // safety and mate threats for both sides, in the same order and with the same labels.
    for line in include_str!("fixtures/features-c9fdfb5.jsonl").lines() {
        let case: Fixture = serde_json::from_str(line).unwrap();
        let game = Game::from_fen(&case.fen).unwrap();
        let actual =
            serde_json::to_value(analyze(game.position(), game.fen().to_string())).unwrap();
        for side in ["white", "black"] {
            for (key, expected) in case.expected["sides"][side].as_object().unwrap() {
                assert_eq!(
                    &actual["sides"][side][key], expected,
                    "{key} for {side} in {}",
                    case.fen
                );
            }
        }
        assert_eq!(actual, case.expected, "{}", case.fen);
    }
}
