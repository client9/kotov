use human_chess::{
    explain::{explain, explain_top_move},
    game::Game,
    positional::Weights,
    search::{Evaluation, Extras, Options, Ply, SWITCHES, analyze, analyze_with},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use shakmaty::{CastlingMode, san::SanPlus, uci::UciMove};

mod support;

#[derive(Deserialize, Serialize)]
struct Fixture {
    origin: String,
    moves: Vec<String>,
    extensions: u8,
    depth: u8,
    evaluation: String,
    use_threat: bool,
    fallback: bool,
    /// The analyze binary's response (the fields checked here; first exported from the
    /// Python reference's analyze_moves).
    expected: Value,
}

fn uci(mv: shakmaty::Move) -> String {
    UciMove::from_move(mv, CastlingMode::Standard).to_string()
}

#[test]
fn search_scores_and_lines_match_the_golden_fixture() {
    let weights = Weights::fitted();
    let mut golden = support::Golden::open("search.jsonl");
    for mut case in golden.cases::<Fixture>() {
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
        let fen = game.fen();
        for (row, line) in actual.ranked.iter().zip(&explanation.lines) {
            assert_eq!(line.features.total(), row.score, "{} in {fen}", row.san);
        }
        let position = game.position();
        let san = |mv| SanPlus::from_move(position.clone(), mv).to_string();
        let ranked: Vec<_> = actual
            .ranked
            .iter()
            .map(|row| {
                let pv: Vec<_> = row
                    .pv
                    .iter()
                    .map(|ply| match ply {
                        Ply::Move(mv) => uci(*mv),
                        Ply::Pass => "0000".to_owned(),
                    })
                    .collect();
                json!({
                    "move": row.san, "uci": uci(row.mv), "score": row.score, "win": row.win,
                    "pv_uci": pv, "pv": row.pv_san(position), "cand_index": row.candidate_index,
                    "vs_threat": row.vs_threat,
                    "reasons": row.reasons.iter().map(|r| r.text(&weights)).collect::<Vec<_>>(),
                })
            })
            .collect();
        let threat = actual.threat.as_ref().map(|threat| {
            json!({"uci": uci(threat.mv), "win": threat.win, "size": threat.size, "real": threat.real})
        });
        let found = json!({
            "fen": fen.to_string(),
            "ranked": ranked,
            "nodes": actual.nodes,
            "stable": actual.stable,
            "verdict": actual.verdict,
            "classification": {
                "kind": actual.classification.kind.as_str(),
                "gap": actual.classification.gap,
                "second_label": actual.classification.second_label.map(|label| label.as_str()),
            },
            "depths": actual.best_by_depth.iter().map(|(depth, _)| *depth).collect::<Vec<_>>(),
            "best_by_depth": actual.best_by_depth.iter().map(|(_, mv)| mv.map(san)).collect::<Vec<_>>(),
            "threat": threat,
        });
        if golden.updating() {
            case.expected = found;
            golden.record(&case);
            continue;
        }
        support::assert_subset(&found, &case.expected, &fen.to_string());
    }
    golden.finish();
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
    let cancelled = || completed.get() != 0;
    let mut on_depth = |depth, rows: &[_]| {
        assert!(!rows.is_empty());
        completed.set(depth);
    };
    let extras = Extras {
        cancelled: Some(&cancelled),
        on_depth: Some(&mut on_depth),
        ..Extras::default()
    };
    let result = analyze_with(&game, &weights, options, extras);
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
fn switches_are_set_by_name() {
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
fn every_switch_reads_back_what_was_set() {
    let defaults = Options::default().switches();
    assert_eq!(defaults.len(), SWITCHES.len());
    let mut options = Options::default();
    for name in SWITCHES {
        options.set(name, &defaults[*name]).unwrap();
    }
    assert_eq!(options.switches(), defaults);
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
