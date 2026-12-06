use human_chess::game::{Game, GameError};
use shakmaty::{CastlingMode, EnPassantMode, Position, perft, san::SanPlus, uci::UciMove};

#[test]
fn standard_perft_positions() {
    assert_eq!(perft(Game::default().position(), 4), 197_281);
    let game =
        Game::from_fen("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1")
            .unwrap();
    assert_eq!(perft(game.position(), 3), 97_862);
}

#[test]
fn replays_standard_castling_in_uci_and_san() {
    let mut game = Game::default();
    for mv in ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6"] {
        game.play_uci(mv).unwrap();
    }
    let before = game.position().clone();
    let castle = game.play_uci("e1g1").unwrap();
    assert!(castle.is_castle());
    assert_eq!(
        UciMove::from_move(castle, CastlingMode::Standard).to_string(),
        "e1g1"
    );
    assert_eq!(SanPlus::from_move(before, castle).to_string(), "O-O");
    assert_eq!(
        game.fen().to_string(),
        "r1bqkbnr/1ppp1ppp/p1n5/1B2p3/4P3/5N2/PPPP1PPP/RNBQ1RK1 b kq - 1 4"
    );
}

#[test]
fn en_passant_notation_matches_python_for_a_pinned_pawn() {
    let mut game = Game::from_fen("k3r3/8/8/3pP3/8/8/8/4K3 w - d6 0 1").unwrap();
    assert_eq!(game.epd().to_string(), "k3r3/8/8/3pP3/8/8/8/4K3 w - -");
    assert_eq!(game.fen().to_string(), "k3r3/8/8/3pP3/8/8/8/4K3 w - - 0 1");
    assert!(matches!(
        game.play_uci("e5d6"),
        Err(GameError::IllegalMove(_))
    ));

    assert_eq!(
        game.position()
            .zobrist_hash::<shakmaty::zobrist::Zobrist64>(EnPassantMode::PseudoLegal)
            .0,
        0xfc93_a441_81d5_0f4e
    );

    let mut game = Game::from_fen("k7/8/8/3pP3/8/8/8/4K3 w - d6 0 1").unwrap();
    assert_eq!(game.epd().to_string(), "k7/8/8/3pP3/8/8/8/4K3 w - d6");
    assert!(game.play_uci("e5d6").unwrap().is_en_passant());
}

#[test]
fn search_history_recognizes_game_repetition_and_resets_on_irreversible_moves() {
    let mut game = Game::default();
    assert!(!game.was_played_before_root(game.position()));
    for mv in ["g1f3", "g8f6", "f3g1", "f6g8"] {
        game.play_uci(mv).unwrap();
    }
    assert!(game.was_played_before_root(game.position()));

    let before_pawn_move = game.position().clone();
    game.play_uci("e2e4").unwrap();
    assert!(!game.was_played_before_root(&before_pawn_move));

    let mut game = Game::from_fen("4k3/8/8/8/8/8/8/4K2R w K - 0 1").unwrap();
    let before_losing_castling_rights = game.position().clone();
    game.play_uci("h1h2").unwrap();
    assert!(!game.was_played_before_root(&before_losing_castling_rights));
}

#[test]
fn invalid_uci_leaves_the_game_intact() {
    let mut game = Game::default();
    let original = game.fen();
    assert!(matches!(game.play_uci("bad"), Err(GameError::Uci(_))));
    for mv in ["e2e5", "0000"] {
        assert!(matches!(game.play_uci(mv), Err(GameError::IllegalMove(_))));
    }
    assert_eq!(game.fen(), original);
    assert!(!game.was_played_before_root(game.position()));
}

#[test]
fn checks_castling_through_attack_and_underpromotion() {
    let mut game = Game::from_fen("k4r2/8/8/8/8/8/8/4K2R w K - 0 1").unwrap();
    assert!(matches!(
        game.play_uci("e1g1"),
        Err(GameError::IllegalMove(_))
    ));

    let mut game = Game::from_fen("7k/P7/8/8/8/8/8/7K w - - 0 1").unwrap();
    let before = game.position().clone();
    let promotion = game.play_uci("a7a8n").unwrap();
    assert_eq!(SanPlus::from_move(before, promotion).to_string(), "a8=N");
    assert!(game.position().is_insufficient_material());
}

#[test]
fn distinguishes_checkmate_from_stalemate() {
    let mate = Game::from_fen("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1").unwrap();
    let stalemate = Game::from_fen("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1").unwrap();
    assert!(mate.position().is_checkmate());
    assert!(stalemate.position().is_stalemate());
}
