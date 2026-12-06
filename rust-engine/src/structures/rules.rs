// Pawn-structure rules and plans (ported from the retired Python engine's structures.py).
use super::{Generator, PawnRule, Plan, Rule};
use shakmaty::{File, Role, Square};

pub(super) const RULES: &[Rule] = &[
    Rule {
        key: "hedgehog",
        name: "Hedgehog",
        description: "{a}'s c4+e4 against {b}'s compact b6/d6/e6 pawns; {b} waits for ...b5 or ...d5",
        sides: [
            PawnRule {
                has: &[Square::C4, Square::E4],
                no_file: &[File::D],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::B6, Square::D6, Square::E6],
                no_file: &[File::C],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "knight to the d5 outpost",
                    generators: &[Generator::To(Role::Knight, Square::D5)],
                },
                Plan {
                    label: "pressure d6 on the d-file",
                    generators: &[Generator::File(File::D)],
                },
            ],
            &[
                Plan {
                    label: "...b6-b5 break",
                    generators: &[Generator::To(Role::Pawn, Square::B5)],
                },
                Plan {
                    label: "...d6-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
            ],
        ],
    },
    Rule {
        key: "maroczy",
        name: "Maroczy bind",
        description: "{a}'s c4+e4 clamp d5; {b} has the d-pawn and no c-pawn",
        sides: [
            PawnRule {
                has: &[Square::C4, Square::E4],
                no_file: &[File::D],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has_any: &[&[Square::D6, Square::D7]],
                no_file: &[File::C],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[Plan {
                label: "knight to the d5 outpost",
                generators: &[Generator::To(Role::Knight, Square::D5)],
            }],
            &[
                Plan {
                    label: "...b7-b5 break",
                    generators: &[Generator::To(Role::Pawn, Square::B5)],
                },
                Plan {
                    label: "...d6-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
                Plan {
                    label: "...f7-f5 break",
                    generators: &[Generator::To(Role::Pawn, Square::F5)],
                },
            ],
        ],
    },
    Rule {
        key: "scheveningen",
        name: "Scheveningen (small centre)",
        description: "{b}'s d6+e6 'small centre' against {a}'s e4; open c- and d-files",
        sides: [
            PawnRule {
                has: &[Square::E4],
                no_file: &[File::D],
                not_on: &[Square::C4],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::D6, Square::E6],
                no_file: &[File::C],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "kingside pawn storm g2-g4-g5",
                    generators: &[
                        Generator::To(Role::Pawn, Square::G4),
                        Generator::To(Role::Pawn, Square::G5),
                    ],
                },
                Plan {
                    label: "f2-f4",
                    generators: &[Generator::To(Role::Pawn, Square::F4)],
                },
            ],
            &[
                Plan {
                    label: "...d6-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
                Plan {
                    label: "queenside expansion ...b7-b5",
                    generators: &[Generator::To(Role::Pawn, Square::B5)],
                },
            ],
        ],
    },
    Rule {
        key: "boleslavsky",
        name: "Boleslavsky hole (d6-e5)",
        description: "{b}'s d6+e5 leave a hole on d5; {a}'s pieces aim at it",
        sides: [
            PawnRule {
                has: &[Square::E4],
                no_file: &[File::D],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::D6, Square::E5],
                no_file: &[File::C],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "knight to the d5 hole",
                    generators: &[Generator::To(Role::Knight, Square::D5)],
                },
                Plan {
                    label: "pressure d6 on the d-file",
                    generators: &[Generator::File(File::D)],
                },
            ],
            &[
                Plan {
                    label: "...d6-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
                Plan {
                    label: "...f7-f5 break",
                    generators: &[Generator::To(Role::Pawn, Square::F5)],
                },
            ],
        ],
    },
    Rule {
        key: "open_sicilian",
        name: "Open Sicilian (d6 vs e4)",
        description: "{a}'s e4 against {b}'s d6 with the c-file half-open for {b}: {a} attacks the king, {b} counterattacks on the queenside",
        sides: [
            PawnRule {
                has: &[Square::E4],
                no_file: &[File::D],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::D6],
                no_file: &[File::C],
                not_on: &[Square::E6, Square::E5],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "kingside pawn storm g2-g4 / h2-h4",
                    generators: &[
                        Generator::To(Role::Pawn, Square::G4),
                        Generator::To(Role::Pawn, Square::H4),
                    ],
                },
                Plan {
                    label: "knight to the d5 square",
                    generators: &[Generator::To(Role::Knight, Square::D5)],
                },
            ],
            &[
                Plan {
                    label: "queenside counterattack ...b7-b5",
                    generators: &[Generator::To(Role::Pawn, Square::B5)],
                },
                Plan {
                    label: "rooks to the half-open c-file",
                    generators: &[Generator::File(File::C)],
                },
                Plan {
                    label: "...d6-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
            ],
        ],
    },
    Rule {
        key: "iqp",
        name: "Isolated queen's pawn (IQP)",
        description: "{a}'s d4 has no neighbours: active pieces and the e5 square for {a}, the d5 blockade for {b}",
        sides: [
            PawnRule {
                has: &[Square::D4],
                no_file: &[File::C, File::E],
                ..PawnRule::EMPTY
            },
            PawnRule {
                no_file: &[File::D],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "d4-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
                Plan {
                    label: "knight to the e5 outpost",
                    generators: &[Generator::To(Role::Knight, Square::E5)],
                },
            ],
            &[
                Plan {
                    label: "blockade d5 with a knight",
                    generators: &[Generator::To(Role::Knight, Square::D5)],
                },
                Plan {
                    label: "pressure the isolani on the d-file",
                    generators: &[Generator::File(File::D)],
                },
                Plan {
                    label: "trade pieces toward an endgame",
                    generators: &[Generator::Trade],
                },
            ],
        ],
    },
    Rule {
        key: "hanging",
        name: "Hanging pawns",
        description: "{a}'s c4+d4 side by side with no pawns on the b- or e-files",
        sides: [
            PawnRule {
                has: &[Square::C4, Square::D4],
                no_file: &[File::B, File::E],
                ..PawnRule::EMPTY
            },
            PawnRule {
                no_file: &[File::C, File::D],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[Plan {
                label: "advance c4-c5 or d4-d5",
                generators: &[
                    Generator::To(Role::Pawn, Square::C5),
                    Generator::To(Role::Pawn, Square::D5),
                ],
            }],
            &[
                Plan {
                    label: "pressure the pawns on the c- and d-files",
                    generators: &[Generator::File(File::C), Generator::File(File::D)],
                },
                Plan {
                    label: "trade pieces",
                    generators: &[Generator::Trade],
                },
            ],
        ],
    },
    Rule {
        key: "carlsbad",
        name: "Carlsbad",
        description: "{a}'s d4/e3 against {b}'s c6/d5: half-open c-file for {a}, half-open e-file for {b}",
        sides: [
            PawnRule {
                has: &[Square::D4],
                has_any: &[&[Square::E2, Square::E3]],
                no_file: &[File::C],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::C6, Square::D5],
                no_file: &[File::E],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "minority attack b4-b5",
                    generators: &[
                        Generator::To(Role::Pawn, Square::B4),
                        Generator::To(Role::Pawn, Square::B5),
                    ],
                },
                Plan {
                    label: "central break f3 and e3-e4",
                    generators: &[
                        Generator::To(Role::Pawn, Square::F3),
                        Generator::To(Role::Pawn, Square::E4),
                    ],
                },
            ],
            &[
                Plan {
                    label: "knight to the e4 outpost",
                    generators: &[Generator::To(Role::Knight, Square::E4)],
                },
                Plan {
                    label: "rooks to the half-open e-file",
                    generators: &[Generator::File(File::E)],
                },
            ],
        ],
    },
    Rule {
        key: "caro_kann",
        name: "Caro-Kann formation",
        description: "{a}'s d4 against {b}'s c6+e6: {a} has more space, {b} is solid and aims for ...c5 or ...e5",
        sides: [
            PawnRule {
                has: &[Square::D4],
                no_file: &[File::E],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::C6, Square::E6],
                no_file: &[File::D],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "d4-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
                Plan {
                    label: "knight to the e5 outpost",
                    generators: &[Generator::To(Role::Knight, Square::E5)],
                },
                Plan {
                    label: "c2-c4 for space",
                    generators: &[Generator::To(Role::Pawn, Square::C4)],
                },
            ],
            &[
                Plan {
                    label: "...c6-c5 break",
                    generators: &[Generator::To(Role::Pawn, Square::C5)],
                },
                Plan {
                    label: "...e6-e5 break",
                    generators: &[Generator::To(Role::Pawn, Square::E5)],
                },
            ],
        ],
    },
    Rule {
        key: "french",
        name: "French chain (d4-e5 vs d5-e6)",
        description: "Locked chain: {a} attacks on the kingside, {b} strikes at the base (...c5) or head (...f6)",
        sides: [
            PawnRule {
                has: &[Square::D4, Square::E5],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::D5, Square::E6],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "kingside attack with f2-f4-f5",
                    generators: &[
                        Generator::To(Role::Pawn, Square::F4),
                        Generator::To(Role::Pawn, Square::F5),
                    ],
                },
                Plan {
                    label: "support the chain with c2-c3",
                    generators: &[Generator::To(Role::Pawn, Square::C3)],
                },
            ],
            &[
                Plan {
                    label: "...c7-c5 break at the base",
                    generators: &[Generator::To(Role::Pawn, Square::C5)],
                },
                Plan {
                    label: "...f7-f6 break at the head",
                    generators: &[Generator::To(Role::Pawn, Square::F6)],
                },
            ],
        ],
    },
    Rule {
        key: "kid",
        name: "King's Indian (d5-e4 vs d6-e5)",
        description: "Locked centre: {a} plays on the queenside, {b} on the kingside with ...f5",
        sides: [
            PawnRule {
                has: &[Square::D5, Square::E4],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::D6, Square::E5],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "queenside attack c4-c5",
                    generators: &[Generator::To(Role::Pawn, Square::C5)],
                },
                Plan {
                    label: "b2-b4 expansion",
                    generators: &[Generator::To(Role::Pawn, Square::B4)],
                },
            ],
            &[
                Plan {
                    label: "kingside attack ...f7-f5",
                    generators: &[Generator::To(Role::Pawn, Square::F5)],
                },
                Plan {
                    label: "pawn storm ...f5-f4 and ...g7-g5",
                    generators: &[
                        Generator::To(Role::Pawn, Square::F4),
                        Generator::To(Role::Pawn, Square::G5),
                    ],
                },
            ],
        ],
    },
    Rule {
        key: "benoni",
        name: "Benoni",
        description: "{a}'s d5 wedge against {b}'s c5/d6: {a}'s central majority vs {b}'s queenside majority",
        sides: [
            PawnRule {
                has: &[Square::D5],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::C5, Square::D6],
                no_file: &[File::E],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "central break e4-e5",
                    generators: &[Generator::To(Role::Pawn, Square::E5)],
                },
                Plan {
                    label: "f2-f4 to prepare e5",
                    generators: &[Generator::To(Role::Pawn, Square::F4)],
                },
            ],
            &[
                Plan {
                    label: "queenside majority ...b7-b5",
                    generators: &[Generator::To(Role::Pawn, Square::B5)],
                },
                Plan {
                    label: "knight to e5",
                    generators: &[Generator::To(Role::Knight, Square::E5)],
                },
            ],
        ],
    },
    Rule {
        key: "stonewall",
        name: "Stonewall",
        description: "{a}'s d4/e3/f4 wall controls e5 but leaves a hole on e4",
        sides: [
            PawnRule {
                has: &[Square::D4, Square::E3, Square::F4],
                ..PawnRule::EMPTY
            },
            PawnRule::EMPTY,
        ],
        plans: [
            &[
                Plan {
                    label: "knight to the e5 outpost",
                    generators: &[Generator::To(Role::Knight, Square::E5)],
                },
                Plan {
                    label: "kingside pawn storm g2-g4",
                    generators: &[Generator::To(Role::Pawn, Square::G4)],
                },
            ],
            &[
                Plan {
                    label: "knight to the e4 hole",
                    generators: &[Generator::To(Role::Knight, Square::E4)],
                },
                Plan {
                    label: "...c7-c5 break against d4",
                    generators: &[Generator::To(Role::Pawn, Square::C5)],
                },
            ],
        ],
    },
    Rule {
        key: "spanish",
        name: "Spanish centre (e4 vs d6-e5)",
        description: "{a}'s e4 with d3/d4 against {b}'s d6+e5: maneuvering, central breaks for both",
        sides: [
            PawnRule {
                has: &[Square::E4],
                has_any: &[&[Square::D3, Square::D4]],
                ..PawnRule::EMPTY
            },
            PawnRule {
                has: &[Square::D6, Square::E5],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[
                Plan {
                    label: "central break d3-d4",
                    generators: &[Generator::To(Role::Pawn, Square::D4)],
                },
                Plan {
                    label: "knight to f5",
                    generators: &[Generator::To(Role::Knight, Square::F5)],
                },
                Plan {
                    label: "queenside lever a2-a4",
                    generators: &[Generator::To(Role::Pawn, Square::A4)],
                },
            ],
            &[
                Plan {
                    label: "...d6-d5 break",
                    generators: &[Generator::To(Role::Pawn, Square::D5)],
                },
                Plan {
                    label: "queenside space ...c7-c5",
                    generators: &[Generator::To(Role::Pawn, Square::C5)],
                },
                Plan {
                    label: "kingside break ...f7-f5",
                    generators: &[Generator::To(Role::Pawn, Square::F5)],
                },
            ],
        ],
    },
    Rule {
        key: "big_centre",
        name: "Big centre (d4+e4)",
        description: "{a} has both centre pawns, {b} has none: {a} expands, {b} pressures d4",
        sides: [
            PawnRule {
                has: &[Square::D4, Square::E4],
                ..PawnRule::EMPTY
            },
            PawnRule {
                no_file: &[File::D, File::E],
                ..PawnRule::EMPTY
            },
        ],
        plans: [
            &[Plan {
                label: "advance for space with d4-d5 or e4-e5",
                generators: &[
                    Generator::To(Role::Pawn, Square::D5),
                    Generator::To(Role::Pawn, Square::E5),
                ],
            }],
            &[Plan {
                label: "pressure d4 with ...c7-c5",
                generators: &[Generator::To(Role::Pawn, Square::C5)],
            }],
        ],
    },
];
