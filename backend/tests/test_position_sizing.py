import unittest
from decimal import Decimal

from app.markets.sizing import (
    CfdSpec,
    CryptoSpec,
    DerivSpec,
    ForexSpec,
    FuturesSpec,
    RiskBudgetError,
    SizingError,
    atr_stop_distance,
    cfd_position_size,
    correlated_risk,
    crypto_position_size,
    deriv_stake_size,
    floor_to_step,
    forex_position_size,
    futures_position_size,
    margin_required,
    notional_exposure,
    portfolio_exposure,
    risk_budget,
    risk_of_ruin,
    volatility_adjusted_quantity,
)

D = Decimal


class RiskBudgetTests(unittest.TestCase):
    def test_budget_is_equity_times_fraction(self) -> None:
        self.assertEqual(risk_budget(D("10000"), D("0.01")), D("100.00"))

    def test_fraction_must_be_a_fraction_not_a_percentage(self) -> None:
        with self.assertRaises(SizingError):
            risk_budget(D("10000"), D("2"))  # 2% written as 2 instead of 0.02
        with self.assertRaises(SizingError):
            risk_budget(D("10000"), D("0"))

    def test_negative_equity_is_rejected(self) -> None:
        with self.assertRaises(SizingError):
            risk_budget(D("-1"), D("0.01"))

    def test_floor_to_step_never_rounds_up(self) -> None:
        self.assertEqual(floor_to_step(D("0.333333333"), D("0.01")), D("0.33"))
        self.assertEqual(floor_to_step(D("0.000000019"), D("0.00000001")), D("0.00000001"))
        with self.assertRaises(SizingError):
            floor_to_step(D("1"), D("0"))


class ForexSizingTests(unittest.TestCase):
    def spec(self, **overrides: object) -> ForexSpec:
        base = {
            "symbol": "EURUSD",
            "contract_size": D("100000"),
            "pip_size": D("0.0001"),
            "min_lot": D("0.01"),
            "max_lot": D("100"),
            "lot_step": D("0.01"),
            "leverage": D("30"),
        }
        base.update(overrides)
        return ForexSpec(**base)  # type: ignore[arg-type]

    def test_pip_value_of_one_standard_lot_is_ten_dollars(self) -> None:
        self.assertEqual(self.spec().pip_value(), D("10.0000"))

    def test_half_a_lot_for_a_twenty_pip_stop(self) -> None:
        # 10,000 * 1% = 100 risk; 20 pips * 10 USD = 200 per lot; 100/200 = 0.5.
        lots = forex_position_size(
            equity=D("10000"), risk_fraction=D("0.01"), stop_pips=D("20"), spec=self.spec()
        )
        self.assertEqual(lots, D("0.50"))

    def test_size_rounds_down_to_the_lot_step(self) -> None:
        # 100 / (30 * 10) = 0.3333... -> 0.33 with a 0.01 step.
        lots = forex_position_size(
            equity=D("10000"), risk_fraction=D("0.01"), stop_pips=D("30"), spec=self.spec()
        )
        self.assertEqual(lots, D("0.33"))
        self.assertLessEqual(lots * D("30") * D("10"), D("100"))

    def test_quote_currency_conversion_scales_the_pip_value(self) -> None:
        lots = forex_position_size(
            equity=D("10000"),
            risk_fraction=D("0.01"),
            stop_pips=D("20"),
            spec=self.spec(),
            quote_to_account_rate=D("0.5"),
        )
        self.assertEqual(lots, D("1.00"))

    def test_below_the_minimum_lot_is_rejected_not_inflated(self) -> None:
        with self.assertRaises(RiskBudgetError):
            forex_position_size(
                equity=D("100"),
                risk_fraction=D("0.01"),  # budget 1.00 buys 0.005 lots, below 0.01
                stop_pips=D("20"),
                spec=self.spec(),
            )

    def test_margin_must_cover_the_position(self) -> None:
        # 100 lots = 10,000,000 notional; at 30:1 that is 333,333 of margin.
        with self.assertRaises(RiskBudgetError):
            forex_position_size(
                equity=D("5000"),
                risk_fraction=D("1"),
                stop_pips=D("1"),
                spec=self.spec(max_lot=D("100")),
            )

    def test_max_lot_caps_the_size(self) -> None:
        lots = forex_position_size(
            equity=D("10000000"),
            risk_fraction=D("1"),
            stop_pips=D("1"),
            spec=self.spec(max_lot=D("5"), leverage=D("500")),
        )
        self.assertEqual(lots, D("5.00"))


class CfdSizingTests(unittest.TestCase):
    spec = CfdSpec(
        symbol="US500",
        tick_size=D("0.1"),
        tick_value=D("0.1"),
        min_quantity=D("0.1"),
        quantity_step=D("0.1"),
        leverage=D("20"),
    )

    def test_two_units_for_a_fifty_tick_stop(self) -> None:
        # 100 risk / (50 ticks * 0.1) = 20 units -> step 0.1 keeps 20.0.
        quantity = cfd_position_size(
            equity=D("10000"), risk_fraction=D("0.01"), stop_ticks=D("50"), spec=self.spec
        )
        self.assertEqual(quantity, D("20.0"))

    def test_rounds_down(self) -> None:
        quantity = cfd_position_size(
            equity=D("10000"), risk_fraction=D("0.01"), stop_ticks=D("33"), spec=self.spec
        )
        self.assertEqual(quantity, D("30.3"))
        self.assertLessEqual(quantity * D("33") * D("0.1"), D("100"))

    def test_below_minimum_is_rejected(self) -> None:
        with self.assertRaises(RiskBudgetError):
            cfd_position_size(equity=D("1"), risk_fraction=D("0.01"), stop_ticks=D("5000"), spec=self.spec)


class CryptoSizingTests(unittest.TestCase):
    linear = CryptoSpec(
        symbol="BTC-USD",
        quantity_step=D("0.00000001"),
        min_quantity=D("0.00000001"),
        min_notional=D("1"),
    )

    def test_linear_spot_size(self) -> None:
        # 100 risk / (30000 - 29700) = 0.3333... BTC.
        quantity = crypto_position_size(
            equity=D("10000"),
            risk_fraction=D("0.01"),
            entry=D("30000"),
            stop=D("29700"),
            spec=self.linear,
        )
        self.assertEqual(quantity, D("0.33333333"))
        self.assertLessEqual(quantity * D("300"), D("100"))

    def test_short_side_uses_the_same_distance(self) -> None:
        quantity = crypto_position_size(
            equity=D("10000"),
            risk_fraction=D("0.01"),
            entry=D("30000"),
            stop=D("30300"),
            spec=self.linear,
        )
        self.assertEqual(quantity, D("0.33333333"))

    def test_minimum_notional_is_enforced(self) -> None:
        with self.assertRaises(RiskBudgetError):
            crypto_position_size(
                equity=D("10000"),
                risk_fraction=D("0.000001"),  # budget 0.01 -> notional below 1
                entry=D("30000"),
                stop=D("29700"),
                spec=self.linear,
            )

    def test_inverse_contract_loss_is_measured_in_the_quote_currency(self) -> None:
        # One 100-USD contract bought at 30,000 is worth 99 USD at 29,700: 1 USD loss.
        # A 100 USD budget therefore buys 100 contracts.
        spec = CryptoSpec(
            symbol="BTCUSD-inverse",
            quantity_step=D("1"),
            min_quantity=D("1"),
            min_notional=D("0"),
            contract_multiplier=D("100"),
            inverse=True,
        )
        quantity = crypto_position_size(
            equity=D("10000"), risk_fraction=D("0.01"), entry=D("30000"), stop=D("29700"), spec=spec
        )
        per_contract = D("100") * (1 - D("29700") / D("30000"))
        self.assertEqual(quantity, D("100"))
        self.assertLessEqual(quantity * per_contract, D("100"))

    def test_equal_entry_and_stop_is_rejected(self) -> None:
        with self.assertRaises(SizingError):
            crypto_position_size(
                equity=D("10000"),
                risk_fraction=D("0.01"),
                entry=D("30000"),
                stop=D("30000"),
                spec=self.linear,
            )


class FuturesSizingTests(unittest.TestCase):
    spec = FuturesSpec(
        symbol="ES",
        multiplier=D("50"),
        tick_size=D("0.25"),
        tick_value=D("12.50"),
        initial_margin=D("12000"),
        maintenance_margin=D("11000"),
    )

    def test_whole_contracts(self) -> None:
        # 500 risk / (10 ticks * 12.50) = 4 contracts.
        contracts = futures_position_size(
            equity=D("50000"), risk_fraction=D("0.01"), stop_ticks=D("10"), spec=self.spec
        )
        self.assertEqual(contracts, 4)

    def test_never_rounds_up(self) -> None:
        contracts = futures_position_size(
            equity=D("50000"), risk_fraction=D("0.01"), stop_ticks=D("13"), spec=self.spec
        )
        self.assertEqual(contracts, 3)  # 500 / 162.5 = 3.07

    def test_budget_below_one_contract_is_rejected(self) -> None:
        with self.assertRaises(RiskBudgetError):
            futures_position_size(
                equity=D("500"), risk_fraction=D("0.01"), stop_ticks=D("40"), spec=self.spec
            )

    def test_initial_margin_must_cover_the_contracts(self) -> None:
        with self.assertRaises(RiskBudgetError):
            futures_position_size(equity=D("20000"), risk_fraction=D("1"), stop_ticks=D("1"), spec=self.spec)


class DerivSizingTests(unittest.TestCase):
    spec = DerivSpec(symbol="R_100", min_stake=D("0.35"), max_stake=D("5000"), stake_step=D("0.01"))

    def test_stake_is_the_risk_budget(self) -> None:
        self.assertEqual(
            deriv_stake_size(equity=D("1000"), risk_fraction=D("0.02"), spec=self.spec), D("20.00")
        )

    def test_stake_below_the_provider_minimum_is_rejected(self) -> None:
        with self.assertRaises(RiskBudgetError):
            deriv_stake_size(equity=D("10"), risk_fraction=D("0.01"), spec=self.spec)

    def test_stake_is_capped(self) -> None:
        self.assertEqual(
            deriv_stake_size(equity=D("1000000"), risk_fraction=D("1"), spec=self.spec), D("5000")
        )


class RiskMeasureTests(unittest.TestCase):
    def test_notional_and_margin(self) -> None:
        self.assertEqual(notional_exposure(D("2"), D("100")), D("200"))
        self.assertEqual(margin_required(D("200"), D("20")), D("10"))
        with self.assertRaises(SizingError):
            margin_required(D("200"), D("0"))

    def test_atr_stop_distance(self) -> None:
        self.assertEqual(atr_stop_distance(D("2"), D("1.5")), D("3.0"))

    def test_volatility_adjusted_quantity(self) -> None:
        # Budget 100, ATR 2 x 1.5 = 3 -> 33.33 units -> step 0.01 -> 33.33.
        quantity = volatility_adjusted_quantity(
            equity=D("10000"),
            risk_fraction=D("0.01"),
            atr=D("2"),
            multiple=D("1.5"),
            quantity_step=D("0.01"),
        )
        self.assertEqual(quantity, D("33.33"))

    def test_portfolio_exposure_gross_and_net(self) -> None:
        gross, net = portfolio_exposure([(D("2"), D("100")), (D("-1"), D("100"))])
        self.assertEqual(gross, D("300"))
        self.assertEqual(net, D("100"))

    def test_correlated_risk(self) -> None:
        legs = [(D("1"), D("100")), (D("1"), D("100"))]
        self.assertEqual(correlated_risk(legs, D("1")), D("200"))
        self.assertEqual(correlated_risk(legs, D("0")), D("20000").sqrt())
        self.assertEqual(correlated_risk(legs, D("-1")), D("0"))
        with self.assertRaises(SizingError):
            correlated_risk(legs, D("2"))

    def test_risk_of_ruin_without_an_edge_is_certain(self) -> None:
        self.assertEqual(risk_of_ruin(D("0.5"), D("1"), D("0.02")), D("1"))

    def test_risk_of_ruin_falls_as_risk_per_trade_falls(self) -> None:
        small = risk_of_ruin(D("0.55"), D("1.5"), D("0.01"))
        large = risk_of_ruin(D("0.55"), D("1.5"), D("0.05"))
        self.assertLess(small, large)
        self.assertLess(large, D("1"))
        self.assertGreater(small, D("0"))

    def test_risk_of_ruin_validates_inputs(self) -> None:
        with self.assertRaises(SizingError):
            risk_of_ruin(D("1"), D("1"), D("0.01"))
        with self.assertRaises(SizingError):
            risk_of_ruin(D("0.5"), D("0"), D("0.01"))


if __name__ == "__main__":
    unittest.main()
