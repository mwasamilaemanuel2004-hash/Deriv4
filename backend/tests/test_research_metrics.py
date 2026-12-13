import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.research.metrics import (
    Trade,
    compute_metrics,
    consistency,
    max_drawdown,
    risk_of_ruin,
    sharpe_ratio,
)


def trade(entry: int, exit_: int, pnl: float, direction: int = 1) -> Trade:
    return Trade(
        entry_index=entry,
        exit_index=exit_,
        entry_price=100.0,
        exit_price=100.0 + pnl,
        direction=direction,
        pnl=pnl,
    )


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.trades = (
            trade(0, 1, 100.0),
            trade(1, 2, -50.0),
            trade(2, 3, 200.0),
            trade(3, 4, -100.0),
        )
        self.equity = (1000.0, 1100.0, 1050.0, 1250.0, 1150.0)
        self.positions = (0, 1, 1, 0, -1)
        self.metrics = compute_metrics(
            self.trades,
            self.equity,
            self.positions,
            starting_equity=1000.0,
            ruin_runs=50,
        )

    def test_profit_side_is_computed_from_trades(self) -> None:
        self.assertEqual(self.metrics.total_trades, 4)
        self.assertAlmostEqual(self.metrics.gross_profit, 300.0)
        self.assertAlmostEqual(self.metrics.gross_loss, 150.0)
        self.assertAlmostEqual(float(self.metrics.profit_factor or 0.0), 2.0)
        self.assertAlmostEqual(self.metrics.net_profit, 150.0)
        self.assertAlmostEqual(float(self.metrics.win_rate or 0.0), 0.5)
        self.assertAlmostEqual(float(self.metrics.expectancy or 0.0), 37.5)
        self.assertAlmostEqual(float(self.metrics.avg_win or 0.0), 150.0)
        self.assertAlmostEqual(float(self.metrics.avg_loss or 0.0), -75.0)

    def test_drawdown_and_recovery_factor(self) -> None:
        absolute, percent = max_drawdown(self.equity)
        self.assertAlmostEqual(absolute, 100.0)
        self.assertAlmostEqual(percent, 8.0)
        self.assertAlmostEqual(float(self.metrics.recovery_factor or 0.0), 1.5)

    def test_exposure_and_frequency(self) -> None:
        self.assertAlmostEqual(self.metrics.exposure, 0.6)
        self.assertAlmostEqual(self.metrics.trade_frequency, 0.8)

    def test_ratios_are_absent_when_they_cannot_be_computed(self) -> None:
        flat = compute_metrics((), (1000.0, 1000.0, 1000.0), (0, 0, 0), starting_equity=1000.0)
        self.assertIsNone(flat.profit_factor)
        self.assertIsNone(flat.sharpe)
        self.assertIsNone(flat.sortino)
        self.assertIsNone(flat.win_rate)
        self.assertIsNone(flat.risk_of_ruin)

    def test_sharpe_is_none_without_variation(self) -> None:
        self.assertIsNone(sharpe_ratio((0.0, 0.0, 0.0), 252.0))
        self.assertIsNotNone(sharpe_ratio((0.01, -0.005, 0.02, -0.001), 252.0))

    def test_consistency_counts_positive_chunks(self) -> None:
        rising = tuple(100.0 + index for index in range(60))
        self.assertEqual(consistency(rising, chunk=10), 1.0)
        falling = tuple(200.0 - index for index in range(60))
        self.assertEqual(consistency(falling, chunk=10), 0.0)
        self.assertIsNone(consistency((100.0, 101.0), chunk=10))

    def test_risk_of_ruin_bounds(self) -> None:
        self.assertEqual(
            risk_of_ruin(
                (10.0, 10.0, 10.0),
                starting_equity=1000.0,
                ruin_threshold_pct=50.0,
                runs=20,
                seed=1,
            ),
            0.0,
        )
        self.assertEqual(
            risk_of_ruin(
                (-600.0,),
                starting_equity=1000.0,
                ruin_threshold_pct=50.0,
                runs=20,
                seed=1,
            ),
            1.0,
        )

    def test_metrics_are_deterministic(self) -> None:
        again = compute_metrics(
            self.trades,
            self.equity,
            self.positions,
            starting_equity=1000.0,
            ruin_runs=50,
        )
        self.assertEqual(self.metrics.as_dict(), again.as_dict())

    def test_trade_rejects_invalid_direction(self) -> None:
        with self.assertRaises(ValueError):
            trade(0, 1, 10.0, direction=0)


if __name__ == "__main__":
    unittest.main()
