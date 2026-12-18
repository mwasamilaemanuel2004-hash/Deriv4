"""Latency instrumentation: real samples, honest percentiles."""

from __future__ import annotations

import time
import unittest

import support  # noqa: F401

from app.observability.latency import LatencyRecorder, Stage, percentile


class PercentileTests(unittest.TestCase):
    def test_nearest_rank_matches_hand_calculation(self) -> None:
        values = [float(n) for n in range(1, 101)]
        self.assertEqual(percentile(values, 0.50), 50.0)
        self.assertEqual(percentile(values, 0.95), 95.0)
        self.assertEqual(percentile(values, 0.99), 99.0)

    def test_an_empty_sample_is_zero_not_a_guess(self) -> None:
        self.assertEqual(percentile([], 0.95), 0.0)


class RecorderTests(unittest.TestCase):
    def test_a_stage_with_no_samples_reports_zero_and_says_nothing_was_measured(self) -> None:
        recorder = LatencyRecorder()
        stats = recorder.stats(Stage.SUBMIT)
        self.assertEqual(stats.samples, 0)
        self.assertEqual(stats.p95_ms, 0.0)
        self.assertIn("not that the stage is fast", str(recorder.snapshot()["note"]))

    def test_observed_samples_produce_ordered_percentiles(self) -> None:
        recorder = LatencyRecorder()
        for milliseconds in (1, 2, 3, 4, 5, 6, 7, 8, 9, 100):
            recorder.observe(Stage.RISK, milliseconds / 1000.0)
        stats = recorder.stats(Stage.RISK)
        self.assertEqual(stats.samples, 10)
        self.assertLessEqual(stats.p50_ms, stats.p95_ms)
        self.assertLessEqual(stats.p95_ms, stats.p99_ms)
        self.assertEqual(stats.max_ms, 100.0)

    def test_the_buffer_is_bounded(self) -> None:
        recorder = LatencyRecorder(capacity=5)
        for _ in range(20):
            recorder.observe(Stage.HTTP, 0.001)
        self.assertEqual(recorder.stats(Stage.HTTP).samples, 5)

    def test_an_error_is_counted_and_rates_are_reported(self) -> None:
        recorder = LatencyRecorder()
        recorder.observe(Stage.SUBMIT, 0.001)
        recorder.observe(Stage.SUBMIT, 0.001, error=True)
        stats = recorder.stats(Stage.SUBMIT)
        self.assertEqual(stats.errors, 1)
        self.assertAlmostEqual(stats.error_rate, 0.5)

    def test_the_context_manager_measures_and_records_failures(self) -> None:
        recorder = LatencyRecorder()
        with recorder.measure(Stage.PERSIST):
            time.sleep(0.002)
        self.assertEqual(recorder.stats(Stage.PERSIST).samples, 1)
        with self.assertRaises(RuntimeError), recorder.measure(Stage.PERSIST):
            raise RuntimeError("boom")
        self.assertEqual(recorder.stats(Stage.PERSIST).errors, 1)

    def test_the_snapshot_declares_its_scope(self) -> None:
        snapshot = LatencyRecorder().snapshot()
        self.assertIn("this process only", str(snapshot["scope"]))
        self.assertIn("stages", snapshot)


if __name__ == "__main__":
    unittest.main()
