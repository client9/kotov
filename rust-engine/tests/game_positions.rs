//! Positions from played games where the engine went wrong (git show cc9485d:docs/experiments.md, "Full
//! games"). Each test names what a strong human sees.

use human_chess::notation::uci;
use human_chess::{
    candidates::generate,
    game::Game,
    positional::Weights,
    search::{Options, analyze},
};
use shakmaty::{Color, Position, Square};

/// First game vs Stockfish 1320, before White's 10th move. Stockfish: 10. Bf6! +4.0 (attacks
/// Rh8 from a square no black piece covers; after the forced ...Rg8 Black can't castle
/// kingside and ...Bg7 always drops the exchange). We played 10. Bb5 (+1.1).
const BF6_GAME: &str = "e4 Nc6 Nf3 d6 d4 Nf6 Nc3 g6 Be3 Bd7 h3 e6 e5 Nd5 Nxd5 exd5 Bg5 Qb8";

fn bf6() -> Game {
    Game::from_san_moves(BF6_GAME).unwrap()
}

#[test]
fn bf6_position_setup() {
    assert_eq!(
        bf6().fen().to_string(),
        "rq2kb1r/pppb1p1p/2np2p1/3pP1B1/3P4/5N1P/PPP2PP1/R2QKB1R w KQkq - 2 10"
    );
}

#[test]
fn bf6_is_generated_as_a_threat_to_a_safe_square() {
    let weights = Weights::fitted();
    let game = bf6();
    let rows = generate(game.position(), Some(&weights), true);
    let bf6 = rows
        .iter()
        .find(|c| uci(c.mv) == "g5f6")
        .expect("Bf6 generated");
    assert!(
        bf6.reasons
            .iter()
            .any(|r| r.text(&weights).contains("threatens"))
    );
    let mut after = game.clone();
    after.play_uci("g5f6").unwrap();
    let board = after.position().board();
    assert!(
        board
            .attacks_to(Square::F6, Color::Black, board.occupied())
            .is_empty()
    );
}

#[test]
fn bf6_forces_rg8_and_is_best() {
    // Needs the positional term king_stuck_centre (...Rg8 gives up kingside castling). The
    // margin is small (about 1 win%; Stockfish: 3 pawns), so this guards the direction only.
    // Since the 2026-12-11 evaluation, at 200k nodes (play mode's budget): at the default 50k
    // c4 still edges it (Stockfish 19: Bf6 80 win%, c4 59%).
    let game = bf6();
    let mut options = Options::default();
    options
        .set("AB_NODES", &serde_json::json!(200_000))
        .unwrap();
    let analysis = analyze(&game, &Weights::fitted(), options);
    assert_eq!(uci(analysis.ranked[0].mv), "g5f6");
    let line = analysis.ranked[0].pv_san(game.position()).unwrap();
    assert_eq!(line[1], "Rg8");
}
