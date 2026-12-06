use std::{collections::HashMap, fmt, sync::LazyLock};

use shakmaty::{Chess, EnPassantMode, Position, fen::Epd, san::San};

use crate::game::Game;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Opening {
    pub eco: String,
    pub name: String,
    pub line: String,
}

#[derive(Debug)]
pub struct NamedOpening<'a> {
    pub opening: &'a Opening,
    pub plies_out: usize,
}

#[derive(Debug)]
pub struct OpeningError {
    row: usize,
    text: String,
}

impl fmt::Display for OpeningError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "invalid opening row {} ({})", self.row, self.text)
    }
}

impl std::error::Error for OpeningError {}

#[derive(Debug, Default)]
pub struct Openings {
    table: HashMap<Epd, Opening>,
}

impl Openings {
    /// The opening tables built into the binary (data/openings/), parsed on first use.
    pub fn bundled() -> &'static Self {
        static OPENINGS: LazyLock<Openings> = LazyLock::new(|| {
            Openings::from_tsv([
                include_str!("../../data/openings/a.tsv"),
                include_str!("../../data/openings/b.tsv"),
                include_str!("../../data/openings/c.tsv"),
                include_str!("../../data/openings/d.tsv"),
                include_str!("../../data/openings/e.tsv"),
            ])
            .expect("the checked-in opening tables are valid")
        });
        &OPENINGS
    }

    pub fn from_tsv<'a>(sources: impl IntoIterator<Item = &'a str>) -> Result<Self, OpeningError> {
        let mut table = HashMap::new();
        for source in sources {
            for (row, line) in source.lines().enumerate().skip(1) {
                if line.is_empty() {
                    continue;
                }
                let invalid = || OpeningError {
                    row: row + 1,
                    text: line.to_owned(),
                };
                let mut columns = line.splitn(3, '\t');
                let eco = columns.next().ok_or_else(invalid)?;
                let name = columns.next().ok_or_else(invalid)?;
                let pgn = columns.next().ok_or_else(invalid)?;
                let mut position = Chess::default();
                for san in pgn
                    .split_whitespace()
                    .filter(|token| !token.as_bytes()[0].is_ascii_digit())
                {
                    let mv = san
                        .parse::<San>()
                        .ok()
                        .and_then(|san| san.to_move(&position).ok())
                        .ok_or_else(invalid)?;
                    position.play_unchecked(mv);
                }
                let key = Epd::from_position(&position, EnPassantMode::Legal);
                table.entry(key).or_insert_with(|| Opening {
                    eco: eco.to_owned(),
                    name: name.to_owned(),
                    line: pgn.to_owned(),
                });
            }
        }
        Ok(Self { table })
    }

    pub fn lookup(&self, game: &Game) -> Option<NamedOpening<'_>> {
        game.positions_backwards()
            .enumerate()
            .find_map(|(plies_out, position)| {
                self.table
                    .get(&Epd::from_position(position, EnPassantMode::Legal))
                    .map(|opening| NamedOpening { opening, plies_out })
            })
    }
}
