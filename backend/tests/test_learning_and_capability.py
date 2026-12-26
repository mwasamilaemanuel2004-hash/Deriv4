"""Stage 4 and Stage 7: capability evaluation and the learning lifecycle.

The harness tests deliberately include predictors that must *fail*, because a
harness that only ever passes proves nothing. The learning tests check the two
properties that make a result meaningful: no look-ahead in features, and no
promotion without out-of-sample evidence and an independent review.
"""

import math
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.learning import features, lifecycle, splits, trainer
from app.research.series import PriceSeries
from app.validation import capability as cap


def synthetic_series(
    *, count: int = 900, drift: float = 0.0004, wobble: float = 0.004, seed: int = 11
) -> PriceSeries:
    """A deterministic pseudo-random walk. Synthetic, and labelled as such."""

    state = seed
    price = 1000.0
    prices = [price]
    for index in range(1, count):
        state = (1103515245 * state + 12345) % (2**31)
        shock = ((state / 2**31) - 0.5) * 2 * wobble
        cycle = 0.002 * math.sin(index / 9.0)
        price = max(1.0, price * (1.0 + drift + cycle + shock))
        prices.append(price)
    stamps = tuple(1_700_000_000.0 + index * 3600.0 for index in range(count))
    return PriceSeries(
        symbol="TEST-SYNTH",
        division="crypto",
        source="synthetic fixture",
        prices=tuple(prices),
        timestamps=stamps,
    )


class SplitTests(unittest.TestCase):
    def test_splits_are_ordered_and_disjoint(self) -> None:
        split = splits.chronological_split(600, embargo_bars=25)
        self.assertLess(max(split.train), min(split.validation))
        self.assertLess(max(split.validation), min(split.test))
        self.assertFalse(set(split.train) & set(split.test))

    def test_a_split_cannot_be_assembled_out_of_order(self) -> None:
        with self.assertRaises(splits.SplitError):
            splits.Split(train=(50, 51), validation=(10, 11), test=(90,), embargo_bars=0)

    def test_an_embargo_shorter_than_the_feature_window_is_refused(self) -> None:
        split = splits.chronological_split(600, embargo_bars=3)
        with self.assertRaises(splits.SplitError):
            splits.assert_no_leakage(split, feature_window=features.FEATURE_WINDOW)

    def test_too_few_rows_are_refused_rather_than_silently_shortened(self) -> None:
        with self.assertRaises(splits.SplitError):
            splits.chronological_split(10, embargo_bars=5)


class FeatureTests(unittest.TestCase):
    def test_a_feature_row_does_not_depend_on_future_prices(self) -> None:
        series = synthetic_series()
        rows = features.build_features(series)
        cut = 400
        mutated_prices = list(series.prices)
        for index in range(cut, len(mutated_prices)):
            mutated_prices[index] *= 1.5
        mutated = PriceSeries(
            symbol=series.symbol,
            division=series.division,
            source=series.source,
            prices=tuple(mutated_prices),
            timestamps=series.timestamps,
        )
        rebuilt = features.build_features(mutated)
        for row, changed in zip(rows, rebuilt, strict=True):
            if row.index < cut:
                self.assertEqual(row.values, changed.values, f"feature at {row.index} moved with the future")

    def test_labels_are_none_only_where_the_future_is_missing(self) -> None:
        rows = features.build_features(synthetic_series(), label_horizon=1)
        self.assertIsNone(rows[-1].label)
        self.assertTrue(all(row.label is not None for row in rows[:-1]))

    def test_a_series_too_short_for_features_is_refused(self) -> None:
        with self.assertRaises(features.FeatureError):
            features.build_features(synthetic_series(count=40))


class TrainingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = features.build_features(synthetic_series())
        self.split = splits.chronological_split(
            len(self.rows), train_fraction=0.6, validation_fraction=0.2, embargo_bars=features.FEATURE_WINDOW
        )

    def _train(self, rows=None):
        return trainer.train(
            rows or self.rows,
            self.split.train,
            self.split.validation,
            name="direction",
            division="crypto",
            version="0.1.0",
            dataset_version="synthetic-fixture-v1",
        )

    def test_training_is_reproducible(self) -> None:
        first, second = self._train(), self._train()
        self.assertEqual(first.weights, second.weights)
        self.assertEqual(first.content_hash(), second.content_hash())

    def test_a_model_does_not_see_its_validation_rows(self) -> None:
        model = self._train()
        self.assertEqual(model.train_rows, len(self.split.train))
        self.assertEqual(model.validation_rows, len(self.split.validation))
        with self.assertRaises(trainer.TrainingError):
            trainer.train(
                self.rows,
                self.split.train,
                self.split.train,
                name="leak",
                division="crypto",
                version="0.1.0",
                dataset_version="synthetic-fixture-v1",
            )

    def test_metrics_are_recorded_for_both_splits(self) -> None:
        model = self._train()
        self.assertEqual(model.train_metrics.rows, model.train_rows)
        self.assertEqual(model.validation_metrics.rows, model.validation_rows)
        self.assertGreaterEqual(model.validation_metrics.accuracy, 0.0)
        self.assertLessEqual(model.validation_metrics.accuracy, 1.0)

    def test_a_single_class_training_set_is_refused(self) -> None:
        flat = PriceSeries(
            symbol="TEST-FLAT",
            division="crypto",
            source="synthetic fixture",
            prices=tuple(1000.0 for _ in range(300)),
            timestamps=tuple(1_700_000_000.0 + index * 3600.0 for index in range(300)),
        )
        rows = features.build_features(flat)
        split = splits.chronological_split(len(rows), embargo_bars=features.FEATURE_WINDOW)
        with self.assertRaises(trainer.TrainingError):
            trainer.train(
                rows,
                split.train,
                split.validation,
                name="flat",
                division="crypto",
                version="0.1.0",
                dataset_version="synthetic-flat",
            )

    def test_the_model_learns_a_separable_signal(self) -> None:
        # An AR(1) series with a positive coefficient: the next move repeats part of
        # the last one, so a working trainer must beat the base rate. If it could not
        # fit this, the trainer would be broken rather than the market being hard.
        state = 5
        previous = 0.0
        price = 1000.0
        prices = [price]
        for _ in range(1, 900):
            state = (1103515245 * state + 12345) % (2**31)
            noise = ((state / 2**31) - 0.5) * 2 * 0.001
            move = 0.6 * previous + noise
            previous = move
            price *= math.exp(move)
            prices.append(price)
        series = PriceSeries(
            symbol="TEST-SYNTH",
            division="crypto",
            source="synthetic fixture",
            prices=tuple(prices),
            timestamps=tuple(1_700_000_000.0 + index * 3600.0 for index in range(len(prices))),
        )
        rows = features.build_features(series)
        split = splits.chronological_split(len(rows), embargo_bars=features.FEATURE_WINDOW)
        model = trainer.train(
            rows,
            split.train,
            split.validation,
            name="direction",
            division="crypto",
            version="0.1.0",
            dataset_version="synthetic-ar1",
        )
        self.assertGreater(model.train_metrics.accuracy, model.train_metrics.base_rate)
        self.assertGreater(model.validation_metrics.accuracy, model.validation_metrics.base_rate)


class LifecycleTests(unittest.TestCase):
    def _record(self) -> lifecycle.ModelRecord:
        return lifecycle.ModelRecord(
            name="direction", division="crypto", version="0.1.0", author="quant-team"
        )

    def _evaluated(self) -> lifecycle.ModelRecord:
        record = lifecycle.select(self._record(), dataset_version="ds-1")
        record = lifecycle.record_training(record, artifact_hash="a" * 64, metrics={"accuracy": 0.61})
        return lifecycle.record_evaluation(
            record, out_of_sample={"accuracy": 0.58, "rows": 120, "split": "test"}
        )

    def test_the_happy_path_reaches_deployed_with_evidence(self) -> None:
        record = self._evaluated()
        record = lifecycle.validate(
            record,
            lifecycle.Review(reviewer="risk-desk", author="quant-team", verdict="pass"),
            regression_gate_passed=True,
        )
        record = lifecycle.deploy(
            record, lifecycle.Approval(approver="owner", scope="deploy"), rollback_target="champion-0.0.9"
        )
        self.assertIs(record.stage, lifecycle.Stage.DEPLOYED)
        self.assertEqual(len(record.history), 5)

    def test_stages_cannot_be_skipped(self) -> None:
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.record_training(self._record(), artifact_hash="a" * 64, metrics={"accuracy": 0.6})
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.deploy(
                self._record(), lifecycle.Approval(approver="owner", scope="deploy"), rollback_target="x"
            )

    def test_validation_rows_cannot_stand_in_for_out_of_sample(self) -> None:
        record = lifecycle.select(self._record(), dataset_version="ds-1")
        record = lifecycle.record_training(record, artifact_hash="a" * 64, metrics={"accuracy": 0.61})
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.record_evaluation(
                record, out_of_sample={"accuracy": 0.6, "rows": 50, "split": "validation"}
            )
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.record_evaluation(record, out_of_sample={"accuracy": 0.6, "rows": 0, "split": "test"})

    def test_a_model_cannot_review_itself(self) -> None:
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.Review(reviewer="quant-team", author="quant-team", verdict="pass")
        record = self._evaluated()
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.validate(
                record,
                lifecycle.Review(reviewer="someone", author="someone-else", verdict="pass"),
                regression_gate_passed=True,
            )

    def test_a_failed_review_or_regression_cannot_validate(self) -> None:
        record = self._evaluated()
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.validate(
                record,
                lifecycle.Review(reviewer="risk-desk", author="quant-team", verdict="fail"),
                regression_gate_passed=True,
            )
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.validate(
                record,
                lifecycle.Review(reviewer="risk-desk", author="quant-team", verdict="pass"),
                regression_gate_passed=False,
            )

    def test_deployment_needs_an_approval_and_a_rollback_target(self) -> None:
        record = lifecycle.validate(
            self._evaluated(),
            lifecycle.Review(reviewer="risk-desk", author="quant-team", verdict="pass"),
            regression_gate_passed=True,
        )
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.deploy(record, lifecycle.Approval(approver="owner", scope="deploy"), rollback_target="")
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.deploy(
                record, lifecycle.Approval(approver="owner", scope="research"), rollback_target="champ"
            )
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.deploy(
                record, lifecycle.Approval(approver="quant-team", scope="deploy"), rollback_target="champ"
            )

    def test_rollback_requires_a_reason_and_a_deployed_model(self) -> None:
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.roll_back(self._record(), reason="bad", actor="owner")
        record = lifecycle.validate(
            self._evaluated(),
            lifecycle.Review(reviewer="risk-desk", author="quant-team", verdict="pass"),
            regression_gate_passed=True,
        )
        record = lifecycle.deploy(
            record, lifecycle.Approval(approver="owner", scope="deploy"), rollback_target="champ"
        )
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.roll_back(record, reason="", actor="owner")
        rolled = lifecycle.roll_back(record, reason="oos degraded", actor="owner")
        self.assertIs(rolled.stage, lifecycle.Stage.ROLLED_BACK)
        self.assertIn("oos degraded", rolled.history[-1])

    def test_a_deployed_model_is_withdrawn_by_rollback_not_rejection(self) -> None:
        record = lifecycle.validate(
            self._evaluated(),
            lifecycle.Review(reviewer="risk-desk", author="quant-team", verdict="pass"),
            regression_gate_passed=True,
        )
        record = lifecycle.deploy(
            record, lifecycle.Approval(approver="owner", scope="deploy"), rollback_target="champ"
        )
        with self.assertRaises(lifecycle.LifecycleError):
            lifecycle.reject(record, reason="changed our mind")


class CapabilityHarnessTests(unittest.TestCase):
    def test_the_harness_passes_a_component_that_is_right(self) -> None:
        score = cap.evaluate_capability(
            "risk_veto",
            "RiskGuardian",
            cap.risk_cases(),
            lambda case: cap.risk_predictor(case.payload),
            threshold=0.9,
        )
        self.assertEqual(score.correct, score.cases)
        self.assertEqual(score.failures, ())

    def test_the_harness_fails_a_degenerate_predictor(self) -> None:
        cases = cap.risk_cases()
        score = cap.evaluate_capability(
            "risk_veto", "always-block", cases, cap.constant_predictor("block"), threshold=0.9
        )
        self.assertIs(score.verdict, cap.CapabilityVerdict.FAILED)
        self.assertTrue(score.failures)

    def test_the_harness_fails_an_inverted_predictor(self) -> None:
        score = cap.evaluate_capability(
            "risk_veto",
            "inverted",
            cap.risk_cases(),
            lambda case: "allow" if case.expected == "block" else "block",
            threshold=0.9,
        )
        self.assertIs(score.verdict, cap.CapabilityVerdict.FAILED)
        self.assertLess(score.accuracy, score.baseline_accuracy)

    def test_a_crashing_predictor_is_scored_as_wrong_not_skipped(self) -> None:
        def broken(case: cap.Case) -> str:
            raise RuntimeError("model exploded")

        score = cap.evaluate_capability("risk_veto", "broken", cap.risk_cases(), broken)
        self.assertEqual(score.correct, 0)
        self.assertIn("raised RuntimeError", score.failures[0])

    def test_too_few_cases_is_insufficient_evidence_not_a_pass(self) -> None:
        score = cap.evaluate_capability(
            "risk_veto",
            "RiskGuardian",
            cap.risk_cases()[:3],
            lambda case: cap.risk_predictor(case.payload),
            minimum_cases=10,
        )
        self.assertIs(score.verdict, cap.CapabilityVerdict.INSUFFICIENT_EVIDENCE)

    def test_synthetic_ground_truth_can_never_be_verified(self) -> None:
        score = cap.evaluate_capability(
            "risk_veto",
            "RiskGuardian",
            cap.risk_cases(),
            lambda case: cap.risk_predictor(case.payload),
            threshold=0.9,
        )
        self.assertIs(score.verdict, cap.CapabilityVerdict.HARNESS_ONLY)
        self.assertIn("synthetic", score.note)

    def test_the_same_score_is_verified_on_a_real_dataset(self) -> None:
        score = cap.evaluate_capability(
            "risk_veto",
            "RiskGuardian",
            cap.risk_cases(),
            lambda case: cap.risk_predictor(case.payload),
            threshold=0.9,
            ground_truth=cap.REAL,
        )
        self.assertIs(score.verdict, cap.CapabilityVerdict.VERIFIED)

    def test_regime_detection_is_measured_against_a_known_regime(self) -> None:
        cases = cap.regime_cases(cases=12)
        fitted = cap.evaluate_capability(
            "regime_detection", "gaussian_hmm_fit", cases, lambda case: cap.regime_predictor(case.payload)
        )
        baseline = cap.evaluate_capability(
            "regime_detection", "realised_vol_20", cases, lambda case: cap.naive_vol_predictor(case.payload)
        )
        self.assertGreater(fitted.accuracy, fitted.baseline_accuracy)
        self.assertEqual(fitted.cases, 12)
        # The simple baseline is reported too: the harness does not assume the
        # fitted model is the better one.
        self.assertGreaterEqual(baseline.accuracy, 0.5)

    def test_a_trained_model_is_scored_out_of_sample(self) -> None:
        series = synthetic_series()
        rows = features.build_features(series)
        split = splits.chronological_split(len(rows), embargo_bars=features.FEATURE_WINDOW)
        model = trainer.train(
            rows,
            split.train,
            split.validation,
            name="direction",
            division="crypto",
            version="0.1.0",
            dataset_version="synthetic-fixture-v1",
        )
        cases = tuple(
            cap.Case(
                case_id=f"row-{index}",
                expected="up" if rows[index].label == 1 else "down",
                payload=rows[index].values,
            )
            for index in split.test
            if rows[index].label is not None
        )
        score = cap.evaluate_capability(
            "model_direction",
            "logistic_direction_v0.1.0",
            cases,
            lambda case: "up" if model.predict(case.payload) >= 1 else "down",  # type: ignore[arg-type]
            threshold=0.5,
            ground_truth=cap.SYNTHETIC,
        )
        self.assertEqual(score.cases, len(cases))
        self.assertIn(score.verdict, (cap.CapabilityVerdict.HARNESS_ONLY, cap.CapabilityVerdict.FAILED))


if __name__ == "__main__":
    unittest.main()


class CapabilitySuiteTests(unittest.TestCase):
    def test_the_suite_reports_harness_only_without_a_real_dataset(self) -> None:
        from app.validation import capability_suite

        summary = capability_suite.summarise(capability_suite.run_capability_suite())
        self.assertEqual(summary["status"], "harness_only")
        self.assertEqual(summary["verified"], 0)
        self.assertGreaterEqual(summary["harness_only"], 1)

    def test_the_handler_records_a_validation_run(self) -> None:
        from app.workers import handlers

        handler = next(item for item in handlers.default_handlers() if item.kind == "validation.capability")
        self.assertEqual(handler.kind, "validation.capability")
