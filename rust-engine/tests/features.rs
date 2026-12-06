use human_chess::{features::analyze, game::Game};
use serde::{Deserialize, Serialize};
use serde_json::Value;

mod support;

#[derive(Deserialize, Serialize)]
struct Fixture {
    fen: String,
    expected: Value,
}

#[test]
fn position_summary_matches_the_golden_fixture() {
    // Attacked, loose, en prise and trapped pieces, captures, king safety and mate threats
    // for both sides, in a fixed order and with fixed labels (features.py's analyze() when
    // exported from the Python reference).
    let mut golden = support::Golden::open("features.jsonl");
    for mut case in golden.cases::<Fixture>() {
        let game = Game::from_fen(&case.fen).unwrap();
        let actual =
            serde_json::to_value(analyze(game.position(), game.fen().to_string())).unwrap();
        if golden.updating() {
            case.expected = actual;
            golden.record(&case);
            continue;
        }
        for side in ["white", "black"] {
            for (key, expected) in case.expected["sides"][side].as_object().unwrap() {
                assert_eq!(
                    &actual["sides"][side][key], expected,
                    "{key} for {side} in {}",
                    case.fen
                );
            }
        }
        assert_eq!(actual, case.expected, "{}", case.fen);
    }
    golden.finish();
}

// Behaviour of the position summary (ported from tests/test_features.py). The summary is
// read through its JSON form, the one rust_client.features() and the report use.

fn summary(game: &Game) -> Value {
    serde_json::to_value(analyze(game.position(), game.fen().to_string())).unwrap()
}

fn moves(san: &str) -> Game {
    Game::from_san_moves(san).unwrap()
}

fn fen(fen: &str) -> Game {
    Game::from_fen(fen).unwrap()
}

fn field<'a>(rows: &'a Value, key: &str) -> Vec<&'a str> {
    rows.as_array()
        .unwrap()
        .iter()
        .map(|row| row[key].as_str().unwrap())
        .collect()
}

fn exchange(game: &Game, uci: &str) -> i32 {
    let position = game.position();
    let mv = uci
        .parse::<shakmaty::uci::UciMove>()
        .unwrap()
        .to_move(position)
        .unwrap();
    human_chess::tactics::static_exchange(position, mv).unwrap()
}

const SCHOLAR: &str = "e4 e5 Bc4 Nc6 Qh5"; // White threatens Qxf7#

#[test]
fn a_queen_taking_a_defended_pawn_loses() {
    // Queen takes a pawn defended by a pawn.
    assert_eq!(
        exchange(&fen("6k1/8/2p5/3p4/8/8/8/3Q2K1 w - - 0 1"), "d1d5"),
        -800
    );
}

#[test]
fn both_e_pawns_are_en_prise_in_the_elephant_gambit() {
    let s = summary(&moves("e4 e5 Nf3 d5"));
    assert_eq!(
        field(&s["sides"]["white"]["hanging"]["en_prise"], "square"),
        ["e4"]
    );
    assert_eq!(
        field(&s["sides"]["black"]["hanging"]["en_prise"], "square"),
        ["e5"]
    );
    let white = &s["sides"]["white"]["captures"];
    assert_eq!(field(white, "move"), ["Nxe5", "exd5"]);
    assert_eq!(white[0]["see"], 100);
    assert_eq!(white[1]["see"], 0);
    assert_eq!(white[0]["uci"], "f3e5");
    // The waiting side's captures are computed too (as if it were its move).
    let black = &s["sides"]["black"]["captures"];
    assert_eq!(field(black, "move"), ["dxe4"]);
    assert_eq!(black[0]["see"], 100);
}

#[test]
fn a_pinned_defender_does_not_count() {
    // 1.e4 e5 2.Nf3 Nc6 3.Bb5 d5?: Nc6 is pinned, so e5 is loose and en prise.
    let s = summary(&moves("e4 e5 Nf3 Nc6 Bb5 d5"));
    let hanging = &s["sides"]["black"]["hanging"];
    let loose = |square: &str| {
        hanging["loose"]
            .as_array()
            .unwrap()
            .iter()
            .find(|row| row["square"] == square)
            .map(|row| row["attacked"].as_bool().unwrap())
    };
    assert_eq!(loose("e5"), Some(true));
    assert_eq!((loose("a8"), loose("h8")), (Some(false), Some(false)));
    assert_eq!(
        hanging["en_prise"],
        serde_json::json!([{"piece": "Pawn e5", "square": "e5", "loses": 100, "mates": false}])
    );
}

#[test]
fn a_defended_piece_attacked_by_a_cheaper_piece_is_en_prise() {
    // 4.d5 attacks the defended Nc6 with a pawn: dxc6 wins N for P, 320 - 100.
    let s = summary(&moves("e4 e5 Nf3 Nf6 d4 Nc6 d5"));
    let en_prise = &s["sides"]["black"]["hanging"]["en_prise"];
    let c6 = en_prise
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row["square"] == "c6");
    assert_eq!(c6.unwrap()["loses"], 220);
}

#[test]
fn nothing_is_en_prise_in_the_start_position() {
    let s = summary(&Game::default());
    for side in ["white", "black"] {
        assert_eq!(
            s["sides"][side]["hanging"]["en_prise"],
            serde_json::json!([])
        );
        assert_eq!(s["sides"][side]["captures"], serde_json::json!([]));
    }
    assert_eq!(
        s["material"],
        serde_json::json!({"white": 4000, "black": 4000})
    );
    assert_eq!(summary(&moves("e4 d5 exd5"))["material"]["black"], 3900);
}

#[test]
fn in_check_the_waiting_side_has_no_threats() {
    // 1.e4 d5 2.exd5 Qxd5 3.Nc3 Qe5+: White to move, in check.
    let s = summary(&moves("e4 d5 exd5 Qxd5 Nc3 Qe5+"));
    let king = &s["sides"]["white"]["king"];
    assert_eq!(king["in_check"], true);
    assert!(king["enemy_checks"].is_null());
    assert_eq!(s["sides"]["black"]["captures"], serde_json::json!([]));
    assert_eq!(
        s["sides"]["white"]["hanging"]["en_prise"],
        serde_json::json!([])
    );
    assert!(s["sides"]["black"]["mates"].is_null());
    assert_eq!(s["sides"]["white"]["mates"], serde_json::json!([]));
}

#[test]
fn king_safety_in_the_start_position() {
    assert_eq!(
        summary(&Game::default())["sides"]["white"]["king"],
        serde_json::json!({
            "king": "e1", "in_check": false, "pawn_shield": "3/3",
            "open_files": [], "half_open_files": [],
            "king_zone_attacks": 0, "enemy_checks": [],
        })
    );
}

#[test]
fn king_safety_open_and_half_open_files() {
    // White Kg1 with only an h-pawn; black pawn on g6. f open, g half-open.
    let king = &summary(&fen("6k1/8/6p1/8/8/8/7P/6K1 w - - 0 1"))["sides"]["white"]["king"];
    assert_eq!(king["open_files"], serde_json::json!(["f"]));
    assert_eq!(king["half_open_files"], serde_json::json!(["g"]));
    assert_eq!(king["pawn_shield"], "1/3");
}

#[test]
fn the_enemy_checks_are_listed() {
    // Black queen on d4 vs Kg1 behind unmoved pawns: Qxf2+ and two back-rank mates.
    let s = summary(&fen("6k1/8/8/8/3q4/8/5PPP/6K1 w - - 0 1"));
    let mut checks: Vec<_> = s["sides"]["white"]["king"]["enemy_checks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c.as_str().unwrap().to_owned())
        .collect();
    checks.sort();
    assert_eq!(checks, ["Qa1#", "Qd1#", "Qxf2+"]);
}

#[test]
fn the_waiting_side_threatens_mate() {
    let s = summary(&moves(SCHOLAR));
    assert_eq!(
        s["sides"]["white"]["mates"],
        serde_json::json!([{"move": "Qxf7#", "uci": "h5f7"}])
    );
    assert_eq!(s["sides"]["black"]["mates"], serde_json::json!([]));
    // The mating capture outranks material.
    assert_eq!(
        s["sides"]["black"]["hanging"]["en_prise"][0],
        serde_json::json!({"piece": "Pawn f7", "square": "f7", "loses": 100, "mates": true})
    );
    let captures = &s["sides"]["white"]["captures"];
    assert_eq!(
        (&captures[0]["move"], &captures[0]["mates"]),
        (&"Qxf7#".into(), &true.into())
    );
}

#[test]
fn a_back_rank_mate_depends_on_the_defender() {
    // Rook d8 behind Qd6 (blocking the file): no mate.
    let s = summary(&fen("3r2k1/5ppp/3q4/8/8/8/8/3R2K1 w - - 0 1"));
    assert_eq!(s["sides"]["white"]["mates"], serde_json::json!([]));
    // Without the queen, Rxd8# is mate.
    let s = summary(&fen("3r2k1/5ppp/8/8/8/8/8/3R2K1 w - - 0 1"));
    assert_eq!(field(&s["sides"]["white"]["mates"], "move"), ["Rxd8#"]);
    assert_eq!(
        s["sides"]["black"]["hanging"]["en_prise"],
        serde_json::json!([{"piece": "Rook d8", "square": "d8", "loses": 500, "mates": true}])
    );
}

#[test]
fn an_underpromotion_mate_is_found() {
    // f8=N#: the king on h7 is boxed in by its own pieces; f8=Q gives no check.
    let s = summary(&fen("6bq/5Ppk/6pp/8/8/8/8/K7 w - - 0 1"));
    assert_eq!(
        s["sides"]["white"]["mates"],
        serde_json::json!([{"move": "f8=N#", "uci": "f7f8n"}])
    );
}

// Trapped pieces: en prise and no safe square (positions from the sweep games)

fn trapped(game: &Game, side: &str) -> Value {
    summary(game)["sides"][side]["trapped"].clone()
}

#[test]
fn a_knight_on_the_rim_is_trapped_by_a_pawn() {
    let mut game = fen("r1bqkb1r/ppp2ppp/2np1n2/8/2P1p2N/P1N1P3/1P1P1PPP/R1BQKB1R b KQkq - 1 6");
    game.play_san("g5").unwrap(); // the knight on h4 has nowhere to go
    let t = trapped(&game, "white");
    assert_eq!(field(&t, "square"), ["h4"]);
    assert_eq!(t[0]["loses"], 320);
}

#[test]
fn a_queen_is_trapped_on_a2() {
    let game = fen("r3k1nr/pp1n1ppp/2p1p3/3pP3/3P4/R2P1N2/q2B1PPP/2Q1K2R b Kkq - 3 13");
    assert_eq!(field(&trapped(&game, "black"), "square"), ["a2"]);
}

#[test]
fn not_trapped_with_a_safe_square_or_an_even_trade() {
    // Bb5 attacked, can retreat or take.
    assert_eq!(
        trapped(&moves("e4 e5 Nf3 Nc6 Bb5 a6"), "white"),
        serde_json::json!([])
    );
    // Bishop e7 "en prise" only by 10 (bishop for knight): below a pawn, not a trap.
    let game = fen("r1bq1rk1/ppp1bppp/2np1n2/3Np1N1/2P5/P3P1PB/1PQP1P1P/R1B1K2R b KQ - 1 10");
    assert_eq!(trapped(&game, "black"), serde_json::json!([]));
}
