import math
import random

import selfplay


def test_elo_and_expected_are_inverse():
    for diff in (-200, -30, 0, 15, 300):
        assert math.isclose(selfplay.elo(selfplay.expected(diff)), diff, abs_tol=1e-6)


def test_pair_stats_counts_pentanomial_and_centres_on_even():
    pairs = [0, 0.5, 1, 1, 1, 1.5, 2]
    n, e, lo, hi, penta = selfplay.pair_stats(pairs)
    assert n == 7 and penta == [1, 1, 3, 1, 1]
    assert math.isclose(e, 0, abs_tol=1e-9) and lo < 0 < hi


def test_llr_sign_follows_the_score():
    rng = random.Random(1)
    strong = [rng.choice((1, 1.5, 1.5, 2)) for _ in range(400)]
    weak = [2 - p for p in strong]
    assert selfplay.llr(strong, 0, 5) > 2.94
    assert selfplay.llr(weak, 0, 5) < -2.94


def test_settings_round_trip():
    settings = {"AB_NULL_STEP": 116, "AB_LMR_DIV": 1.8, "AB_SEE": True}
    text = selfplay.settings_string(settings)
    assert text == "AB_NULL_STEP=116,AB_LMR_DIV=1.8,AB_SEE=true"
    assert selfplay.parse_settings(text) == settings
    assert selfplay.settings_string({}) == "none"


def test_spsa_schedule_ends_at_c_end():
    param = {"c_end": 20, "r_end": 0.002}
    steps = 1000
    c, a, big_a = selfplay.spsa_constants(param, steps)
    assert math.isclose(c / steps ** 0.101, 20)
    assert math.isclose(a / (big_a + steps) ** 0.602, 0.002 * 20 ** 2)


def test_perturbation_is_symmetric_rounded_and_clamped():
    params = {"X": {"start": 100, "min": 0, "max": 105, "c_end": 10, "r_end": 0.002}}
    flips, plus, minus = selfplay.perturbed(params, {"X": 100.0}, 0, 100, random.Random(3))
    d, ck = flips["X"]
    assert isinstance(plus["X"], int) and isinstance(minus["X"], int)
    assert max(plus["X"], minus["X"]) == 105            # clamped at max
    assert min(plus["X"], minus["X"]) == round(100 - ck)
