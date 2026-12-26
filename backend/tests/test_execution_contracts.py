"""Contract, lifecycle and routing tests for the execution gateway."""

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderState, OrderType, TimeInForce
from app.execution.contracts import (
    CapabilityClaim,
    CostEstimate,
    ExecutionCapability,
    ExecutionContractError,
    InstrumentRules,
    NoEligibleVenue,
    OrderIntent,
    VenueBalance,
    VenueHealth,
)
from app.execution.lifecycle import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    InvalidTransition,
    can_transition,
    is_terminal,
    is_working,
    require_transition,
)
from app.execution.router import ExecutionRouter

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def rules(**changes: object) -> InstrumentRules:
    base = InstrumentRules(
        symbol="BTC-USD",
        tick_size=Decimal("0.01"),
        quantity_step=Decimal("0.00000001"),
        min_quantity=Decimal("0.00000001"),
        min_notional=Decimal("1"),
        max_quantity=Decimal("100"),
        order_types=frozenset(
            {OrderType.MARKET, OrderType.LIMIT, OrderType.STOP, OrderType.STOP_LIMIT, OrderType.BRACKET}
        ),
        supports_reduce_only=True,
        supports_bracket=True,
        source="test fixture",
    )
    return base if not changes else InstrumentRules(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class InstrumentRulesTests(unittest.TestCase):
    def test_rejects_non_positive_increments(self) -> None:
        for field, value in (
            ("tick_size", Decimal("0")),
            ("quantity_step", Decimal("-1")),
            ("min_quantity", Decimal("0")),
            ("contract_multiplier", Decimal("0")),
        ):
            with self.subTest(field=field), self.assertRaises(ExecutionContractError):
                rules(**{field: value}).validate()

    def test_rejects_maximum_below_minimum(self) -> None:
        with self.assertRaises(ExecutionContractError):
            rules(max_quantity=Decimal("0.000000001")).validate()

    def test_alignment_helpers(self) -> None:
        spec = rules()
        self.assertTrue(spec.aligns_quantity(Decimal("0.00000002")))
        self.assertFalse(spec.aligns_quantity(Decimal("0.000000015")))
        self.assertFalse(spec.aligns_quantity(Decimal("0")))
        self.assertTrue(spec.aligns_price(Decimal("64000.01")))
        self.assertFalse(spec.aligns_price(Decimal("64000.005")))

    def test_as_dict_is_serialisable_and_names_its_source(self) -> None:
        payload = rules().as_dict()
        self.assertEqual(payload["symbol"], "BTC-USD")
        self.assertEqual(payload["source"], "test fixture")
        self.assertIn("market", payload["order_types"])  # type: ignore[operator]


class CapabilityClaimTests(unittest.TestCase):
    def test_a_claim_needs_evidence(self) -> None:
        with self.assertRaises(ExecutionContractError):
            CapabilityClaim(ExecutionCapability.VERIFIED_ORDER_SUBMISSION, "  ").validate()

    def test_verified_submission_is_not_implied_by_public_data(self) -> None:
        public_only = frozenset({ExecutionCapability.VERIFIED_PUBLIC_DATA})
        self.assertNotIn(ExecutionCapability.VERIFIED_ORDER_SUBMISSION, public_only)


class LifecycleTests(unittest.TestCase):
    def test_happy_path_is_walkable(self) -> None:
        path = [
            OrderState.CREATED,
            OrderState.VALIDATING,
            OrderState.RISK_APPROVED,
            OrderState.ROUTING,
            OrderState.READY_TO_SUBMIT,
            OrderState.SUBMITTED,
            OrderState.ACKNOWLEDGED,
            OrderState.PARTIALLY_FILLED,
            OrderState.FILLED,
        ]
        for current, target in zip(path, path[1:], strict=False):
            self.assertEqual(require_transition(current, target), target)

    def test_illegal_edges_raise(self) -> None:
        for current, target in (
            (OrderState.CREATED, OrderState.FILLED),
            (OrderState.REJECTED, OrderState.SUBMITTED),
            (OrderState.FILLED, OrderState.CANCELLED),
            (OrderState.VALIDATING, OrderState.ACKNOWLEDGED),
        ):
            with self.subTest(current=current, target=target):
                self.assertFalse(can_transition(current, target))
                with self.assertRaises(InvalidTransition):
                    require_transition(current, target)

    def test_a_timeout_may_only_be_resolved_from_unknown(self) -> None:
        self.assertTrue(can_transition(OrderState.READY_TO_SUBMIT, OrderState.UNKNOWN))
        self.assertTrue(can_transition(OrderState.UNKNOWN, OrderState.FILLED))
        self.assertTrue(can_transition(OrderState.SUBMITTED, OrderState.UNKNOWN))
        self.assertFalse(can_transition(OrderState.READY_TO_SUBMIT, OrderState.FILLED))
        self.assertFalse(can_transition(OrderState.UNKNOWN, OrderState.READY_TO_SUBMIT))

    def test_terminal_states_have_no_exit(self) -> None:
        self.assertEqual(
            TERMINAL_STATES,
            {
                OrderState.FILLED,
                OrderState.CANCELLED,
                OrderState.REJECTED,
                OrderState.EXPIRED,
                OrderState.FAILED,
            },
        )
        for state in TERMINAL_STATES:
            self.assertEqual(ALLOWED_TRANSITIONS[state], frozenset())
            self.assertTrue(is_terminal(state))
            self.assertFalse(is_working(state))

    def test_unknown_is_working_not_terminal(self) -> None:
        self.assertTrue(is_working(OrderState.UNKNOWN))
        self.assertFalse(is_terminal(OrderState.UNKNOWN))


class StubAdapter:
    """Minimal adapter for router tests; claims exactly what the test needs."""

    def __init__(
        self,
        provider: str,
        capabilities: set[ExecutionCapability],
        *,
        division: MarketDivision = MarketDivision.CRYPTO,
        instruments: dict[str, InstrumentRules] | None = None,
        connected: bool = True,
        cost: CostEstimate | None = None,
    ) -> None:
        self.provider = provider
        self.divisions = (division,)
        self._capabilities = capabilities
        self._instruments = instruments if instruments is not None else {"BTC-USD": rules()}
        self._connected = connected
        self._cost = cost

    def capabilities(self) -> tuple[CapabilityClaim, ...]:
        return tuple(CapabilityClaim(capability, "stub") for capability in self._capabilities)

    def capability_names(self) -> frozenset[ExecutionCapability]:
        return frozenset(self._capabilities)

    def has_capability(self, capability: ExecutionCapability) -> bool:
        return capability in self._capabilities

    def instrument_rules(self, symbol: str) -> InstrumentRules | None:
        return self._instruments.get(symbol)

    def health(self) -> VenueHealth:
        return VenueHealth(connected=self._connected, reason="" if self._connected else "down")

    def cost_estimate(self, symbol: str) -> CostEstimate | None:
        return self._cost

    def describe(self) -> dict[str, object]:
        return {"provider": self.provider}


def intent(**changes: object) -> OrderIntent:
    base = OrderIntent(
        division=MarketDivision.CRYPTO,
        symbol="BTC-USD",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.01"),
        mode=ExecutionMode.LIVE,
        strategy_key="crypto.trend",
        agent_id="crypto-x100",
        risk_approval_ref="risk-1",
        idempotency_key="idem-1",
        reference_price=Decimal("64000"),
    )
    return base if not changes else OrderIntent(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class RouterTests(unittest.TestCase):
    def test_a_paper_order_only_reaches_a_simulator(self) -> None:
        real = StubAdapter("real", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        sim = StubAdapter("sim", {ExecutionCapability.SIMULATION_ONLY})
        decision = ExecutionRouter((real, sim)).route(intent(mode=ExecutionMode.PAPER))
        self.assertEqual(decision.provider, "sim")
        self.assertEqual(decision.rejected["real"], "missing capability: simulation_only")

    def test_a_sandbox_order_needs_a_sandbox_capability(self) -> None:
        live_only = StubAdapter("real", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        sim = StubAdapter("sim", {ExecutionCapability.SIMULATION_ONLY})
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((live_only, sim)).route(intent(mode=ExecutionMode.SANDBOX))
        self.assertEqual(
            caught.exception.rejected,
            {
                "real": "missing capability: verified_sandbox_submission",
                "sim": "missing capability: verified_sandbox_submission",
            },
        )
        sandboxed = StubAdapter("demo", {ExecutionCapability.VERIFIED_SANDBOX_SUBMISSION})
        decision = ExecutionRouter((live_only, sandboxed)).route(intent(mode=ExecutionMode.SANDBOX))
        self.assertEqual(decision.provider, "demo")

    def test_research_and_backtest_never_route(self) -> None:
        adapter = StubAdapter("real", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        for mode in (ExecutionMode.RESEARCH, ExecutionMode.BACKTEST):
            with self.subTest(mode=mode), self.assertRaises(NoEligibleVenue):
                ExecutionRouter((adapter,)).route(intent(mode=mode))

    def test_no_verified_venue_raises_with_every_reason(self) -> None:
        public_only = StubAdapter("coinbase", {ExecutionCapability.VERIFIED_PUBLIC_DATA})
        restricted = StubAdapter("binance", {ExecutionCapability.RESTRICTED})
        router = ExecutionRouter((public_only, restricted))
        with self.assertRaises(NoEligibleVenue) as caught:
            router.route(intent(mode=ExecutionMode.LIVE))
        self.assertEqual(
            caught.exception.rejected,
            {
                "coinbase": "missing capability: verified_order_submission",
                "binance": "restricted in this jurisdiction",
            },
        )

    def test_unknown_instrument_is_rejected(self) -> None:
        adapter = StubAdapter("real", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((adapter,)).route(intent(symbol="ETH-USD"))
        self.assertIn("no instrument rules", caught.exception.rejected["real"])

    def test_unhealthy_venue_is_rejected(self) -> None:
        adapter = StubAdapter("real", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((adapter,)).route(
                intent(), health={"real": VenueHealth(connected=False, reason="socket closed")}
            )
        self.assertIn("unhealthy", caught.exception.rejected["real"])

    def test_unsupported_order_type_and_tif_are_rejected(self) -> None:
        limited = rules(order_types=frozenset({OrderType.LIMIT}), time_in_force=frozenset({TimeInForce.GTC}))
        adapter = StubAdapter(
            "real", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION}, instruments={"BTC-USD": limited}
        )
        router = ExecutionRouter((adapter,))
        with self.assertRaises(NoEligibleVenue) as caught:
            router.route(intent())
        self.assertIn("market not offered", caught.exception.rejected["real"])
        with self.assertRaises(NoEligibleVenue) as caught:
            router.route(
                intent(order_type=OrderType.LIMIT, price=Decimal("64000.00"), time_in_force=TimeInForce.IOC)
            )
        self.assertIn("ioc not offered", caught.exception.rejected["real"])

    def test_cheapest_published_cost_wins_and_ties_break_by_name(self) -> None:
        cheap = StubAdapter(
            "cheap",
            {ExecutionCapability.VERIFIED_ORDER_SUBMISSION},
            cost=CostEstimate(fee_bps=Decimal("2"), source="published"),
        )
        expensive = StubAdapter(
            "expensive",
            {ExecutionCapability.VERIFIED_ORDER_SUBMISSION},
            cost=CostEstimate(fee_bps=Decimal("20"), source="published"),
        )
        decision = ExecutionRouter((expensive, cheap)).route(intent(mode=ExecutionMode.LIVE))
        self.assertEqual(decision.provider, "cheap")
        self.assertEqual(decision.cost.total_bps, Decimal("2"))  # type: ignore[union-attr]

    def test_an_explicit_provider_is_honoured_or_refused(self) -> None:
        first = StubAdapter("first", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        second = StubAdapter("second", {ExecutionCapability.VERIFIED_ORDER_SUBMISSION})
        decision = ExecutionRouter((first, second)).route(intent(provider="second"))
        self.assertEqual(decision.provider, "second")
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((first,)).route(intent(provider="absent"))
        self.assertEqual(caught.exception.rejected, {"absent": "provider is not registered"})

    def test_a_venue_that_serves_another_division_is_rejected(self) -> None:
        adapter = StubAdapter(
            "forex-only",
            {ExecutionCapability.VERIFIED_ORDER_SUBMISSION},
            division=MarketDivision.FOREX,
        )
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((adapter,)).route(intent())
        self.assertIn("does not serve crypto", caught.exception.rejected["forex-only"])

    def test_gtd_needs_an_expiry(self) -> None:
        adapter = StubAdapter(
            "real",
            {ExecutionCapability.VERIFIED_ORDER_SUBMISSION},
            instruments={"BTC-USD": rules(time_in_force=frozenset({TimeInForce.GTD}))},
        )
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((adapter,)).route(intent(time_in_force=TimeInForce.GTD))
        self.assertIn("GTD needs an expiry", caught.exception.rejected["real"])
        decision = ExecutionRouter((adapter,)).route(
            intent(time_in_force=TimeInForce.GTD, expires_at=NOW + timedelta(hours=1))
        )
        self.assertEqual(decision.provider, "real")


class SimulatedVenueStateTests(unittest.TestCase):
    def test_simulator_claims_only_simulation(self) -> None:
        from app.execution.adapters import default_simulated_venue

        venue = default_simulated_venue(now=NOW)
        self.assertEqual(venue.capability_names(), {ExecutionCapability.SIMULATION_ONLY})
        self.assertTrue(venue.health().connected)
        self.assertIsNone(venue.instrument_rules("DOGE-USD"))

    def test_simulator_reports_a_balance_it_can_explain(self) -> None:
        from app.execution.adapters import default_simulated_venue

        venue = default_simulated_venue(now=NOW)
        balances = venue.balances()
        self.assertEqual(len(balances), 1)
        self.assertIsInstance(balances[0], VenueBalance)
        self.assertEqual(balances[0].currency, "USD")


if __name__ == "__main__":
    unittest.main()
