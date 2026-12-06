use human_chess::{
    explain::{explain, explain_top_move},
    game::Game,
    positional::Weights,
    search::{Evaluation, Options, Ply, analyze, analyze_with_control},
};
use serde::Deserialize;
use serde_json::{Value, json};
use shakmaty::{CastlingMode, san::SanPlus, uci::UciMove};

#[derive(Deserialize)]
struct Fixture {
    origin: String,
    moves: Vec<String>,
    extensions: u8,
    depth: u8,
    evaluation: String,
    use_threat: bool,
    fallback: bool,
    expected: Value,
}

fn uci(mv: shakmaty::Move) -> String {
    UciMove::from_move(mv, CastlingMode::Standard).to_string()
}

#[test]
fn search_scores_lines_and_four_extension_regression_match_python() {
    let weights = Weights::fitted();
    for line in include_str!("fixtures/search-91efaef.jsonl").lines() {
        let case: Fixture = serde_json::from_str(line).unwrap();
        let mut game = Game::from_fen(&case.origin).unwrap();
        for mv in &case.moves {
            game.play_uci(mv).unwrap();
        }
        let evaluation = match case.evaluation.as_str() {
            "material" => Evaluation::Material,
            "plans" => Evaluation::Plans,
            name => panic!("unknown fixture evaluation {name}"),
        };
        let options = Options {
            depth: case.depth,
            evaluation,
            threat: case.use_threat,
            fallback_all: case.fallback,
            extensions: case.extensions,
            ..Options::default()
        };
        let actual = analyze(&game, &weights, options);
        let explanation = explain(&game, &actual, &weights).expect("search PVs replay legally");
        let short = explain_top_move(&game, &actual, &weights);
        assert_eq!(
            short.as_ref().map(|top| &top.pv),
            explanation.lines.first().map(|line| &line.pv)
        );
        assert_eq!(
            short.and_then(|top| top.versus_next),
            explanation.describe_versus(1)
        );
        let expected = case.expected;
        let fen = game.fen();
        let rows = expected["ranked"].as_array().unwrap();
        let order: Vec<_> = actual.ranked.iter().map(|row| uci(row.mv)).collect();
        assert_eq!(
            json!(order),
            json!(rows.iter().map(|row| &row["uci"]).collect::<Vec<_>>()),
            "{fen}"
        );
        for (row, expected) in actual.ranked.iter().zip(rows) {
            let pv = row
                .pv
                .iter()
                .map(|ply| match ply {
                    Ply::Move(mv) => uci(*mv),
                    Ply::Pass => "0000".to_owned(),
                })
                .collect::<Vec<_>>();
            for (key, value) in [
                ("score", json!(row.score)),
                ("win", json!(row.win)),
                ("pv_uci", json!(pv)),
                ("pv", json!(row.pv_san(game.position()))),
                ("cand_index", json!(row.candidate_index)),
                ("vs_threat", json!(row.vs_threat)),
                (
                    "reasons",
                    json!(
                        row.reasons
                            .iter()
                            .map(|reason| reason.text(&weights))
                            .collect::<Vec<_>>()
                    ),
                ),
            ] {
                assert_eq!(value, expected[key], "{key} for {} in {fen}", row.san);
            }
        }
        for (row, line) in actual.ranked.iter().zip(explanation.lines) {
            assert_eq!(line.features.total(), row.score, "{} in {fen}", row.san);
        }
        assert_eq!(json!(actual.nodes), expected["nodes"], "{fen}");
        assert_eq!(json!(actual.stable), expected["stable"], "{fen}");
        assert_eq!(json!(actual.verdict), expected["verdict"], "{fen}");
        assert_eq!(
            json!(actual.classification.kind),
            expected["classification"]["kind"],
            "{fen}"
        );
        assert_eq!(
            json!(actual.classification.gap),
            expected["classification"]["gap"],
            "{fen}"
        );
        assert_eq!(
            json!(actual.classification.second_label),
            expected["classification"]["second_label"],
            "{fen}"
        );
        assert_eq!(
            json!(
                actual
                    .best_by_depth
                    .iter()
                    .map(|(depth, _)| *depth)
                    .collect::<Vec<_>>()
            ),
            expected["depths"],
            "{fen}"
        );
        assert_eq!(
            json!(
                actual
                    .best_by_depth
                    .iter()
                    .map(|(_, mv)| mv
                        .map(|mv| { SanPlus::from_move(game.position().clone(), mv).to_string() }))
                    .collect::<Vec<_>>()
            ),
            expected["best_by_depth"],
            "{fen}"
        );
        if let Some(threat) = actual.threat {
            assert_eq!(json!(uci(threat.mv)), expected["threat"]["uci"], "{fen}");
            assert_eq!(json!(threat.win), expected["threat"]["win"], "{fen}");
            assert_eq!(json!(threat.size), expected["threat"]["size"], "{fen}");
            assert_eq!(
                threat.real,
                expected["threat"]["real"].as_bool().unwrap_or_default(),
                "{fen}"
            );
        } else {
            assert!(expected["threat"].is_null(), "{fen}");
        }
    }
}

#[test]
fn cancellation_keeps_the_last_completed_depth() {
    let game = Game::default();
    let weights = Weights::fitted();
    let completed = std::cell::Cell::new(0);
    let options = Options {
        threat: false,
        ..Options::default()
    };
    let result = analyze_with_control(
        &game,
        &weights,
        options,
        &|| completed.get() != 0,
        &mut |depth, rows| {
            assert!(!rows.is_empty());
            completed.set(depth);
        },
    );
    assert!(result.is_err());
    assert_eq!(completed.get(), 2);
}

#[test]
fn search_prefers_a_win_over_a_stalemating_promotion_at_the_horizon() {
    let game = Game::from_fen("5K2/1PQ2r2/8/8/8/8/k7/8 w - - 0 1").unwrap();
    let options = Options {
        depth: 1,
        threat: false,
        ..Options::default()
    };
    let analysis = analyze(&game, &Weights::fitted(), options);
    assert_eq!(analysis.ranked[0].san, "Kxf7");
    let queen_capture = analysis
        .ranked
        .iter()
        .find(|row| row.san == "Qxf7+")
        .unwrap();
    assert!(queen_capture.score < analysis.ranked[0].score);
    assert_eq!(
        queen_capture.pv_san(game.position()).unwrap(),
        ["Qxf7+", "Ka1"]
    );
}

#[test]
fn principal_variation_rejects_an_illegal_move_or_pass() {
    let game = Game::default();
    let options = Options {
        depth: 1,
        threat: false,
        ..Options::default()
    };
    let mut analysis = analyze(&game, &Weights::fitted(), options);
    let best = &mut analysis.ranked[0];
    let checked = Game::from_fen("7k/8/6Q1/8/8/8/8/K6R b - - 0 1").unwrap();
    assert!(best.pv_san(checked.position()).is_none());
    best.pv = vec![Ply::Pass];
    assert!(best.pv_san(checked.position()).is_none());
}

#[test]
fn switches_are_set_by_their_python_names() {
    let mut options = Options::default();
    options.set("LEAF_MATE", &json!(false)).unwrap();
    options.set("EXTENSIONS", &json!(2)).unwrap();
    options.set("THREAT_MIN", &json!(7.5)).unwrap();
    options.set("DEFAULT_EVAL", &json!("material")).unwrap();
    assert!(!options.leaf_mate);
    assert_eq!(options.extensions, 2);
    assert_eq!(options.threat_min, 7.5);
    assert_eq!(options.evaluation, Evaluation::Material);
    assert!(options.set("DEEPEN", &json!(true)).is_err());
    assert!(options.set("LEAF_MATE", &json!(1)).is_err());
    assert!(options.set("EXTENSIONS", &json!(-1)).is_err());
}

#[test]
fn four_extensions_see_the_rook_check() {
    // Lichess 00Upm (as tests/test_search.py): Rh1+ needs 4 extensions; with 2, cxd4.
    let weights = Weights::fitted();
    let game =
        Game::from_fen("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30").unwrap();
    let best = |options| analyze(&game, &weights, options).ranked[0].san.clone();
    assert_eq!(best(Options::default()), "Rh1+");
    let mut two = Options::default();
    two.set("EXTENSIONS", &json!(2)).unwrap();
    assert_eq!(best(two), "cxd4");
}
