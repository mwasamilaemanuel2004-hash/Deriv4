"""End-to-end gateway tests against the deterministic simulator.

These tests are the evidence that the vertical slice works: an intent is risk
checked, capped, routed, built, submitted, filled, captured, reconciled and
audited, and every refusal has a code. None of them touches a network.
"""

import unittest
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import select

from app.database import SessionLocal
from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderState, OrderType, TimeInForce
from app.execution.adapters import (
    FillBehaviour,
    SimulatedVenue,
    SimulatedVenueConfig,
    default_simulated_venue,
)
from app.execution.adapters.live import LiveVenueAdapter, ack_for, claims_from_evidence
from app.execution import modes
from app.execution.contracts import (
    ExecutionCapability,
    InstrumentRules,
    OrderIntent,
    VenueHealth,
    VenueFill,
    VenueOrderStatus,
    VenuePosition,
)
from app.execution.gateway import ExecutionGateway, GatewayError
from app.models import (
    AuditEvent,
    BrokerConnection,
    Execution,
    ExecutionReconciliation,
    Order,
    OrderEvent,
    Position,
    StrategyChampion,
    StrategyEvaluation,
    TradingAccount,
    User,
)
from app.orchestration.risk_guardian import RiskContext, RiskLimits

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
EQUITY = Decimal("10000")
REFERENCE = Decimal("64000.00")
QUANTITY = Decimal("0.01")


def make_user(email: str = "gateway@example.com") -> tuple[int, int]:
    with SessionLocal() as db:
        user = User(email=email, password_hash="x")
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
        return user.id, account.id


def intent(**changes: object) -> OrderIntent:
    base = OrderIntent(
        division=MarketDivision.CRYPTO,
        symbol="BTC-USD",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=QUANTITY,
        mode=ExecutionMode.PAPER,
        strategy_key="crypto.trend",
        agent_id="crypto-x100",
        risk_approval_ref="risk-1",
        idempotency_key="idem-default",
        reference_price=REFERENCE,
    )
    return base if not changes else OrderIntent(**{**base.__dict__, **changes})  # type: ignore[arg-type]


def context(**changes: object) -> RiskContext:
    base = RiskContext(equity=EQUITY, proposed_size=QUANTITY * REFERENCE)
    return base if not changes else RiskContext(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class GatewayTestCase(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.venue = default_simulated_venue(now=NOW)
        self.gateway = ExecutionGateway(
            adapters=(self.venue,),
            risk=__import__("app.orchestration.risk_guardian", fromlist=["RiskGuardian"]).RiskGuardian(
                RiskLimits(
                    max_drawdown_pct=Decimal("50"),
                    max_exposure_pct=Decimal("100"),
                    max_position_size_pct=Decimal("100"),
                    max_correlated_exposure_pct=Decimal("100"),
                    max_consecutive_losses=10,
                )
            ),
        )
        self.user_id, self.account_id = make_user()
        # Paper orders need an explicit, time-boxed authorization from an operator.
        with SessionLocal() as db:
            modes.grant_authorization(
                db, mode=ExecutionMode.PAPER, granted_by="test", hours=1, reason="test run", now=NOW
            )

    def submit(self, order_intent: OrderIntent | None = None, risk: RiskContext | None = None):
        with SessionLocal() as db:
            return self.gateway.submit(
                db,
                user_id=self.user_id,
                intent=order_intent or intent(account_id=self.account_id),
                risk_context=risk or context(),
                now=NOW,
            )


class HappyPathTests(GatewayTestCase):
    def test_a_paper_order_travels_the_whole_pipeline(self) -> None:
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.FILLED)
        self.assertTrue(outcome.accepted)
        self.assertEqual(outcome.order.provider, "simulated")
        self.assertEqual(outcome.order.venue_capability, "simulation_only")
        self.assertEqual(len(outcome.fills), 1)
        self.assertIsNotNone(outcome.reconciliation)
        self.assertTrue(outcome.reconciliation.clean)  # type: ignore[union-attr]

    def test_the_lifecycle_is_recorded_edge_by_edge(self) -> None:
        outcome = self.submit()
        with SessionLocal() as db:
            events = list(
                db.scalars(
                    select(OrderEvent).where(OrderEvent.order_id == outcome.order.id).order_by(OrderEvent.id)
                )
            )
        path = [(event.from_state, event.to_state) for event in events]
        self.assertEqual(
            path,
            [
                ("created", "validating"),
                ("validating", "risk_approved"),
                ("risk_approved", "routing"),
                ("routing", "ready_to_submit"),
                ("ready_to_submit", "submitted"),
                ("submitted", "acknowledged"),
                ("acknowledged", "filled"),
            ],
        )
        self.assertTrue(all(event.actor for event in events))

    def test_a_fill_is_persisted_with_its_cost_and_provenance(self) -> None:
        outcome = self.submit()
        with SessionLocal() as db:
            rows = list(db.scalars(select(Execution).where(Execution.order_id == outcome.order.id)))
        self.assertEqual(len(rows), 1)
        fill = rows[0]
        self.assertEqual(fill.verification_status, "simulated")
        self.assertEqual(fill.provider_execution_id, "simulated-000001-f1")
        self.assertGreater(fill.fee, Decimal("0"))
        self.assertEqual(fill.commission, Decimal("0"))
        self.assertIsNotNone(fill.slippage_bps)

    def test_the_position_is_opened_from_the_fill_not_from_the_intent(self) -> None:
        self.submit()
        with SessionLocal() as db:
            position = db.scalar(select(Position).where(Position.account_id == self.account_id))
        self.assertIsNotNone(position)
        self.assertEqual(position.quantity, QUANTITY)  # type: ignore[union-attr]
        self.assertGreater(position.average_price, Decimal("0"))  # type: ignore[union-attr]

    def test_submission_and_audit_are_recorded(self) -> None:
        outcome = self.submit()
        with SessionLocal() as db:
            actions = [row.action for row in db.scalars(select(AuditEvent))]
        self.assertIn("execution.submit", actions)
        self.assertEqual(outcome.order.state, OrderState.FILLED.value)

    def test_a_limit_order_fills_at_its_limit_price(self) -> None:
        outcome = self.submit(
            intent(
                account_id=self.account_id,
                order_type=OrderType.LIMIT,
                price=Decimal("63000.00"),
                time_in_force=TimeInForce.GTC,
            )
        )
        self.assertEqual(outcome.state, OrderState.FILLED)
        self.assertEqual(outcome.fills[0].price, Decimal("63000.00"))
        self.assertEqual(outcome.fills[0].liquidity_role, "maker")


class RefusalTests(GatewayTestCase):
    def test_live_is_refused_while_disabled(self) -> None:
        with self.assertRaises(GatewayError) as caught:
            self.submit(intent(account_id=self.account_id, mode=ExecutionMode.LIVE))
        self.assertEqual(caught.exception.code, "live_disabled")

    def test_research_and_backtest_are_refused(self) -> None:
        for mode in (ExecutionMode.RESEARCH, ExecutionMode.BACKTEST):
            with self.subTest(mode=mode):
                with self.assertRaises(GatewayError) as caught:
                    self.submit(intent(account_id=self.account_id, mode=mode))
                self.assertEqual(caught.exception.code, "mode_not_executing")

    def test_paper_without_an_authorization_is_refused(self) -> None:
        with SessionLocal() as db:
            from app.models import ExecutionAuthorization

            for row in db.scalars(select(ExecutionAuthorization)):
                db.delete(row)
            db.commit()
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("mode_gate", outcome.reasons[0])

    def test_a_risk_veto_stops_the_order_and_says_why(self) -> None:
        outcome = self.submit(risk=context(kill_switch=True))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("risk_blocked", outcome.reasons[0])
        self.assertEqual(self.venue.known_orders(), ())
        with SessionLocal() as db:
            order = db.get(Order, outcome.order.id)
            self.assertEqual(order.risk_verdict, "emergency_stop")  # type: ignore[union-attr]

    def test_the_risk_cap_reduces_the_quantity(self) -> None:
        outcome = self.submit(risk=context(equity=Decimal("500"), proposed_size=Decimal("640")))
        self.assertEqual(outcome.state, OrderState.FILLED)
        self.assertLess(outcome.order.quantity, QUANTITY)
        self.assertLessEqual(outcome.order.notional, Decimal("500"))  # type: ignore[operator]
        self.assertGreater(outcome.order.quantity, Decimal("0"))

    def test_a_cap_that_buys_less_than_the_minimum_refuses_the_order(self) -> None:
        outcome = self.submit(risk=context(equity=Decimal("1000"), proposed_size=Decimal("0.50")))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("risk_cap_below_minimum", outcome.reasons[0])

    def test_a_duplicate_order_inside_the_window_is_refused(self) -> None:
        self.submit(intent(account_id=self.account_id, idempotency_key="first"))
        outcome = self.submit(intent(account_id=self.account_id, idempotency_key="second"))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("duplicate_order", outcome.reasons[0])
        self.assertEqual(len(self.venue.known_orders()), 1)

    def test_an_unsupported_order_type_is_refused_with_the_builder_code(self) -> None:
        self.venue.add_instrument(
            self.venue.instrument_rules("BTC-USD").__class__(  # type: ignore[union-attr]
                symbol="BTC-USD",
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.00000001"),
                min_quantity=Decimal("0.00000001"),
                min_notional=Decimal("1"),
                order_types=frozenset({OrderType.MARKET}),
                source="narrowed for the test",
            )
        )
        outcome = self.submit(
            intent(account_id=self.account_id, order_type=OrderType.LIMIT, price=Decimal("63000.00"))
        )
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("no_eligible_venue", outcome.reasons[0])

    def test_a_close_without_a_position_is_refused(self) -> None:
        outcome = self.submit(
            intent(
                account_id=self.account_id,
                order_type=OrderType.CLOSE_POSITION,
                side=OrderSide.SELL,
                reduce_only=True,
            )
        )
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("position_mismatch", outcome.reasons[0])


class IdempotencyTests(GatewayTestCase):
    def test_the_same_key_never_submits_twice(self) -> None:
        first = self.submit(intent(account_id=self.account_id, idempotency_key="same"))
        second = self.submit(intent(account_id=self.account_id, idempotency_key="same"))
        self.assertEqual(first.order.id, second.order.id)
        self.assertTrue(second.replayed)
        self.assertEqual(len(self.venue.known_orders()), 1)
        with SessionLocal() as db:
            self.assertEqual(len(list(db.scalars(select(Order)))), 1)

    def test_another_users_key_is_a_conflict(self) -> None:
        self.submit(intent(account_id=self.account_id, idempotency_key="mine"))
        other_user, _ = make_user("other@example.com")
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway.submit(
                db,
                user_id=other_user,
                intent=intent(account_id=self.account_id, idempotency_key="mine"),
                risk_context=context(),
                now=NOW,
            )
        self.assertEqual(caught.exception.code, "idempotency_conflict")


class SandboxGatewayTests(GatewayTestCase):
    def test_sandbox_requires_a_bound_risk_approval_when_gateway_is_strict(self) -> None:
        gateway = ExecutionGateway(adapters=(), require_approval=True)
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            gateway._check_approval(
                None,
                session=db,
                intent=intent(mode=ExecutionMode.SANDBOX),
                user_id=self.user_id,
                connection_id=7,
                moment=NOW,
            )
        self.assertEqual(caught.exception.code, "risk_approval_required")

    def test_demo_order_routes_through_gateway_once_and_reconciles_in_scope(self) -> None:
        submitted: list[str] = []
        adapter = LiveVenueAdapter(
            "fake-sandbox",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: InstrumentRules(
                symbol=symbol,
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.00000001"),
                min_quantity=Decimal("0.00000001"),
                min_notional=Decimal("1"),
            ),
            submitter=lambda _draft: (submitted.append("sent") or ack_for("sandbox-order-1")),
            fills_lookup=lambda _order_id, _symbol=None: (),
            claims=claims_from_evidence(
                {
                    ExecutionCapability.VERIFIED_SANDBOX_SUBMISSION: (
                        "fixture: fake sandbox adapter used only to verify gateway routing"
                    ),
                }
            ),
            health=VenueHealth(connected=True, reason="local fake sandbox"),
        )
        with SessionLocal() as db:
            connection = BrokerConnection(
                user_id=self.user_id,
                provider="fake-sandbox",
                environment="demo",
                label="demo",
                status="connected",
                encrypted_credentials="fixture-only",
            )
            db.add(connection)
            db.flush()
            evaluation = StrategyEvaluation(
                strategy_key="crypto.trend",
                fingerprint="sandbox-fixture",
                division="crypto",
                symbol="BTC-USD",
                dataset_version=1,
                dataset_hash="fixture-only",
                sample_size=1,
                status="accepted",
                gates={},
                reasons={},
                evidence={},
            )
            db.add(evaluation)
            db.flush()
            db.add(
                StrategyChampion(
                    division="crypto",
                    symbol="BTC-USD",
                    strategy_key="crypto.trend",
                    fingerprint="sandbox-fixture",
                    evaluation_id=evaluation.id,
                    status="champion",
                )
            )
            account = db.get(TradingAccount, self.account_id)
            assert account is not None
            account.connection_id = connection.id
            db.commit()
            connection_id = connection.id
            modes.grant_authorization(
                db, mode=ExecutionMode.SANDBOX, granted_by="test", hours=1, reason="sandbox test", now=NOW
            )
        scoped = SimpleNamespace(
            context=SimpleNamespace(
                user_id=self.user_id,
                venue="fake-sandbox",
                environment="demo",
                strategy_key="crypto.trend",
                connection_id=connection_id,
                connection_label="demo",
                method="API",
            ),
            adapter=adapter,
        )
        gateway = ExecutionGateway(adapters=(adapter,), risk=self.gateway.risk)
        request = intent(
            account_id=self.account_id,
            provider="fake-sandbox",
            mode=ExecutionMode.SANDBOX,
            idempotency_key="sandbox-gateway-once",
            quote_at=NOW,
            quote_source="fake-sandbox",
            quote_provenance="provider",
        )
        with SessionLocal() as db:
            first = gateway.submit(
                db, user_id=self.user_id, intent=request, risk_context=context(), account=scoped, now=NOW
            )
        with SessionLocal() as db:
            second = gateway.submit(
                db, user_id=self.user_id, intent=request, risk_context=context(), account=scoped, now=NOW
            )
        self.assertEqual(first.order.provider, "fake-sandbox")
        self.assertTrue(second.replayed)
        self.assertEqual(first.order.id, second.order.id)
        self.assertEqual(submitted, ["sent"])
        self.assertIsNotNone(first.reconciliation)
        with SessionLocal() as db:
            sweep = db.query(ExecutionReconciliation).filter_by(provider="fake-sandbox").one()
        self.assertEqual(sweep.user_id, self.user_id)
        self.assertEqual(sweep.connection_id, connection_id)
        self.assertEqual(sweep.environment, "demo")

        follow_up = LiveVenueAdapter(
            "fake-sandbox",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: InstrumentRules(
                symbol=symbol,
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.00000001"),
                min_quantity=Decimal("0.00000001"),
                min_notional=Decimal("1"),
            ),
            status_lookup=lambda order_id: VenueOrderStatus(
                provider_order_id=order_id,
                state=OrderState.ACKNOWLEDGED,
                filled_quantity=Decimal("0"),
                remaining_quantity=QUANTITY,
            ),
            fills_lookup=lambda _order_id, _symbol=None: (),
        )
        with patch.object(gateway, "_adapter_for_order", return_value=follow_up) as scoped_lookup:  # noqa: SIM117 - preserve explicit context lifetime
            with patch.object(
                gateway,
                "_adapter",
                side_effect=AssertionError("refresh must not use a process-global adapter"),
            ):
                with SessionLocal() as db:
                    refreshed = gateway.refresh(
                        db, order_id=first.order.id, user_id=self.user_id, now=NOW
                    )
        self.assertEqual(refreshed.state, OrderState.ACKNOWLEDGED)
        scoped_lookup.assert_called_once()


class FillTests(GatewayTestCase):
    def make_venue(self, behaviour: FillBehaviour) -> None:
        self.venue = SimulatedVenue(SimulatedVenueConfig(fill_behaviour=behaviour), now=NOW)
        self.venue.add_instrument(default_simulated_venue(now=NOW).instrument_rules("BTC-USD"))  # type: ignore[arg-type]
        self.gateway = ExecutionGateway(adapters=(self.venue,), risk=self.gateway.risk)

    def test_a_partial_fill_is_reported_and_can_complete(self) -> None:
        self.make_venue(FillBehaviour.PARTIAL)
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.PARTIALLY_FILLED)
        provider_order_id = outcome.order.provider_order_id
        self.venue.pump(provider_order_id)  # type: ignore[arg-type]
        with SessionLocal() as db:
            halfway = self.gateway.refresh(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(halfway.state, OrderState.PARTIALLY_FILLED)
        self.venue.pump(provider_order_id)  # type: ignore[arg-type]
        with SessionLocal() as db:
            refreshed = self.gateway.refresh(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(refreshed.state, OrderState.FILLED)
        with SessionLocal() as db:
            fills = list(db.scalars(select(Execution).where(Execution.order_id == outcome.order.id)))
        self.assertEqual(len(fills), 3)
        self.assertEqual(sum(fill.filled_quantity for fill in fills), QUANTITY)

    def test_a_venue_rejection_is_terminal_and_recorded(self) -> None:
        self.make_venue(FillBehaviour.REJECT)
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("venue_rejected", outcome.reasons[0])
        with SessionLocal() as db:
            fills = list(db.scalars(select(Execution)))
        self.assertEqual(fills, [])

    def test_a_timeout_is_unknown_not_failed(self) -> None:
        self.make_venue(FillBehaviour.TIMEOUT)
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.UNKNOWN)
        self.assertIn("timeout", outcome.reasons[0])
        with SessionLocal() as db:
            order = db.get(Order, outcome.order.id)
            self.assertEqual(order.state, "unknown")  # type: ignore[union-attr]
            self.assertIsNone(order.provider_order_id)  # type: ignore[union-attr]

    def test_an_acknowledged_order_waits_for_the_venue(self) -> None:
        self.make_venue(FillBehaviour.ACK_ONLY)
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.ACKNOWLEDGED)
        self.assertEqual(outcome.fills, ())
        with SessionLocal() as db:
            still = self.gateway.refresh(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(still.state, OrderState.ACKNOWLEDGED)


class CancelTests(GatewayTestCase):
    def test_a_working_order_can_be_cancelled(self) -> None:
        venue = SimulatedVenue(SimulatedVenueConfig(fill_behaviour=FillBehaviour.ACK_ONLY), now=NOW)
        venue.add_instrument(default_simulated_venue(now=NOW).instrument_rules("BTC-USD"))  # type: ignore[arg-type]
        self.gateway = ExecutionGateway(adapters=(venue,), risk=self.gateway.risk)
        outcome = self.submit()
        with SessionLocal() as db:
            cancelled = self.gateway.cancel(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(cancelled.state, OrderState.CANCELLED)

    def test_a_refused_cancel_returns_the_order_to_acknowledged(self) -> None:
        from app.execution.adapters import CancelBehaviour

        venue = SimulatedVenue(
            SimulatedVenueConfig(
                fill_behaviour=FillBehaviour.ACK_ONLY, cancel_behaviour=CancelBehaviour.REFUSE
            ),
            now=NOW,
        )
        venue.add_instrument(default_simulated_venue(now=NOW).instrument_rules("BTC-USD"))  # type: ignore[arg-type]
        self.gateway = ExecutionGateway(adapters=(venue,), risk=self.gateway.risk)
        outcome = self.submit()
        with SessionLocal() as db:
            result = self.gateway.cancel(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(result.state, OrderState.ACKNOWLEDGED)
        self.assertIn("refused", result.reasons[0])

    def test_a_filled_order_cannot_be_cancelled(self) -> None:
        outcome = self.submit()
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway.cancel(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(caught.exception.code, "order_not_cancellable")

    def test_another_users_order_cannot_be_cancelled(self) -> None:
        outcome = self.submit()
        other_user, _ = make_user("other-cancel@example.com")
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway.cancel(db, order_id=outcome.order.id, user_id=other_user, now=NOW)
        self.assertEqual(caught.exception.code, "order_not_found")


class ProviderFailureSafetyTests(GatewayTestCase):
    def _acknowledged_order(self):
        venue = SimulatedVenue(SimulatedVenueConfig(fill_behaviour=FillBehaviour.ACK_ONLY), now=NOW)
        venue.add_instrument(default_simulated_venue(now=NOW).instrument_rules("BTC-USD"))  # type: ignore[arg-type]
        self.gateway = ExecutionGateway(adapters=(venue,), risk=self.gateway.risk)
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.ACKNOWLEDGED)
        return outcome

    @staticmethod
    def _failing_adapter(*, status=False, cancel=False, fills=False):
        def unavailable(operation: str):
            raise RuntimeError(f"provider {operation} temporarily unavailable")

        return LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            status_lookup=(lambda order_id: unavailable("status")) if status else None,
            cancel_lookup=(lambda order_id: unavailable("cancel")) if cancel else None,
            fills_lookup=(
                (lambda order_id, symbol=None: unavailable("fills")) if fills else (lambda *_: ())
            ),
        )

    def test_fill_capture_contract_error_is_recorded_not_raised(self) -> None:
        outcome = self._acknowledged_order()
        adapter = self._failing_adapter(fills=True)
        with SessionLocal() as db:
            order = db.get(Order, outcome.order.id)
            captured = self.gateway._capture(db, order, adapter)  # type: ignore[arg-type]
            self.assertEqual(captured, ())
            self.assertIn("fill_capture_unavailable", order.last_error)  # type: ignore[union-attr]

    def test_non_finite_provider_fill_is_not_persisted(self) -> None:
        outcome = self._acknowledged_order()
        invalid_fill = VenueFill(
            provider_execution_id="non-finite-fill",
            quantity=Decimal("NaN"),
            price=Decimal("1"),
            executed_at=NOW,
        )
        adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            fills_lookup=lambda *_: (invalid_fill,),
        )
        with SessionLocal() as db:
            order = db.get(Order, outcome.order.id)
            captured = self.gateway._capture(db, order, adapter)  # type: ignore[arg-type]
            self.assertEqual(captured, ())
            self.assertIn("invalid_provider_fill", order.last_error)  # type: ignore[union-attr]
            stored = list(db.scalars(select(Execution).where(Execution.order_id == outcome.order.id)))
        self.assertEqual(stored, [])

    def test_invalid_provider_fill_is_not_persisted(self) -> None:
        outcome = self._acknowledged_order()
        invalid_fill = VenueFill(
            provider_execution_id="bad-fill",
            quantity=Decimal("0"),
            price=Decimal("1"),
            executed_at=NOW,
        )
        adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            fills_lookup=lambda *_: (invalid_fill,),
        )
        with SessionLocal() as db:
            order = db.get(Order, outcome.order.id)
            captured = self.gateway._capture(db, order, adapter)  # type: ignore[arg-type]
            self.assertEqual(captured, ())
            self.assertIn("invalid_provider_fill", order.last_error)  # type: ignore[union-attr]
            stored = list(db.scalars(select(Execution).where(Execution.order_id == outcome.order.id)))
        self.assertEqual(stored, [])

    def test_non_finite_provider_status_preserves_last_known_state(self) -> None:
        outcome = self._acknowledged_order()
        adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            status_lookup=lambda provider_order_id: VenueOrderStatus(
                provider_order_id=provider_order_id,
                state=OrderState.FILLED,
                filled_quantity=Decimal("NaN"),
                remaining_quantity=Decimal("0"),
            ),
            fills_lookup=lambda *_: (),
        )
        with patch.object(self.gateway, "_adapter_for_order", return_value=adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                refreshed = self.gateway.refresh(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(refreshed.state, OrderState.ACKNOWLEDGED)
        self.assertIn("finite Decimal", refreshed.order.last_error)

    def test_status_read_failure_preserves_last_known_order_state(self) -> None:
        outcome = self._acknowledged_order()
        adapter = self._failing_adapter(status=True)
        with patch.object(self.gateway, "_adapter_for_order", return_value=adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                refreshed = self.gateway.refresh(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(refreshed.state, OrderState.ACKNOWLEDGED)
        self.assertIn("status_unavailable", refreshed.order.last_error)

    def test_refresh_rejects_status_for_a_different_provider_order(self) -> None:
        outcome = self._acknowledged_order()
        adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            status_lookup=lambda _: VenueOrderStatus(
                provider_order_id="foreign-order",
                state=OrderState.FILLED,
                filled_quantity=QUANTITY,
                remaining_quantity=Decimal("0"),
            ),
            fills_lookup=lambda *_: (),
        )
        with patch.object(self.gateway, "_adapter_for_order", return_value=adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                refreshed = self.gateway.refresh(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(refreshed.state, OrderState.ACKNOWLEDGED)
        self.assertIn("different provider order", refreshed.order.last_error)

    def test_cancel_rejects_status_for_a_different_provider_order(self) -> None:
        outcome = self._acknowledged_order()
        adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            cancel_lookup=lambda _: VenueOrderStatus(
                provider_order_id="foreign-order",
                state=OrderState.CANCELLED,
                filled_quantity=Decimal("0"),
                remaining_quantity=QUANTITY,
            ),
            fills_lookup=lambda *_: (),
        )
        with patch.object(self.gateway, "_adapter_for_order", return_value=adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                cancelled = self.gateway.cancel(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(cancelled.state, OrderState.CANCEL_PENDING)
        self.assertIn("different provider order", cancelled.order.last_error)

    def test_uncertain_cancel_remains_cancel_pending_until_status_is_verified(self) -> None:
        outcome = self._acknowledged_order()
        adapter = self._failing_adapter(cancel=True)
        with patch.object(self.gateway, "_adapter_for_order", return_value=adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                cancelled = self.gateway.cancel(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(cancelled.state, OrderState.CANCEL_PENDING)
        self.assertIn("cancel_outcome_unknown", cancelled.order.last_error)
        self.assertIn("refresh provider status", cancelled.reasons[1])


    def test_cancel_pending_refuses_a_second_cancel_until_refresh(self) -> None:
        outcome = self._acknowledged_order()
        adapter = self._failing_adapter(cancel=True)
        with patch.object(self.gateway, "_adapter_for_order", return_value=adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                pending = self.gateway.cancel(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(pending.state, OrderState.CANCEL_PENDING)
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway.cancel(db, order_id=outcome.order.id, user_id=self.user_id, now=NOW)
        self.assertEqual(caught.exception.code, "cancel_pending")


    def test_non_finite_provider_position_is_a_critical_discrepancy(self) -> None:
        self._acknowledged_order()
        venue = self.gateway.router.adapters[0]
        with (  # noqa: SIM117 - preserve explicit context lifetime
            patch.object(
                venue,
                "capability_names",
                return_value=frozenset({ExecutionCapability.VERIFIED_POSITION_ACCESS}),
            ),
            patch.object(
                venue,
                "positions",
                return_value=(
                    VenuePosition(
                        symbol="BTC-USD",
                        quantity=Decimal("Infinity"),
                        average_price=Decimal("64000"),
                    ),
                ),
            ),
        ):
            with SessionLocal() as db:
                report = self.gateway.reconcile(
                    db,
                    provider="simulated",
                    account_id=self.account_id,
                    now=NOW,
                )
        self.assertIn(
            "invalid_provider_position",
            {item.code for item in report.discrepancies},
        )
        self.assertEqual(report.status, "discrepancy")

    def test_position_read_failure_is_a_critical_reconciliation_discrepancy(self) -> None:
        outcome = self._acknowledged_order()
        venue = self.gateway.router.adapters[0]
        with (  # noqa: SIM117 - preserve explicit context lifetime
            patch.object(
                venue,
                "capability_names",
                return_value=frozenset({ExecutionCapability.VERIFIED_POSITION_ACCESS}),
            ),
            patch.object(venue, "positions", side_effect=RuntimeError("position endpoint unavailable")),
        ):
            with SessionLocal() as db:
                report = self.gateway.reconcile(
                    db,
                    provider="simulated",
                    account_id=self.account_id,
                    now=NOW,
                )
        self.assertIn(
            "provider_position_read_failed",
            {item.code for item in report.discrepancies},
        )
        self.assertEqual(report.status, "discrepancy")

    def test_reconciliation_marks_invalid_provider_fill_as_critical(self) -> None:
        outcome = self._acknowledged_order()
        invalid_fill = VenueFill(
            provider_execution_id="bad-reconcile-fill",
            quantity=Decimal("0"),
            price=Decimal("1"),
            executed_at=NOW,
        )
        adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            fills_lookup=lambda *_: (invalid_fill,),
        )
        with SessionLocal() as db:
            report = self.gateway.reconcile(
                db,
                provider="simulated",
                account_id=self.account_id,
                adapter=adapter,
                now=NOW,
            )
        self.assertIn("invalid_provider_fill", {item.code for item in report.discrepancies})
        self.assertEqual(report.status, "discrepancy")

    def test_refresh_resolves_cancel_pending_only_after_provider_confirms_order_open(self) -> None:
        outcome = self._acknowledged_order()
        cancel_adapter = self._failing_adapter(cancel=True)
        with patch.object(self.gateway, "_adapter_for_order", return_value=cancel_adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                pending = self.gateway.cancel(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(pending.state, OrderState.CANCEL_PENDING)

        status_adapter = LiveVenueAdapter(
            "simulated",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: None,
            status_lookup=lambda provider_order_id: VenueOrderStatus(
                provider_order_id=provider_order_id,
                state=OrderState.ACKNOWLEDGED,
                filled_quantity=Decimal("0"),
                remaining_quantity=QUANTITY,
                reason="still open",
            ),
            fills_lookup=lambda *_: (),
        )
        with patch.object(self.gateway, "_adapter_for_order", return_value=status_adapter):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                refreshed = self.gateway.refresh(
                    db, order_id=outcome.order.id, user_id=self.user_id, now=NOW
                )
        self.assertEqual(refreshed.state, OrderState.ACKNOWLEDGED)
        with SessionLocal() as db:
            event = db.scalar(
                select(OrderEvent)
                .where(OrderEvent.order_id == outcome.order.id)
                .order_by(OrderEvent.id.desc())
            )
        self.assertIn("cancel was not confirmed", event.reason)  # type: ignore[union-attr]


class ReconciliationTests(GatewayTestCase):
    def test_a_clean_run_reports_matched(self) -> None:
        self.submit()
        with SessionLocal() as db:
            report = self.gateway.reconcile(db, provider="simulated", account_id=self.account_id, now=NOW)
        self.assertTrue(report.clean)
        self.assertEqual(report.status, "matched")
        self.assertEqual(report.orders_checked, 1)
        self.assertEqual(report.fills_checked, 1)

    def test_a_deleted_fill_is_detected(self) -> None:
        outcome = self.submit()
        with SessionLocal() as db:
            row = db.scalar(select(Execution).where(Execution.order_id == outcome.order.id))
            db.delete(row)
            db.commit()
        with SessionLocal() as db:
            report = self.gateway.reconcile(db, provider="simulated", account_id=self.account_id, now=NOW)
        codes = {item.code for item in report.discrepancies}
        self.assertIn("missing_fill", codes)
        self.assertIn("quantity_mismatch", codes)
        self.assertEqual(report.status, "discrepancy")

    def test_a_position_drift_is_detected(self) -> None:
        self.submit()
        with SessionLocal() as db:
            position = db.scalar(select(Position).where(Position.account_id == self.account_id))
            position.quantity = Decimal("99")  # type: ignore[union-attr]
            db.commit()
        with SessionLocal() as db:
            report = self.gateway.reconcile(db, provider="simulated", account_id=self.account_id, now=NOW)
        self.assertIn("position_mismatch", {item.code for item in report.discrepancies})

    def test_an_unknown_provider_cannot_be_reconciled(self) -> None:
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway.reconcile(db, provider="deriv", now=NOW)
        self.assertEqual(caught.exception.code, "venue_unknown")

    def test_provider_reconciliation_requires_the_exact_connection(self) -> None:
        adapter = LiveVenueAdapter(
            "fake-provider",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: InstrumentRules(
                symbol=symbol,
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.0001"),
                min_quantity=Decimal("0.0001"),
                min_notional=Decimal("1"),
            ),
            health=VenueHealth(connected=True, reason="fixture"),
        )
        gateway = ExecutionGateway(adapters=(adapter,))
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            gateway.reconcile(
                db,
                provider="fake-provider",
                user_id=self.user_id,
                adapter=adapter,
                now=NOW,
            )
        self.assertEqual(caught.exception.code, "connection_selection_required")

    def test_provider_reconciliation_requires_owner_scope(self) -> None:
        adapter = LiveVenueAdapter(
            "fake-provider",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=lambda symbol: InstrumentRules(
                symbol=symbol,
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.0001"),
                min_quantity=Decimal("0.0001"),
                min_notional=Decimal("1"),
            ),
            health=VenueHealth(connected=True, reason="fixture"),
        )
        gateway = ExecutionGateway(adapters=(adapter,))
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            gateway.reconcile(db, provider="fake-provider", adapter=adapter, now=NOW)
        self.assertEqual(caught.exception.code, "user_scope_required")

    def test_the_report_is_persisted(self) -> None:
        self.submit()
        with SessionLocal() as db:
            self.gateway.reconcile(db, provider="simulated", account_id=self.account_id, now=NOW)
        from app.models import ExecutionReconciliation

        with SessionLocal() as db:
            rows = list(db.scalars(select(ExecutionReconciliation)))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.status == "matched" for row in rows))


class ClosePositionTests(GatewayTestCase):
    def test_a_close_reduces_the_position_and_leaves_it_flat(self) -> None:
        self.submit()
        close = self.submit(
            intent(
                account_id=self.account_id,
                idempotency_key="close-1",
                order_type=OrderType.CLOSE_POSITION,
                side=OrderSide.SELL,
                reduce_only=True,
            )
        )
        self.assertEqual(close.state, OrderState.FILLED)
        with SessionLocal() as db:
            position = db.scalar(select(Position).where(Position.account_id == self.account_id))
        self.assertEqual(position.quantity, Decimal("0"))  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
