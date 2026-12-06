use human_chess::{
    book::{Book, BookOptions},
    game::Game,
    openings::Openings,
    positional::Weights,
    search::{Options, analyze_with_book},
};
use serde_json::json;
use shakmaty::{CastlingMode, uci::UciMove};

fn play(moves: &str) -> Game {
    let mut game = Game::default();
    for mv in moves.split_whitespace() {
        game.play_uci(mv).unwrap();
    }
    game
}

#[test]
fn book_considers_popular_and_weighted_moves_after_search() {
    let book = Book::bundled();
    let weights = Weights::fitted();
    let game = Game::default();
    let entry = book.lookup(game.position()).unwrap();
    assert_eq!(entry.games, 31_120);
    assert_eq!(entry.moves[0].uci, "e2e4");
    let options = Options {
        depth: 1,
        threat: false,
        ..Options::default()
    };
    let choose = |draw| {
        analyze_with_book(
            &game,
            &weights,
            options,
            Some(BookOptions { book: &book, draw }),
            &|| false,
            &mut |_, _| {},
        )
        .unwrap()
    };
    let popular = choose(None);
    assert_eq!(popular.ranked[0].mv, entry.moves[0].mv);
    let last = |total| total - 1;
    let weighted = choose(Some(&last));
    let selected = weighted.book.unwrap().chosen.unwrap();
    assert_ne!(selected, entry.moves[0].mv);
    assert!(entry.moves.iter().any(|mv| mv.mv == selected));
    assert_eq!(weighted.ranked[0].mv, selected);
}

#[test]
fn book_rejects_a_losing_move_and_ignores_illegal_entries() {
    let game = play("e2e4 e7e5 g1f3");
    let book = Book::from_json(
        &json!({"positions": {
            game.epd().to_string(): {"games": 50, "moves": {"d8g5": [30, 0.5], "e8e5": [20, 0.7]}}
        }})
        .to_string(),
    )
    .unwrap();
    assert_eq!(book.lookup(game.position()).unwrap().moves.len(), 1);
    let weights = Weights::fitted();
    let analysis = analyze_with_book(
        &game,
        &weights,
        Options {
            depth: 2,
            ..Options::default()
        },
        Some(BookOptions {
            book: &book,
            draw: None,
        }),
        &|| false,
        &mut |_, _| {},
    )
    .unwrap();
    let book = analysis.book.unwrap();
    assert_eq!(book.chosen, None);
    assert_eq!(
        UciMove::from_move(book.rejected[0].0, CastlingMode::Standard).to_string(),
        "d8g5"
    );
}

#[test]
fn opening_lookup_follows_transpositions_and_real_game_history() {
    let openings = Openings::bundled();
    let a = play("d2d4 g8f6 c2c4 e7e6 b1c3 f8b4");
    let b = play("c2c4 e7e6 b1c3 g8f6 d2d4 f8b4");
    let found = openings.lookup(&a).unwrap();
    assert_eq!(found.opening.name, "Nimzo-Indian Defense");
    assert_eq!(openings.lookup(&b).unwrap().opening, found.opening);
    assert_eq!(found.plies_out, 0);
    let french =
        play("e2e4 e7e6 d2d4 d7d5 e4e5 c7c5 c2c3 b8c6 g1f3 d8b6 a2a3 g8h6 b2b4 c5d4 c3d4 h6f5");
    let found = openings.lookup(&french).unwrap();
    assert!(
        found
            .opening
            .name
            .starts_with("French Defense: Advance Variation")
    );
    assert_eq!(found.plies_out, 4);
    assert!(
        openings
            .lookup(&Game::from_fen(&french.fen().to_string()).unwrap())
            .is_none()
    );
}
