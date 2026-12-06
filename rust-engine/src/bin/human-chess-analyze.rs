use std::{
    io::{self, BufRead, Write},
    sync::OnceLock,
};

use human_chess::{
    book::{Book, BookOptions},
    explain::{Explanation, Feature, Features, explain},
    game::Game,
    openings::Openings,
    positional::{Term, Weights, game_phase},
    search::{Analysis, DEFAULT_DEPTH, Evaluation, Options, Ply, analyze_with_book},
};
use serde::Deserialize;
use serde_json::{Value, json};
use shakmaty::{CastlingMode, Chess, Color, Move, Position, san::SanPlus, uci::UciMove};

use human_chess::{candidates, features, structures, tactics::static_exchange};

#[derive(Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Request {
    fen: Option<String>,
    moves: Vec<String>,
    depth: u8,
    eval: Evaluation,
    book: bool,
    threat: bool,
    fallback_all: bool,
    explain: bool,
    /// No search: the position's raw term values for fit_weights.py (evaluate_json).
    evaluate: bool,
    /// No search: the position summary (features::analyze).
    features: bool,
    /// No search: the candidate generator's list (candidates::generate), best first.
    candidates: Option<Generate>,
    /// No search: the search switches by name, after `set`.
    switches: bool,
    /// No search: every evaluation term in order, with its textbook weights (fit_weights.py).
    terms: bool,
    /// A number in [0, 1) that picks a book move in proportion to its games (weighted play);
    /// leave out for the most popular accepted move.
    book_draw: Option<f64>,
    /// Search switches by name, e.g. {"LEAF_MATE": false} (Options::set).
    set: serde_json::Map<String, Value>,
}

impl Default for Request {
    fn default() -> Self {
        Self {
            fen: None,
            moves: Vec::new(),
            depth: DEFAULT_DEPTH,
            eval: Evaluation::default(),
            book: true,
            threat: true,
            fallback_all: false,
            explain: true,
            evaluate: false,
            features: false,
            candidates: None,
            switches: false,
            terms: false,
            book_draw: None,
            set: serde_json::Map::new(),
        }
    }
}

#[derive(Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Generate {
    positional: bool,
    plans: bool,
}

impl Default for Generate {
    fn default() -> Self {
        // candidates.generate()'s defaults
        Self {
            positional: true,
            plans: false,
        }
    }
}

/// candidates.generate()'s rows: move, uci, score, gain, reply, reasons, positional,
/// threat_gain, positional_reason.
fn candidates_json(position: &Chess, generate: &Generate, weights: &Weights) -> Value {
    let rows: Vec<_> = candidates::generate(
        position,
        generate.positional.then_some(weights),
        generate.plans,
    )
    .into_iter()
    .map(|candidate| {
        let mut next = position.clone();
        next.play_unchecked(candidate.mv);
        json!({
            "move": candidate.san, "uci": uci(candidate.mv), "score": candidate.score,
            "gain": candidate.gain,
            "reply": {
                "move": candidate.reply.mv.map(|mv| SanPlus::from_move(next, mv).to_string()),
                "loss": candidate.reply.loss, "mates": candidate.reply.mates,
            },
            "reasons": candidate.reasons.iter().map(|reason| reason.text(weights)).collect::<Vec<_>>(),
            "positional": candidate.positional, "threat_gain": candidate.threat_gain,
            "positional_reason": candidate.positional_reason
                .map(|(term, cp)| format!("{} {cp:+}", weights.label(term))),
        })
    })
    .collect();
    json!(rows)
}

fn uci(mv: Move) -> String {
    UciMove::from_move(mv, CastlingMode::Standard).to_string()
}

fn analysis_json(
    game: &Game,
    analysis: &Analysis,
    weights: &Weights,
    explanation: Option<&Explanation>,
) -> Result<Value, &'static str> {
    let position = game.position();
    let san = |mv| SanPlus::from_move(position.clone(), mv).to_string();
    let ranked = analysis
        .ranked
        .iter()
        .enumerate()
        .map(|(index, row)| {
            let pv: Vec<_> = row
                .pv
                .iter()
                .map(|ply| match *ply {
                    Ply::Move(mv) => uci(mv),
                    Ply::Pass => "0000".to_owned(),
                })
                .collect();
            let san = if let Some(explanation) = explanation {
                json!(explanation.lines[index].pv)
            } else {
                json!(row.pv_san(position).ok_or("invalid principal variation")?)
            };
            Ok(json!({
                "move": row.san, "uci": uci(row.mv), "reasons": row.reasons.iter()
                    .map(|reason| reason.text(weights)).collect::<Vec<_>>(),
                "cand_index": row.candidate_index, "score": row.score, "win": row.win,
                "pv": san, "pv_uci": pv, "vs_threat": row.vs_threat,
            }))
        })
        .collect::<Result<Vec<_>, &str>>()?;
    let book = analysis.book.as_ref().map(|book| {
        json!({
            "games": book.position.games,
            "moves": book.position.moves.iter().map(|mv| json!({
                "uci": mv.uci, "san": mv.san, "games": mv.games, "share": mv.share, "score": mv.score,
            })).collect::<Vec<_>>(),
            "chosen": book.chosen.map(san),
            "rejected": book.rejected.iter().map(|&(mv, loss)| json!({"move": san(mv), "loss": loss}))
                .collect::<Vec<_>>(),
        })
    });
    let threat = analysis.threat.as_ref().map(|threat| -> Result<_, &str> {
        let line = threat.pv_san(position).ok_or("invalid threat principal variation")?;
        Ok(json!({
            "move": threat.san, "uci": uci(threat.mv), "line": line,
            "win": threat.win, "size": threat.size, "real": threat.real,
            "reasons": threat.reasons.iter().map(|reason| reason.text(weights)).collect::<Vec<_>>(),
            "stopped_by": threat.stopped_by.iter().copied().map(san).collect::<Vec<_>>(),
            "allowed_by": threat.allowed_by.iter().copied().map(san).collect::<Vec<_>>(),
        }))
    }).transpose()?;
    Ok(json!({
        "fen": game.fen().to_string(), "to_move": position.turn() == Color::White,
        "depth": analysis.depth, "eval": analysis.evaluation, "nodes": analysis.nodes,
        "ranked": ranked, "stable": analysis.stable, "verdict": analysis.verdict,
        "depths": analysis.best_by_depth.iter().map(|&(depth, _)| depth).collect::<Vec<_>>(),
        "best_by_depth": analysis.best_by_depth.iter().map(|&(_, mv)| mv.map(san)).collect::<Vec<_>>(),
        "classification": {
            "kind": analysis.classification.kind,
            "gap": analysis.classification.gap,
            "second_label": analysis.classification.second_label,
        },
        "book": book, "threat": threat,
    }))
}

fn features_json(features: &Features) -> Value {
    let scored: Vec<_> = features
        .scored
        .iter()
        .map(|term| {
            let name = match term.feature {
                Feature::Mate => "mate",
                Feature::Draw => "draw",
                Feature::Material => "material",
                Feature::SurrenderedPiece => "en_prise_end",
                Feature::Positional(feature) => feature.name(),
            };
            json!({"term": name, "label": term.label, "cp": term.cp})
        })
        .collect();
    let context: Vec<_> = features
        .context
        .iter()
        .map(|context| {
            json!({
                "key": context.key, "label": context.label, "value": context.value,
                "impact": context.impact_per_unit,
            })
        })
        .collect();
    json!({"total": features.total(), "scored": scored, "context": context})
}

fn explanation_json(game: &Game, explanation: &Explanation, openings: &Openings) -> Value {
    let opening = openings.lookup(game).map(|found| {
        json!({
            "eco": found.opening.eco, "name": found.opening.name, "line": found.opening.line,
            "named": found.plies_out == 0, "plies_out": found.plies_out,
        })
    });
    let lines: Vec<_> = explanation.lines.iter().map(|line| {
        json!({"move": line.san, "pv": line.pv, "features": features_json(&line.features)})
    }).collect();
    let versus: Vec<_> = (1..explanation.lines.len()).filter_map(|index| {
        explanation.describe_versus(index).map(|reason| json!({
            "move": explanation.lines[index].san, "reason": reason,
            "score_gap": explanation.lines[0].features.total() - explanation.lines[index].features.total(),
        }))
    }).collect();
    json!({
        "opening": opening, "structure": explanation.structure, "plans": explanation.plans,
        "start": features_json(&explanation.start), "lines": lines,
        "achieves": explanation.describe_achievement(), "versus": versus,
    })
}

/// What fit_weights.py needs from a position, from White's side: phase, material, each
/// term's value (White's count minus Black's; tempo +1 if White is to move), whether it is
/// quiet (not in check, no capture that wins material by SEE) and whether a pawn structure
/// is named.
fn evaluate_json(game: &Game, weights: &Weights) -> Value {
    let position = game.position();
    let breakdown = weights.breakdown(position, Color::White);
    let terms: serde_json::Map<String, Value> = breakdown
        .terms
        .iter()
        .map(|term| (term.term.name().to_owned(), json!(term.ours - term.theirs)))
        .collect();
    // The scored terms (fitted weights), as positional.evaluate_breakdown(board, WHITE).
    let scored: Vec<_> = breakdown
        .terms
        .iter()
        .map(|term| json!({"term": term.term.name(), "label": weights.label(term.term), "cp": term.cp}))
        .collect();
    let quiet = !position.is_check()
        && position.legal_moves().into_iter().all(|mv| {
            !mv.is_capture() || static_exchange(position, mv).is_none_or(|gain| gain <= 0)
        });
    json!({
        "fen": game.fen().to_string(), "phase": game_phase(position),
        "material": breakdown.material, "terms": terms, "quiet": quiet, "scored": scored,
        "positional": breakdown.positional(), "total": breakdown.total(),
        "structured": !structures::classify(position).is_empty(),
    })
}

fn run(
    request: Request,
    weights: &Weights,
    book: &OnceLock<Book>,
    openings: &OnceLock<Openings>,
) -> Result<Value, String> {
    let mut game = match request.fen {
        Some(fen) => Game::from_fen(&fen).map_err(|error| error.to_string())?,
        None => Game::default(),
    };
    for mv in &request.moves {
        game.play_uci(mv)
            .map_err(|error| format!("{mv}: {error}"))?;
    }
    if let Some(r) = request.book_draw
        && !(0.0..1.0).contains(&r)
    {
        return Err("book_draw must be in [0, 1)".into());
    }
    let pick = request
        .book_draw
        .map(|r| move |total: u64| (r * total as f64) as u64);
    if request.evaluate {
        return Ok(evaluate_json(&game, weights));
    }
    if request.terms {
        let textbook = Weights::textbook();
        let terms: Vec<_> = Term::all()
            .map(|term| {
                let (mg, eg) = textbook.weight(term);
                json!({"term": term.name(), "label": textbook.label(term), "mg": mg, "eg": eg})
            })
            .collect();
        return Ok(json!({ "terms": terms }));
    }
    if let Some(generate) = &request.candidates {
        return Ok(candidates_json(game.position(), generate, weights));
    }
    if request.features {
        let summary = features::analyze(game.position(), game.fen().to_string());
        return serde_json::to_value(summary).map_err(|error| error.to_string());
    }
    let book = request.book.then(|| BookOptions {
        book: book.get_or_init(Book::bundled),
        draw: pick.as_ref().map(|pick| pick as &dyn Fn(u64) -> u64),
    });
    let mut options = Options {
        depth: request.depth,
        evaluation: request.eval,
        threat: request.threat,
        fallback_all: request.fallback_all,
        ..Options::default()
    };
    for (name, value) in &request.set {
        options.set(name, value)?;
    }
    if request.switches {
        return Ok(Value::Object(options.switches()));
    }
    if !(1..=6).contains(&options.depth) {
        return Err("depth must be between 1 and 6".into());
    }
    let analysis = analyze_with_book(&game, weights, options, book, &|| false, &mut |_, _| {})
        .expect("uninterruptible search");
    let explanation = request
        .explain
        .then(|| explain(&game, &analysis, weights).ok_or("invalid principal variation"))
        .transpose()?;
    let mut response = analysis_json(&game, &analysis, weights, explanation.as_ref())?;
    if let Some(explanation) = explanation {
        response["explanation"] =
            explanation_json(&game, &explanation, openings.get_or_init(Openings::bundled));
    }
    Ok(response)
}

const USAGE: &str =
    "usage: human-chess-analyze                 JSON requests on stdin, one per line
       human-chess-analyze --report [--depth N] [--eval material|positional|plans] [--no-book]
                           [--moves \"e4 e5 Nf3\"] [FEN]
  --report prints the text report for one position: FEN (default: the initial position),
  then --moves in SAN.";

/// `--report`: the text report for one position.
fn report(args: &[String]) -> Result<String, String> {
    let mut depth = DEFAULT_DEPTH;
    let mut evaluation = Evaluation::default();
    let mut use_book = true;
    let mut moves = String::new();
    let mut fen = Vec::new();
    let mut args = args.iter();
    while let Some(arg) = args.next() {
        let mut value = || args.next().ok_or(format!("{arg} needs a value"));
        match arg.as_str() {
            "--depth" => {
                depth = value()?
                    .parse()
                    .map_err(|_| "--depth: a number from 1 to 6")?
            }
            "--eval" => {
                evaluation = serde_json::from_value(json!(value()?))
                    .map_err(|_| "--eval: material, positional or plans")?
            }
            "--no-book" => use_book = false,
            "--moves" => moves = value()?.clone(),
            "-h" | "--help" => return Err(USAGE.to_owned()),
            _ if arg.starts_with("--") => return Err(format!("{arg}: unknown option\n{USAGE}")),
            _ => fen.push(arg.as_str()),
        }
    }
    if !(1..=6).contains(&depth) {
        return Err("--depth: a number from 1 to 6".to_owned());
    }
    let mut game = if fen.is_empty() {
        Game::default()
    } else {
        Game::from_fen(&fen.join(" ")).map_err(|error| error.to_string())?
    };
    for san in moves.split_whitespace() {
        game.play_san(san).map_err(|error| error.to_string())?;
    }
    let weights = Weights::fitted();
    let book = Book::bundled();
    let options = Options {
        depth,
        evaluation,
        ..Options::default()
    };
    let book = use_book.then_some(BookOptions {
        book: &book,
        draw: None,
    });
    let analysis = analyze_with_book(&game, &weights, options, book, &|| false, &mut |_, _| {})
        .expect("uninterruptible search");
    let explanation = explain(&game, &analysis, &weights).ok_or("invalid principal variation")?;
    let summary = features::analyze(game.position(), game.fen().to_string());
    let openings = Openings::bundled();
    Ok(human_chess::report::report(
        &game,
        &analysis,
        &explanation,
        &summary,
        openings.lookup(&game),
        &weights,
    ))
}

fn main() -> io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Some(first) = args.first() {
        if first != "--report" {
            eprintln!("{USAGE}");
            std::process::exit(2);
        }
        match report(&args[1..]) {
            Ok(text) => print!("{text}"),
            Err(error) => {
                eprintln!("{error}");
                std::process::exit(2);
            }
        }
        return Ok(());
    }
    let weights = Weights::fitted();
    let book = OnceLock::new();
    let openings = OnceLock::new();
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let result = serde_json::from_str::<Request>(&line)
            .map_err(|error| error.to_string())
            .and_then(|request| run(request, &weights, &book, &openings));
        let response = result.unwrap_or_else(|error| json!({ "error": error }));
        serde_json::to_writer(&mut out, &response)?;
        writeln!(out)?;
        out.flush()?;
    }
    Ok(())
}
