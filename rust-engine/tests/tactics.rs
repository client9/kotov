use human_chess::notation::uci;
use human_chess::{
    game::Game,
    tactics::{best_reply, static_exchange},
};
use shakmaty::{Move, Role, Square, uci::UciMove};

// Golden exchange scores, first taken from the old Python engine.
fn assert_exchange(game: &Game, uci: &str, expected: i32) {
    let position = game.position();
    let mv = uci.parse::<UciMove>().unwrap().to_move(position).unwrap();
    assert_eq!(
        static_exchange(position, mv),
        Some(expected),
        "{uci} in {}",
        game.fen()
    );
}

#[test]
fn exchange_rejects_an_illegal_move_with_a_fabricated_capture() {
    let game = Game::default();
    let forged = Move::Normal {
        role: Role::Pawn,
        from: Square::A3,
        to: Square::A4,
        capture: Some(Role::Queen),
        promotion: None,
    };
    assert_eq!(static_exchange(game.position(), forged), None);
}

#[test]
fn exchange_accounts_for_pins_x_rays_and_mate() {
    for (fen, uci, expected) in [
        ("4k3/8/8/4p3/8/8/4R3/4K3 w - - 0 1", "e2e5", 100),
        ("4r1k1/8/8/4p3/8/8/4R3/6K1 w - - 0 1", "e2e5", -400),
        ("4r1k1/8/8/4p3/8/8/4R3/4R1K1 w - - 0 1", "e2e5", 100),
        ("6k1/5b2/4p3/8/8/8/4Q3/5RK1 w - - 0 1", "e2e6", -800),
        ("5k2/5b2/4p3/8/8/8/4Q3/5RK1 w - - 0 1", "e2e6", 100),
        (
            "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
            "h5f7",
            100,
        ),
    ] {
        assert_exchange(&Game::from_fen(fen).unwrap(), uci, expected);
    }
}

#[test]
fn exchange_accounts_for_promotions_and_en_passant() {
    for (fen, uci, expected) in [
        ("8/P7/7k/8/8/8/8/K7 w - - 0 1", "a7a8q", 800),
        ("8/P7/7k/8/8/8/8/K7 w - - 0 1", "a7a8n", 220),
        ("1r6/P7/7k/8/8/8/8/K7 w - - 0 1", "a7a8q", -100),
        ("1r6/P7/7k/8/8/8/8/K7 w - - 0 1", "a7b8q", 1300),
        ("7k/8/8/8/R7/8/1p5K/n7 w - - 0 1", "a4a1", -980),
    ] {
        assert_exchange(&Game::from_fen(fen).unwrap(), uci, expected);
    }

    let mut game = Game::default();
    for mv in ["e2e4", "a7a6", "e4e5", "d7d5"] {
        game.play_uci(mv).unwrap();
    }
    assert_exchange(&game, "e5d6", 0);
}

#[test]
fn equal_value_recaptures_use_the_higher_square_first() {
    let game = Game::from_fen("3r4/4k3/8/3p1b2/2P4R/3P1P2/8/3K4 b - - 2 22").unwrap();
    // f3xe4 leaves d3 blocking the rook on d8. d3xe4 opens the d-file with check.
    assert_exchange(&game, "f5e4", -330);
}

#[test]
fn best_reply_counts_a_queen_promotion() {
    // A pawn on the 7th threatens to queen (00AuR: h7 threatens h8=Q); a guarded square doesn't.
    let reply = |fen: &str| {
        let reply = best_reply(Game::from_fen(fen).unwrap().position());
        let mv = reply.mv.map(uci);
        (mv, reply.loss, reply.mates)
    };
    assert_eq!(
        reply("8/P7/7k/8/8/8/8/K7 w - - 0 1"),
        (Some("a7a8q".to_owned()), 800, false)
    );
    assert_eq!(
        reply("1r6/P7/7k/8/8/8/8/K7 w - - 0 1").0.as_deref(),
        Some("a7b8q")
    );
    assert_eq!(reply("r7/P7/7k/8/8/8/8/K7 w - - 0 1").0, None);
}

#[test]
fn gives_check_matches_playing_the_move() {
    use human_chess::tactics::gives_check;
    use shakmaty::{CastlingMode, Chess, Position, fen::Fen};
    let check = |position: &Chess| {
        for mv in position.legal_moves() {
            let mut next = position.clone();
            next.play_unchecked(mv);
            assert_eq!(
                gives_check(position, mv),
                next.is_check(),
                "{mv:?} in {}",
                Fen::from_position(position, shakmaty::EnPassantMode::Legal)
            );
        }
    };
    // Castling with check, en passant discovering a check, promotions with check,
    // a king move discovering a check.
    for fen in [
        "5k2/8/8/8/8/8/8/4K2R w K - 0 1",
        "8/8/8/K2pP2q/8/8/8/7k w - d6 0 1",
        "8/8/8/1k1pP2R/8/8/8/K7 w - d6 0 1",
        "3k4/1P6/8/8/8/8/8/K7 w - - 0 1",
        "8/8/8/8/8/8/8/R1K4k w - - 0 1",
        "4k3/8/8/8/4K3/8/8/4R3 w - - 0 1",
    ] {
        let position: Chess = fen
            .parse::<Fen>()
            .unwrap()
            .into_position(CastlingMode::Standard)
            .unwrap();
        check(&position);
    }
    // Every legal move along pseudo-random games.
    let mut seed: u64 = 0x2545_f491_4f6c_dd1d;
    for _ in 0..200 {
        let mut position = Chess::default();
        for _ in 0..120 {
            let moves = position.legal_moves();
            if moves.is_empty() {
                break;
            }
            check(&position);
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            position.play_unchecked(moves[(seed % moves.len() as u64) as usize]);
        }
    }
}
