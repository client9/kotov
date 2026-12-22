use std::io::{self, BufRead, Write};

use human_chess::{
    book::{Book, BookOptions},
    candidates,
    explain::{Explanation, Feature, Features, explain},
    features,
    game::Game,
    notation::{san, uci},
    openings::Openings,
    positional::{Family, Term, Weights, game_phase, material, param_counts, param_names},
    search::{Analysis, DEFAULT_DEPTH, Evaluation, Extras, Options, Ply, analyze_with},
    structures,
    tactics::static_exchange,
};
use serde::Deserialize;
use serde_json::{Value, json};
use shakmaty::{Chess, Color, Move, Position, uci::UciMove};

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
    /// Include the decision search's efficiency counters (`stats`).
    stats: bool,
    /// No search: the position's raw term values, for the weight fit (evaluate_json).
    evaluate: bool,
    /// No search: the position summary (features::analyze).
    features: bool,
    /// No search: the candidate generator's list (candidates::generate), best first.
    candidates: Option<Generate>,
    /// No search: the search switches by name, after `set`.
    switches: bool,
    /// No search: every evaluation term in order, with its textbook weights.
    terms: bool,
    /// A number in [0, 1) that picks a book move in proportion to its games (weighted play);
    /// leave out for the most popular accepted move.
    book_draw: Option<f64>,
    /// Search switches by name, e.g. {"LEAF_MATE": false} (Options::set_all; PLAY_MODE
    /// selects the UCI engine's play mode).
    set: serde_json::Map<String, Value>,
    /// Search only these root moves (UCI, as `go searchmoves`); empty: every move.
    root_moves: Vec<String>,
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
            stats: false,
            evaluate: false,
            features: false,
            candidates: None,
            switches: false,
            terms: false,
            book_draw: None,
            set: serde_json::Map::new(),
            root_moves: Vec::new(),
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
        Self {
            positional: true,
            plans: false,
        }
    }
}

/// The generator's candidates, best first: move, uci, score, gain, reply, reasons,
/// positional, threat_gain, positional_reason.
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
                "move": candidate.reply.mv.map(|mv| san(&next, mv)),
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

fn analysis_json(
    game: &Game,
    analysis: &Analysis,
    weights: &Weights,
    explanation: Option<&Explanation>,
) -> Result<Value, &'static str> {
    let position = game.position();
    let to_san = |mv| san(position, mv);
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
            "chosen": book.chosen.map(to_san),
            "rejected": book.rejected.iter().map(|&(mv, loss)| json!({"move": to_san(mv), "loss": loss}))
                .collect::<Vec<_>>(),
        })
    });
    let threat = analysis.threat.as_ref().map(|threat| -> Result<_, &str> {
        let line = threat.pv_san(position).ok_or("invalid threat principal variation")?;
        Ok(json!({
            "move": threat.san, "uci": uci(threat.mv), "line": line,
            "win": threat.win, "size": threat.size, "real": threat.real,
            "reasons": threat.reasons.iter().map(|reason| reason.text(weights)).collect::<Vec<_>>(),
            "stopped_by": threat.stopped_by.iter().copied().map(to_san).collect::<Vec<_>>(),
            "allowed_by": threat.allowed_by.iter().copied().map(to_san).collect::<Vec<_>>(),
        }))
    }).transpose()?;
    Ok(json!({
        "fen": game.fen().to_string(), "to_move": position.turn() == Color::White,
        "depth": analysis.depth, "eval": analysis.evaluation, "nodes": analysis.nodes,
        "ranked": ranked, "stable": analysis.stable, "verdict": analysis.verdict,
        "depths": analysis.best_by_depth.iter().map(|&(depth, _)| depth).collect::<Vec<_>>(),
        "best_by_depth": analysis.best_by_depth.iter().map(|&(_, mv)| mv.map(to_san)).collect::<Vec<_>>(),
        "classification": {
            "kind": analysis.classification.kind.as_str(),
            "gap": analysis.classification.gap,
            "second_label": analysis.classification.second_label.map(|label| label.as_str()),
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
    let families: Vec<_> = features
        .groups()
        .iter()
        .map(|group| {
            json!({
                "family": group.family.map(Family::name), "label": group.label, "cp": group.cp,
            })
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
    json!({"total": features.total(), "scored": scored, "families": families, "context": context})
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

/// What the weight fit (fit_weights.py) needs from a position, from White's side: phase, material, each
/// term's value (White's count minus Black's; tempo +1 if White is to move), whether it is
/// quiet (not in check, no capture that wins material by SEE) and whether a pawn structure
/// is named.
fn evaluate_json(game: &Game, weights: &Weights) -> Value {
    let position = game.position();
    let breakdown = weights.breakdown_all(position, Color::White);
    let terms: serde_json::Map<String, Value> = breakdown
        .terms
        .iter()
        .map(|term| (term.term.name().to_owned(), json!(term.ours - term.theirs)))
        .collect();
    // The scored terms (fitted weights), from White's side.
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

fn run(request: Request, weights: &Weights) -> Result<Value, String> {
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
                json!({"term": term.name(), "label": textbook.label(term), "family": term.family().name(), "mg": mg, "eg": eg, "fixed": term.is_fixed()})
            })
            .collect();
        return Ok(json!({ "terms": terms }));
    }
    if let Some(generate) = &request.candidates {
        return Ok(candidates_json(game.position(), generate, weights));
    }
    if request.features {
        let summary = features::analyze(game.position());
        return serde_json::to_value(summary).map_err(|error| error.to_string());
    }
    let book = request.book.then(|| BookOptions {
        book: Book::bundled(),
        draw: pick.as_ref().map(|pick| pick as &dyn Fn(u64) -> u64),
    });
    let mut options = Options {
        depth: request.depth,
        evaluation: request.eval,
        threat: request.threat,
        fallback_all: request.fallback_all,
        ..Options::default()
    };
    options.set_all(&request.set)?;
    if request.switches {
        return Ok(Value::Object(options.switches()));
    }
    if !(1..=6).contains(&options.depth) {
        return Err("depth must be between 1 and 6".into());
    }
    let weights = &*options.weights(weights);
    let root_moves = request
        .root_moves
        .iter()
        .map(|uci| {
            uci.parse::<UciMove>()
                .map_err(|error| error.to_string())
                .and_then(|mv| {
                    mv.to_move(game.position())
                        .map_err(|error| error.to_string())
                })
                .map_err(|error| format!("root move {uci}: {error}"))
        })
        .collect::<Result<Vec<Move>, String>>()?;
    let root_moves = (!root_moves.is_empty()).then_some(root_moves.as_slice());
    let analysis = search(&game, weights, options, book, root_moves);
    let explanation = request
        .explain
        .then(|| explain(&game, &analysis, weights).ok_or("invalid principal variation"))
        .transpose()?;
    let mut response = analysis_json(&game, &analysis, weights, explanation.as_ref())?;
    if let Some(explanation) = explanation {
        response["explanation"] = explanation_json(&game, &explanation, Openings::bundled());
    }
    if request.stats {
        response["stats"] = json!(analysis.stats);
    }
    Ok(response)
}

const USAGE: &str =
    "usage: human-chess-analyze                 JSON requests on stdin, one per line
       human-chess-analyze --export-params PREFIX   FENs on stdin: parameter counts for the fit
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
    let options = Options {
        depth,
        evaluation,
        ..Options::default()
    };
    let book = use_book.then(|| BookOptions {
        book: Book::bundled(),
        draw: None,
    });
    let analysis = search(&game, &weights, options, book, None);
    let explanation = explain(&game, &analysis, &weights).ok_or("invalid principal variation")?;
    Ok(human_chess::report::report(
        &game,
        &analysis,
        &explanation,
        &features::analyze(game.position()),
        Openings::bundled().lookup(&game),
        &weights,
    ))
}

/// A search with the book (if any), restricted to `root_moves` (if any), and no cancellation.
fn search(
    game: &Game,
    weights: &Weights,
    options: Options,
    book: Option<BookOptions>,
    root_moves: Option<&[Move]>,
) -> Analysis {
    let extras = Extras {
        book,
        root_moves,
        ..Extras::default()
    };
    analyze_with(game, weights, options, extras)
        .expect("a search without a cancellation check finishes")
}

/// `--export-params PREFIX`: for each FEN on stdin (one per line), every evaluation
/// parameter's count for the side to move and for the other side, and the game phase: the
/// input of the evaluation fit (`fit_eval.py`). Written as flat little-endian arrays, a
/// sparse list of the non-zero entries:
///   PREFIX.json        parameter names ([term key, index]), positions, entries
///   PREFIX.valid.u8    per position: 1, or 0 for a FEN the engine refuses
///   PREFIX.phase.u8    per position: game phase (0 endgame .. 24 middlegame)
///   PREFIX.material.i16  per position: fixed material balance, side to move's view
///   PREFIX.row.u32     per entry: the position's index
///   PREFIX.col.u16     per entry: the parameter's index
///   PREFIX.ours.f32 / PREFIX.theirs.f32   per entry: the side to move's count, the other's
fn export_params(prefix: &str) -> io::Result<()> {
    use std::{fs::File, io::BufWriter};
    let open = |suffix: &str| File::create(format!("{prefix}.{suffix}")).map(BufWriter::new);
    let (mut valid, mut phase, mut material_out, mut row, mut col, mut ours, mut theirs) = (
        open("valid.u8")?,
        open("phase.u8")?,
        open("material.i16")?,
        open("row.u32")?,
        open("col.u16")?,
        open("ours.f32")?,
        open("theirs.f32")?,
    );
    let (mut positions, mut entries) = (0u32, 0u64);
    for line in io::stdin().lock().lines() {
        let line = line?;
        let fen = line.trim();
        if fen.is_empty() {
            continue;
        }
        match Game::from_fen(fen) {
            Ok(game) => {
                let position = game.position();
                let (game_phase, us, them) = param_counts(position, position.turn());
                valid.write_all(&[1])?;
                phase.write_all(&[game_phase as u8])?;
                let balance =
                    material(position, position.turn()) - material(position, !position.turn());
                material_out.write_all(&(balance as i16).to_le_bytes())?;
                for (index, (&a, &b)) in us.iter().zip(&them).enumerate() {
                    if a != 0.0 || b != 0.0 {
                        row.write_all(&positions.to_le_bytes())?;
                        col.write_all(&(index as u16).to_le_bytes())?;
                        ours.write_all(&(a as f32).to_le_bytes())?;
                        theirs.write_all(&(b as f32).to_le_bytes())?;
                        entries += 1;
                    }
                }
            }
            Err(_) => {
                valid.write_all(&[0])?;
                phase.write_all(&[0])?;
                material_out.write_all(&0i16.to_le_bytes())?;
            }
        }
        positions += 1;
    }
    for writer in [
        &mut valid,
        &mut phase,
        &mut material_out,
        &mut row,
        &mut col,
        &mut ours,
        &mut theirs,
    ] {
        writer.flush()?;
    }
    let names: Vec<_> = param_names().collect();
    std::fs::write(
        format!("{prefix}.json"),
        json!({"params": names, "positions": positions, "entries": entries}).to_string(),
    )
}

fn main() -> io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let [flag, prefix] = args.as_slice()
        && flag == "--export-params"
    {
        return export_params(prefix);
    }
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
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let result = serde_json::from_str::<Request>(&line)
            .map_err(|error| error.to_string())
            .and_then(|request| run(request, &weights));
        let response = result.unwrap_or_else(|error| json!({ "error": error }));
        serde_json::to_writer(&mut out, &response)?;
        writeln!(out)?;
        out.flush()?;
    }
    Ok(())
}
