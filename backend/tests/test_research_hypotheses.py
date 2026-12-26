"""The research gate must be able to say no - and does, in every way that matters."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

import support  # noqa: F401  (must be imported before app modules)

from app.research.hypotheses import (
    MIN_TRADES,
    Evidence,
    ExperimentLog,
    Hypothesis,
    HypothesisBook,
    HypothesisState,
    ResearchError,
    evaluate,
    full_report,
)

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def hypothesis(hypothesis_id: str = "H-001", dataset: str = "dataset-alpha-01") -> Hypothesis:
    return Hypothesis(
        hypothesis_id=hypothesis_id,
        statement="When realised volatility is in the top decile, a 5-bar mean reversion entry nets a profit after costs.",
        prediction="net Sharpe > 0.5 out of sample on two independent datasets",
        falsification="net Sharpe <= 0, or PBO > 0.5, or the effect disappears on a second dataset",
        method="cointegration-free z-score entry; costs from app.quant.costs; walk-forward split",
        market="deriv_synthetics",
        dataset_hash=dataset,
        registered_at=NOW,
        registered_by="quant.research",
    )


def evidence(
    run_id: str = "run-1",
    *,
    dataset: str = "dataset-alpha-01",
    net_sharpe: float = 0.8,
    gross_sharpe: float = 1.4,
    dsr: float = 0.97,
    pbo: float = 0.2,
    trades: int = MIN_TRADES,
    trials: int = 20,
    oos: bool = True,
    costs: bool = True,
) -> Evidence:
    return Evidence(
        hypothesis_id="H-001",
        run_id=run_id,
        tested_at=NOW,
        period="2024-01-01/2025-12-31",
        dataset_hash=dataset,
        trials=trials,
        out_of_sample=oos,
        costs_included=costs,
        trades=trades,
        net_sharpe=net_sharpe,
        gross_sharpe=gross_sharpe,
        deflated_sharpe_probability=dsr,
        pbo=pbo,
        max_drawdown=0.12,
        cost_bps_per_trade=3.5,
    )


class RegistrationTests(unittest.TestCase):
    def test_a_hypothesis_needs_a_prediction_and_a_falsification(self) -> None:
        for field in ("prediction", "falsification", "statement", "method"):
            with self.subTest(field=field):
                values = {
                    "hypothesis_id": "H-002",
                    "statement": "statement",
                    "prediction": "prediction",
                    "falsification": "falsification",
                    "method": "method",
                    "market": "crypto",
                    "dataset_hash": "dataset-01",
                    "registered_at": NOW,
                }
                values[field] = "  "
                with self.assertRaises(ResearchError):
                    Hypothesis(**values)  # type: ignore[arg-type]

    def test_a_dataset_hash_is_required(self) -> None:
        with self.assertRaises(ResearchError):
            Hypothesis(
                hypothesis_id="H-003",
                statement="s",
                prediction="p",
                falsification="f",
                method="m",
                market="crypto",
                dataset_hash="short",
                registered_at=NOW,
            )

    def test_duplicate_ids_are_refused(self) -> None:
        book = HypothesisBook()
        book.register(hypothesis())
        with self.assertRaises(ResearchError):
            book.register(hypothesis())

    def test_an_unknown_hypothesis_raises(self) -> None:
        with self.assertRaises(ResearchError):
            HypothesisBook().get("H-999")


class EvidenceTests(unittest.TestCase):
    def test_probabilities_are_bounded(self) -> None:
        with self.assertRaises(ResearchError):
            Evidence(
                hypothesis_id="H-001",
                run_id="r",
                tested_at=NOW,
                period="p",
                dataset_hash="dataset-alpha",
                trials=1,
                out_of_sample=True,
                costs_included=True,
                trades=200,
                net_sharpe=1.0,
                deflated_sharpe_probability=1.5,
            )

    def test_a_duplicate_run_is_refused(self) -> None:
        book = HypothesisBook()
        book.register(hypothesis())
        log = ExperimentLog()
        log.record(evidence(), book=book)
        with self.assertRaises(ResearchError):
            log.record(evidence(), book=book)

    def test_evidence_for_an_unregistered_hypothesis_is_refused(self) -> None:
        with self.assertRaises(ResearchError):
            ExperimentLog().record(evidence(), book=HypothesisBook())


class DecisionTests(unittest.TestCase):
    def test_no_evidence_is_inconclusive(self) -> None:
        decision = evaluate(hypothesis(), [])
        self.assertEqual(decision.state, HypothesisState.INCONCLUSIVE)
        self.assertEqual(decision.reasons, ("NO_EVIDENCE",))
        self.assertFalse(decision.may_advance)

    def test_in_sample_only_is_not_usable(self) -> None:
        decision = evaluate(hypothesis(), [evidence(oos=False)])
        self.assertEqual(decision.state, HypothesisState.INCONCLUSIVE)
        self.assertIn("run-1:IN_SAMPLE_ONLY", decision.reasons)

    def test_missing_costs_is_not_usable(self) -> None:
        decision = evaluate(hypothesis(), [evidence(costs=False)])
        self.assertIn("run-1:COSTS_NOT_INCLUDED", decision.reasons)

    def test_undeclared_trials_and_thin_samples_are_not_usable(self) -> None:
        decision = evaluate(hypothesis(), [evidence(trials=0, trades=10)])
        self.assertIn("run-1:TRIALS_UNDECLARED", decision.reasons)
        self.assertIn("run-1:INSUFFICIENT_TRADES", decision.reasons)

    def test_a_negative_net_edge_is_rejected_even_with_a_pretty_gross_figure(self) -> None:
        decision = evaluate(
            hypothesis(),
            [evidence(net_sharpe=-0.2, gross_sharpe=1.8)],
        )
        self.assertEqual(decision.state, HypothesisState.REJECTED)
        self.assertIn("run-1:NET_EDGE_NON_POSITIVE", decision.reasons)

    def test_a_high_pbo_is_rejected_as_overfitting(self) -> None:
        decision = evaluate(hypothesis(), [evidence(pbo=0.71)])
        self.assertEqual(decision.state, HypothesisState.REJECTED)
        self.assertIn("run-1:OVERFIT_PBO", decision.reasons)

    def test_an_undeflated_result_is_rejected(self) -> None:
        decision = evaluate(hypothesis(), [evidence(dsr=0.61)])
        self.assertEqual(decision.state, HypothesisState.REJECTED)
        self.assertIn("run-1:NOT_DEFLATED", decision.reasons)

    def test_net_above_gross_is_a_calculation_error_and_is_rejected(self) -> None:
        decision = evaluate(hypothesis(), [evidence(net_sharpe=1.2, gross_sharpe=1.0)])
        self.assertEqual(decision.state, HypothesisState.REJECTED)
        self.assertIn("run-1:NET_EXCEEDS_GROSS", decision.reasons)

    def test_one_dataset_can_never_support_a_hypothesis(self) -> None:
        decision = evaluate(hypothesis(), [evidence("run-1"), evidence("run-2")])
        self.assertEqual(decision.state, HypothesisState.INCONCLUSIVE)
        self.assertEqual(decision.reasons, ("SINGLE_DATASET",))
        self.assertEqual(decision.independent_datasets, 1)

    def test_two_independent_datasets_support_it(self) -> None:
        decision = evaluate(hypothesis(), [evidence("run-1"), evidence("run-2", dataset="dataset-beta-02")])
        self.assertEqual(decision.state, HypothesisState.SUPPORTED)
        self.assertTrue(decision.may_advance)
        self.assertEqual(decision.independent_datasets, 2)

    def test_a_report_contains_the_hypothesis_evidence_and_decision(self) -> None:
        book = HypothesisBook()
        book.register(hypothesis())
        log = ExperimentLog()
        log.record(evidence("run-1"), book=book)
        log.record(evidence("run-2", dataset="dataset-beta-02"), book=book)
        report = full_report(book, log, "H-001", now=NOW)
        self.assertEqual(report["decision"]["state"], "supported")
        self.assertEqual(len(report["evidence"]), 2)
        self.assertIn("promotion still requires", str(report["decision"]["note"]))


if __name__ == "__main__":
    unittest.main()
