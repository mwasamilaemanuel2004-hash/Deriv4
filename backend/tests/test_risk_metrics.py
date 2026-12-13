import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.enums import RiskVerdict
from app.orchestration import risk_metrics
from app.orchestration.risk_guardian import (
    RiskConfigurationError,
    RiskContext,
    RiskGuardian,
    RiskLimits,
)


def returns(count: int = 100) -> tuple[float, ...]:
    return tuple(0.002 if index % 4 else -0.01 for index in range(count))


class RiskMeasurementTests(unittest.TestCase):
    def test_historical_var_is_the_observed_quantile(self) -> None:
        sample = tuple(-0.01 * index for index in range(1, 21))
        var = risk_metrics.historical_var(sample, 0.95)
        self.assertIsNotNone(var)
        self.assertGreater(float(var), 0.0)
        self.assertAlmostEqual(float(var), 0.19, places=9)

    def test_cvar_is_never_smaller_than_var(self) -> None:
        sample = returns(200) + (-0.05, -0.08, -0.12)
        var = risk_metrics.historical_var(sample)
        cvar = risk_metrics.historical_cvar(sample)
        self.assertIsNotNone(var)
        self.assertIsNotNone(cvar)
        self.assertGreaterEqual(float(cvar), float(var))

    def test_parametric_var_uses_the_normal_assumption(self) -> None:
        value = risk_metrics.parametric_var(returns(200))
        self.assertIsNotNone(value)
        self.assertGreater(float(value), 0.0)

    def test_short_samples_return_none(self) -> None:
        self.assertIsNone(risk_metrics.historical_var((0.01, -0.01)))
        self.assertIsNone(risk_metrics.parametric_var(()))
        self.assertIsNone(risk_metrics.max_drawdown_pct((1000.0,)))

    def test_drawdown_is_a_percentage_of_the_peak(self) -> None:
        self.assertAlmostEqual(float(risk_metrics.max_drawdown_pct((100.0, 120.0, 90.0, 130.0)) or 0.0), 25.0)

    def test_concentration_index(self) -> None:
        self.assertAlmostEqual(float(risk_metrics.concentration_hhi((1, 1, 1, 1)) or 0.0), 0.25)
        self.assertAlmostEqual(float(risk_metrics.concentration_hhi((5, 0, 0)) or 0.0), 1.0)
        self.assertIsNone(risk_metrics.concentration_hhi(()))

    def test_correlation_of_identical_and_inverted_series(self) -> None:
        left = (1.0, 2.0, 3.0, 4.0, 5.0)
        self.assertAlmostEqual(float(risk_metrics.correlation(left, left) or 0.0), 1.0)
        inverted = tuple(-value for value in left)
        self.assertAlmostEqual(float(risk_metrics.correlation(left, inverted) or 0.0), -1.0)
        self.assertIsNone(risk_metrics.correlation(left, (1.0, 2.0)))

    def test_slippage_and_failure_rate(self) -> None:
        self.assertAlmostEqual(float(risk_metrics.slippage_bps(((100.0, 100.1),)) or 0.0), 10.0, places=6)
        self.assertIsNone(risk_metrics.slippage_bps(()))
        self.assertAlmostEqual(
            float(risk_metrics.execution_failure_rate(("filled", "rejected", "filled", "failed")) or 0.0),
            0.5,
        )

    def test_measure_reports_notes_when_data_is_thin(self) -> None:
        measurement = risk_metrics.measure(returns=(0.01, -0.01))
        self.assertIsNone(measurement.var_95)
        self.assertTrue(measurement.notes)
        self.assertEqual(measurement.sample_size, 2)


class GuardianExtensionTests(unittest.TestCase):
    def base_context(self, **overrides: object) -> RiskContext:
        values: dict[str, object] = {
            "equity": Decimal("10000"),
            "daily_pnl": Decimal("0"),
            "weekly_pnl": Decimal("0"),
            "drawdown_pct": Decimal("0"),
            "consecutive_losses": 0,
            "gross_exposure": Decimal("0"),
            "correlated_exposure": Decimal("0"),
            "proposed_size": Decimal("100"),
            "market_open": True,
        }
        values.update(overrides)
        return RiskContext(**values)  # type: ignore[arg-type]

    def test_defaults_add_no_new_breaches(self) -> None:
        decision = RiskGuardian().evaluate(self.base_context())
        self.assertIs(decision.verdict, RiskVerdict.ALLOW)

    def test_weekly_loss_limit_blocks(self) -> None:
        guardian = RiskGuardian(RiskLimits(weekly_loss_limit=Decimal("500")))
        decision = guardian.evaluate(self.base_context(weekly_pnl=Decimal("-600")))
        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertIn("weekly_loss_limit", {breach.code for breach in decision.breaches})

    def test_var_limit_blocks_only_when_measured(self) -> None:
        guardian = RiskGuardian(RiskLimits(max_var_pct=Decimal("2")))
        no_measurement = guardian.evaluate(self.base_context())
        self.assertIs(no_measurement.verdict, RiskVerdict.ALLOW)
        breached = guardian.evaluate(self.base_context(var_pct=Decimal("3.5")))
        self.assertIs(breached.verdict, RiskVerdict.BLOCK)

    def test_concentration_limit_blocks(self) -> None:
        guardian = RiskGuardian(RiskLimits(max_concentration_hhi=Decimal("0.4")))
        decision = guardian.evaluate(self.base_context(concentration_hhi=Decimal("0.8")))
        self.assertIs(decision.verdict, RiskVerdict.BLOCK)

    def test_execution_failure_rate_blocks(self) -> None:
        guardian = RiskGuardian(RiskLimits(max_execution_failure_rate=Decimal("0.2")))
        decision = guardian.evaluate(self.base_context(execution_failure_rate=Decimal("0.5")))
        self.assertIs(decision.verdict, RiskVerdict.BLOCK)

    def test_configuration_is_validated(self) -> None:
        with self.assertRaises(RiskConfigurationError):
            RiskGuardian(RiskLimits(weekly_loss_limit=Decimal("0")))
        with self.assertRaises(RiskConfigurationError):
            RiskGuardian(RiskLimits(max_execution_failure_rate=Decimal("1.5")))


if __name__ == "__main__":
    unittest.main()
