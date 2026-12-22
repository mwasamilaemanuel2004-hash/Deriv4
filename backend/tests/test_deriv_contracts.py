"""Deriv contract maths: exact probabilities, a testable uniformity claim, and EV.

The point of these tests is the arithmetic and the refusals. A probability module that
only ever says "favourable" is worse than none, so the tests build samples whose answer is
known and assert that the module refuses when it should: too few ticks, no quote, and a
digit bias that does not survive the ten-way correction.
"""

from __future__ import annotations

import random
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.markets.deriv_contracts import (
    BIAS_Z_THRESHOLD,
    MIN_SAMPLE,
    ContractError,
    DigitSample,
    digit_table,
    digits_from_ticks,
    evaluate_contract,
    exact_probability,
    measured_probability,
    rise_fall_probability,
)


def _uniform_sample(n: int = 1000, seed: int = 5) -> DigitSample:
    rng = random.Random(seed)
    return DigitSample(tuple(rng.randrange(10) for _ in range(n)))


def _biased_sample(digit: int = 7, share: float = 0.35, n: int = 1000) -> DigitSample:
    rng = random.Random(9)
    values = []
    for _ in range(n):
        values.append(digit if rng.random() < share else rng.randrange(10))
    return DigitSample(tuple(values))


class DigitSampleTests(unittest.TestCase):
    def test_counts_cover_all_ten_digits(self) -> None:
        counts = _uniform_sample(100).counts()
        self.assertEqual(sorted(counts), list(range(10)))
        self.assertEqual(sum(counts.values()), 100)

    def test_frequency_of_an_out_of_range_digit_is_refused(self) -> None:
        with self.assertRaises(ContractError):
            _uniform_sample(10).frequency(10)

    def test_a_uniform_sample_shows_no_bias(self) -> None:
        report = _uniform_sample(2000).bias_report()
        self.assertFalse(report["bias_detected"])
        self.assertLess(abs(float(report["worst_z"])), BIAS_Z_THRESHOLD)  # type: ignore[arg-type]

    def test_a_strongly_biased_sample_is_flagged(self) -> None:
        report = _biased_sample().bias_report()
        self.assertTrue(report["bias_detected"])
        self.assertEqual(report["worst_digit"], 7)
        self.assertGreater(float(report["worst_z"]), BIAS_Z_THRESHOLD)  # type: ignore[arg-type]

    def test_the_threshold_is_the_ten_way_bonferroni_value(self) -> None:
        self.assertAlmostEqual(BIAS_Z_THRESHOLD, 2.81, places=2)


class TickToDigitTests(unittest.TestCase):
    def test_the_last_quoted_digit_is_taken_at_the_given_precision(self) -> None:
        sample = digits_from_ticks([1.23, 1.27, 1.20], decimals=2)
        self.assertEqual(sample.digits, (3, 7, 0))

    def test_precision_changes_the_digit_and_is_not_guessed(self) -> None:
        self.assertEqual(digits_from_ticks([1.23], decimals=2).digits, (3,))
        self.assertEqual(digits_from_ticks([1.23], decimals=1).digits, (2,))

    def test_a_negative_precision_is_refused(self) -> None:
        with self.assertRaises(ContractError):
            digits_from_ticks([1.0], decimals=-1)


class ProbabilityTests(unittest.TestCase):
    def test_uniform_probabilities_are_exact(self) -> None:
        self.assertAlmostEqual(exact_probability("DIGIT_MATCHES"), 0.1)
        self.assertAlmostEqual(exact_probability("DIGIT_DIFFERS"), 0.9)
        self.assertAlmostEqual(exact_probability("DIGIT_OVER", barrier=7), 0.2)
        self.assertAlmostEqual(exact_probability("DIGIT_UNDER", barrier=3), 0.3)
        self.assertAlmostEqual(exact_probability("DIGIT_EVEN"), 0.5)

    def test_an_unknown_contract_is_refused(self) -> None:
        with self.assertRaises(ContractError):
            exact_probability("MAGIC")  # type: ignore[arg-type]

    def test_measured_matches_and_differs_complement_each_other(self) -> None:
        sample = _biased_sample(digit=7, share=0.35)
        matches = measured_probability("DIGIT_MATCHES", sample, digit=7)
        differs = measured_probability("DIGIT_DIFFERS", sample, digit=7)
        self.assertAlmostEqual(matches + differs, 1.0)
        self.assertGreater(matches, 0.3)

    def test_over_and_under_partition_the_digits(self) -> None:
        sample = _uniform_sample(500)
        over = measured_probability("DIGIT_OVER", sample, barrier=5)
        under = measured_probability("DIGIT_UNDER", sample, barrier=5)
        equal = sample.frequency(5)
        self.assertAlmostEqual(over + under + equal, 1.0)

    def test_even_and_odd_partition_the_digits(self) -> None:
        sample = _uniform_sample(500)
        total = measured_probability("DIGIT_EVEN", sample) + measured_probability("DIGIT_ODD", sample)
        self.assertAlmostEqual(total, 1.0)

    def test_rise_fall_counts_ties_as_losses_by_default(self) -> None:
        prices = [1.0, 1.0, 1.0, 1.0]
        self.assertEqual(rise_fall_probability(prices, direction="RISE"), 0.0)
        self.assertEqual(rise_fall_probability(prices, direction="RISE", allow_equals=True), 1.0)

    def test_rise_fall_measures_direction(self) -> None:
        prices = [1.0, 1.1, 1.2, 1.3]
        self.assertEqual(rise_fall_probability(prices, direction="RISE"), 1.0)
        self.assertEqual(rise_fall_probability(prices, direction="FALL"), 0.0)

    def test_rise_fall_needs_two_prices(self) -> None:
        with self.assertRaises(ContractError):
            rise_fall_probability([1.0], direction="RISE")


class VerdictTests(unittest.TestCase):
    def test_a_small_sample_is_insufficient_rather_than_promising(self) -> None:
        verdict = evaluate_contract(
            "DIGIT_MATCHES",
            probability=0.5,
            exact=0.1,
            n=MIN_SAMPLE - 1,
            payout=9.5,
            stake=1.0,
        )
        self.assertEqual(verdict.status, "insufficient_sample")
        self.assertIsNone(verdict.expected_value)

    def test_no_quote_means_quote_required_not_favourable(self) -> None:
        verdict = evaluate_contract("DIGIT_MATCHES", probability=0.2, exact=0.1, n=100)
        self.assertEqual(verdict.status, "quote_required")
        self.assertIsNone(verdict.expected_value)
        self.assertIn("live payout quote", verdict.reason)

    def test_a_payout_that_pays_less_than_the_odds_is_unfavourable(self) -> None:
        # p = 0.12 against a break-even of 1/9.5 = 0.105 is favourable; 1/8.0 = 0.125 is not.
        generous = evaluate_contract(
            "DIGIT_MATCHES", probability=0.12, exact=0.1, n=100, payout=9.5, stake=1.0
        )
        stingy = evaluate_contract("DIGIT_MATCHES", probability=0.12, exact=0.1, n=100, payout=8.0, stake=1.0)
        self.assertEqual(generous.status, "favourable")
        self.assertEqual(stingy.status, "unfavourable")
        self.assertGreater(float(generous.edge or 0), 0)
        self.assertLess(float(stingy.edge or 0), 0)

    def test_expected_value_matches_the_definition(self) -> None:
        verdict = evaluate_contract(
            "DIGIT_MATCHES", probability=0.15, exact=0.1, n=100, payout=8.0, stake=2.0
        )
        self.assertAlmostEqual(float(verdict.expected_value or 0), 0.15 * 8.0 - 2.0)
        self.assertAlmostEqual(float(verdict.breakeven_probability or 0), 0.25)

    def test_a_zero_stake_is_refused_as_a_quote(self) -> None:
        verdict = evaluate_contract("DIGIT_EVEN", probability=0.5, exact=0.5, n=100, payout=0, stake=0)
        self.assertEqual(verdict.status, "quote_required")

    def test_a_probability_outside_zero_to_one_is_refused(self) -> None:
        with self.assertRaises(ContractError):
            evaluate_contract("DIGIT_EVEN", probability=1.4, exact=0.5, n=100)

    def test_the_digit_table_covers_every_digit_contract(self) -> None:
        rows = digit_table(_uniform_sample(300), digit=7, barrier=5, payout=9.5, stake=1.0)
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            {row.kind for row in rows},
            {
                "DIGIT_MATCHES",
                "DIGIT_DIFFERS",
                "DIGIT_OVER",
                "DIGIT_UNDER",
                "DIGIT_EVEN",
                "DIGIT_ODD",
            },
        )
        for row in rows:
            with self.subTest(contract=row.kind):
                self.assertIn(row.status, ("favourable", "unfavourable"))
                self.assertIsNotNone(row.expected_value)

    def test_a_verdict_serialises_without_hiding_its_status(self) -> None:
        payload = evaluate_contract(
            "DIGIT_MATCHES", probability=0.12, exact=0.1, n=100, payout=9.5, stake=1.0
        ).as_dict()
        self.assertEqual(payload["status"], "favourable")
        self.assertEqual(payload["sample_size"], 100)
        self.assertIn("breakeven_probability", payload)


if __name__ == "__main__":
    unittest.main()
