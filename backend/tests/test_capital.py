"""Capital planning: tiers, sessions, feasibility, suitability, checklist.

The tests pin the arithmetic and the refusals. None of them assert a profit.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401 - must precede app imports

from app.capital import checklist, feasibility, sessions, suitability, tiers
from app.enums import MarketDivision
from app.orchestration.risk_guardian import RiskLimits


class TierTests(unittest.TestCase):
    def test_tiers_follow_the_stated_bounds(self) -> None:
        self.assertIs(tiers.classify(Decimal("1")), tiers.CapitalTier.MICRO)
        self.assertIs(tiers.classify(Decimal("10")), tiers.CapitalTier.MICRO)
        self.assertIs(tiers.classify(Decimal("10.01")), tiers.CapitalTier.SMALL)
        self.assertIs(tiers.classify(Decimal("50")), tiers.CapitalTier.SMALL)
        self.assertIs(tiers.classify(Decimal("100")), tiers.CapitalTier.DEVELOPING)
        self.assertIs(tiers.classify(Decimal("100.01")), tiers.CapitalTier.EXTENDED)
        self.assertIs(tiers.classify(Decimal("1000000")), tiers.CapitalTier.EXTENDED)

    def test_zero_capital_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            tiers.classify(Decimal("0"))

    def test_every_tier_has_a_profile_and_a_caution(self) -> None:
        for tier in tiers.CapitalTier:
            profile = tiers.profile_for(tier)
            self.assertTrue(profile.focus)
            self.assertTrue(profile.caution)


class SessionTests(unittest.TestCase):
    def test_forex_is_preferred_during_the_london_new_york_overlap(self) -> None:
        forex = next(item for item in sessions.MARKETS if item.division is MarketDivision.FOREX)
        wednesday_1300 = datetime(2026, 12, 16, 13, 0, tzinfo=UTC)
        self.assertIs(sessions.state_for(forex, wednesday_1300), sessions.SessionState.PREFERRED)

    def test_forex_is_closed_at_the_weekend(self) -> None:
        forex = next(item for item in sessions.MARKETS if item.division is MarketDivision.FOREX)
        saturday = datetime(2026, 12, 19, 13, 0, tzinfo=UTC)
        self.assertIs(sessions.state_for(forex, saturday), sessions.SessionState.CLOSED)

    def test_stocks_are_closed_before_the_us_open(self) -> None:
        stocks = next(item for item in sessions.MARKETS if item.division is MarketDivision.STOCKS)
        early = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
        self.assertIs(sessions.state_for(stocks, early), sessions.SessionState.CLOSED)

    def test_crypto_is_always_open_and_preferred_at_us_hours(self) -> None:
        crypto = next(item for item in sessions.MARKETS if item.division is MarketDivision.CRYPTO)
        self.assertIs(
            sessions.state_for(crypto, datetime(2026, 12, 16, 13, 0, tzinfo=UTC)),
            sessions.SessionState.PREFERRED,
        )
        self.assertIs(
            sessions.state_for(crypto, datetime(2026, 12, 16, 3, 0, tzinfo=UTC)),
            sessions.SessionState.ALWAYS_OPEN,
        )

    def test_synthetics_say_the_window_is_operator_discipline(self) -> None:
        deriv = next(item for item in sessions.MARKETS if item.division is MarketDivision.DERIV)
        self.assertIn("not a property of the instrument", deriv.note)

    def test_snapshot_covers_every_division_and_shows_eat(self) -> None:
        rows = sessions.snapshot(datetime(2026, 12, 16, 13, 0, tzinfo=UTC))
        self.assertEqual({row["division"] for row in rows}, {division.value for division in MarketDivision})
        for row in rows:
            self.assertTrue(row["preferred_windows_eat"])
            self.assertTrue(all("EAT" in window for window in row["preferred_windows_eat"]))


class FeasibilityTests(unittest.TestCase):
    def test_a_modest_target_is_feasible(self) -> None:
        plan = feasibility.plan(start=Decimal("100"), target=Decimal("105"), days=365)
        self.assertIs(plan.verdict, feasibility.Verdict.FEASIBLE)
        self.assertLess(plan.required_annual_rate, Decimal("0.1"))

    def test_doubling_in_a_month_is_refused(self) -> None:
        plan = feasibility.plan(start=Decimal("10"), target=Decimal("20"), days=30)
        self.assertIs(plan.verdict, feasibility.Verdict.NOT_FEASIBLE)
        self.assertTrue(any("unreachable without ruin risk" in reason for reason in plan.reasons))

    def test_a_target_below_the_start_is_invalid(self) -> None:
        plan = feasibility.plan(start=Decimal("100"), target=Decimal("90"), days=30)
        self.assertIs(plan.verdict, feasibility.Verdict.INVALID)

    def test_an_equal_target_needs_no_return(self) -> None:
        plan = feasibility.plan(start=Decimal("50"), target=Decimal("50"), days=10)
        self.assertIs(plan.verdict, feasibility.Verdict.FEASIBLE)
        self.assertEqual(plan.required_total_return, Decimal(0))

    def test_the_plan_never_promises_the_rate(self) -> None:
        plan = feasibility.plan(start=Decimal("100"), target=Decimal("150"), days=365)
        self.assertIn("not a forecast", plan.note)


class SuitabilityTests(unittest.TestCase):
    def test_a_minimum_stake_above_the_risk_budget_is_unsuitable(self) -> None:
        result = suitability.assess(
            equity=Decimal("5"),
            risk_fraction=Decimal("0.01"),
            costs=suitability.InstrumentCosts(symbol="R_100", min_stake=Decimal("0.35")),
        )
        self.assertFalse(result.suitable)
        self.assertIn("exceeds", " ".join(result.reasons))

    def test_a_cheap_trade_inside_the_budget_is_suitable(self) -> None:
        result = suitability.assess(
            equity=Decimal("100"),
            risk_fraction=Decimal("0.01"),
            costs=suitability.InstrumentCosts(symbol="R_100", min_stake=Decimal("0.35")),
        )
        self.assertTrue(result.suitable)

    def test_an_invalid_risk_fraction_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            suitability.assess(
                equity=Decimal("100"),
                risk_fraction=Decimal("0"),
                costs=suitability.InstrumentCosts(symbol="X", min_stake=Decimal("1")),
            )


class ChecklistTests(unittest.TestCase):
    NOW = datetime(2026, 12, 16, 13, 0, tzinfo=UTC)

    def _limits(self) -> RiskLimits:
        return RiskLimits(daily_loss_limit=Decimal("2"))

    def test_a_compliant_trade_passes_every_rule(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertTrue(result.ready)
        self.assertEqual(result.blocking, ())

    def test_risk_above_one_percent_blocks(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("5"),
                reward_amount=Decimal("10"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertIn("risk_per_trade", result.blocking)

    def test_a_reward_below_twice_the_risk_blocks(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("1.5"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertIn("reward_to_risk", result.blocking)

    def test_the_fourth_trade_of_the_day_blocks(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
                trades_today=3,
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertIn("trades_per_day", result.blocking)

    def test_a_hit_daily_limit_blocks(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
                daily_loss=Decimal("2"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertIn("daily_stop", result.blocking)

    def test_an_increased_stake_blocks(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
                stake=Decimal("2"),
                previous_stake=Decimal("1"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertIn("no_martingale", result.blocking)

    def test_a_flat_stake_passes(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
                stake=Decimal("1"),
                previous_stake=Decimal("1"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertTrue(result.ready)

    def test_trading_outside_the_preferred_window_blocks(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.STOCKS,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=datetime(2026, 12, 16, 2, 0, tzinfo=UTC),
        )
        self.assertIn("session", result.blocking)

    def test_a_missing_daily_limit_is_unknown_not_a_pass(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
            ),
            equity=Decimal("100"),
            limits=RiskLimits(daily_loss_limit=None),
            now=self.NOW,
        )
        daily = next(rule for rule in result.results if rule.rule == "daily_stop")
        self.assertIs(daily.verdict, checklist.RuleVerdict.UNKNOWN)

    def test_the_checklist_states_it_is_advisory(self) -> None:
        result = checklist.evaluate(
            checklist.ProposedTrade(
                division=MarketDivision.FOREX,
                risk_amount=Decimal("1"),
                reward_amount=Decimal("2"),
            ),
            equity=Decimal("100"),
            limits=self._limits(),
            now=self.NOW,
        )
        self.assertIn("Risk Guardian", str(result.as_dict()["note"]))


if __name__ == "__main__":
    unittest.main()
