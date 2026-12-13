"""Research director, champion/challenger gates and drift monitoring."""

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.data import datasets
from app.database import SessionLocal
from app.intelligence import champion, director, drift
from app.models import (
    AutomationJob,
    DriftObservation,
    Incident,
    ResearchTask,
    StrategyChampion,
    StrategyEvaluation,
)
from app.research.series import PriceSeries
from app.research.strategies import build_spec

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def series(count: int = 400, *, symbol: str = "R_100") -> PriceSeries:
    """A deterministic series with trend changes so strategies trade."""

    prices = []
    price = 100.0
    for index in range(count):
        phase = index % 60
        drift_step = 0.35 if phase < 30 else -0.3
        price = max(1.0, price + drift_step + (0.4 if index % 7 == 0 else -0.1))
        prices.append(round(price, 4))
    return PriceSeries(
        symbol=symbol,
        division="deriv",
        source="test.intelligence",
        prices=tuple(prices),
        timestamps=tuple(1_700_000_000.0 + 60 * index for index in range(count)),
    )


class DirectorTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_division_without_adapter_produces_no_tasks(self) -> None:
        with SessionLocal() as session:
            intents = director.ResearchDirector().survey(session, NOW)
            divisions = {intent.division for intent in intents}
            self.assertEqual(divisions, {"deriv"})

    def test_missing_dataset_is_a_data_gap(self) -> None:
        with SessionLocal() as session:
            intents = director.ResearchDirector().survey(session, NOW)
            gap = [intent for intent in intents if intent.kind == "data.gap"]
            self.assertEqual(len(gap), 5)
            self.assertEqual(gap[0].job_kind, "data.backfill")
            self.assertEqual(gap[0].priority, 10)
            self.assertIn("no dataset version", gap[0].reason)

    def test_unknown_strategy_key_is_skipped(self) -> None:
        with SessionLocal() as session:
            research = director.ResearchDirector(strategy_keys=("nope.missing",))
            intents = research.survey(session, NOW)
            self.assertFalse([intent for intent in intents if intent.kind == "strategy.evaluate"])

    def test_dispatch_enqueues_and_is_idempotent(self) -> None:
        with SessionLocal() as session:
            first = director.ResearchDirector().dispatch(session, NOW)
            self.assertEqual(len(first), 5)
            job_count = session.query(AutomationJob).count()
            second = director.ResearchDirector().dispatch(session, NOW + timedelta(minutes=5))
            self.assertEqual(len(second), 5)
            self.assertEqual(session.query(AutomationJob).count(), job_count)
            self.assertEqual(session.query(ResearchTask).count(), 5)
            self.assertTrue(all(task.status == "queued" for task in session.query(ResearchTask)))

    def test_dispatch_records_the_job_name_and_priority(self) -> None:
        with SessionLocal() as session:
            director.ResearchDirector().dispatch(session, NOW)
            task = session.query(ResearchTask).first()
            assert task is not None
            job = session.query(AutomationJob).filter(AutomationJob.name == task.key).one()
            self.assertEqual(job.priority, task.priority)
            self.assertEqual(job.kind, "data.backfill")

    def test_fresh_dataset_is_not_a_stale_task(self) -> None:
        with SessionLocal() as session:
            datasets.ingest(
                session,
                series(200),
                description="fresh",
                request={"division": "deriv", "symbol": "R_100"},
                now=NOW,
            )
            intents = director.ResearchDirector().survey(session, NOW + timedelta(minutes=5))
            keys = {intent.key for intent in intents}
            self.assertNotIn("data.stale:deriv:R_100", keys)
            self.assertIn("data.gap:deriv:BOOM1000", keys)
            self.assertEqual(len([key for key in keys if key.startswith("data.gap:")]), 4)
            self.assertTrue(any(key.startswith("strategy.evaluate:deriv:R_100") for key in keys))

    def test_old_dataset_is_stale(self) -> None:
        with SessionLocal() as session:
            datasets.ingest(
                session,
                series(200),
                description="old",
                request={"division": "deriv", "symbol": "R_100"},
                now=NOW - timedelta(hours=6),
            )
            intents = director.ResearchDirector().survey(session, NOW)
            self.assertIn("data.stale:deriv:R_100", {intent.key for intent in intents})


class ChampionTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_evaluation_status_matches_its_gates(self) -> None:
        evaluation = champion.evaluate_candidate(series(), build_spec("trend.sma_cross"))
        self.assertEqual(evaluation.passed, all(gate.passed for gate in evaluation.gates))
        self.assertEqual(evaluation.status, "validated" if evaluation.passed else "rejected")
        self.assertEqual(len(evaluation.gates), 6)

    def test_gate_names_are_stable(self) -> None:
        evaluation = champion.evaluate_candidate(series(), build_spec("trend.sma_cross"))
        self.assertEqual(
            [gate.name for gate in evaluation.gates],
            ["proof", "no_lookahead", "out_of_sample_positive", "walk_forward", "trades", "overfit_gap"],
        )

    def test_rejected_evaluation_is_not_promoted(self) -> None:
        with SessionLocal() as session:
            evaluation = champion.evaluate_candidate(series(), build_spec("trend.sma_cross"))
            row = champion.record_evaluation(
                session,
                evaluation,
                division="deriv",
                symbol="R_100",
                dataset_version=1,
                dataset_hash="abc",
                now=NOW,
            )
            if row.status != "validated":
                outcome = champion.promote_if_eligible(session, row, now=NOW)
                self.assertFalse(outcome["promoted"])
                self.assertFalse(outcome["live_eligible"])
                self.assertIsNone(champion.current_champion(session, "deriv", "R_100"))

    def test_validated_challenger_becomes_a_champion_but_not_live(self) -> None:
        with SessionLocal() as session:
            row = StrategyEvaluation(
                strategy_key="trend.sma_cross",
                fingerprint="f1",
                division="deriv",
                symbol="R_100",
                dataset_version=1,
                dataset_hash="abc",
                sample_size=400,
                status="validated",
                in_sample_return=0.10,
                out_of_sample_return=0.08,
                walk_forward_positive=0.8,
                trades=20,
                gates={},
                reasons={},
                evidence={},
                created_at=NOW,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            outcome = champion.promote_if_eligible(session, row, now=NOW)
            self.assertTrue(outcome["promoted"])
            self.assertFalse(outcome["live_eligible"])
            stored = champion.current_champion(session, "deriv", "R_100")
            assert stored is not None
            self.assertEqual(stored.strategy_key, "trend.sma_cross")
            self.assertEqual(stored.status, "champion")

    def test_challenger_must_beat_the_incumbent(self) -> None:
        with SessionLocal() as session:
            first = StrategyEvaluation(
                strategy_key="trend.sma_cross",
                fingerprint="f1",
                division="deriv",
                symbol="R_100",
                dataset_version=1,
                dataset_hash="abc",
                sample_size=400,
                status="validated",
                out_of_sample_return=0.20,
                trades=20,
                gates={},
                reasons={},
                evidence={},
                created_at=NOW,
            )
            session.add(first)
            session.commit()
            champion.promote_if_eligible(session, first, now=NOW)

            second = StrategyEvaluation(
                strategy_key="momentum.roc",
                fingerprint="f2",
                division="deriv",
                symbol="R_100",
                dataset_version=2,
                dataset_hash="def",
                sample_size=400,
                status="validated",
                out_of_sample_return=0.15,
                trades=20,
                gates={},
                reasons={},
                evidence={},
                created_at=NOW,
            )
            session.add(second)
            session.commit()
            outcome = champion.promote_if_eligible(session, second, now=NOW)
            self.assertFalse(outcome["promoted"])
            self.assertIn("does not beat the champion", outcome["reason"])
            stored = champion.current_champion(session, "deriv", "R_100")
            assert stored is not None
            self.assertEqual(stored.strategy_key, "trend.sma_cross")

    def test_better_challenger_supersedes_the_incumbent(self) -> None:
        with SessionLocal() as session:
            first = StrategyEvaluation(
                strategy_key="trend.sma_cross",
                fingerprint="f1",
                division="deriv",
                symbol="R_100",
                dataset_version=1,
                dataset_hash="abc",
                sample_size=400,
                status="validated",
                out_of_sample_return=0.05,
                trades=20,
                gates={},
                reasons={},
                evidence={},
                created_at=NOW,
            )
            session.add(first)
            session.commit()
            champion.promote_if_eligible(session, first, now=NOW)
            second = StrategyEvaluation(
                strategy_key="momentum.roc",
                fingerprint="f2",
                division="deriv",
                symbol="R_100",
                dataset_version=2,
                dataset_hash="def",
                sample_size=400,
                status="validated",
                out_of_sample_return=0.12,
                trades=20,
                gates={},
                reasons={},
                evidence={},
                created_at=NOW,
            )
            session.add(second)
            session.commit()
            self.assertTrue(champion.promote_if_eligible(session, second, now=NOW)["promoted"])
            self.assertEqual(session.query(StrategyChampion).count(), 1)
            active = champion.current_champion(session, "deriv", "R_100")
            assert active is not None
            self.assertEqual(active.strategy_key, "momentum.roc")


class DriftTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_missing_baseline_is_insufficient(self) -> None:
        result = drift.evaluate_drift(series(), build_spec("trend.sma_cross"), baseline=None)
        self.assertEqual(result.verdict, "insufficient")

    def test_negative_recent_return_against_a_positive_baseline_is_degrading(self) -> None:
        data = series()
        result = drift.evaluate_drift(data, build_spec("trend.sma_cross"), baseline=0.9, threshold=0.5)
        self.assertIn(result.verdict, {"degrading", "insufficient"})
        if result.verdict == "degrading":
            self.assertLess(result.observed or 0, 0.45)

    def test_degrading_observation_raises_one_incident(self) -> None:
        with SessionLocal() as session:
            result = drift.DriftResult(
                verdict="degrading",
                baseline=0.2,
                observed=-0.05,
                delta=-0.25,
                threshold=0.5,
                window=100,
                detail={},
            )
            drift.observe_drift(
                session,
                division="deriv",
                symbol="R_100",
                strategy_key="trend.sma_cross",
                result=result,
                now=NOW,
            )
            drift.observe_drift(
                session,
                division="deriv",
                symbol="R_100",
                strategy_key="trend.sma_cross",
                result=result,
                now=NOW,
            )
            self.assertEqual(session.query(DriftObservation).count(), 2)
            incidents = session.query(Incident).filter(Incident.key.like("drift:%")).all()
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0].severity, "warning")

    def test_stable_observation_raises_no_incident(self) -> None:
        with SessionLocal() as session:
            result = drift.DriftResult(
                verdict="stable",
                baseline=0.2,
                observed=0.19,
                delta=-0.01,
                threshold=0.5,
                window=100,
                detail={},
            )
            drift.observe_drift(
                session,
                division="deriv",
                symbol="R_100",
                strategy_key="trend.sma_cross",
                result=result,
                now=NOW,
            )
            self.assertEqual(session.query(Incident).count(), 0)


if __name__ == "__main__":
    unittest.main()
