use human_chess::notation::{san, uci};
use human_chess::tactics::MATE;
use human_chess::{
    explain::{explain, explain_top_move},
    game::Game,
    positional::Weights,
    search::{Evaluation, Extras, Memory, Options, Ply, SWITCHES, analyze, analyze_with},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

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
    /// The analyze binary's response (the fields checked here).
    expected: Value,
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
            // The fixtures pin the candidate tree (exported from the Python reference).
            alphabeta: false,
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
        let to_san = |mv| san(position, mv);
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
            "best_by_depth": actual.best_by_depth.iter().map(|(_, mv)| mv.map(to_san)).collect::<Vec<_>>(),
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
    // The tree iterates over depths 2, 4; alpha-beta over 1, 2, ...: cancelled after the
    // first, each reports it and returns no analysis.
    let game = Game::default();
    let weights = Weights::fitted();
    for (alphabeta, first) in [(false, 2), (true, 1)] {
        let completed = std::cell::Cell::new(0);
        let options = Options {
            threat: false,
            alphabeta,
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
        assert_eq!(completed.get(), first);
    }
}

#[test]
fn time_up_ends_the_decision_but_keeps_its_move() {
    // Up from the start: depth 1 still completes, so there is a searched move to play.
    let game = Game::default();
    let mut deepest = 0;
    let mut on_depth = |depth, _: &[_]| deepest = depth;
    let extras = Extras {
        time_up: Some(&|| true),
        on_depth: Some(&mut on_depth),
        ..Extras::default()
    };
    let options = Options::default().play_mode();
    let analysis = analyze_with(&game, &Weights::fitted(), options, extras).unwrap();
    assert_eq!(analysis.ranked.len(), 1);
    assert_eq!(deepest, 1);
}

#[test]
fn ab_keep_uses_the_memory_of_earlier_searches() {
    // The same position searched again to the same depth: with `ab_keep` much of it is found
    // in the memory, without it the search is exactly as before. (On the next moves of a game the
    // memory saves nodes on average, not in every position.)
    let weights = Weights::fitted();
    let game = Game::from_san_moves("e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6").unwrap();
    let options = Options {
        ab_nodes: 0,
        ab_depth: 8,
        ab_explain: 0,
        threat: false,
        ..Options::default()
    };
    for keeps in [true, false] {
        let options = Options {
            ab_keep: keeps,
            ..options.play_mode()
        };
        let mut memory = Memory::default();
        let mut nodes = || {
            let extras = Extras {
                memory: Some(&mut memory),
                ..Extras::default()
            };
            analyze_with(&game, &weights, options, extras).unwrap().nodes
        };
        let (first, second) = (nodes(), nodes());
        if keeps {
            assert!(second < first, "{first} {second}");
        } else {
            assert_eq!(second, first);
        }
    }
}

#[test]
fn search_prefers_a_win_over_a_stalemating_promotion_at_the_horizon() {
    // The candidate tree at depth 1 (alpha-beta, below, sees both moves mate).
    let game = Game::from_fen("5K2/1PQ2r2/8/8/8/8/k7/8 w - - 0 1").unwrap();
    let options = Options {
        depth: 1,
        threat: false,
        alphabeta: false,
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
    // One reply, then the line ends (the reply itself depends on the evaluation).
    assert_eq!(queen_capture.pv_san(game.position()).unwrap().len(), 2);
    // Alpha-beta sees both win by mate; Kxf7 mates sooner.
    let deep = analyze(&game, &Weights::fitted(), Options::default());
    assert_eq!(deep.ranked[0].san, "Kxf7");
    assert!(deep.ranked[0].score >= MATE - 20);
    let deep_queen = deep.ranked.iter().find(|row| row.san == "Qxf7+").unwrap();
    assert!(deep_queen.score >= MATE - 20);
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
fn play_mode_is_set_before_the_other_switches() {
    let set = |switches: serde_json::Value| {
        let mut options = Options::default();
        let result = options.set_all(switches.as_object().unwrap());
        result.map(|()| options)
    };
    let play = set(json!({"PLAY_MODE": true})).unwrap();
    assert_eq!(play.switches(), Options::default().play_mode().switches());
    assert!(!play.threat && !play.stand_pat_escapes);
    assert_eq!(play.ab_explain, 0);
    // AB_SEE sorts before PLAY_MODE, and still overrides it.
    let without_see = set(json!({"AB_SEE": false, "PLAY_MODE": true})).unwrap();
    assert!(!without_see.ab_see && without_see.ab_futility);
    let off = set(json!({"PLAY_MODE": false})).unwrap();
    assert_eq!(off.switches(), Options::default().switches());
    assert!(set(json!({"PLAY_MODE": 1})).is_err());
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
    // Lichess 00Upm: Rh1+ needs 4 extensions; with 2, cxd4. A test of the old candidate
    // tree's mechanics, measured with the evaluation of its time (the weights before the
    // 2026-12-11 rebuild).
    let weights = Weights::from_json(include_str!("fixtures/weights_v1.json")).unwrap();
    let game =
        Game::from_fen("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30").unwrap();
    let best = |options| analyze(&game, &weights, options).ranked[0].san.clone();
    let tree = Options {
        alphabeta: false,
        ..Options::default()
    };
    assert_eq!(best(tree), "Rh1+");
    let mut two = tree;
    two.set("EXTENSIONS", &json!(2)).unwrap();
    // The generator's relative safety (2026-12-06) also finds Rh1+ with 2 extensions:
    // isolate the extensions.
    two.set("RELATIVE_SAFETY", &json!(false)).unwrap();
    assert_eq!(best(two), "cxd4");
}

fn alphabeta(nodes: usize) -> Options {
    let mut options = Options::default();
    options.set("ALPHABETA", &json!(true)).unwrap();
    options.set("AB_NODES", &json!(nodes)).unwrap();
    options
}

#[test]
fn alphabeta_finds_the_rook_check() {
    // Lichess 00Upm (see four_extensions_see_the_rook_check): the full search finds Rh1+.
    let weights = Weights::fitted();
    let game =
        Game::from_fen("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30").unwrap();
    let analysis = analyze(&game, &weights, alphabeta(13_000));
    assert_eq!(analysis.ranked[0].san, "Rh1+");
    assert!(analysis.depth >= 4);
}

#[test]
fn alphabeta_keeps_to_its_node_budget() {
    // Without the explanation pass, only quiescence at the last node can overshoot.
    let weights = Weights::fitted();
    let game = Game::from_san_moves("e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O").unwrap();
    let mut options = alphabeta(5_000);
    options.set("AB_EXPLAIN", &json!(0)).unwrap();
    let analysis = analyze(&game, &weights, options);
    assert_eq!(analysis.ranked.len(), 1);
    assert!(analysis.nodes < 5_500, "{} nodes", analysis.nodes);
}

#[test]
fn alphabeta_lines_explain_every_searched_move() {
    // The decision and each re-searched alternative: a main line that replays legally and
    // ends in a position whose named terms add up to its score.
    let weights = Weights::fitted();
    for moves in [
        "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O",
        "d4 Nf6 c4 e6 Nc3 Bb4 e3 O-O Bd3 d5 Nf3 c5 O-O",
        "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be3 e5 Nb3 Be6 f3 Be7 Qd2 O-O O-O-O Nbd7 g4 b5",
    ] {
        let game = Game::from_san_moves(moves).unwrap();
        let analysis = analyze(&game, &weights, alphabeta(13_000));
        assert!(
            analysis.ranked.len() >= 3,
            "{moves}: alternatives explained"
        );
        let explanation = explain(&game, &analysis, &weights).expect("lines replay legally");
        for (row, line) in analysis.ranked.iter().zip(&explanation.lines) {
            assert_eq!(
                line.features.total(),
                row.score,
                "{moves}: {} {:?}",
                row.san,
                line.pv
            );
        }
    }
}

fn with_probcut_and_singular(mut options: Options) -> Options {
    options.set("AB_PROBCUT", &json!(true)).unwrap();
    options.set("AB_SINGULAR", &json!(true)).unwrap();
    options
}

#[test]
fn probcut_and_singular_extensions_fire_and_keep_the_tactic() {
    // In play mode at 200k nodes both techniques act, and the rook check is still found.
    let weights = Weights::fitted();
    let mut options = with_probcut_and_singular(Options::default().play_mode());
    options.set("AB_NODES", &json!(200_000)).unwrap();
    let game = Game::from_san_moves(
        "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be3 e5 Nb3 Be6 f3 Be7 Qd2 O-O O-O-O Nbd7 g4 b5",
    )
    .unwrap();
    let stats = &analyze(&game, &weights, options).stats;
    assert!(stats.probcut_tries > 0 && stats.probcut_cutoffs > 0, "{stats:?}");
    assert!(stats.singular_tries > 0 && stats.singular_extensions > 0, "{stats:?}");
    let game =
        Game::from_fen("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30").unwrap();
    let mut options = with_probcut_and_singular(alphabeta(13_000));
    options.set("AB_EXPLAIN", &json!(0)).unwrap();
    assert_eq!(analyze(&game, &weights, options).ranked[0].san, "Rh1+");
}

#[test]
fn explained_lines_stay_complete_with_probcut_and_singular_extensions() {
    // Neither technique cuts or extends a line so that it ends away from its score.
    let weights = Weights::fitted();
    let game = Game::from_san_moves("d4 Nf6 c4 e6 Nc3 Bb4 e3 O-O Bd3 d5 Nf3 c5 O-O").unwrap();
    let analysis = analyze(&game, &weights, with_probcut_and_singular(alphabeta(50_000)));
    let explanation = explain(&game, &analysis, &weights).expect("lines replay legally");
    for (row, line) in analysis.ranked.iter().zip(&explanation.lines) {
        assert_eq!(line.features.total(), row.score, "{} {:?}", row.san, line.pv);
    }
}

#[test]
fn a_singular_search_without_another_move_extends_the_only_move() {
    // Back-rank checks leave the king one move (Kf8 or a block), so the excluded-move search
    // often has no move to try; it fails low (the only move is extended) instead of
    // panicking.
    let weights = Weights::fitted();
    let game = Game::from_fen("r5k1/5ppp/8/8/8/8/5PPP/3Q2K1 w - - 0 1").unwrap();
    let mut options = with_probcut_and_singular(Options::default().play_mode());
    options.set("AB_NODES", &json!(200_000)).unwrap();
    let analysis = analyze(&game, &weights, options);
    assert!(analysis.stats.singular_extensions > 0);
    assert!(analysis.ranked[0].score > 300, "{}", analysis.ranked[0].score);
}

/// Search round 3's bundle candidates: ProbCut, improving, razoring, expected cut nodes and
/// the table-capture reduction.
fn with_round3_bundle(mut options: Options) -> Options {
    for (name, value) in [
        ("AB_PROBCUT", json!(true)),
        ("AB_PROBCUT_MARGIN", json!(30)),
        ("AB_IMPROVING", json!(true)),
        ("AB_RAZOR", json!(true)),
        ("AB_CUT_REDUCTION", json!(2)),
        ("AB_LMR_TT_CAPTURE", json!(true)),
    ] {
        options.set(name, &value).unwrap();
    }
    options
}

#[test]
fn round3_bundle_switches_act_and_keep_the_tactic() {
    let weights = Weights::fitted();
    let game = Game::from_san_moves(
        "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be3 e5 Nb3 Be6 f3 Be7 Qd2 O-O O-O-O Nbd7 g4 b5",
    )
    .unwrap();
    let mut base = Options::default().play_mode();
    base.set("AB_NODES", &json!(200_000)).unwrap();
    let stats = analyze(&game, &weights, with_round3_bundle(base)).stats;
    assert!(stats.razor_tries > 0 && stats.razor_cutoffs > 0, "{stats:?}");
    assert!(stats.not_improving > 0, "{stats:?}");
    // Each reduction switch alone changes the search (it has no counter of its own).
    let shape = |stats: &human_chess::search::SearchStats| {
        (stats.interior, stats.reduced, stats.cutoffs)
    };
    let plain = analyze(&game, &weights, base).stats;
    for name in ["AB_CUT_REDUCTION", "AB_LMR_TT_CAPTURE"] {
        let mut options = base;
        let value = if name == "AB_CUT_REDUCTION" { json!(2) } else { json!(true) };
        options.set(name, &value).unwrap();
        let stats = analyze(&game, &weights, options).stats;
        assert_ne!(shape(&stats), shape(&plain), "{name}");
    }
    let game =
        Game::from_fen("5rr1/1p5k/p2b1Pn1/2p1p1P1/P1PpP3/2P5/1P3KB1/R4R2 w - - 3 30").unwrap();
    let mut options = with_round3_bundle(alphabeta(13_000));
    options.set("AB_EXPLAIN", &json!(0)).unwrap();
    assert_eq!(analyze(&game, &weights, options).ranked[0].san, "Rh1+");
}

#[test]
fn explained_lines_stay_complete_with_the_round3_bundle() {
    let weights = Weights::fitted();
    let game = Game::from_san_moves("d4 Nf6 c4 e6 Nc3 Bb4 e3 O-O Bd3 d5 Nf3 c5 O-O").unwrap();
    let analysis = analyze(&game, &weights, with_round3_bundle(alphabeta(50_000)));
    let explanation = explain(&game, &analysis, &weights).expect("lines replay legally");
    for (row, line) in analysis.ranked.iter().zip(&explanation.lines) {
        assert_eq!(line.features.total(), row.score, "{} {:?}", row.san, line.pv);
    }
}

#[test]
fn reductions_from_depth_one_do_not_panic() {
    // `AB_LMR_MIN_DEPTH` below 2 lets a reduction reach depth 1, where its cap (depth - 2)
    // is negative.
    let game = Game::from_san_moves("e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O").unwrap();
    for min_depth in [0, 1] {
        let mut options = Options::default().play_mode();
        options.set("AB_NODES", &json!(20_000)).unwrap();
        options.set("AB_LMR_MIN_DEPTH", &json!(min_depth)).unwrap();
        assert_eq!(analyze(&game, &Weights::fitted(), options).ranked.len(), 1);
    }
}

#[test]
fn a_tiny_budget_still_bounds_the_threat_search() {
    // A quarter of 1 to 3 nodes is 0, which would mean no limit at all.
    let game = Game::from_san_moves("e4 e5 Nf3 Nc6 Bb5 a6").unwrap();
    for nodes in [1, 3] {
        let analysis = analyze(&game, &Weights::fitted(), alphabeta(nodes));
        assert!(analysis.nodes < 100_000, "{nodes}: {} nodes", analysis.nodes);
    }
}

#[test]
fn a_decision_changed_in_the_unfinished_iteration_is_not_stable() {
    // Depths 1-5 choose b4; the budget runs out in depth 6 after Ng5 has an exact score
    // above it, so Ng5 is played. The stability check must see the switch.
    let game =
        Game::from_fen("3r4/1r1n1pkp/q2p1np1/1Np1p3/P1Q1P3/1P1P1N1P/5PP1/R1R3K1 w - - 6 26")
            .unwrap();
    let analysis = analyze(&game, &Weights::fitted(), alphabeta(50_000));
    let sans: Vec<String> = analysis
        .best_by_depth
        .iter()
        .map(|&(_, mv)| san(game.position(), mv.unwrap()))
        .collect();
    assert_eq!(sans, ["b4", "b4", "b4", "b4", "b4", "Ng5"], "depth {}", analysis.depth);
    assert_eq!(usize::from(analysis.depth) + 1, analysis.best_by_depth.len());
    assert_eq!(analysis.ranked[0].san, "Ng5");
    assert!(!analysis.stable);
}
