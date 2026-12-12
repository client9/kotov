use human_chess::{
    candidates::{Candidate, generate},
    game::Game,
    positional::Weights,
    structures::classify,
};
use serde::{Deserialize, Serialize};

mod support;
use human_chess::notation::{san, uci};
use shakmaty::{Chess, Color, Position};
use support::{fen, moves};

#[derive(Deserialize, Serialize)]
struct Fixture {
    fen: String,
    positional: bool,
    plans: bool,
    structures: Vec<(String, String, bool)>,
    plan_names: Vec<String>,
    candidates: Vec<Row>,
}

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq)]
struct Row {
    #[serde(rename = "move")]
    san: String,
    uci: String,
    score: i32,
    gain: i32,
    reply: Reply,
    reasons: Vec<String>,
    positional: i32,
    threat_gain: i32,
    positional_reason: Option<String>,
}

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq)]
struct Reply {
    #[serde(rename = "move")]
    san: Option<String>,
    loss: i32,
    mates: bool,
}

impl Row {
    fn from_candidate(candidate: Candidate, position: &Chess, weights: &Weights) -> Self {
        let mut next = position.clone();
        next.play_unchecked(candidate.mv);
        Self {
            san: candidate.san,
            uci: uci(candidate.mv),
            score: candidate.score,
            gain: candidate.gain,
            reply: Reply {
                san: candidate.reply.mv.map(|mv| san(&next, mv)),
                loss: candidate.reply.loss,
                mates: candidate.reply.mates,
            },
            reasons: candidate
                .reasons
                .iter()
                .map(|reason| reason.text(weights))
                .collect(),
            positional: candidate.positional,
            threat_gain: candidate.threat_gain,
            positional_reason: candidate
                .positional_reason
                .map(|(term, cp)| format!("{} {cp:+}", weights.label(term))),
        }
    }
}

#[test]
fn candidate_scores_reasons_order_and_plans_match_the_golden_fixture() {
    let weights = Weights::fitted();
    let mut golden = support::Golden::open("candidates.jsonl");
    for case in golden.cases::<Fixture>() {
        let game = Game::from_fen(&case.fen).unwrap_or_else(|err| panic!("{}: {err}", case.fen));
        let position = game.position();
        let structures = classify(position);
        let found = Fixture {
            fen: case.fen.clone(),
            positional: case.positional,
            plans: case.plans,
            structures: structures
                .iter()
                .map(|s| {
                    (
                        s.key().to_owned(),
                        s.name().to_owned(),
                        s.owner == Color::White,
                    )
                })
                .collect(),
            plan_names: structures
                .iter()
                .flat_map(|s| s.plans(position.turn()))
                .collect(),
            candidates: generate(position, case.positional.then_some(&weights), case.plans)
                .into_iter()
                .map(|c| Row::from_candidate(c, position, &weights))
                .collect(),
        };
        if golden.updating() {
            golden.record(&found);
            continue;
        }
        assert_eq!(found.structures, case.structures, "{}", case.fen);
        assert_eq!(found.plan_names, case.plan_names, "{}", case.fen);
        let order = |rows: &[Row]| rows.iter().map(|row| row.uci.clone()).collect::<Vec<_>>();
        assert_eq!(
            order(&found.candidates),
            order(&case.candidates),
            "{}",
            case.fen
        );
        for (actual, expected) in found.candidates.iter().zip(&case.candidates) {
            assert_eq!(actual, expected, "{} in {}", actual.uci, case.fen);
        }
    }
    golden.finish();
}

// Behaviour of the generator. These pin the
// material-only generator (no weights); positional suggestions are in positional.rs.

const MATE: i32 = human_chess::tactics::MATE;

fn rows_for(game: &Game, weights: Option<&Weights>) -> Vec<Row> {
    let fitted = Weights::fitted();
    let position = game.position();
    generate(position, weights, false)
        .into_iter()
        .map(|c| Row::from_candidate(c, position, &fitted))
        .collect()
}

fn material_rows(game: &Game) -> Vec<Row> {
    rows_for(game, None)
}

fn find<'a>(rows: &'a [Row], san: &str) -> &'a Row {
    rows.iter()
        .find(|row| row.san == san)
        .unwrap_or_else(|| panic!("{san} not generated"))
}

fn sans(rows: &[Row]) -> Vec<&str> {
    rows.iter().map(|row| row.san.as_str()).collect()
}

fn has(row: &Row, reason: &str) -> bool {
    row.reasons.iter().any(|r| r == reason)
}

#[test]
fn best_reply_prefers_mate_then_material() {
    let reply = |game: &Game| {
        let position = game.position();
        let reply = human_chess::tactics::best_reply(position);
        let san = reply.mv.map(|mv| san(position, mv));
        (san, reply.loss, reply.mates)
    };
    assert_eq!(
        reply(&moves("e4 e5 Bc4 Nc6 Qh5 a6")),
        (Some("Qxf7#".to_owned()), 0, true)
    );
    assert_eq!(
        reply(&moves("e4 e5 Nf3 d5")),
        (Some("Nxe5".to_owned()), 100, false)
    );
    assert_eq!(reply(&Game::default()).0, None);
}

#[test]
fn only_moves_with_a_reason_are_generated() {
    // Start position: nothing is forcing, nothing is threatened.
    assert!(material_rows(&Game::default()).is_empty());
}

#[test]
fn in_check_every_candidate_escapes_check() {
    let game = moves("e4 d5 exd5 Qxd5 Nc3 Qe5+");
    let rows = material_rows(&game);
    assert_eq!(rows.len(), game.position().legal_moves().len());
    assert!(rows.iter().all(|row| has(row, "escapes check")));
    // Blocking with the knight on e4 drops it to ...Qxe4+.
    assert_eq!(find(&rows, "Ne4").score, -320);
}

#[test]
fn a_mate_threat_is_answered_and_g6_ranks_first() {
    // Scholar: Black must stop Qxf7#. g6 also attacks the queen.
    let rows = material_rows(&moves("e4 e5 Bc4 Nc6 Qh5"));
    assert_eq!(rows[0].san, "g6");
    assert!(has(&rows[0], "stops mate threat Qxf7#"));
    assert!(has(&rows[0], "threatens gxh5"));
    // Moves that don't stop the mate aren't candidates (unless forcing).
    assert!(!sans(&rows).contains(&"a6"));
    assert!(rows[..3].iter().all(|row| row.score > -MATE));
}

#[test]
fn a_threatened_piece_is_saved() {
    // 4.d5 hits Nc6; moving the knight "saves" it.
    let rows = material_rows(&moves("e4 e5 Nf3 Nf6 d4 Nc6 d5"));
    let saves: Vec<_> = rows.iter().filter(|r| has(r, "saves Knight c6")).collect();
    assert!(!saves.is_empty());
    // Pure "saves X" moves are capped so one idea doesn't crowd the list.
    assert!(saves.iter().filter(|r| r.reasons.len() == 1).count() <= 2);
}

#[test]
fn a_threat_reason_requires_a_new_threat() {
    // Elephant Gambit: White can already win e5. A quiet move that keeps that same option
    // open isn't a "threat".
    let rows = material_rows(&moves("e4 e5 Nf3 d5"));
    assert!(rows.iter().all(|row| !has(row, "threatens Nxe5")));
}

#[test]
fn captures_and_promotions_are_reasons() {
    let rows = material_rows(&fen("1r4k1/P7/8/8/8/8/8/6K1 w - - 0 1"));
    assert!(has(find(&rows, "axb8=Q+"), "captures Rook b8"));
    assert!(has(find(&rows, "axb8=Q+"), "promotes to queen"));
    assert!(has(find(&rows, "a8=Q"), "promotes to queen"));
}

#[test]
fn mate_ranks_first() {
    let rows = material_rows(&moves("f3 e5 g4"));
    assert_eq!(rows[0].san, "Qh4#");
    assert_eq!(rows[0].score, MATE);
    assert!(has(&rows[0], "mates"));
}

/// 03BAr: Rxc8+ (+500, and saves Rc2) beats Nxg5 (+900, but ...Rxc2).
const RXC8: &str = "2r3k1/1p3p1p/p3p1pP/3pP1q1/1P1P4/5N2/2R2PP1/6K1 w - - 0 40";

#[test]
fn a_capture_with_check_comes_before_a_bigger_capture() {
    let rows = material_rows(&fen(RXC8));
    assert_eq!(sans(&rows)[..2], ["Rxc8+", "Nxg5"]);
    assert_eq!((rows[0].score, rows[1].score), (500, 400));
    assert_eq!(
        rows[1].reply,
        Reply {
            san: Some("Rxc2".to_owned()),
            loss: 500,
            mates: false
        }
    );
}

#[test]
fn the_score_uses_the_captured_value_not_the_exchange() {
    // Nxe5 wins a pawn but allows ...dxe4: net 0 (not +100 - 100 - recapture).
    let rows = material_rows(&moves("e4 e5 Nf3 d5"));
    let nxe5 = find(&rows, "Nxe5");
    assert_eq!((nxe5.gain, nxe5.reply.loss, nxe5.score), (100, 100, 0));
}

#[test]
fn castling_is_always_a_candidate() {
    let weights = Weights::fitted();
    let rows = rows_for(&moves("e4 e5 Nf3 Nc6 Bc4 Bc5"), Some(&weights));
    assert!(has(find(&rows, "O-O"), "castles"));
}

#[test]
fn a_threat_to_the_queen_ranks_among_the_first_replies() {
    // Sweep game 043, 22.Qxh7?: ...Rh8 attacks the queen (and the Bh5 behind it). Ranked 6th
    // on one-move gain, outside the 5 replies the search takes; the threat's value puts it
    // among them (THREAT_ORDER_WEIGHT). Since the 2026-12-11 evaluation, king moves out of
    // the attack rank first.
    let mut game = fen("3r2r1/1p1k1pQp/pqn1b3/7B/4P3/B1P5/P4RPP/R5K1 w - - 9 22");
    game.play_san("Qxh7").unwrap();
    let weights = Weights::fitted();
    let rows = rows_for(&game, Some(&weights));
    assert!(rows[..5].iter().any(|row| row.san == "Rh8"));
}

#[test]
fn a_threat_parried_by_capturing_its_piece_gets_no_credit() {
    // Nxg5 "threatens Rxc8#", but the best reply ...Rxc2 takes the rook that would mate.
    let weights = Weights::fitted();
    let rows = rows_for(&fen(RXC8), Some(&weights));
    let nxg5 = find(&rows, "Nxg5");
    assert!(has(nxg5, "threatens mate Rxc8#"));
    assert_eq!(nxg5.threat_gain, 0);
}

#[test]
fn discovered_and_double_checks_are_named() {
    // Lichess puzzle CCtkt: 1...Ke4+! (the king unmasks Rh3) 2.Rd3 Rxd3#.
    let rows = material_rows(&fen("2Q5/3RN3/8/p6p/2P5/1PK1k2r/r7/8 b - - 0 1"));
    assert_eq!(
        find(&rows, "Ke4+").reasons,
        ["check", "discovered check by Rook h3"]
    );
    assert_eq!(find(&rows, "Rc2+").reasons, ["check"]); // an ordinary check
    let rows = material_rows(&fen("4k3/8/8/8/4N3/8/8/4R1K1 w - - 0 1"));
    assert!(has(
        find(&rows, "Nf6+"),
        "double check (Knight f6 and Rook e1)"
    ));
    assert!(has(find(&rows, "Nc5+"), "discovered check by Rook e1"));
    // Castling with check is not a discovered check.
    let rows = material_rows(&fen("5k2/8/8/8/8/8/8/4K2R w K - 0 1"));
    assert_eq!(find(&rows, "O-O+").reasons, ["check", "castles"]);
}

#[test]
fn relative_safety_admits_a_quiet_move_that_leaves_an_already_hanging_pawn() {
    // A-0304: Black's e6 pawn already hangs to Qxe6. Kh8 leaves it hanging, as every move
    // but Nc7 does, so it loses nothing the position didn't already lose.
    let game = fen("r2q2k1/pp2br1p/n3p2Q/1p1pP3/3P4/2PB1N2/P2K1PP1/1R6 b - - 2 19");
    let weights = Weights::fitted();
    let proposed = |relative_safety| {
        human_chess::candidates::generate_with(
            game.position(),
            Some(&weights),
            false,
            human_chess::candidates::Settings { relative_safety },
        )
        .iter()
        .any(|candidate| uci(candidate.mv) == "g8h8")
    };
    assert!(!proposed(false));
    assert!(proposed(true));
}
