//! Search behaviour: mates, threats, extensions, stability and classification, repetition.

use human_chess::notation::san;
use human_chess::{
    game::Game,
    positional::{Weights, material},
    search::{
        Analysis, Draw, Ending, Evaluation, MoveKind, Options, Ply, RankedMove, analyze,
        is_mate_score, unproven_mate_in, win_probability,
    },
    tactics::MATE,
};
use shakmaty::Position;

mod support;
use support::{fen, moves};

/// The candidate tree at `depth` (its mechanics are what these tests pin; the default
/// alpha-beta search has its own tests in search.rs).
fn options(depth: u8, evaluation: Evaluation) -> Options {
    Options {
        depth,
        evaluation,
        alphabeta: false,
        ..Options::default()
    }
}

/// The candidate tree with the default settings.
fn tree() -> Options {
    Options {
        alphabeta: false,
        ..Options::default()
    }
}

fn run(game: &Game, options: Options) -> Analysis {
    analyze(game, &Weights::fitted(), options)
}

fn row<'a>(analysis: &'a Analysis, san: &str) -> Option<&'a RankedMove> {
    analysis.ranked.iter().find(|row| row.san == san)
}

fn pv(analysis: &Analysis, game: &Game, san: &str) -> Vec<String> {
    row(analysis, san).unwrap().pv_san(game.position()).unwrap()
}

fn reasons(row: &RankedMove) -> Vec<String> {
    let weights = Weights::fitted();
    row.reasons
        .iter()
        .map(|reason| reason.text(&weights))
        .collect()
}

fn best(game: &Game, options: Options) -> String {
    run(game, options).ranked[0].san.clone()
}

// Building blocks

#[test]
fn win_probability_is_symmetric_and_certain_at_mate() {
    assert_eq!(win_probability(0, 1.0), 50.0);
    assert!(50.0 < win_probability(100, 1.0) && win_probability(100, 1.0) < 60.0);
    assert!((win_probability(-100, 1.0) - (100.0 - win_probability(100, 1.0))).abs() < 1e-9);
    assert_eq!(win_probability(MATE - 3, 1.0), 100.0);
    assert_eq!(win_probability(-(MATE - 3), 1.0), 0.0);
}

#[test]
fn material_is_counted_from_the_side_to_move() {
    let mut game = moves("e4 d5 exd5"); // White up a pawn, Black to move
    let balance = |game: &Game| {
        let position = game.position();
        material(position, position.turn()) - material(position, !position.turn())
    };
    assert_eq!(balance(&game), -100);
    game.play_san("Qxd5").unwrap();
    assert_eq!(balance(&game), 0);
}

#[test]
fn finds_mate_in_one_and_scores_it() {
    let analysis = run(&moves("f3 e5 g4"), options(1, Evaluation::Material));
    let top = &analysis.ranked[0];
    assert_eq!(top.san, "Qh4#");
    assert!(top.score >= MATE - 2);
    assert_eq!(top.win, 100.0);
}

// Search fixes what the one-reply candidate score gets wrong

#[test]
fn counter_capture_is_seen() {
    // 00LI0: Black's Nxd5 looks like -250 by one-reply safety (...Bxd8 follows), but after
    // Nxd5 Bxd8 Nxe3 Black is up a knight.
    let game = fen("r2qk2r/pp1n1ppp/4pn2/3N2B1/1b1P4/4QN1P/PPb1BPP1/R4RK1 b kq - 0 12");
    let analysis = run(&game, options(3, Evaluation::Material));
    assert_eq!(analysis.ranked[0].san, "Nxd5");
    assert!(analysis.ranked[0].score > 0);
}

#[test]
fn mate_threat_answers_hold_and_bad_moves_lose() {
    // Scholar position: g6 / Nh6 / Qe7 hold; ...Nf6?? allows Qxf7#.
    let game = moves("e4 e5 Bc4 Nc6 Qh5");
    let analysis = run(&game, options(3, Evaluation::Material));
    for good in ["g6", "Nh6", "Qe7"] {
        assert_eq!(row(&analysis, good).unwrap().score, 0, "{good}");
    }
    assert!(row(&analysis, "Nf6").unwrap().score <= -(MATE - 10));
    assert_eq!(pv(&analysis, &game, "Nf6"), ["Nf6", "Qxf7#"]);
    assert!(analysis.stable);
}

/// Lichess 001w5 after the setup move ...Rf7: 1.Qh7+! Kxh7 2.g8=Q# (queen sacrifice).
const MATE_IN_2: &str = "1rb3k1/q4rP1/4p2p/3p3p/3P1P2/2P5/2QK3P/3R2R1 w - - 1 30";

#[test]
fn mate_in_two_is_found() {
    let game = fen(MATE_IN_2);
    let analysis = run(&game, options(3, Evaluation::Material));
    let top = &analysis.ranked[0];
    assert_eq!(top.san, "Qh7+");
    assert_eq!(top.score, MATE - 3); // mate on ply 3
    assert_eq!(pv(&analysis, &game, "Qh7+"), ["Qh7+", "Kxh7", "g8=Q#"]);
}

#[test]
fn a_mate_score_requires_every_legal_defense_to_lose() {
    // After Bc7, ...Kb4 escapes mate in three and the candidate generator omits it.
    // The candidate tree's mate proof (alpha-beta searches every defense anyway).
    let game = fen("8/8/p7/1k1K4/8/5QB1/8/8 w - - 0 1");
    let deep = run(&game, Options::default());
    assert_eq!(deep.ranked[0].san, "Qb3+");
    assert!(is_mate_score(deep.ranked[0].score));
    let result = run(&game, tree());
    let rejected = row(&result, "Bc7").unwrap();
    assert!(!is_mate_score(rejected.score));
    assert_eq!(rejected.ending, Ending::UnprovenMate);
    assert_eq!(rejected.win, 99.4);
    assert_eq!(unproven_mate_in(rejected.score), Some(3));
    assert_eq!(human_chess::report::score_text(rejected.score), "#3?");
    assert_eq!(result.ranked[0].san, "Qb3+");
    assert!(is_mate_score(result.ranked[0].score));
    assert_eq!(result.ranked[0].ending, Ending::Mate);
    assert!(!result.ranked[0].pv.contains(&Ply::Pass));
}

#[test]
fn an_unproven_mate_stays_decisive() {
    // Puzzle 01273: Kh6 wins (Stockfish +9.95; after Kh6 Bd6, Qf1+ Kg3 Qg2# mates), but White's
    // best defense Qxe3 avoids mate. Scoring the line by static evaluation made it 43%.
    let game = fen("8/p1B4p/1p3pk1/6p1/3PQ1P1/2P1nP1K/P3q2P/8 b - - 10 36");
    // Alpha-beta finds Kh6 too, scored by evaluation (Qxe3 avoids mate).
    assert_eq!(run(&game, Options::default()).ranked[0].san, "Kh6");
    let result = run(&game, tree());
    let best = &result.ranked[0];
    assert_eq!(best.san, "Kh6");
    assert!(!is_mate_score(best.score));
    assert!(best.win > 99.0, "{}", best.win);
}

#[test]
fn the_halfmove_clock_applies_to_quiet_moves_but_mate_takes_precedence() {
    let game = fen("7k/8/8/8/8/8/8/R5K1 w - - 149 76");
    let result = run(&game, options(2, Evaluation::Plans));
    assert!(result.ranked.iter().any(|row| row.san == "Ra7"));
    assert!(
        result
            .ranked
            .iter()
            .all(|row| row.score == 0 && row.ending == Ending::Draw(Draw::SeventyFiveMoves))
    );

    let game = fen("7k/5Q2/6K1/8/8/8/8/8 w - - 149 76");
    let result = run(&game, options(1, Evaluation::Plans));
    assert_eq!(result.ranked[0].score, MATE - 1);
    let game = fen("7k/8/8/8/8/8/8/R5K1 w - - 150 76");
    assert_eq!(
        run(&game, Options::default()).verdict,
        "draw by the 75-move rule"
    );
}

#[test]
fn a_player_can_claim_a_fifty_move_draw_or_play_a_winning_move() {
    // No pawn move or capture is possible: whatever White plays, the game is drawn.
    let game = fen("7k/8/8/8/8/8/8/R5K1 w - - 99 50");
    let result = run(&game, options(1, Evaluation::Plans));
    assert_eq!(result.ranked[0].ending, Ending::Draw(Draw::FiftyMoves));

    let game = fen("7k/8/8/8/8/8/P7/R5K1 w - - 99 50");
    let result = run(
        &game,
        Options {
            fallback_all: true,
            ..options(1, Evaluation::Material)
        },
    );
    assert!(result.ranked[0].score > 0);
    assert!(result.ranked[0].mv.is_zeroing());
}

// Stability and classification

#[test]
fn only_move_when_the_alternatives_get_mated() {
    let analysis = run(&fen(MATE_IN_2), options(3, Evaluation::Material));
    assert_eq!(analysis.classification.kind, MoveKind::OnlyMove);
    assert_eq!(analysis.verdict, "prefer Qh7+");
}

#[test]
fn roughly_equal_when_the_gap_is_small() {
    let analysis = run(&moves("e4 e5 Nf3 d5"), options(3, Evaluation::Material));
    assert!(analysis.classification.gap.unwrap() < Options::default().equal_gap);
    assert_eq!(analysis.verdict, "roughly equal");
}

#[test]
fn best_move_is_recorded_per_depth() {
    // Iterative search over depths of the same parity: stability compares d with d - 2.
    let game = moves("e4 e5 Nf3 d5");
    let depths = |options| {
        run(&game, options)
            .best_by_depth
            .iter()
            .map(|&(depth, _)| depth)
            .collect::<Vec<_>>()
    };
    assert_eq!(depths(options(4, Evaluation::Material)), [2, 4]);
    assert_eq!(depths(options(3, Evaluation::Material)), [1, 3]);
    let single = run(
        &game,
        Options {
            iterative: false,
            ..options(2, Evaluation::Material)
        },
    );
    assert_eq!(single.best_by_depth.len(), 1);
    assert!(single.stable);
}

#[test]
fn no_candidates_in_the_start_position_without_the_book() {
    // The generator has no reasons in the start position; the book would supply moves.
    let analysis = run(&Game::default(), options(2, Evaluation::Material));
    assert!(analysis.ranked.is_empty());
    assert_eq!(analysis.verdict, "no candidates");
}

// Fixes from the puzzle-miss diagnosis (the default evaluation)

#[test]
fn a_sacrificial_check_reaches_the_root() {
    // Lichess 00HEh: Qe8+ gives up the queen on one-reply safety, so it ranked outside the
    // top 10 candidates. The search finds Qe8+ Rxe8 Rxe8#.
    let game = fen("3r2k1/pp3ppp/2p3b1/2n3P1/2B2q1P/5N2/PPP1QP2/4R1K1 w - - 0 24");
    assert_eq!(best(&game, Options::default()), "Qe8+");
    assert_eq!(best(&game, tree()), "Qe8+");
    let without = run(
        &game,
        Options {
            root_all_checks: false,
            ..tree()
        },
    );
    assert!(row(&without, "Qe8+").is_none());
}

#[test]
fn the_check_extension_sees_past_a_spite_check() {
    // Lichess 007gO: ...Qg5 threatens mate on g2 and the rook on c1. Without the extension,
    // Qd4+ e5 used up the plies. Depth 2: at depth 4 the tree finds Qg5 without extensions.
    let game = fen("2r3rk/5p2/4p2p/4q3/1Q6/8/1P3PPP/2R2RK1 b - - 1 31");
    let depth2 = options(2, Evaluation::default());
    assert_eq!(best(&game, depth2), "Qg5");
    assert_ne!(
        best(
            &game,
            Options {
                extensions: 0,
                ..depth2
            }
        ),
        "Qg5"
    );
}

#[test]
fn a_follow_up_check_is_searched_after_the_root() {
    // Lichess 001Fg: Ne2+ Kh2 Qf4+ wins; Qf4+ gives up material on one-reply safety, so it
    // was outside the top reply_width at ply 2 and the line was never seen. (At depth 3 that
    // cost the puzzle; at depth 4 Ne2+ ranks first either way, but only for another line.)
    let game = fen("5r1k/pQR3pp/5rp1/3B4/q2n4/7P/P4PP1/5RK1 b - - 4 30");
    for options in [Options::default(), tree()] {
        let analysis = run(&game, options);
        assert_eq!(analysis.ranked[0].san, "Ne2+");
        assert_eq!(pv(&analysis, &game, "Ne2+")[2], "Qf4+");
    }
    let without = run(
        &game,
        Options {
            all_checks_full: false,
            ..tree()
        },
    );
    assert!(!pv(&without, &game, "Ne2+").contains(&"Qf4+".to_owned()));
}

// Repetition: a position played earlier in the game is a draw

#[test]
fn only_positions_from_the_game_count_as_repeated() {
    let mut game = moves("Nf3 Nf6 Ng1 Ng8 Nf3 Nf6");
    let mut after = game.position().clone();
    after.play_unchecked(
        game.position()
            .legal_moves()
            .into_iter()
            .find(|&mv| san(game.position(), mv) == "Ng1")
            .unwrap(),
    );
    assert!(game.was_played_before_root(&after)); // back to a position of the game
    // A position repeated only within a line (not in the game) is not a draw.
    game = moves("e4 e5");
    let mut line = game.position().clone();
    for uci in ["g1f3", "g8f6", "f3g1", "f6g8", "g1f3"] {
        let mv = uci
            .parse::<shakmaty::uci::UciMove>()
            .unwrap()
            .to_move(&line)
            .unwrap();
        line.play_unchecked(mv);
        assert!(!game.was_played_before_root(&line), "{uci}");
    }
}

#[test]
fn repetition_on_a_quiescence_reply_matches_the_main_search() {
    let mut game = fen("8/2K2k2/8/1r6/Q7/8/8/8 w - - 0 1");
    for mv in ["a4a8", "f7e6", "a8a1", "e6d5"] {
        game.play_uci(mv).unwrap();
    }
    for depth in [1, 2] {
        let result = run(
            &game,
            Options {
                extensions: 0,
                threat: false,
                ..options(depth, Evaluation::Plans)
            },
        );
        assert_eq!(pv(&result, &game, "Qa8+"), ["Qa8+", "Ke6"]);
        assert_eq!(
            row(&result, "Qa8+").unwrap().ending,
            Ending::Draw(Draw::Repetition)
        );
        assert_eq!(row(&result, "Qa8+").unwrap().score, 0);
    }
}

/// Sweep game vs Stockfish 1600: winning (Stockfish 93% for Qxf5+), we gave checks that
/// repeated and the game was drawn by threefold repetition.
const REPEAT_GAME: &str = "c4 e5 Nc3 Nf6 Nf3 Nc6 g3 d5 cxd5 Nb4 Nxe5 Nfxd5 Qa4+ c6 d4 f6 Nc4 \
    Nxc3 bxc3 Qd5 Nb6 axb6 Qxa8 Qf5 cxb4 Bd6 Bd2 O-O Bg2 Be6 Qxb7 Bd5 g4 Qe6 Bxd5 cxd5 Qxb6 f5 \
    Bf4 Qe4 f3 Qxf4 h3 Rc8 Qb7 Rc2 Qa8+ Bb8 Qxd5+ Kf8 Qd8+ Kf7 Qd7+ Kf8";

#[test]
fn the_winning_side_avoids_repetition() {
    let analysis = run(&moves(REPEAT_GAME), Options::default());
    assert_ne!(analysis.ranked[0].san, "Qd8+"); // Qd8+ Kf7 Qd7+ repeats
    if let Some(repeat) = row(&analysis, "Qd8+") {
        assert!(repeat.win < analysis.ranked[0].win);
    }
}

#[test]
fn trap_reason_on_a_root_candidate() {
    let game = fen("r1bqkb1r/ppp2ppp/2np1n2/8/2P1p2N/P1N1P3/1P1P1PPP/R1BQKB1R b KQkq - 1 6");
    let analysis = run(&game, options(1, Evaluation::default()));
    assert!(reasons(row(&analysis, "g5").unwrap()).contains(&"traps Knight h4".to_owned()));
}

// The opponent's threat (game 006 of the phase 2 sweep, 17...Bh7?? 18.Nh5)

const NH5: &str = "1r1qk1br/p4pb1/2p1p1np/p2pP3/1P1P1NP1/P4N1R/2P2P2/R1BQ1K2 b k - 1 17";

#[test]
fn the_threat_is_a_quiet_knight_move() {
    // Nh5 ranks 8th on one-move gain, yet it is the threat.
    let analysis = run(&fen(NH5), Options::default());
    assert_eq!(analysis.threat.unwrap().san, "Nh5");
}

#[test]
fn no_threat_when_in_check() {
    let analysis = run(&moves("e4 e5 Qh5 Nc6 Qxf7+"), Options::default());
    assert!(analysis.threat.is_none());
}

#[test]
fn the_threat_is_searched_and_named() {
    let game = fen(NH5);
    let analysis = run(&game, Options::default());
    assert_eq!(analysis.ranked[0].san, "Nxf4"); // the only move that stops it (Stockfish too)
    let threat = analysis.threat.as_ref().unwrap();
    assert!(threat.real);
    let stoppers: Vec<_> = threat
        .stopped_by
        .iter()
        .map(|&mv| san(game.position(), mv))
        .collect();
    assert!(stoppers.contains(&"Nxf4".to_owned()));
    let bh7 = row(&analysis, "Bh7").unwrap();
    assert!(reasons(bh7).contains(&"allows Nh5".to_owned()));
    assert_eq!(pv(&analysis, &game, "Bh7")[1], "Nh5");
}

#[test]
fn a_pass_in_a_line_is_shown_as_quiet() {
    // Lines may contain a pass (the side to move has nothing better than a quiet move); the
    // replay names it and a pass cannot be replayed from a position in check.
    let game = Game::default();
    let mut analysis = run(&game, options(1, Evaluation::Material));
    analysis.ranked.clear();
    let line = RankedMove {
        mv: game.position().legal_moves()[0],
        san: String::new(),
        reasons: Vec::new(),
        candidate_index: 0,
        score: 0,
        win: 50.0,
        pv: vec![Ply::Pass],
        ending: human_chess::search::Ending::Evaluation,
        vs_threat: None,
    };
    assert_eq!(line.pv_san(game.position()).unwrap(), ["(quiet)"]);
}
