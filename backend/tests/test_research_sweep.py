import json
import math
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.research.series import PriceSeries
from app.research.sweep import SweepError, sweep_moving_average_crossover


def wavy(count: int = 600, start: float = 1000.0) -> PriceSeries:
    """A series with swings and drift, so fast and slow windows disagree sometimes."""

    prices = [start]
    for index in range(1, count):
        trend = 0.0008
        cycle = 0.006 * math.sin(index / 11.0)
        prices.append(prices[-1] * (1.0 + trend + cycle))
    return PriceSeries(symbol="SYNTH", division="crypto", source="test.synthetic", prices=tuple(prices))


def short_series(count: int = 40) -> PriceSeries:
    return PriceSeries(
        symbol="SHORT",
        division="crypto",
        source="test.synthetic",
        prices=tuple(1000.0 + index for index in range(count)),
    )


class SweepShapeTests(unittest.TestCase):
    def test_one_candidate_per_valid_pair(self) -> None:
        report = sweep_moving_average_crossover(wavy(), fast=(4, 8), slow=(18, 30, 40))
        self.assertEqual(report.trials, 6)
        self.assertEqual(len(report.candidates), 6)
        pairs = {(candidate.fast, candidate.slow) for candidate in report.candidates}
        self.assertEqual(pairs, {(4, 18), (4, 30), (4, 40), (8, 18), (8, 30), (8, 40)})

    def test_pairs_where_fast_is_not_shorter_are_skipped(self) -> None:
        report = sweep_moving_average_crossover(wavy(), fast=(20, 30), slow=(18, 40))
        pairs = {(candidate.fast, candidate.slow) for candidate in report.candidates}
        self.assertEqual(pairs, {(20, 40), (30, 40)})

    def test_report_is_json_serialisable(self) -> None:
        report = sweep_moving_average_crossover(wavy(), fast=(4, 8), slow=(18, 30))
        payload = json.dumps(report.as_dict())
        self.assertIn("selection_rule", payload)
        self.assertIn("caveats", payload)

    def test_caveats_are_attached_to_every_report(self) -> None:
        report = sweep_moving_average_crossover(wavy(), fast=(4, 8), slow=(18, 30))
        self.assertGreaterEqual(len(report.caveats), 3)
        self.assertTrue(any("upward-biased" in caveat for caveat in report.caveats))


class SweepSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report = sweep_moving_average_crossover(wavy(), fast=(4, 8, 12), slow=(18, 30))

    def test_best_is_the_highest_out_of_sample_profit(self) -> None:
        measured = [
            candidate
            for candidate in self.report.candidates
            if candidate.status != "insufficient_data" and candidate.out_of_sample_net_profit is not None
        ]
        if not measured:
            self.assertIsNone(self.report.best)
            return
        best_value = max(candidate.out_of_sample_net_profit or 0.0 for candidate in measured)
        self.assertIsNotNone(self.report.best)
        self.assertAlmostEqual(self.report.best.out_of_sample_net_profit or 0.0, best_value)

    def test_rank_of_the_winner_in_the_in_sample_ordering_is_reported(self) -> None:
        if self.report.best is None:
            self.assertIsNone(self.report.in_sample_rank_of_best)
            return
        self.assertGreaterEqual(self.report.in_sample_rank_of_best, 1)
        self.assertLessEqual(self.report.in_sample_rank_of_best, self.report.trials)

    def test_positive_fraction_is_a_share(self) -> None:
        self.assertGreaterEqual(self.report.positive_fraction, 0.0)
        self.assertLessEqual(self.report.positive_fraction, 1.0)

    def test_same_seed_gives_the_same_answer(self) -> None:
        again = sweep_moving_average_crossover(wavy(), fast=(4, 8, 12), slow=(18, 30))
        self.assertEqual(self.report.best, again.best)
        self.assertEqual(self.report.median_out_of_sample_net_profit, again.median_out_of_sample_net_profit)

    def test_short_series_produces_no_winner_rather_than_a_default(self) -> None:
        report = sweep_moving_average_crossover(short_series(), fast=(4, 8), slow=(18, 30))
        self.assertTrue(all(candidate.status == "insufficient_data" for candidate in report.candidates))
        self.assertIsNone(report.best)
        self.assertIsNone(report.median_out_of_sample_net_profit)
        self.assertEqual(report.positive_fraction, 0.0)
        self.assertIsNone(report.in_sample_rank_of_best)


class SweepValidationTests(unittest.TestCase):
    def test_a_single_pair_is_not_a_sweep(self) -> None:
        with self.assertRaises(SweepError):
            sweep_moving_average_crossover(wavy(), fast=(4,), slow=(18,))

    def test_every_pair_invalid_is_rejected(self) -> None:
        with self.assertRaises(SweepError):
            sweep_moving_average_crossover(wavy(), fast=(30, 40), slow=(18, 20))

    def test_window_below_two_is_rejected(self) -> None:
        with self.assertRaises(SweepError):
            sweep_moving_average_crossover(wavy(), fast=(1, 4), slow=(18, 30))
