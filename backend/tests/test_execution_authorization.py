"""EXE-02 and CIS-03: a failed screen cannot reach the venue, and risk scales with conditions.

The integration tests use the real gateway and the real simulator. The claim is not "the code
looks right"; it is that a refused authorisation leaves no order row and no venue submission.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import func, select

from app.capital.classes import classify
from app.capital.dynamic_risk import ConditionError, MarketCondition, budget_for
from app.database import SessionLocal
from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderType
from app.execution.adapters import default_simulated_venue
from app.execution.authorization import (
    AuthorizationRequest,
    AuthorizerConfig,
    OrderAuthorizer,
)
from app.execution.gateway import ExecutionGateway, GatewayError
from app.execution.micro import MicroRules
from app.models import Order, User, TradingAccount
from app.orchestration.risk_guardian import RiskContext, RiskGuardian, RiskLimits

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

CLEAN = MarketCondition(
    regime_quality=Decimal("1"),
    volatility_percentile=Decimal("0.5"),
    recent_drawdown_pct=Decimal("0"),
    data_age_seconds=0,
)


def rules() -> MicroRules:
    return MicroRules(
        venue="deriv",
        symbol="R_100",
        min_notional=Decimal("1"),
        min_quantity=Decimal("1"),
        quantity_step=Decimal("1"),
        fee_bps=Decimal("5"),
        spread_bps=Decimal("2"),
        slippage_bps=Decimal("1"),
        source="test",
    )


def config(**changes: object) -> AuthorizerConfig:
    base = AuthorizerConfig(
        rules=rules(),
        expected_edge_bps=Decimal("60"),
        tick_price=Decimal("0.01"),
        tick_size_ticks=10,
        max_notional_ticks=100_000_000_000,
        reference_price_ticks=10_000,
        collar_bps=50,
    )
    return base if not changes else AuthorizerConfig(**{**base.__dict__, **changes})  # type: ignore[arg-type]


def request(**changes: object) -> AuthorizationRequest:
    base = AuthorizationRequest(
        equity=Decimal("10000"),
        price=Decimal("100"),
        price_ticks=10_000,
        stop_pct=Decimal("0.01"),
        condition=CLEAN,
    )
    return base if not changes else AuthorizationRequest(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class DynamicRiskTests(unittest.TestCase):
    def test_clean_conditions_restore_the_class_base_and_never_exceed_it(self) -> None:
        position = classify(Decimal("10000"))
        budget = budget_for(position, CLEAN)
        self.assertEqual(budget.multiplier, Decimal("1.0"))
        self.assertEqual(budget.effective, position.risk_budget)

    def test_a_hostile_regime_halves_the_budget(self) -> None:
        position = classify(Decimal("10000"))
        budget = budget_for(
            position,
            MarketCondition(
                regime_quality=Decimal("0.3"),
                volatility_percentile=Decimal("0.5"),
                recent_drawdown_pct=Decimal("0"),
                data_age_seconds=0,
            ),
        )
        self.assertEqual(budget.multiplier, Decimal("0.5"))
        self.assertTrue(any("REGIME_UNPROVEN" in reason for reason in budget.reasons))

    def test_stacked_conditions_floor_at_a_quarter_not_at_zero(self) -> None:
        budget = budget_for(
            classify(Decimal("10000")),
            MarketCondition(
                regime_quality=Decimal("0.2"),
                volatility_percentile=Decimal("0.95"),
                recent_drawdown_pct=Decimal("25"),
                data_age_seconds=0,
            ),
        )
        self.assertEqual(budget.multiplier, Decimal("0.25"))
        self.assertGreater(budget.effective, Decimal("0"))

    def test_stale_data_halts_instead_of_shrinking(self) -> None:
        budget = budget_for(
            classify(Decimal("10000")),
            MarketCondition(
                regime_quality=Decimal("1"),
                volatility_percentile=Decimal("0.5"),
                recent_drawdown_pct=Decimal("0"),
                data_age_seconds=600,
            ),
        )
        self.assertTrue(budget.halted)
        self.assertEqual(budget.effective, Decimal("0"))

    def test_the_effective_budget_never_exceeds_the_class_base(self) -> None:
        for condition in (
            CLEAN,
            MarketCondition(Decimal("0.9"), Decimal("0.5"), Decimal("0"), 0),
            MarketCondition(Decimal("0.4"), Decimal("0.85"), Decimal("12"), 0),
        ):
            budget = budget_for(classify(Decimal("500")), condition)
            self.assertLessEqual(budget.effective, budget.base)

    def test_out_of_range_conditions_are_refused(self) -> None:
        for bad in (
            {"regime_quality": Decimal("1.5")},
            {"volatility_percentile": Decimal("-0.1")},
            {"recent_drawdown_pct": Decimal("-1")},
            {"data_age_seconds": -1},
        ):
            arguments: dict[str, object] = {
                "regime_quality": Decimal("0.9"),
                "volatility_percentile": Decimal("0.5"),
                "recent_drawdown_pct": Decimal("0"),
                "data_age_seconds": 0,
            }
            arguments.update(bad)
            with self.subTest(bad=bad), self.assertRaises(ConditionError):
                MarketCondition(**arguments)  # type: ignore[arg-type]


class AuthorizerTests(unittest.TestCase):
    def test_a_clean_eligible_order_is_authorised(self) -> None:
        decision = OrderAuthorizer(config()).authorize(request())
        self.assertTrue(decision.allowed, decision.codes)
        self.assertEqual(decision.verdict, "trade")
        self.assertIsNotNone(decision.assessment)
        self.assertEqual(decision.assessment.quantity, Decimal("99"))

    def test_an_edge_below_the_class_multiple_is_refused(self) -> None:
        decision = OrderAuthorizer(config(expected_edge_bps=Decimal("10"))).authorize(request())
        self.assertFalse(decision.allowed)
        self.assertIn("EDGE_BELOW_COST", decision.codes)

    def test_a_price_off_the_kernel_tick_grid_is_refused(self) -> None:
        decision = OrderAuthorizer(config()).authorize(request(price_ticks=10_005))
        self.assertFalse(decision.allowed)
        self.assertIn("KERNEL_PRICE_NOT_ON_TICK_GRID", decision.codes)
        self.assertTrue(decision.kernel_mask & 16)

    def test_a_price_beyond_the_kernel_collar_is_refused(self) -> None:
        decision = OrderAuthorizer(config()).authorize(request(price_ticks=20_000))
        self.assertFalse(decision.allowed)
        self.assertIn("KERNEL_PRICE_OUTSIDE_COLLAR", decision.codes)

    def test_stale_data_blocks_before_sizing(self) -> None:
        decision = OrderAuthorizer(config()).authorize(
            request(
                condition=MarketCondition(
                    regime_quality=Decimal("1"),
                    volatility_percentile=Decimal("0.5"),
                    recent_drawdown_pct=Decimal("0"),
                    data_age_seconds=600,
                )
            )
        )
        self.assertFalse(decision.allowed)
        self.assertIn("DATA_STALE", decision.codes)
        self.assertIsNone(decision.assessment)

    def test_the_position_cap_refuses_a_second_micro_position(self) -> None:
        decision = OrderAuthorizer(config()).authorize(request(equity=Decimal("25"), open_positions=1))
        self.assertFalse(decision.allowed)
        self.assertIn("POSITION_CAP", decision.codes)

    def test_a_fractional_authorised_size_is_refused_rather_than_rounded(self) -> None:
        fractional = MicroRules(
            venue="deriv",
            symbol="R_100",
            min_notional=Decimal("1"),
            min_quantity=Decimal("0.001"),
            quantity_step=Decimal("0.001"),
            fee_bps=Decimal("5"),
            spread_bps=Decimal("2"),
            slippage_bps=Decimal("1"),
            source="test",
        )
        decision = OrderAuthorizer(config(rules=fractional)).authorize(
            request(
                equity=Decimal("10000"),
                price=Decimal("64000"),
                price_ticks=6_400_000,
                stop_pct=Decimal("0.01"),
            )
        )
        self.assertFalse(decision.allowed)
        self.assertIn("LOT_FRACTIONAL", decision.codes)

    def test_a_missing_stop_is_a_refusal_not_a_default(self) -> None:
        class Intent:
            price = Decimal("100")
            reference_price = Decimal("100")
            stop_price = None

        decision = OrderAuthorizer(config()).from_intent(
            Intent(), RiskContext(equity=Decimal("10000"), proposed_size=Decimal("100"))
        )
        self.assertFalse(decision.allowed)
        self.assertIn("STOP_REQUIRED", decision.codes)


class GatewayGateTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.made = 0

        class CountingVenue(type(default_simulated_venue(now=NOW))):  # type: ignore[misc]
            def submit(inner, draft):  # noqa: N805
                self.made += 1
                return super().submit(draft)

        self.venue = CountingVenue(now=NOW)
        self.gateway = ExecutionGateway(
            adapters=(self.venue,),
            risk=RiskGuardian(
                RiskLimits(
                    max_drawdown_pct=Decimal("50"),
                    max_exposure_pct=Decimal("100"),
                    max_position_size_pct=Decimal("100"),
                    max_correlated_exposure_pct=Decimal("100"),
                    max_consecutive_losses=10,
                )
            ),
            authorizer=OrderAuthorizer(config()),
        )
        with SessionLocal() as db:
            user = User(email="gate@example.com", password_hash="x")
            db.add(user)
            db.commit()
            db.refresh(user)
            account = TradingAccount(
                user_id=user.id,
                account_type="demo",
                login_id="demo-1",
                currency="USD",
                encrypted_token="not-a-real-token",
            )
            db.add(account)
            db.commit()
            db.refresh(account)
            self.user_id, self.account_id = user.id, account.id
        from app.execution import modes

        with SessionLocal() as db:
            modes.grant_authorization(
                db, mode=ExecutionMode.PAPER, granted_by="test", hours=1, reason="test", now=NOW
            )

    def _submit(self, **intent_changes: object):
        from app.enums import TimeInForce
        from app.execution.contracts import OrderIntent

        payload = {
            "division": MarketDivision.CRYPTO,
            "symbol": "BTC-USD",
            "side": OrderSide.BUY,
            "order_type": OrderType.MARKET,
            "quantity": Decimal("1"),
            "mode": ExecutionMode.PAPER,
            "strategy_key": "crypto.trend",
            "agent_id": "crypto-x100",
            "risk_approval_ref": "risk-1",
            "idempotency_key": "idem-gate",
            "reference_price": Decimal("100"),
            "price": Decimal("100"),
            "stop_price": Decimal("99"),
            "account_id": self.account_id,
            "time_in_force": TimeInForce.GTC,
        }
        payload.update(intent_changes)
        with SessionLocal() as db:
            return self.gateway.submit(
                db,
                user_id=self.user_id,
                intent=OrderIntent(**payload),  # type: ignore[arg-type]
                risk_context=RiskContext(equity=Decimal("10000"), proposed_size=Decimal("100")),
                now=NOW,
            )

    def _order_count(self) -> int:
        with SessionLocal() as db:
            return int(db.execute(select(func.count()).select_from(Order)).scalar() or 0)

    def test_a_refused_order_never_reaches_the_venue_or_the_ledger(self) -> None:
        with self.assertRaises(GatewayError) as caught:
            self._submit(price=Decimal("100.005"))
        self.assertEqual(caught.exception.code, "authorization_denied")
        self.assertEqual(self.made, 0)
        self.assertEqual(self._order_count(), 0)

    def test_an_authorised_order_passes_the_gate_and_reaches_the_ledger(self) -> None:
        # The simulator rejects this draft for its own reasons (no venue rules in the fresh
        # test database). What matters here is the gate: it did not block, and the order
        # reached the ledger and the router rather than being refused before either.
        outcome = self._submit()
        self.assertNotIn("authorization_denied", outcome.reasons)
        self.assertEqual(self._order_count(), 1)


if __name__ == "__main__":
    unittest.main()
