"""Weekly rest cycle: phases, classification and the shutdown assessment.

The tests pin the refusals: a long-term position is preserved, an unclassified
one is never closed, a closed venue reports MARKET_CLOSED, and a gate that
refuses produces NOT_PERMITTED rather than a claimed closure.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401 - must precede app imports

from app.enums import MarketDivision
from app.schedule import cycle
from app.schedule.plan import Action, PositionView, build, summarise
from app.schedule.policy import DEFAULT_POLICY, Horizon, WeeklyPolicy


def eat(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """A wall-clock EAT moment, expressed in UTC."""

    from datetime import timedelta

    return datetime(year, month, day, hour, minute, tzinfo=UTC) - timedelta(hours=3)


def allow(_position: PositionView) -> tuple[bool, str]:
    return True, "permitted"


def refuse(_position: PositionView) -> tuple[bool, str]:
    return False, "the execution gate refuses a live close: live trading is disabled"


class PhaseTests(unittest.TestCase):
    #: 2026-12-18 is a Friday, 2026-12-19 a Saturday.
    def test_friday_before_eighteen_is_trading(self) -> None:
        self.assertIs(cycle.phase_at(eat(2026, 12, 18, 17, 59), DEFAULT_POLICY).phase, cycle.Phase.TRADING)

    def test_friday_at_eighteen_is_rest(self) -> None:
        self.assertIs(cycle.phase_at(eat(2026, 12, 18, 18, 0), DEFAULT_POLICY).phase, cycle.Phase.REST)

    def test_saturday_morning_is_still_rest(self) -> None:
        self.assertIs(cycle.phase_at(eat(2026, 12, 19, 9, 0), DEFAULT_POLICY).phase, cycle.Phase.REST)

    def test_saturday_at_eighteen_resumes_trading(self) -> None:
        self.assertIs(cycle.phase_at(eat(2026, 12, 19, 18, 0), DEFAULT_POLICY).phase, cycle.Phase.TRADING)

    def test_the_next_transition_is_the_restart_during_rest(self) -> None:
        position = cycle.phase_at(eat(2026, 12, 18, 20, 0), DEFAULT_POLICY)
        self.assertIs(position.next_phase, cycle.Phase.RESTART)
        self.assertGreater(position.seconds_until_transition, 0)

    def test_short_term_entries_are_refused_during_rest(self) -> None:
        self.assertFalse(cycle.is_short_term_entry_allowed(eat(2026, 12, 18, 18, 30), DEFAULT_POLICY))
        self.assertTrue(cycle.is_short_term_entry_allowed(eat(2026, 12, 18, 12, 0), DEFAULT_POLICY))

    def test_a_different_policy_moves_the_window(self) -> None:
        policy = WeeklyPolicy(shutdown_weekday=2, shutdown_time=__import__("datetime").time(10, 0))
        self.assertIs(cycle.phase_at(eat(2026, 12, 16, 11, 0), policy).phase, cycle.Phase.REST)


class PlanTests(unittest.TestCase):
    NOW = eat(2026, 12, 18, 18, 5)  # Friday 18:05 EAT

    def _position(
        self, horizon: Horizon, division: MarketDivision = MarketDivision.CRYPTO, **kwargs: object
    ) -> PositionView:
        return PositionView(
            position_id=int(kwargs.get("position_id", 1)),
            symbol=str(kwargs.get("symbol", "BTCUSDT")),
            division=division,
            horizon=horizon,
            quantity=Decimal("1"),
            unrealized_pnl=kwargs.get("unrealized_pnl", Decimal("0")),  # type: ignore[arg-type]
        )

    def test_a_permitted_short_term_position_is_only_ready(self) -> None:
        rows = build([self._position(Horizon.SHORT_TERM)], now=self.NOW, policy=DEFAULT_POLICY, permit=allow)
        self.assertIs(rows[0].action, Action.CLOSE_READY)
        self.assertIn("nothing was submitted", rows[0].detail)

    def test_a_refused_close_is_not_permitted_not_closed(self) -> None:
        rows = build([self._position(Horizon.SHORT_TERM)], now=self.NOW, policy=DEFAULT_POLICY, permit=refuse)
        self.assertIs(rows[0].action, Action.NOT_PERMITTED)
        self.assertIn("live trading is disabled", rows[0].detail)

    def test_a_long_term_position_is_preserved(self) -> None:
        rows = build([self._position(Horizon.LONG_TERM)], now=self.NOW, policy=DEFAULT_POLICY, permit=allow)
        self.assertIs(rows[0].action, Action.PRESERVED)
        self.assertIn("preserved_by_policy", rows[0].flags)

    def test_a_long_term_position_in_loss_is_flagged(self) -> None:
        rows = build(
            [self._position(Horizon.LONG_TERM, unrealized_pnl=Decimal("-5"))],
            now=self.NOW,
            policy=DEFAULT_POLICY,
            permit=allow,
        )
        self.assertIn("open_loss_over_the_weekend", rows[0].flags)

    def test_an_unclassified_position_is_never_closed(self) -> None:
        rows = build(
            [self._position(Horizon.UNCLASSIFIED)], now=self.NOW, policy=DEFAULT_POLICY, permit=allow
        )
        self.assertIs(rows[0].action, Action.NEEDS_CLASSIFICATION)

    def test_a_closed_venue_reports_market_closed(self) -> None:
        # US stocks at 18:05 EAT on a Friday are closed (session ends 21:00 UTC = 00:00 EAT).
        rows = build(
            [self._position(Horizon.SHORT_TERM, division=MarketDivision.STOCKS)],
            now=datetime(2026, 12, 18, 22, 0, tzinfo=UTC),
            policy=DEFAULT_POLICY,
            permit=allow,
        )
        self.assertIs(rows[0].action, Action.MARKET_CLOSED)

    def test_an_already_closed_position_is_left_alone(self) -> None:
        position = PositionView(
            position_id=9,
            symbol="BTCUSDT",
            division=MarketDivision.CRYPTO,
            horizon=Horizon.SHORT_TERM,
            quantity=Decimal("1"),
            closed=True,
        )
        rows = build([position], now=self.NOW, policy=DEFAULT_POLICY, permit=allow)
        self.assertIs(rows[0].action, Action.ALREADY_CLOSED)

    def test_the_policy_can_keep_short_term_positions(self) -> None:
        policy = WeeklyPolicy(close_short_term=False)
        rows = build([self._position(Horizon.SHORT_TERM)], now=self.NOW, policy=policy, permit=allow)
        self.assertIs(rows[0].action, Action.PRESERVED)

    def test_the_summary_counts_each_action(self) -> None:
        rows = build(
            [
                self._position(Horizon.SHORT_TERM, position_id=1),
                self._position(Horizon.LONG_TERM, position_id=2),
                self._position(Horizon.UNCLASSIFIED, position_id=3),
            ],
            now=self.NOW,
            policy=DEFAULT_POLICY,
            permit=refuse,
        )
        counts = summarise(rows)
        self.assertEqual(counts["not_permitted"], 1)
        self.assertEqual(counts["preserved"], 1)
        self.assertEqual(counts["needs_classification"], 1)


if __name__ == "__main__":
    unittest.main()
