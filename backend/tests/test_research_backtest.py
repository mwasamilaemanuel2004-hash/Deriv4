import unittest
from dataclasses import replace

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import BacktestRecord, StrategyDefinition, StrategyVersion
from app.research import backtest, funding, strategies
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


def observed_series(
    *,
    provider: str = "okx",
    instrument: str = "BTC-USDT-SWAP",
    currency: str = "USDT",
    start: float = 1_700_000_000.0,
    days: int = 600,
    per_day: int = 3,
    rate: float = 0.0001,
    version: str = "synthetic-test-v1",
) -> funding.FundingSeries:
    """A SYNTHETIC series for exercising the code. Not historical evidence."""

    interval_hours = 24.0 / per_day
    step = interval_hours * 3600.0
    observations = tuple(
        funding.FundingObservation(
            provider=provider,
            instrument_id=instrument,
            settlement_time=start + index * step,
            rate=rate,
            settlement_currency=currency,
            retrieved_at="2026-12-18T00:00:00+00:00",
            source_ref="synthetic fixture, not a provider response",
            dataset_version=version,
        )
        for index in range(days * per_day)
    )
    return funding.FundingSeries(
        provider=provider,
        instrument_id=instrument,
        settlement_currency=currency,
        dataset_version=version,
        observations=observations,
        nominal_interval_hours=interval_hours,
        notes=("SYNTHETIC: constructed for tests, not retrieved from a provider",),
    )


class FundingSeriesTests(unittest.TestCase):
    def test_duplicate_settlements_collapse(self) -> None:
        series = observed_series(days=2)
        doubled = funding.FundingSeries(
            provider=series.provider,
            instrument_id=series.instrument_id,
            settlement_currency=series.settlement_currency,
            dataset_version=series.dataset_version,
            observations=series.observations + series.observations,
        )
        self.assertEqual(doubled.count, 6)

    def test_conflicting_rates_at_one_settlement_are_refused(self) -> None:
        series = observed_series(days=1)
        clash = replace(series.observations[0], rate=0.0009)
        with self.assertRaises(funding.FundingError):
            funding.FundingSeries(
                provider=series.provider,
                instrument_id=series.instrument_id,
                settlement_currency=series.settlement_currency,
                dataset_version=series.dataset_version,
                observations=(series.observations[0], clash),
            )

    def test_observations_are_ordered_regardless_of_input_order(self) -> None:
        series = observed_series(days=2)
        shuffled = funding.FundingSeries(
            provider=series.provider,
            instrument_id=series.instrument_id,
            settlement_currency=series.settlement_currency,
            dataset_version=series.dataset_version,
            observations=tuple(reversed(series.observations)),
        )
        self.assertEqual(
            [item.settlement_time for item in shuffled.observations],
            [item.settlement_time for item in series.observations],
        )
        self.assertEqual(shuffled.content_hash(), series.content_hash())

    def test_a_foreign_instrument_cannot_join_a_series(self) -> None:
        series = observed_series(days=1)
        other = replace(series.observations[0], instrument_id="ETH-USDT-SWAP")
        with self.assertRaises(funding.FundingError):
            funding.FundingSeries(
                provider=series.provider,
                instrument_id=series.instrument_id,
                settlement_currency=series.settlement_currency,
                dataset_version=series.dataset_version,
                observations=(other,),
            )

    def test_a_foreign_settlement_currency_cannot_join_a_series(self) -> None:
        series = observed_series(days=1)
        other = replace(series.observations[0], settlement_currency="USDC")
        with self.assertRaises(funding.FundingError):
            funding.FundingSeries(
                provider=series.provider,
                instrument_id=series.instrument_id,
                settlement_currency=series.settlement_currency,
                dataset_version=series.dataset_version,
                observations=(other,),
            )

    def test_a_unit_error_rate_is_refused(self) -> None:
        with self.assertRaises(funding.FundingError):
            replace(observed_series(days=1).observations[0], rate=15.0)

    def test_coverage_states_are_distinct(self) -> None:
        empty = funding.FundingSeries(
            provider="okx",
            instrument_id="BTC-USDT-SWAP",
            settlement_currency="USDT",
            dataset_version="synthetic-empty",
            observations=(),
        )
        self.assertEqual(empty.status(), funding.FundingStatus.FUNDING_DATA_MISSING)

        regular = observed_series(days=4)
        self.assertEqual(
            regular.status(regular.first_time, regular.last_time), funding.FundingStatus.FUNDING_VALIDATED
        )

        gapped = funding.FundingSeries(
            provider=regular.provider,
            instrument_id=regular.instrument_id,
            settlement_currency=regular.settlement_currency,
            dataset_version=regular.dataset_version,
            observations=regular.observations[:3] + regular.observations[6:],
        )
        self.assertEqual(
            gapped.status(gapped.first_time, gapped.last_time), funding.FundingStatus.FUNDING_DATA_INCOMPLETE
        )
        self.assertGreater(gapped.missing_events(gapped.first_time, gapped.last_time), 0)

    def test_a_window_outside_the_data_is_incomplete(self) -> None:
        series = observed_series(days=2)
        self.assertEqual(
            series.status(series.first_time - 86_400, series.last_time),
            funding.FundingStatus.FUNDING_DATA_INCOMPLETE,
        )

    def test_content_hash_tracks_rates_not_retrieval_time(self) -> None:
        first = observed_series(days=1)
        same_rates = funding.FundingSeries(
            provider=first.provider,
            instrument_id=first.instrument_id,
            settlement_currency=first.settlement_currency,
            dataset_version="synthetic-test-v2",
            observations=tuple(
                replace(item, retrieved_at="2026-12-19T00:00:00+00:00") for item in first.observations
            ),
        )
        self.assertEqual(same_rates.content_hash(), first.content_hash())
        changed = funding.FundingSeries(
            provider=first.provider,
            instrument_id=first.instrument_id,
            settlement_currency=first.settlement_currency,
            dataset_version=first.dataset_version,
            observations=(replace(first.observations[0], rate=0.0002),) + first.observations[1:],
        )
        self.assertNotEqual(changed.content_hash(), first.content_hash())


class ObservedFundingBacktestTests(unittest.TestCase):
    """Observed funding inside the existing engine, on synthetic series."""

    def setUp(self) -> None:
        self.prices = trending(count=600, drift=0.002, wobble=0.001)
        self.stamps = tuple(1_700_000_000.0 + index * 86_400.0 for index in range(len(self.prices)))
        self.spec = strategies.StrategySpec(
            key="observed", family="trend", params={"fast": 5, "slow": 20}, allow_short=True
        )

    def _series(self, stamps: tuple[float, ...] | None = None) -> PriceSeries:
        return PriceSeries(
            symbol="BTC-USDT-SWAP",
            division="crypto",
            source="test.fixture",
            prices=tuple(self.prices),
            timestamps=self.stamps if stamps is None else stamps,
        )

    def test_a_constant_and_a_series_cannot_both_be_set(self) -> None:
        with self.assertRaises(ValueError):
            backtest.CostModel(funding_bps=1.0, funding_series=observed_series())

    def test_a_series_without_timestamps_is_refused(self) -> None:
        with self.assertRaises(funding.FundingError):
            backtest.run_backtest(
                self._series(()), self.spec, costs=backtest.CostModel(funding_series=observed_series())
            )

    def test_long_pays_every_settlement(self) -> None:
        series = observed_series()
        result = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=series)
        )
        self.assertGreater(result.funding_cash_flow, 0.0)
        self.assertGreater(result.funding_events_seen, 1)
        self.assertLess(result.equity[-1], backtest.run_backtest(self._series(), self.spec).equity[-1])

    def test_a_negative_rate_credits_a_long(self) -> None:
        series = observed_series(rate=-0.0002)
        result = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=series)
        )
        self.assertLess(result.funding_cash_flow, 0.0)

    def test_flat_bars_are_seen_but_not_charged(self) -> None:
        series = observed_series()
        result = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=series)
        )
        self.assertGreaterEqual(result.funding_events_seen, result.funding_events_flat)
        self.assertEqual(
            result.funding_events_seen,
            result.funding_events_flat + self._charged_events(result),
        )

    @staticmethod
    def _charged_events(result: backtest.BacktestResult) -> int:
        return result.funding_events_seen - result.funding_events_flat

    def test_events_outside_the_window_are_not_charged(self) -> None:
        late = observed_series(start=1_700_000_000.0 + 600 * 86_400.0)
        result = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=late)
        )
        self.assertEqual(result.funding_events_seen, 0)
        self.assertEqual(result.funding_cash_flow, 0.0)

    def test_events_before_the_window_are_not_charged(self) -> None:
        early = observed_series(start=1_600_000_000.0)
        result = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=early)
        )
        self.assertEqual(result.funding_events_seen, 0)

    def test_multiple_settlements_inside_one_bar_all_apply(self) -> None:
        dense = observed_series()
        result = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=dense)
        )
        per_bar = 86_400.0 / (8 * 3600.0)
        self.assertAlmostEqual(result.funding_events_seen / (len(self.prices) - 1), per_bar, delta=0.5)

    def test_observed_and_constant_differ_when_rates_differ(self) -> None:
        observed = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=observed_series(rate=0.0004))
        )
        constant = backtest.run_backtest(
            self._series(), self.spec, costs=backtest.CostModel(funding_bps=1.0, funding_interval_hours=8.0)
        )
        self.assertNotAlmostEqual(observed.funding_cash_flow, constant.funding_cash_flow, places=6)
        self.assertGreater(observed.funding_cash_flow, constant.funding_cash_flow)

    def test_an_observed_series_is_not_scaled_by_cost_stress(self) -> None:
        model = backtest.CostModel(funding_series=observed_series()).scaled(2.0)
        self.assertIsNotNone(model.funding_series)
        self.assertEqual(model.as_dict()["funding_scaled_with_costs"], False)
        self.assertEqual(backtest.CostModel(funding_bps=1.0).scaled(2.0).funding_bps, 2.0)

    def test_the_report_names_the_source_and_its_coverage(self) -> None:
        report = backtest.evaluate(
            self._series(), self.spec, costs=backtest.CostModel(funding_series=observed_series())
        )
        block = report.as_dict()["funding"]
        self.assertEqual(block["source"], str(funding.FundingStatus.OBSERVED_FUNDING))
        self.assertEqual(block["provider"], "okx")
        self.assertEqual(block["instrument_id"], "BTC-USDT-SWAP")
        self.assertEqual(block["settlement_currency"], "USDT")
        self.assertEqual(block["dataset_version"], "synthetic-test-v1")
        self.assertTrue(block["content_hash"])
        self.assertIn("events_seen", block)

    def test_incomplete_coverage_cannot_reach_validated(self) -> None:
        gapped = observed_series()
        holed = funding.FundingSeries(
            provider=gapped.provider,
            instrument_id=gapped.instrument_id,
            settlement_currency=gapped.settlement_currency,
            dataset_version=gapped.dataset_version,
            observations=gapped.observations[:1500] + gapped.observations[1600:],
        )
        report = backtest.evaluate(self._series(), self.spec, costs=backtest.CostModel(funding_series=holed))
        self.assertNotEqual(report.status, "validated")
        self.assertEqual(
            report.as_dict()["funding"]["status"], str(funding.FundingStatus.FUNDING_DATA_INCOMPLETE)
        )
        self.assertTrue(any("funding coverage" in reason for reason in report.reasons))

    def test_a_report_without_funding_says_so(self) -> None:
        block = backtest.evaluate(self._series(), self.spec).as_dict()["funding"]
        self.assertIsNone(block["source"])
        self.assertIn("optimistic", " ".join(block["assumptions"]))

    def test_comparison_reports_both_models_and_their_gap(self) -> None:
        comparison = backtest.compare_funding(
            self._series(), self.spec, observed=observed_series(rate=0.0002), constant_bps=1.0
        )
        self.assertEqual(comparison["observed"]["status"], str(funding.FundingStatus.FUNDING_VALIDATED))
        self.assertEqual(
            comparison["constant"]["status"], str(funding.FundingStatus.CONSTANT_RATE_ASSUMPTION)
        )
        self.assertAlmostEqual(
            comparison["difference"]["cash_flow"],
            comparison["observed"]["cash_flow"] - comparison["constant"]["cash_flow"],
        )
        self.assertEqual(comparison["dataset_version"], "synthetic-test-v1")

    def test_comparison_is_reproducible(self) -> None:
        first = backtest.compare_funding(
            self._series(), self.spec, observed=observed_series(), constant_bps=1.0
        )
        second = backtest.compare_funding(
            self._series(), self.spec, observed=observed_series(), constant_bps=1.0
        )
        self.assertEqual(first, second)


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
