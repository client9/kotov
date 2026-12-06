//! Shared test helpers: games from SAN moves or a FEN, and the golden fixtures.
//!
//! Golden fixtures: one JSON case per line in tests/fixtures/, each with the engine's
//! expected output. They were first exported from the old Python engine (when the Rust
//! port had to match it); now they pin the current engine's results. After a deliberate change to the search,
//! evaluation or candidates, regenerate them with
//!
//!     UPDATE_FIXTURES=1 cargo test --release --manifest-path rust-engine/Cargo.toml
//!
//! and review the diff (`git diff rust-engine/tests/fixtures/`) like any other change.

// Each test file compiles this module and uses only part of it.
#![allow(dead_code)]

use std::path::PathBuf;

use human_chess::game::Game;
use serde::{Serialize, de::DeserializeOwned};
use serde_json::Value;

/// The game after these SAN moves from the initial position ("e4 e5 Nf3").
pub fn moves(san: &str) -> Game {
    Game::from_san_moves(san).unwrap()
}

/// A game starting from this FEN.
pub fn fen(fen: &str) -> Game {
    Game::from_fen(fen).unwrap()
}

pub struct Golden {
    path: PathBuf,
    update: bool,
    cases: Vec<String>,
}

impl Golden {
    pub fn open(name: &str) -> Self {
        Self {
            path: PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("tests/fixtures")
                .join(name),
            update: std::env::var_os("UPDATE_FIXTURES").is_some(),
            cases: Vec::new(),
        }
    }

    pub fn cases<T: DeserializeOwned>(&self) -> Vec<T> {
        std::fs::read_to_string(&self.path)
            .unwrap_or_else(|error| panic!("{}: {error}", self.path.display()))
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect()
    }

    /// True when the fixture is being rewritten instead of checked.
    pub fn updating(&self) -> bool {
        self.update
    }

    /// A case with its expected output replaced by the engine's (update mode).
    pub fn record(&mut self, case: &impl Serialize) {
        self.cases.push(serde_json::to_string(case).unwrap());
    }

    pub fn finish(self) {
        if self.update {
            std::fs::write(&self.path, self.cases.join("\n") + "\n").unwrap();
        }
    }
}

/// `expected` agrees with `actual` on every key `actual` has (objects), element by
/// element (arrays); extra keys in `expected` are ignored.
pub fn assert_subset(actual: &Value, expected: &Value, path: &str) {
    match (actual, expected) {
        (Value::Object(actual), _) => {
            for (key, value) in actual {
                assert_subset(value, &expected[key], &format!("{path}.{key}"));
            }
        }
        (Value::Array(actual), Value::Array(expected)) => {
            assert_eq!(actual.len(), expected.len(), "length of {path}");
            for (index, (a, e)) in actual.iter().zip(expected).enumerate() {
                assert_subset(a, e, &format!("{path}[{index}]"));
            }
        }
        _ => assert_eq!(actual, expected, "{path}"),
    }
}
