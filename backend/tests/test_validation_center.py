import asyncio
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import support  # noqa: F401  (must be imported before app modules)

from app.config import settings
from app.data import datasets
from app.database import SessionLocal
from app.enums import DatasetStatus
from app.markets.readiness import readiness_summary
from app.models import Dataset, DatasetVersion, Order, QuantumBenchmark, ValidationRun
from app.research.series import PriceSeries
from app.validation import risk_scenarios, security_checks
from app.validation.replay import MAX_REPLAY_BARS, ReplayConfig, ReplaySession, verify_no_lookahead
from app.research import strategies
from app.workers import runtime
from app.workers.handlers import (
    DataBackfillHandler,
    DatasetValidationHandler,
    OperationsReportHandler,
    QuantumScalingHandler,
    ReplayHandler,
    RiskScenarioHandler,
    SecurityCheckHandler,
    default_registry,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def series(count: int = 300, symbol: str = "R_100", drift: float = 0.001) -> PriceSeries:
    prices = [1000.0]
    for index in range(1, count):
        prices.append(prices[-1] * (1.0 + drift + 0.002 * (1 if index % 2 else -1)))
    return PriceSeries(
        symbol=symbol,
        division="deriv",
        source="test.handlers",
        prices=tuple(prices),
        timestamps=tuple(float(1_700_000_000 + 60 * index) for index in range(count)),
    )


def job(name: str = "job", kind: str = "data.backfill", payload: dict | None = None):
    with SessionLocal() as session:
        return runtime.enqueue(session, name=name, kind=kind, payload=payload, now=NOW)


class DatasetTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_ingest_creates_version_one_with_lineage(self) -> None:
        with SessionLocal() as session:
            row, created = datasets.ingest(session, series(), request={"count": 300}, now=NOW)
            self.assertTrue(created)
            self.assertEqual(row.version, 1)
            self.assertEqual(row.status, DatasetStatus.VERIFIED.value)
            self.assertEqual(row.bar_count, 300)
            self.assertEqual(row.lineage["request"]["count"], 300)
            self.assertEqual(row.lineage["source"], "test.handlers")
            self.assertEqual(session.query(Dataset).count(), 1)

    def test_identical_content_does_not_create_a_new_version(self) -> None:
        with SessionLocal() as session:
            first, _ = datasets.ingest(session, series(), now=NOW)
            second, created = datasets.ingest(session, series(), now=NOW)
        self.assertFalse(created)
        self.assertEqual(first.id, second.id)
        self.assertEqual(first.version, second.version)

    def test_changed_content_creates_a_new_version(self) -> None:
        with SessionLocal() as session:
            first, _ = datasets.ingest(session, series(), now=NOW)
            second, created = datasets.ingest(
                session, series(drift=0.002), parent_version_id=first.id, now=NOW
            )
        self.assertTrue(created)
        self.assertEqual(second.version, 2)
        self.assertEqual(second.lineage["parent_version_id"], first.id)
        self.assertNotEqual(first.content_hash, second.content_hash)

    def test_duplicate_timestamps_are_removed_and_counted(self) -> None:
        # PriceSeries itself rejects duplicates; validate_series must still
        # catch them when an adapter hands over raw rows.
        base = series(50)

        class RawRows:
            symbol = base.symbol
            division = base.division
            source = base.source
            prices = base.prices + (base.prices[-1],)
            timestamps = base.timestamps + (base.timestamps[-1],)

            def __len__(self) -> int:
                return len(self.prices)

        duplicated = RawRows()
        report = datasets.validate_series(duplicated)
        self.assertEqual(report.duplicates, 1)
        self.assertFalse(report.passed)
        cleaned = datasets.normalise(duplicated)  # type: ignore[arg-type]
        self.assertEqual(len(cleaned), 50)

    def test_gap_detection_flags_a_missing_window(self) -> None:
        base = series(60)
        stamps = list(base.timestamps)
        stamps = stamps[:30] + [stamp + 86_400 for stamp in stamps[30:]]
        gapped = PriceSeries(base.symbol, base.division, base.source, base.prices, tuple(stamps))
        report = datasets.validate_series(gapped)
        self.assertEqual(report.gaps, 1)
        self.assertFalse(report.passed)

    def test_non_positive_prices_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PriceSeries("R_100", "deriv", "test", (1000.0, 0.0, 1001.0), (1.0, 2.0, 3.0))

    def test_oversized_history_is_rejected(self) -> None:
        with self.assertRaises(datasets.DatasetRejected):
            datasets.validate_series(series(datasets.MAX_STORED_BARS + 1))

    def test_version_series_roundtrip(self) -> None:
        with SessionLocal() as session:
            row, _ = datasets.ingest(session, series(120), now=NOW)
            restored = datasets.version_series(row)
        self.assertEqual(restored.symbol, "R_100")
        self.assertEqual(len(restored), 120)
        self.assertEqual(restored.prices[0], 1000.0)

    def test_staleness_and_readiness_use_stored_data(self) -> None:
        with SessionLocal() as session:
            datasets.ingest(session, series(), now=NOW)
            fresh = readiness_summary(session, now=NOW + timedelta(minutes=5))
            stale = readiness_summary(session, now=NOW + timedelta(hours=6))
            old = datasets.stale_datasets(session, NOW + timedelta(hours=6), 7200)
        deriv_fresh = next(row for row in fresh["divisions"] if row["division"] == "deriv")
        deriv_stale = next(row for row in stale["divisions"] if row["division"] == "deriv")
        self.assertEqual(deriv_fresh["status"], "verified")
        self.assertEqual(deriv_fresh["data_state"], "verified")
        self.assertEqual(deriv_stale["status"], "stale")
        self.assertEqual(len(old), 1)

    def test_divisions_without_adapters_are_reported_as_such(self) -> None:
        with SessionLocal() as session:
            summary = readiness_summary(session, now=NOW)
        forex = next(row for row in summary["divisions"] if row["division"] == "forex")
        self.assertEqual(forex["status"], "no_adapter")
        self.assertEqual(forex["adapter_state"], "unavailable")
        self.assertFalse(forex["execution_available"])
        self.assertEqual(len(summary["divisions"]), 7)

    def test_freshness_gate_refuses_missing_measurements(self) -> None:
        gate = datasets.freshness_gate(None, cadence_minutes=60)
        self.assertFalse(gate.usable)
        self.assertIn("no dataset version", gate.reason)


class ReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = series(240)

    def test_replay_is_deterministic(self) -> None:
        spec = strategies.build_spec("trend.sma_cross")
        first = ReplaySession(self.data, spec, dataset_hash="hash").run()
        second = ReplaySession(self.data, spec, dataset_hash="hash").run()
        self.assertEqual(first.decision_digest, second.decision_digest)
        self.assertEqual(first.ending_equity, second.ending_equity)
        self.assertEqual(first.dataset_hash, "hash")
        self.assertEqual(len(first.steps), 240)

    def test_different_bars_produce_a_different_digest(self) -> None:
        spec = strategies.build_spec("trend.sma_cross")
        first = ReplaySession(self.data, spec).run()
        choppy = series(240, drift=0.0)
        second = ReplaySession(choppy, spec).run()
        self.assertNotEqual(first.decision_digest, second.decision_digest)

    def test_no_lookahead_is_provable(self) -> None:
        for key in ("trend.sma_cross", "momentum.lookback"):
            self.assertTrue(verify_no_lookahead(self.data, strategies.build_spec(key), index=150))

    def test_resume_from_checkpoint_continues_the_same_run(self) -> None:
        spec = strategies.build_spec("trend.sma_cross")
        full = ReplaySession(self.data, spec).run()
        session = ReplaySession(self.data, spec, config=ReplayConfig(checkpoint_every=50))
        partial = session.run(max_steps=100)
        self.assertEqual(partial.steps[-1].index, 99)
        self.assertIn(49, partial.checkpoints)
        rest = session.run()
        self.assertEqual(rest.ending_equity, full.ending_equity)
        self.assertEqual(rest.decision_digest, full.decision_digest)

    def test_costs_reduce_equity_on_a_position_change(self) -> None:
        from app.research.backtest import CostModel

        spec = strategies.build_spec("trend.sma_cross")
        free = ReplaySession(self.data, spec, costs=CostModel(fee_bps=0, spread_bps=0, slippage_bps=0)).run()
        costly = ReplaySession(
            self.data, spec, costs=CostModel(fee_bps=50, spread_bps=50, slippage_bps=50)
        ).run()
        self.assertLess(costly.ending_equity, free.ending_equity)

    def test_invalid_configuration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ReplayConfig(start_index=-1)
        with self.assertRaises(ValueError):
            ReplayConfig(checkpoint_every=0)

    def test_replay_refuses_an_unbounded_window(self) -> None:
        spec = strategies.build_spec("trend.sma_cross")
        oversized = series(MAX_REPLAY_BARS + 1)
        with self.assertRaises(ValueError):
            ReplaySession(oversized, spec)


class RiskScenarioTests(unittest.TestCase):
    def test_suite_runs_and_has_no_failures(self) -> None:
        results = risk_scenarios.run_risk_scenarios()
        failed = [result.as_dict() for result in results if result.status == "failed"]
        self.assertEqual(failed, [])
        self.assertGreaterEqual(len(results), 20)

    def test_summary_counts_exercised_scenarios(self) -> None:
        summary = risk_scenarios.summarise(risk_scenarios.run_risk_scenarios())
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["blocked"], 0)
        self.assertEqual(summary["unverified"], 0)
        self.assertEqual(summary["exercised"], summary["total"])
        self.assertEqual(summary["blockers"], [])

    def test_execution_scenarios_run_against_the_gateway_simulator(self) -> None:
        results = {result.scenario_id: result for result in risk_scenarios.run_risk_scenarios()}
        for scenario_id in ("RS-12", "RS-13", "RS-14", "RS-15"):
            self.assertEqual(results[scenario_id].status, "passed", results[scenario_id].actual)
        self.assertEqual(results["RS-12"].evidence["venue_capability"], "simulation_only")
        self.assertEqual(results["RS-12"].evidence["fills"], 0)
        self.assertTrue(results["RS-13"].evidence["replayed"])
        self.assertEqual(results["RS-13"].evidence["orders"], 1)
        self.assertEqual(results["RS-14"].evidence["refreshed_state"], "acknowledged")
        self.assertEqual(results["RS-15"].evidence["fills"], 1)
        self.assertLess(
            Decimal(results["RS-15"].evidence["filled_quantity"]),
            Decimal(results["RS-15"].evidence["intent_quantity"]),
        )

    def test_execution_scenarios_do_not_write_to_the_caller_database(self) -> None:
        def order_count() -> int:
            with SessionLocal() as db:
                return int(db.query(Order).count())

        before = order_count()
        risk_scenarios.run_risk_scenarios()
        self.assertEqual(order_count(), before)


class SecurityCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._live_was = settings.live_trading_enabled
        settings.__dict__["live_trading_enabled"] = False

    def tearDown(self) -> None:
        settings.__dict__["live_trading_enabled"] = self._live_was

    def test_no_check_fails(self) -> None:
        summary = security_checks.summarise(security_checks.run_security_checks())
        self.assertEqual(summary["failed"], 0, summary["findings"])
        self.assertGreater(summary["passed"], 0)

    def test_external_tool_checks_are_unverified(self) -> None:
        results = {check.check_id: check for check in security_checks.run_security_checks()}
        self.assertEqual(results["SEC-10"].status, "unverified")
        self.assertIn("pip-audit", results["SEC-10"].evidence)

    def test_live_trading_check_reflects_the_setting(self) -> None:
        check = security_checks.check_live_trading_disabled()
        self.assertEqual(check.status, "passed")
        self.assertIn("LIVE_TRADING_ENABLED=False", check.evidence)
        settings.__dict__["live_trading_enabled"] = True
        enabled = security_checks.check_live_trading_disabled()
        self.assertEqual(enabled.status, "failed")
        self.assertIn("LIVE_TRADING_ENABLED=True", enabled.evidence)


class HandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.registry = default_registry()

    def run_handler(self, handler, payload=None, name="job", kind=None):
        with SessionLocal() as session:
            row = runtime.enqueue(
                session, name=name, kind=kind or handler.kind, payload=payload or {}, now=NOW
            )
            return asyncio.run(handler.run(session, row, dict(payload or {})))

    def test_backfill_without_an_adapter_is_skipped(self) -> None:
        outcome = self.run_handler(
            DataBackfillHandler(), {"division": "forex", "symbol": "EURUSD"}, name="backfill-forex"
        )
        self.assertEqual(outcome.status, "skipped")
        self.assertIn("no market data adapter", str(outcome.detail["reason"]))
        with SessionLocal() as session:
            self.assertEqual(session.query(Dataset).count(), 0)

    def test_backfill_stores_a_version(self) -> None:
        class FakeSource:
            name = "test.backfill"

            async def fetch(self, request):
                return series(200, symbol=request.symbol)

        with patch("app.workers.handlers.source_for", return_value=FakeSource()):
            outcome = self.run_handler(
                DataBackfillHandler(), {"division": "deriv", "symbol": "R_100"}, name="backfill-deriv"
            )
        self.assertEqual(outcome.status, "succeeded")
        self.assertTrue(outcome.detail["created"])
        self.assertEqual(outcome.detail["bars"], 200)
        with SessionLocal() as session:
            self.assertEqual(session.query(DatasetVersion).count(), 1)

    def test_dataset_validation_records_quality(self) -> None:
        with SessionLocal() as session:
            datasets.ingest(session, series(200), now=NOW)
        outcome = self.run_handler(DatasetValidationHandler(), {"division": "deriv", "symbol": "R_100"})
        self.assertEqual(outcome.status, "succeeded")
        with SessionLocal() as session:
            row = session.query(DatasetVersion).one()
            self.assertTrue(row.quality["passed"])
            self.assertIn("jumps", row.quality)

    def test_replay_without_data_is_skipped(self) -> None:
        outcome = self.run_handler(ReplayHandler(), {"symbol": "R_100"}, name="replay-empty")
        self.assertEqual(outcome.status, "skipped")
        self.assertIn("ingest data first", str(outcome.detail["reason"]))

    def test_replay_records_a_validation_run(self) -> None:
        with SessionLocal() as session:
            datasets.ingest(session, series(240), now=NOW)
        outcome = self.run_handler(
            ReplayHandler(), {"symbol": "R_100", "strategy": "trend.sma_cross"}, name="replay-deriv"
        )
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(outcome.detail["status"], "passed")
        with SessionLocal() as session:
            run = session.query(ValidationRun).one()
            self.assertEqual(run.kind, "replay")
            self.assertTrue(run.results["deterministic"])
            self.assertTrue(run.results["no_lookahead"])
            self.assertEqual(run.triggered_by, "replay-deriv")

    def test_risk_handler_records_scenarios(self) -> None:
        outcome = self.run_handler(RiskScenarioHandler(), name="risk-run")
        self.assertEqual(outcome.status, "succeeded")
        with SessionLocal() as session:
            run = session.query(ValidationRun).one()
            self.assertEqual(run.kind, "risk_scenarios")
            self.assertEqual(run.status, "passed")
            self.assertGreater(len(run.results["scenarios"]), 20)

    def test_security_handler_records_checks(self) -> None:
        outcome = self.run_handler(SecurityCheckHandler(), name="security-run")
        self.assertEqual(outcome.status, "succeeded")
        with SessionLocal() as session:
            run = session.query(ValidationRun).one()
            self.assertEqual(run.kind, "security")
            self.assertGreater(len(run.results["checks"]), 0)

    def test_quantum_scaling_records_benchmarks(self) -> None:
        outcome = self.run_handler(
            QuantumScalingHandler(), {"sizes": [4, 6], "shots": 128}, name="quantum-scaling"
        )
        self.assertEqual(outcome.status, "succeeded")
        with SessionLocal() as session:
            rows = session.query(QuantumBenchmark).all()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(not row.is_hardware for row in rows))
            run = session.query(ValidationRun).one()
            self.assertEqual(run.kind, "quantum_scaling")
            self.assertFalse(run.evidence["hardware_available"])

    def test_operations_report_records_absent_worker(self) -> None:
        outcome = self.run_handler(OperationsReportHandler(), name="ops-report")
        self.assertEqual(outcome.status, "succeeded")
        with SessionLocal() as session:
            run = session.query(ValidationRun).one()
            self.assertEqual(run.results["worker"]["state"], "absent")
            self.assertIsInstance(run.results["divisions"], dict)
            self.assertGreater(len(run.results["divisions"]), 0)

    def test_registry_exposes_every_handler_kind(self) -> None:
        self.assertEqual(
            self.registry.kinds(),
            (
                "alerts.sweep",
                "backtest.campaign",
                "data.backfill",
                "data.validate",
                "execution.reconciliation",
                "intelligence.champion",
                "intelligence.director",
                "intelligence.drift",
                "news.retention",
                "ops.health",
                "ops.provider_check",
                "ops.report",
                "research.lab",
                "research.quantum_scaling",
                "validation.capability",
                "validation.replay",
                "validation.risk",
                "validation.security",
            ),
        )


if __name__ == "__main__":
    unittest.main()
