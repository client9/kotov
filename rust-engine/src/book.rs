use std::{collections::HashMap, sync::LazyLock};

use serde::Deserialize;
use shakmaty::{Chess, EnPassantMode, Move, fen::Epd, san::SanPlus, uci::UciMove};

#[derive(Debug, Default, Deserialize)]
pub struct Book {
    #[serde(default)]
    positions: HashMap<String, Entry>,
}

#[derive(Debug, Deserialize)]
struct Entry {
    games: u64,
    moves: HashMap<String, (u64, f64)>,
}

#[derive(Clone, Debug)]
pub struct BookMove {
    pub mv: Move,
    pub san: String,
    pub uci: String,
    pub games: u64,
    pub share: f64,
    pub score: f64,
}

#[derive(Debug)]
pub struct BookPosition {
    pub games: u64,
    pub moves: Vec<BookMove>,
}

pub struct BookOptions<'a> {
    pub book: &'a Book,
    /// Selects a ticket in 0..total games for weighted play.
    /// Leave empty for the most popular accepted move.
    pub draw: Option<&'a dyn Fn(u64) -> u64>,
}

impl Book {
    pub fn from_json(text: &str) -> Result<Self, serde_json::Error> {
        serde_json::from_str(text)
    }

    /// The book built into the binary (data/book/book.json), parsed on first use.
    pub fn bundled() -> &'static Self {
        static BOOK: LazyLock<Book> = LazyLock::new(|| {
            Book::from_json(include_str!("../../data/book/book.json"))
                .expect("the checked-in opening book is valid")
        });
        &BOOK
    }

    pub fn lookup(&self, position: &Chess) -> Option<BookPosition> {
        let key = Epd::from_position(position, EnPassantMode::Legal).to_string();
        let entry = self.positions.get(&key).filter(|entry| entry.games > 0)?;
        let mut moves: Vec<_> = entry
            .moves
            .iter()
            .filter_map(|(uci, &(games, score))| {
                let mv = uci.parse::<UciMove>().ok()?.to_move(position).ok()?;
                // Rounded to 3 decimals, as book.json's shares were when the baselines were made.
                let share = format!("{:.3}", games as f64 / entry.games as f64)
                    .parse()
                    .expect("finite book share");
                Some(BookMove {
                    mv,
                    san: SanPlus::from_move(position.clone(), mv).to_string(),
                    uci: uci.clone(),
                    games,
                    share,
                    score,
                })
            })
            .collect();
        moves.sort_by(|a, b| b.games.cmp(&a.games).then_with(|| a.uci.cmp(&b.uci)));
        (!moves.is_empty()).then_some(BookPosition {
            games: entry.games,
            moves,
        })
    }
}
