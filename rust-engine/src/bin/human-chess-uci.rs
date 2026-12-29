use std::{
    collections::VecDeque,
    fmt::Write as _,
    io::{self, BufRead, Write},
    sync::{
        Arc, LazyLock, Mutex, PoisonError,
        atomic::{AtomicBool, Ordering},
        mpsc::{self, Receiver, RecvTimeoutError, Sender},
    },
    thread,
    time::{Duration, Instant},
};

use human_chess::{
    book::{Book, BookOptions},
    candidates::Reason,
    explain::explain_top_move,
    game::Game,
    notation::uci,
    positional::Weights,
    search::{
        Analysis, DEFAULT_DEPTH, Extras, Memory, Options, Ply, RankedMove, analyze_with, mate_in,
    },
};
use shakmaty::{Color, Move, Position, uci::UciMove};

/// The fitted weights, shared by every search thread.
static WEIGHTS: LazyLock<Weights> = LazyLock::new(Weights::fitted);

/// Explained mode: decision nodes per millisecond the whole move should take (threat,
/// decision, 9 explained alternatives), the median of 40 positions at 50,000 nodes on
/// 2026-12-12. Play mode needs no such rate: its decision stops on the clock.
const NODES_PER_MS: usize = 300;
const MIN_NODES: usize = 5_000;
/// A timed move's most nodes. It bounds the transposition table's memory (about 14 MB per
/// million nodes); play mode searches about 1,000 nodes per millisecond.
const MAX_NODES: usize = 30_000_000;

/// When play mode's decision stops: the time the move should take, less a little for
/// finishing and sending it. In a book position a third of that: checking the book moves
/// takes about as long again, and running into the hard limit would lose the book's choice.
fn decision_time(budget_ms: u64, in_book: bool) -> Duration {
    let time = Duration::from_millis(budget_ms - (budget_ms / 10).min(5));
    if in_book { time / 3 } else { time }
}

enum Event {
    Command(String),
    Eof,
    Depth {
        job: u64,
        best: Move,
        info: String,
    },
    Finished {
        job: u64,
        best: Option<Move>,
        book_info: Option<String>,
        explanation: Option<String>,
        elapsed: Duration,
        /// The search's nodes (reported as `info nodes`, so a match can count them).
        nodes: u64,
    },
}

struct Job {
    id: u64,
    stop: Arc<AtomicBool>,
    best: Option<Move>,
    deadline: Option<Instant>,
    infinite: bool,
    full_depth: bool,
}

#[derive(Default)]
struct Go {
    depth: Option<u8>,
    nodes: Option<usize>,
    movetime: Option<u64>,
    wtime: Option<u64>,
    btime: Option<u64>,
    winc: u64,
    binc: u64,
    infinite: bool,
    searchmoves: Option<Vec<UciMove>>,
}

impl Go {
    fn parse(words: &[&str]) -> Self {
        fn number<T: std::str::FromStr>(word: Option<&&str>) -> Option<T> {
            word.and_then(|word| word.parse().ok())
        }
        let mut go = Self::default();
        let mut words = words.iter().peekable();
        while let Some(word) = words.next() {
            match *word {
                "depth" => go.depth = number(words.next()),
                "nodes" => go.nodes = number(words.next()),
                "movetime" => go.movetime = number(words.next()),
                "wtime" => go.wtime = number(words.next()),
                "btime" => go.btime = number(words.next()),
                "winc" => go.winc = number(words.next()).unwrap_or_default(),
                "binc" => go.binc = number(words.next()).unwrap_or_default(),
                "infinite" => go.infinite = true,
                "searchmoves" => {
                    let moves = go.searchmoves.get_or_insert_with(Vec::new);
                    while let Some(mv) = words.peek().and_then(|word| word.parse::<UciMove>().ok())
                    {
                        moves.push(mv);
                        words.next();
                    }
                }
                _ => {}
            }
        }
        go
    }
}

struct Engine {
    game: Game,
    use_book: bool,
    weighted: bool,
    explain: bool,
    depth: u8,
    /// Search switches set by the `Set` option (`NAME=VALUE,NAME=VALUE`; for tuning and
    /// experiments), applied over the mode's settings at each `go`.
    overrides: Vec<(String, serde_json::Value)>,
    /// What the game's searches learned (play mode), replaced by an empty one for a new game or
    /// new settings. A search holds the lock until it ends, so the next one waits for a
    /// stopped one, which ends within a few nodes.
    memory: Arc<Mutex<Memory>>,
    full_depth_times: VecDeque<Duration>,
    next_id: u64,
    active: Option<Job>,
}

impl Default for Engine {
    fn default() -> Self {
        Self {
            game: Game::default(),
            use_book: true,
            weighted: false,
            // Play mode by default (2026-12-07): the time goes to the decision.
            explain: false,
            depth: DEFAULT_DEPTH,
            overrides: Vec::new(),
            memory: Arc::default(),
            full_depth_times: VecDeque::new(),
            next_id: 0,
            active: None,
        }
    }
}

impl Engine {
    fn run(
        &mut self,
        events: Receiver<Event>,
        sender: &Sender<Event>,
        out: &mut impl Write,
    ) -> io::Result<()> {
        loop {
            let event = if let Some(deadline) = self.active.as_ref().and_then(|job| job.deadline) {
                match events.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
                    Ok(event) => event,
                    Err(RecvTimeoutError::Timeout) => {
                        self.stop(out)?;
                        continue;
                    }
                    Err(RecvTimeoutError::Disconnected) => break,
                }
            } else {
                match events.recv() {
                    Ok(event) => event,
                    Err(_) => break,
                }
            };
            match event {
                Event::Command(line) => {
                    if !self.command(&line, sender, out)? {
                        break;
                    }
                }
                Event::Eof => {
                    self.stop(out)?;
                    break;
                }
                Event::Depth { job, best, info } => {
                    if let Some(active) = &mut self.active
                        && active.id == job
                    {
                        active.best = Some(best);
                        send(out, &info)?;
                    }
                }
                Event::Finished {
                    job,
                    best,
                    book_info,
                    explanation,
                    elapsed,
                    nodes,
                } => {
                    if let Some(active) = &mut self.active
                        && active.id == job
                    {
                        active.best = best.or(active.best);
                        if active.full_depth && best.is_some() {
                            if self.full_depth_times.len() == 10 {
                                self.full_depth_times.pop_front();
                            }
                            self.full_depth_times.push_back(elapsed);
                        }
                        if let Some(info) = book_info {
                            send(out, &info)?;
                        }
                        if nodes > 0 {
                            send(
                                out,
                                &format!("info nodes {nodes} time {}", elapsed.as_millis()),
                            )?;
                        }
                        if let Some(explanation) = explanation {
                            send(out, &format!("info string {explanation}"))?;
                        }
                        if !active.infinite {
                            self.stop(out)?;
                        }
                    }
                }
            }
        }
        Ok(())
    }

    fn command(
        &mut self,
        line: &str,
        sender: &Sender<Event>,
        out: &mut impl Write,
    ) -> io::Result<bool> {
        let words: Vec<_> = line.split_whitespace().collect();
        match words.as_slice() {
            ["uci"] => {
                for message in [
                    "id name human-chess Rust",
                    "id author human-chess",
                    "option name Depth type spin default 4 min 1 max 6",
                    "option name Book type check default true",
                    "option name BookChoice type combo default popular var popular var weighted",
                    "option name Explain type check default false",
                    "option name Set type string default none",
                    "uciok",
                ] {
                    send(out, message)?;
                }
            }
            ["isready"] => send(out, "readyok")?,
            ["ucinewgame"] => {
                self.stop(out)?;
                self.game = Game::default();
                self.memory = Arc::default();
            }
            ["setoption", "name", name, "value", value] => {
                if let Some(problem) = self.option(name, value) {
                    send(out, &format!("info string {problem}"))?;
                }
            }
            ["position", args @ ..] => {
                self.stop(out)?;
                match parse_position(args) {
                    Ok((game, problem)) => {
                        self.game = game;
                        if let Some(problem) = problem {
                            send(out, &format!("info string {problem}"))?;
                        }
                    }
                    Err(problem) => send(out, &format!("info string {problem}"))?,
                }
            }
            ["go", args @ ..] => {
                self.stop(out)?;
                self.go(Go::parse(args), sender);
            }
            ["stop"] => self.stop(out)?,
            ["quit"] => {
                self.stop(out)?;
                return Ok(false);
            }
            _ => {}
        }
        Ok(true)
    }

    /// Applies a `setoption`; a problem with its value is returned for an `info string`.
    fn option(&mut self, name: &str, value: &str) -> Option<String> {
        let value = value.to_ascii_lowercase();
        match name.to_ascii_lowercase().as_str() {
            "depth" => {
                if let Ok(depth) = value.parse::<i32>() {
                    self.depth = depth.clamp(1, 6) as u8;
                }
            }
            "book" => {
                if let Ok(enabled) = value.parse() {
                    self.use_book = enabled;
                }
            }
            "bookchoice" if value == "popular" || value == "weighted" => {
                self.weighted = value == "weighted"
            }
            "explain" => {
                if let Ok(enabled) = value.parse() {
                    self.explain = enabled;
                    self.memory = Arc::default();
                }
            }
            "set" => return self.set_overrides(&value).err(),
            _ => {}
        }
        None
    }

    /// The `Set` option: `NAME=VALUE` pairs separated by commas (`none` clears them), each a
    /// switch of `Options::set` with a JSON value. All or nothing: on any bad pair the
    /// previous overrides stay.
    fn set_overrides(&mut self, value: &str) -> Result<(), String> {
        let mut overrides = Vec::new();
        let mut check = Options::default();
        for pair in value
            .split(',')
            .filter(|pair| !pair.is_empty() && *pair != "none")
        {
            let (name, raw) = pair
                .split_once('=')
                .ok_or_else(|| format!("Set: {pair} is not NAME=VALUE"))?;
            // Switch names are upper case, evaluation term keys (`TERM_<key>`) lower case.
            let name = match name.get(..5) {
                Some(prefix) if prefix.eq_ignore_ascii_case("TERM_") => {
                    format!("TERM_{}", name[5..].to_ascii_lowercase())
                }
                _ => name.to_ascii_uppercase(),
            };
            let value: serde_json::Value =
                serde_json::from_str(raw).map_err(|_| format!("Set: {pair}: not a JSON value"))?;
            check
                .set(&name, &value)
                .map_err(|problem| format!("Set: {problem}"))?;
            overrides.push((name, value));
        }
        self.overrides = overrides;
        self.memory = Arc::default();
        Ok(())
    }

    /// The tree's depth, the hard time limit, and the time the move should take (ms).
    fn plan(&self, go: &Go) -> (u8, Option<Duration>, Option<u64>) {
        let depth = go
            .depth
            .map_or(self.depth, |depth| depth.clamp(1, self.depth));
        if go.infinite {
            return (depth, None, None);
        }
        let (left, inc) = if self.game.position().turn() == Color::White {
            (go.wtime, go.winc)
        } else {
            (go.btime, go.binc)
        };
        let available = left.map(|ms| ms.saturating_sub(10));
        let (budget, hard) = if let Some(ms) = go.movetime {
            let ms = ms.min(available.unwrap_or(ms));
            (ms, ms)
        } else if let Some((left, available)) = left.zip(available) {
            let increment = inc / 5 * 4 + (inc % 5) * 4 / 5;
            (
                (left / 20).saturating_add(increment).min(available),
                (left / 10).saturating_add(increment).min(available),
            )
        } else {
            return (depth, None, None);
        };
        let avg = if self.full_depth_times.is_empty() {
            Duration::from_secs(6)
        } else {
            self.full_depth_times.iter().sum::<Duration>() / self.full_depth_times.len() as u32
        };
        let depth = if go.depth.is_none() && avg > Duration::from_millis(budget) && depth > 2 {
            depth - 2
        } else {
            depth
        };
        (depth, Some(Duration::from_millis(hard)), Some(budget))
    }

    /// The alpha-beta search's limits for this `go`: `go nodes`, else a node budget from
    /// the time the move should take (in play mode only a cap: the clock stops the
    /// decision), else the default; `go depth` caps the depth, and
    /// without a clock or a node count it searches to that depth; `go infinite` runs until
    /// stopped.
    fn alphabeta_limits(go: &Go, budget_ms: Option<u64>, explain: bool, options: &mut Options) {
        if let Some(depth) = go.depth {
            options.ab_depth = depth.max(1);
        }
        options.ab_nodes = if let Some(nodes) = go.nodes {
            nodes.max(1)
        } else if go.infinite || (go.depth.is_some() && budget_ms.is_none()) {
            0
        } else if let Some(ms) = budget_ms {
            if explain {
                (ms as usize)
                    .saturating_mul(NODES_PER_MS)
                    .clamp(MIN_NODES, MAX_NODES)
            } else {
                MAX_NODES
            }
        } else {
            options.ab_nodes
        };
    }

    fn go(&mut self, go: Go, sender: &Sender<Event>) {
        let (depth, timeout, budget_ms) = self.plan(&go);
        let mut options = Options {
            depth,
            fallback_all: true,
            ..Options::default()
        };
        if options.alphabeta {
            if !self.explain {
                options = options.play_mode();
            }
            for (name, value) in &self.overrides {
                options.set(name, value).expect("checked by set_overrides");
            }
            Self::alphabeta_limits(&go, budget_ms, self.explain, &mut options);
        }
        let started = Instant::now();
        let deadline = timeout.and_then(|timeout| started.checked_add(timeout));
        let in_book = self.use_book && Book::bundled().lookup(self.game.position()).is_some();
        let decide_by = budget_ms
            .filter(|_| !self.explain && go.nodes.is_none())
            .and_then(|ms| started.checked_add(decision_time(ms, in_book)));
        let id = self.next_id;
        self.next_id += 1;
        let stop = Arc::new(AtomicBool::new(false));
        let position = self.game.position();
        let root_moves = go.searchmoves.map(|moves| {
            moves
                .into_iter()
                .filter_map(|mv| mv.to_move(position).ok())
                .collect::<Vec<_>>()
        });
        let fallback = if self.game.is_game_over() {
            None
        } else {
            match &root_moves {
                Some(moves) => moves.first().copied(),
                None => position.legal_moves().first().copied(),
            }
        };
        self.active = Some(Job {
            id,
            stop: Arc::clone(&stop),
            best: fallback,
            deadline,
            infinite: go.infinite,
            full_depth: depth == self.depth,
        });
        let game = self.game.clone();
        let use_book = self.use_book;
        let weighted = self.weighted;
        let explain_move = self.explain;
        let sender = sender.clone();
        let memory = Arc::clone(&self.memory);
        thread::spawn(move || {
            // A search that panicked leaves a memory that is still sound.
            let mut memory = memory.lock().unwrap_or_else(PoisonError::into_inner);
            let cancelled =
                || stop.load(Ordering::Relaxed) || deadline.is_some_and(|t| Instant::now() >= t);
            let time_up = || decide_by.is_some_and(|t| Instant::now() >= t);
            // `TERM_<key>` overrides scale the fitted weights.
            let scaled = options.weights(&WEIGHTS);
            let weights = &*scaled;
            let random = |total| rand::random_range(0..total);
            let mut on_depth = |d, rows: &[RankedMove]| {
                if let Some(best) = rows.first() {
                    let _ = sender.send(Event::Depth {
                        job: id,
                        best: best.mv,
                        info: info(d, best, started, weights.scale),
                    });
                }
            };
            let extras = Extras {
                book: use_book.then(|| BookOptions {
                    book: Book::bundled(),
                    draw: weighted.then_some(&random),
                }),
                root_moves: root_moves.as_deref(),
                cancelled: Some(&cancelled),
                time_up: decide_by.is_some().then_some(&time_up),
                on_depth: Some(&mut on_depth),
                memory: Some(&mut memory),
            };
            let result = analyze_with(&game, weights, options, extras);
            let Ok(analysis) = result else {
                return;
            };
            if cancelled() {
                return;
            }
            let best = analysis.ranked.first();
            let book_info = best
                .filter(|_| {
                    analysis
                        .book
                        .as_ref()
                        .is_some_and(|book| book.chosen.is_some())
                })
                .map(|best| info(depth, best, started, weights.scale));
            let explanation =
                (explain_move && best.is_some()).then(|| comment(&game, &analysis, weights));
            let _ = sender.send(Event::Finished {
                job: id,
                best: best.map(|row| row.mv),
                book_info,
                explanation,
                elapsed: started.elapsed(),
                nodes: analysis.nodes,
            });
        });
    }

    fn stop(&mut self, out: &mut impl Write) -> io::Result<()> {
        if let Some(job) = self.active.take() {
            job.stop.store(true, Ordering::Relaxed);
            let best = job.best.map_or_else(|| "0000".to_owned(), uci);
            send(out, &format!("bestmove {best}"))?;
        }
        Ok(())
    }
}

/// The game a `position` command sets up. Its moves are played up to the first illegal
/// one, which is returned as the problem (as other engines do). `Err` when the starting
/// position itself is invalid: the previous game stays.
fn parse_position(words: &[&str]) -> Result<(Game, Option<String>), String> {
    let (start, moves) = match words.iter().position(|&word| word == "moves") {
        Some(index) => (&words[..index], &words[index + 1..]),
        None => (words, &[][..]),
    };
    let mut game = match start {
        ["startpos"] => Game::default(),
        ["fen", fen @ ..] if !fen.is_empty() => {
            Game::from_fen(&fen.join(" ")).map_err(|error| format!("position ignored: {error}"))?
        }
        _ => return Err(format!("position ignored: {}", start.join(" "))),
    };
    for mv in moves {
        if let Err(error) = game.play_uci(mv) {
            return Ok((game, Some(format!("moves from {mv} ignored: {error}"))));
        }
    }
    Ok((game, None))
}

fn info(depth: u8, row: &RankedMove, started: Instant, scale: f64) -> String {
    let score = mate_in(row.score).map_or_else(
        || {
            let cp = (f64::from(row.score) * scale).round_ties_even() as i32;
            format!("cp {cp}")
        },
        |moves| format!("mate {moves}"),
    );
    let pv: Vec<_> = row
        .pv
        .iter()
        .map_while(|ply| match *ply {
            Ply::Move(mv) => Some(uci(mv)),
            Ply::Pass => None,
        })
        .collect();
    format!(
        "info depth {depth} score {score} time {} pv {}",
        started.elapsed().as_millis(),
        pv.join(" ")
    )
}

fn comment(game: &Game, analysis: &Analysis, weights: &Weights) -> String {
    let best = &analysis.ranked[0];
    if let Some(book) = &analysis.book
        && let Some(chosen) = book.chosen
        && let Some(selected) = book
            .position
            .moves
            .iter()
            .find(|candidate| candidate.mv == chosen)
    {
        return format!(
            "{:.0}% book: {:.0}% of {} master games",
            best.win,
            selected.share * 100.0,
            book.position.games
        );
    }
    let reasons: Vec<_> = best
        .reasons
        .iter()
        .filter(|reason| !matches!(reason, Reason::Book { .. }))
        .map(|reason| reason.text(weights))
        .collect();
    let mut text = format!("{:.0}% {}", best.win, analysis.classification.kind);
    if !reasons.is_empty() {
        let _ = write!(text, ": {}", reasons.join(", "));
    }
    if let Some(explanation) = explain_top_move(game, analysis, weights) {
        if let [_, expected @ ..] = explanation.pv.as_slice()
            && !expected.is_empty()
        {
            let _ = write!(text, ". Expects {}", expected.join(" "));
        }
        if let Some(versus) = explanation.versus_next {
            let _ = write!(text, ". Against {}: {versus}", analysis.ranked[1].san);
        }
    }
    text
}

fn send(out: &mut impl Write, line: &str) -> io::Result<()> {
    writeln!(out, "{line}")?;
    out.flush()
}

fn main() -> io::Result<()> {
    let (sender, events) = mpsc::channel();
    let input = sender.clone();
    thread::spawn(move || {
        for line in io::stdin().lock().lines() {
            let Ok(line) = line else {
                break;
            };
            if input.send(Event::Command(line)).is_err() {
                return;
            }
        }
        let _ = input.send(Event::Eof);
    });
    Engine::default().run(events, &sender, &mut io::stdout().lock())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn set_option_overrides_switches_all_or_nothing() {
        let mut engine = Engine::default();
        assert_eq!(engine.option("Set", "AB_NULL_STEP=116,ab_lmr_div=1.8"), None);
        assert_eq!(
            engine.overrides,
            vec![
                ("AB_NULL_STEP".to_owned(), serde_json::json!(116)),
                ("AB_LMR_DIV".to_owned(), serde_json::json!(1.8)),
            ]
        );
        // A bad pair keeps the previous overrides.
        assert!(engine.option("Set", "AB_NULL_DIV=0").is_some());
        assert!(engine.option("Set", "NO_SUCH_SWITCH=1").is_some());
        assert_eq!(engine.overrides.len(), 2);
        assert_eq!(engine.option("Set", "none"), None);
        assert!(engine.overrides.is_empty());
    }

    #[test]
    fn set_option_scales_evaluation_terms_by_their_lower_case_key() {
        let mut engine = Engine::default();
        assert_eq!(engine.option("Set", "TERM_mobility_knight=0.67"), None);
        assert_eq!(engine.option("Set", "term_MOBILITY_KNIGHT=0.67,ab_null_base=3"), None);
        assert_eq!(
            engine.overrides,
            vec![
                ("TERM_mobility_knight".to_owned(), serde_json::json!(0.67)),
                ("AB_NULL_BASE".to_owned(), serde_json::json!(3)),
            ]
        );
    }

    #[test]
    fn memory_lasts_until_a_new_game_or_new_settings() {
        let (sender, _events) = mpsc::channel();
        let mut engine = Engine::default();
        for (command, keeps) in [
            ("position startpos moves e2e4", true),
            ("stop", true),
            ("setoption name Book value false", true),
            ("setoption name Set value AB_NULL_STEP=116", false),
            ("setoption name Explain value true", false),
            ("ucinewgame", false),
        ] {
            let before = Arc::clone(&engine.memory);
            engine.command(command, &sender, &mut Vec::new()).unwrap();
            assert_eq!(Arc::ptr_eq(&before, &engine.memory), keeps, "{command}");
        }
    }

    #[test]
    fn increment_cannot_spend_time_that_has_not_been_added_to_the_clock() {
        let mut engine = Engine::default();
        let go = Go::parse(&[
            "wtime", "25", "btime", "5000", "winc", "1000", "binc", "1000",
        ]);
        assert_eq!(engine.plan(&go).1, Some(Duration::from_millis(15)));
        engine.game.play_uci("e2e4").unwrap();
        assert_eq!(engine.plan(&go).1, Some(Duration::from_millis(1300)));
        let go = Go::parse(&["movetime", "500", "btime", "20"]);
        assert_eq!(engine.plan(&go).1, Some(Duration::from_millis(10)));
    }

    #[test]
    fn alphabeta_limits_follow_the_go_command() {
        let limits = |words: &[&str], budget_ms| {
            let mut options = Options::default();
            Engine::alphabeta_limits(&Go::parse(words), budget_ms, true, &mut options);
            (options.ab_nodes, options.ab_depth)
        };
        let default = Options::default();
        assert_eq!(limits(&[], None), (default.ab_nodes, default.ab_depth));
        assert_eq!(
            limits(&["nodes", "1000"], Some(500)),
            (1000, default.ab_depth)
        );
        assert_eq!(limits(&["depth", "7"], None), (0, 7));
        assert_eq!(limits(&["infinite"], None), (0, default.ab_depth));
        assert_eq!(
            limits(&["movetime", "100"], Some(100)),
            (100 * NODES_PER_MS, default.ab_depth)
        );
        assert_eq!(
            limits(&["movetime", "1"], Some(1)),
            (MIN_NODES, default.ab_depth)
        );
        // Explain off: the clock stops the decision, a little before the hard limit.
        let mut options = Options::default();
        let go = Go::parse(&["movetime", "100"]);
        Engine::alphabeta_limits(&go, Some(100), false, &mut options);
        assert_eq!(options.ab_nodes, MAX_NODES);
        assert_eq!(decision_time(100, false), Duration::from_millis(95));
        assert_eq!(decision_time(8, false), Duration::from_millis(8));
        assert_eq!(
            decision_time(100, true),
            Duration::from_micros(31_666) + Duration::from_nanos(666)
        );
    }
}
