import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import BacktestRecord, StrategyDefinition, StrategyVersion
from app.research import backtest, strategies
from app.research.series import MIN_BARS, PriceSeries, SeriesError


def series_from(prices: list[float], *, source: str = "test.fixture") -> PriceSeries:
    return PriceSeries(symbol="R_100", division="deriv", source=source, prices=tuple(prices))


def trending(count: int = 400, drift: float = 0.0015, wobble: float = 0.004) -> list[float]:
    prices = [1000.0]
    for index in range(1, count):
        move = drift + wobble * (1.0 if index % 3 else -1.0)
        prices.append(prices[-1] * (1.0 + move))
    return prices


def choppy(count: int = 200, start: float = 1000.0) -> list[float]:
    prices = [start]
    for index in range(1, count):
        prices.append(prices[-1] * (1.0 + (0.02 if index % 2 else -0.02)))
    return prices


class FundingCostTests(unittest.TestCase):
    """Funding is a carry cost, and 'not modelled' is not the same as zero."""

    def setUp(self) -> None:
        self.prices = trending(count=600, drift=0.002, wobble=0.001)
        self.stamps = tuple(float(index * 86_400) for index in range(len(self.prices)))
        self.spec = strategies.StrategySpec(
            key="funding", family="trend", params={"fast": 5, "slow": 20}, allow_short=True
        )

    def _series(self, stamps: tuple[float, ...]) -> PriceSeries:
        return PriceSeries(
            symbol="BTCUSDT",
            division="crypto",
            source="test.fixture",
            prices=tuple(self.prices),
            timestamps=stamps,
        )

    def _equity(self, costs: backtest.CostModel, stamps: tuple[float, ...]) -> float:
        result = backtest.run_backtest(self._series(stamps), self.spec, costs=costs)
        return result.equity[-1]

    def test_unset_funding_is_reported_as_not_modelled(self) -> None:
        model = backtest.CostModel()
        self.assertFalse(model.funding_modelled)
        self.assertIsNone(model.as_dict()["funding_bps"])
        self.assertFalse(model.as_dict()["funding_modelled"])

    def test_explicit_zero_funding_is_modelled_not_missing(self) -> None:
        model = backtest.CostModel(funding_bps=0.0)
        self.assertTrue(model.funding_modelled)
        self.assertEqual(model.as_dict()["funding_bps"], 0.0)

    def test_long_pays_positive_funding(self) -> None:
        plain = self._equity(backtest.CostModel(), self.stamps)
        charged = self._equity(backtest.CostModel(funding_bps=1.0), self.stamps)
        self.assertLess(charged, plain)

    def test_short_receives_positive_funding(self) -> None:
        falling = [2000.0]
        for index in range(1, 600):
            falling.append(falling[-1] * (1.0 - (0.002 if index % 3 else 0.001)))
        stamps = tuple(float(index * 86_400) for index in range(len(falling)))
        short_series = PriceSeries(
            symbol="BTCUSDT",
            division="crypto",
            source="test.fixture",
            prices=tuple(falling),
            timestamps=stamps,
        )
        spec = strategies.StrategySpec(
            key="funding", family="trend", params={"fast": 5, "slow": 20}, allow_short=True
        )
        plain = backtest.run_backtest(short_series, spec, costs=backtest.CostModel()).equity[-1]
        credited = backtest.run_backtest(
            short_series, spec, costs=backtest.CostModel(funding_bps=1.0)
        ).equity[-1]
        self.assertGreater(credited, plain)

    def test_funding_scales_with_time_held(self) -> None:
        daily = self.stamps
        eight_hourly = tuple(stamp / 3.0 for stamp in self.stamps)
        plain = self._equity(backtest.CostModel(), daily)
        held_a_day = self._equity(backtest.CostModel(funding_bps=1.0), daily)
        held_eight_hours = self._equity(backtest.CostModel(funding_bps=1.0), eight_hourly)
        self.assertLess(held_a_day, held_eight_hours)
        self.assertLess(held_eight_hours, plain)

    def test_no_funding_without_timestamps(self) -> None:
        plain = self._equity(backtest.CostModel(), ())
        charged = self._equity(backtest.CostModel(funding_bps=1.0), ())
        self.assertEqual(plain, charged)

    def test_scaled_preserves_absence_and_scales_presence(self) -> None:
        self.assertIsNone(backtest.CostModel().scaled(2.0).funding_bps)
        self.assertEqual(backtest.CostModel(funding_bps=3.0).scaled(2.0).funding_bps, 6.0)

    def test_report_states_whether_funding_was_modelled(self) -> None:
        series = self._series(self.stamps)
        report = backtest.evaluate(series, self.spec, costs=backtest.CostModel(funding_bps=1.0))
        payload = report.as_dict()
        self.assertTrue(payload["costs"]["funding_modelled"])
        self.assertEqual(payload["costs"]["funding_bps"], 1.0)

        unmodelled = backtest.evaluate(series, self.spec, costs=backtest.CostModel()).as_dict()
        self.assertFalse(unmodelled["costs"]["funding_modelled"])


class SeriesTests(unittest.TestCase):
    def test_series_requires_enough_bars(self) -> None:
        with self.assertRaises(SeriesError):
            series_from([100.0] * (MIN_BARS - 1))

    def test_series_rejects_non_positive_prices(self) -> None:
        with self.assertRaises(SeriesError):
            series_from([100.0] * (MIN_BARS - 1) + [0.0])

    def test_timestamps_must_increase(self) -> None:
        with self.assertRaises(SeriesError):
            PriceSeries(
                symbol="R_100",
                division="deriv",
                source="test.fixture",
                prices=tuple([100.0] * MIN_BARS),
                timestamps=tuple([float(index) for index in reversed(range(MIN_BARS))]),
            )

    def test_split_keeps_both_halves_usable(self) -> None:
        series = series_from(trending(100))
        train, test = series.split(0.6)
        self.assertEqual(len(train) + len(test), 100)
        with self.assertRaises(SeriesError):
            series_from(trending(40)).split(0.5)


class StrategyTests(unittest.TestCase):
    def test_catalogue_is_deterministic(self) -> None:
        first = [(spec.key, spec.fingerprint()) for spec in strategies.catalogue()]
        second = [(spec.key, spec.fingerprint()) for spec in strategies.catalogue()]
        self.assertEqual(first, second)
        self.assertEqual(len({key for key, _ in first}), len(first))

    def test_unknown_strategy_and_family_are_rejected(self) -> None:
        with self.assertRaises(strategies.StrategyError):
            strategies.build_spec("does.not.exist")
        with self.assertRaises(strategies.StrategyError):
            strategies.StrategySpec(key="x", family="magic")

    def test_unknown_parameter_is_rejected(self) -> None:
        with self.assertRaises(strategies.StrategyError):
            strategies.StrategySpec(key="x", family="trend", params={"nonsense": 3}).resolved()

    def test_position_for_a_bar_never_uses_that_bar(self) -> None:
        prices = trending(120)
        baseline = strategies.positions_for(strategies.build_spec("momentum.lookback"), series_from(prices))
        spiked = list(prices)
        spiked[100] = spiked[100] * 1.5
        shifted = strategies.positions_for(strategies.build_spec("momentum.lookback"), series_from(spiked))
        self.assertEqual(baseline[:101], shifted[:101])
        self.assertNotEqual(baseline[101:], shifted[101:])

    def test_every_family_produces_valid_positions(self) -> None:
        series = series_from(trending(200))
        for spec in strategies.catalogue():
            positions = strategies.positions_for(spec, series)
            self.assertEqual(len(positions), len(series))
            self.assertTrue(set(positions) <= {-1, 0, 1}, spec.key)


class BacktestEngineTests(unittest.TestCase):
    def test_engine_is_deterministic(self) -> None:
        series = series_from(trending())
        spec = strategies.build_spec("trend.sma_cross")
        first = backtest.run_backtest(series, spec)
        second = backtest.run_backtest(series, spec)
        self.assertEqual(first.equity, second.equity)
        self.assertEqual(first.metrics, second.metrics)
        self.assertEqual(len(first.trades), len(second.trades))

    def test_equity_starts_at_the_declared_capital(self) -> None:
        result = backtest.run_backtest(
            series_from(trending()), strategies.build_spec("trend.sma_cross"), starting_equity=5000.0
        )
        self.assertEqual(result.equity[0], 5000.0)
        self.assertEqual(len(result.equity), len(result.positions))

    def test_costs_reduce_profit(self) -> None:
        series = series_from(trending())
        spec = strategies.build_spec("trend.sma_cross")
        free = backtest.run_backtest(series, spec, costs=backtest.CostModel(0, 0, 0))
        costly = backtest.run_backtest(
            series, spec, costs=backtest.CostModel(fee_bps=10, spread_bps=10, slippage_bps=10)
        )
        self.assertLess(costly.net_profit, free.net_profit)

    def test_trades_bracket_their_positions(self) -> None:
        result = backtest.run_backtest(series_from(trending()), strategies.build_spec("trend.sma_cross"))
        self.assertTrue(result.trades)
        for trade in result.trades:
            self.assertGreater(trade.exit_index, trade.entry_index)
            self.assertEqual(result.positions[trade.entry_index], trade.direction)

    def test_negative_starting_equity_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            backtest.run_backtest(
                series_from(trending()), strategies.build_spec("trend.sma_cross"), starting_equity=0.0
            )


class ProofCentreTests(unittest.TestCase):
    def test_short_series_is_insufficient_not_a_pass(self) -> None:
        report = backtest.evaluate(series_from(trending(40)), strategies.build_spec("trend.sma_cross"))
        self.assertEqual(report.status, "insufficient_data")
        self.assertTrue(report.reasons)

    def test_in_sample_profit_with_out_of_sample_loss_is_rejected(self) -> None:
        prices = trending(200) + choppy(200)
        report = backtest.evaluate(
            series_from(prices),
            strategies.build_spec("trend.sma_cross", {"fast": 5, "slow": 20}),
            costs=backtest.CostModel(fee_bps=5, spread_bps=10, slippage_bps=5),
            policy=backtest.ValidationPolicy(train_fraction=0.5, min_trades=3),
        )
        self.assertGreater(float(report.in_sample["net_profit"] or 0.0), 0.0)
        self.assertLessEqual(float(report.out_of_sample["net_profit"] or 0.0), 0.0)
        self.assertEqual(report.status, "rejected")

    def test_report_always_carries_the_full_battery(self) -> None:
        report = backtest.evaluate(series_from(trending()), strategies.build_spec("trend.sma_cross"))
        payload = report.as_dict()
        for section in ("in_sample", "out_of_sample", "walk_forward", "monte_carlo", "stress"):
            self.assertIn(section, payload)
        self.assertEqual(len(payload["walk_forward"]), 4)
        self.assertIn("ruin_probability", payload["monte_carlo"])
        self.assertIn("costs_x2", payload["stress"])
        self.assertTrue(payload["sensitivity"])

    def test_validated_requires_every_check_to_pass(self) -> None:
        report = backtest.evaluate(series_from(trending()), strategies.build_spec("trend.sma_cross"))
        self.assertEqual(report.status == "validated", not report.reasons)
        self.assertIn(report.status, {"validated", "tested", "rejected", "insufficient_data"})

    def test_persistence_reuses_strategy_and_appends_records(self) -> None:
        support.fresh_database()
        series = series_from(trending())
        report = backtest.evaluate(series, strategies.build_spec("trend.sma_cross"))
        with SessionLocal() as db:
            first = backtest.persist_report(db, report, timeframe="ticks")
            second = backtest.persist_report(db, report, timeframe="ticks")
            self.assertNotEqual(first.id, second.id)
            self.assertEqual(first.status, report.status)
            self.assertEqual(first.metrics["status"], report.status)
            definitions = db.query(StrategyDefinition).all()
            versions = db.query(StrategyVersion).all()
            records = db.query(BacktestRecord).all()
            self.assertEqual(len(definitions), 1)
            self.assertEqual(len(versions), 1)
            self.assertEqual(len(records), 2)
            self.assertIsNotNone(records[0].finished_at)


if __name__ == "__main__":
    unittest.main()
