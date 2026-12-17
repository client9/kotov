use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, ChildStdin, Command, Stdio},
    sync::mpsc::{self, Receiver},
    thread,
    time::{Duration, Instant},
};

use human_chess::game::Game;
use serde_json::Value;
use shakmaty::uci::UciMove;

struct Engine {
    child: Child,
    input: ChildStdin,
    output: Receiver<String>,
}

impl Engine {
    fn new() -> Self {
        let mut child = Command::new(env!("CARGO_BIN_EXE_human-chess-uci"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let input = child.stdin.take().unwrap();
        let stdout = child.stdout.take().unwrap();
        let (sender, output) = mpsc::channel();
        thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if sender.send(line).is_err() {
                    break;
                }
            }
        });
        Self {
            child,
            input,
            output,
        }
    }

    fn send(&mut self, command: &str) {
        writeln!(self.input, "{command}").unwrap();
        self.input.flush().unwrap();
    }

    fn until(&self, prefix: &str) -> Vec<String> {
        let mut lines = Vec::new();
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            let line = self
                .output
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .unwrap_or_else(|err| panic!("waiting for {prefix}: {err}, got {lines:?}"));
            let done = line.starts_with(prefix);
            lines.push(line);
            if done {
                return lines;
            }
        }
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[test]
fn handshake_replay_and_mate_score() {
    let mut engine = Engine::new();
    engine.send("uci");
    let handshake = engine.until("uciok");
    for option in ["Depth", "Book", "BookChoice", "Explain"] {
        assert!(
            handshake
                .iter()
                .any(|line| line.starts_with(&format!("option name {option} ")))
        );
    }
    engine.send("isready");
    assert_eq!(engine.until("readyok"), ["readyok"]);
    engine.send("setoption name Book value false");
    engine.send("setoption name Explain value true");
    engine.send("position startpos moves f2f3 e7e5 g2g4");
    engine.send("go depth 2");
    let lines = engine.until("bestmove");
    assert_eq!(lines.last().unwrap(), "bestmove d8h4");
    assert!(
        lines
            .iter()
            .any(|line| line.contains("score mate 1") && line.ends_with("pv d8h4"))
    );
    assert!(lines.iter().any(|line| line.starts_with("info string ")));
    let nodes = lines
        .iter()
        .find_map(|line| line.strip_prefix("info nodes "))
        .and_then(|rest| rest.split_whitespace().next())
        .and_then(|n| n.parse::<u64>().ok());
    assert!(nodes.is_some_and(|n| n > 0), "{lines:?}");
    engine.send("quit");
    assert!(engine.child.wait().unwrap().success());
}

#[test]
fn stop_replies_once_and_new_search_ignores_old_worker_output() {
    let mut engine = Engine::new();
    engine.send("setoption name Book value false");
    engine.send("setoption name Explain value false");
    engine.send("setoption name Depth value 6");
    engine.send("position startpos");
    engine.send("go infinite");
    engine.send("isready");
    assert!(
        engine
            .until("readyok")
            .iter()
            .all(|line| !line.starts_with("bestmove "))
    );
    engine.send("stop");
    let lines = engine.until("bestmove");
    let best = lines.last().unwrap().strip_prefix("bestmove ").unwrap();
    assert!(
        best.parse::<UciMove>()
            .unwrap()
            .to_move(Game::default().position())
            .is_ok()
    );

    engine.send("stop");
    engine.send("position fen 7k/6Q1/6K1/8/8/8/8/8 b - - 0 1");
    engine.send("go depth 1");
    assert_eq!(engine.until("bestmove"), ["bestmove 0000"]);
    engine.send("isready");
    assert_eq!(engine.until("readyok"), ["readyok"]);
}

#[test]
fn clock_budget_and_infinite_search_both_return_legal_moves() {
    let mut engine = Engine::new();
    engine.send("setoption name Book value false");
    engine.send("setoption name Explain value false");
    engine.send("setoption name Depth value 1");
    engine.send("go infinite");
    let lines = engine.until("info depth");
    assert!(lines.iter().all(|line| !line.starts_with("bestmove ")));
    engine.send("isready");
    assert!(
        engine
            .until("readyok")
            .iter()
            .all(|line| !line.starts_with("bestmove "))
    );
    engine.send("stop");
    let best = engine.until("bestmove").pop().unwrap();
    engine.send("position startpos");
    engine.send("go movetime 1");
    let timed = engine.until("bestmove").pop().unwrap();
    for line in [best, timed] {
        let value = line.strip_prefix("bestmove ").unwrap();
        assert!(
            value
                .parse::<UciMove>()
                .unwrap()
                .to_move(Game::default().position())
                .is_ok()
        );
    }
}

#[test]
fn a_time_limit_also_applies_to_explicit_depth_searches() {
    let mut engine = Engine::new();
    for command in ["go depth 4 movetime 0", "go depth 4 wtime 0 btime 0"] {
        engine.send(command);
        let lines = engine.until("bestmove");
        assert_eq!(lines.len(), 1, "{command}: {lines:?}");
        let best = lines[0].strip_prefix("bestmove ").unwrap();
        assert!(
            best.parse::<UciMove>()
                .unwrap()
                .to_move(Game::default().position())
                .is_ok()
        );
    }
}

#[test]
fn searchmoves_restricts_the_search_book_and_stop_fallback() {
    let mut engine = Engine::new();
    engine.send("go searchmoves a2a3 e2e5 depth 1");
    let lines = engine.until("bestmove");
    assert!(
        lines
            .iter()
            .any(|line| line.starts_with("info depth 1 ") && line.contains(" pv a2a3"))
    );
    assert_eq!(lines.last().unwrap(), "bestmove a2a3");

    engine.send("go depth 1 searchmoves d2d4 e2e4");
    assert_eq!(engine.until("bestmove").last().unwrap(), "bestmove e2e4");

    engine.send("go infinite searchmoves h2h3");
    engine.send("stop");
    assert_eq!(engine.until("bestmove").last().unwrap(), "bestmove h2h3");

    engine.send("go depth 1 searchmoves e2e5");
    assert_eq!(engine.until("bestmove"), ["bestmove 0000"]);
}

#[test]
fn an_illegal_move_in_position_keeps_the_moves_before_it() {
    let mut engine = Engine::new();
    engine.send("setoption name Book value false");
    // e7e9 is not a move: the game is the position after 1. f3 e5 2. g4, and the
    // engine says which moves it ignored.
    engine.send("position startpos moves f2f3 e7e5 g2g4 e7e9 d8h4");
    engine.send("go depth 2");
    let lines = engine.until("bestmove");
    assert!(
        lines
            .iter()
            .any(|line| line.starts_with("info string moves from e7e9 ignored"))
    );
    assert_eq!(lines.last().unwrap(), "bestmove d8h4");
    // An invalid starting position is reported and the previous game stays.
    engine.send("position fen not-a-fen");
    engine.send("go depth 2");
    let lines = engine.until("bestmove");
    assert!(
        lines
            .iter()
            .any(|line| line.starts_with("info string position ignored"))
    );
    assert_eq!(lines.last().unwrap(), "bestmove d8h4");
}

#[test]
fn batch_analysis_recovers_after_a_bad_request_and_explains_the_score() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_human-chess-analyze"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    writeln!(input, r#"{{"moves":["e2e5"]}}"#).unwrap();
    writeln!(
        input,
        r#"{{"moves":["f2f3","e7e5","g2g4"],"depth":1,"book":false}}"#
    )
    .unwrap();
    drop(input);
    let result = child.wait_with_output().unwrap();
    assert!(result.status.success());
    let lines: Vec<Value> = String::from_utf8(result.stdout)
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert!(lines[0]["error"].is_string());
    assert_eq!(lines[1]["ranked"][0]["uci"], "d8h4");
    assert_eq!(
        lines[1]["ranked"][0]["score"],
        lines[1]["explanation"]["lines"][0]["features"]["total"]
    );
}

#[test]
fn the_text_report_names_the_threat_the_candidates_and_the_reasons() {
    // Scholar position: Black must stop Qxf7#.
    let output = Command::new(env!("CARGO_BIN_EXE_human-chess-analyze"))
        .args(["--report", "--depth", "3", "--moves", "e4 e5 Bc4 Nc6 Qh5"])
        .output()
        .unwrap();
    assert!(output.status.success());
    let text = String::from_utf8(output.stdout).unwrap();
    for expected in [
        "FEN: r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3",
        "Opening: Bishop's Opening (C23)",
        "== Black (to move) ==",
        "!! THREATENS MATE (if it were its move): Qxf7#",
        "Threat: if Black passed, White would play Qxf7#",
        "1. Qf6",
        "Best: Qf6",
        "vs Nf6 (0%): checkmate (Qf6 no mate, Nf6 gets mated).",
    ] {
        assert!(text.contains(expected), "{expected}\n{text}");
    }
    let bad = Command::new(env!("CARGO_BIN_EXE_human-chess-analyze"))
        .args(["--report", "--moves", "e4 e4"])
        .output()
        .unwrap();
    assert!(!bad.status.success());
}

#[test]
fn the_text_report_shows_the_structure_and_plans() {
    let output = Command::new(env!("CARGO_BIN_EXE_human-chess-analyze"))
        .args([
            "--report",
            "--depth",
            "1",
            "--no-book",
            "--moves",
            "d4 d5 c4 e6 Nc3 Nf6 cxd5 exd5 Bg5 c6 e3 Be7 Bd3 O-O Qc2 Nbd7 Nf3 Re8",
        ])
        .output()
        .unwrap();
    let text = String::from_utf8(output.stdout).unwrap();
    assert!(text.contains("Structure: Carlsbad"), "{text}");
    assert!(
        text.contains("Plans for White: minority attack b4-b5"),
        "{text}"
    );
}

#[test]
fn a_timed_move_in_play_mode_still_plays_the_book() {
    // Checking the book moves must end before the hard time limit, or the book's choice is
    // lost. The info line after the book's choice names the move played.
    let mut engine = Engine::new();
    for go in ["go movetime 500", "go wtime 10000 btime 10000"] {
        let started = Instant::now();
        engine.send("position startpos moves e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 b5a4");
        engine.send(go);
        let lines = engine.until("bestmove");
        assert!(started.elapsed() < Duration::from_millis(1000), "{lines:?}");
        assert_eq!(lines.last().unwrap(), "bestmove g8f6", "{lines:?}");
    }
}
