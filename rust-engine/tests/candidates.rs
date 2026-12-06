use human_chess::{
    candidates::{Candidate, generate},
    game::Game,
    positional::Weights,
    structures::classify,
};
use serde::Deserialize;
use shakmaty::{CastlingMode, Chess, Color, Position, san::SanPlus, uci::UciMove};

#[derive(Deserialize)]
struct Fixture {
    fen: String,
    positional: bool,
    plans: bool,
    structures: Vec<(String, String, bool)>,
    plan_names: Vec<String>,
    candidates: Vec<Row>,
}

#[derive(Debug, Deserialize, PartialEq, Eq)]
struct Row {
    #[serde(rename = "move")]
    san: String,
    uci: String,
    score: i32,
    gain: i32,
    reply: Reply,
    reasons: Vec<String>,
    positional: i32,
    threat_gain: i32,
    positional_reason: Option<String>,
}

#[derive(Debug, Deserialize, PartialEq, Eq)]
struct Reply {
    #[serde(rename = "move")]
    san: Option<String>,
    loss: i32,
    mates: bool,
}

impl Row {
    fn from_candidate(candidate: Candidate, position: &Chess, weights: &Weights) -> Self {
        let mut next = position.clone();
        next.play_unchecked(candidate.mv);
        Self {
            san: candidate.san,
            uci: UciMove::from_move(candidate.mv, CastlingMode::Standard).to_string(),
            score: candidate.score,
            gain: candidate.gain,
            reply: Reply {
                san: candidate
                    .reply
                    .mv
                    .map(|mv| SanPlus::from_move(next, mv).to_string()),
                loss: candidate.reply.loss,
                mates: candidate.reply.mates,
            },
            reasons: candidate
                .reasons
                .iter()
                .map(|reason| reason.text(weights))
                .collect(),
            positional: candidate.positional,
            threat_gain: candidate.threat_gain,
            positional_reason: candidate
                .positional_reason
                .map(|(term, cp)| format!("{} {cp:+}", weights.label(term))),
        }
    }
}

#[test]
fn candidate_scores_reasons_order_and_plans_match_python() {
    let weights = Weights::fitted();
    for line in include_str!("fixtures/candidates-5a2d85e.jsonl").lines() {
        let case: Fixture = serde_json::from_str(line).unwrap();
        let game = Game::from_fen(&case.fen).unwrap_or_else(|err| panic!("{}: {err}", case.fen));
        let position = game.position();
        let structures = classify(position);
        assert_eq!(
            structures
                .iter()
                .map(|s| (
                    s.key().to_owned(),
                    s.name().to_owned(),
                    s.owner == Color::White
                ))
                .collect::<Vec<_>>(),
            case.structures,
            "{}",
            case.fen
        );
        assert_eq!(
            structures
                .iter()
                .flat_map(|s| s.plans(position.turn()))
                .collect::<Vec<_>>(),
            case.plan_names,
            "{}",
            case.fen
        );

        let candidates = generate(position, case.positional.then_some(&weights), case.plans);
        let actual: Vec<_> = candidates
            .into_iter()
            .map(|c| Row::from_candidate(c, position, &weights))
            .collect();
        let order = |rows: &[Row]| rows.iter().map(|row| row.uci.clone()).collect::<Vec<_>>();
        assert_eq!(order(&actual), order(&case.candidates), "{}", case.fen);
        for (actual, expected) in actual.iter().zip(&case.candidates) {
            assert_eq!(actual, expected, "{} in {}", actual.uci, case.fen);
        }
    }
}
