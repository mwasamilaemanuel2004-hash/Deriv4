"""The Deriv execution adapter obeys the gate, and buys only what it was quoted.

The fake connection here is a recording of the wire, not a mock of the logic: it returns
what Deriv returns and records the order of calls. Every refusal test asserts that
``buy`` was never sent, which is the property that matters — a refused intent must not
reach the provider at all.
"""

from __future__ import annotations

import unittest
from decimal import Decimal
from typing import Any

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.enums import ExecutionMode
from app.execution import modes
from app.governance.incidents import set_emergency_stop
from app.integrations.deriv_execution import (
    DerivExecutionAdapter,
    DerivIntent,
    ExecutionRefused,
)

INTENT = DerivIntent(
    division="deriv",
    symbol="R_100",
    contract_type="CALL",
    stake=Decimal("10.00"),
    duration=5,
)


class FakeConnection:
    """Records every request and answers in Deriv's shape."""

    def __init__(self, *, proposal: dict[str, Any] | None = None, buy: dict[str, Any] | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self._proposal = (
            proposal
            if proposal is not None
            else {"proposal": {"id": "c-123", "ask_price": 10.0, "payout": 19.5}}
        )
        self._buy = (
            buy
            if buy is not None
            else {
                "buy": {
                    "contract_id": 98765,
                    "buy_price": 10.0,
                    "payout": 19.5,
                    "longcode": "CALL R_100 5 ticks",
                }
            }
        )

    async def call(self, request: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(request)
        if "proposal" in request:
            return self._proposal
        return self._buy

    @property
    def methods(self) -> list[str]:
        return [next(iter(request)) for request in self.requests]


def _grant_live(session, *, hours: float = 1) -> None:
    modes.grant_authorization(session, mode=ExecutionMode.LIVE, granted_by="owner@example.com", hours=hours)


class RefusalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        support.fresh_database()

    async def test_the_default_configuration_refuses_and_never_calls_the_provider(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=False)
            with self.assertRaises(ExecutionRefused) as raised:
                await adapter.submit(INTENT, risk_approved=True)
            self.assertIn("live execution refused", str(raised.exception))
            self.assertIn("live_trading_enabled", str(raised.exception))
        self.assertEqual(connection.requests, [])

    async def test_without_risk_approval_nothing_is_sent(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused) as raised:
                await adapter.submit(INTENT, risk_approved=False)
            self.assertIn("Risk Guardian approval", str(raised.exception))
        self.assertEqual(connection.requests, [])

    async def test_without_an_authorization_nothing_is_sent(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused) as raised:
                await adapter.submit(INTENT, risk_approved=True)
            self.assertIn("authorization", str(raised.exception))
        self.assertEqual(connection.requests, [])

    async def test_with_the_emergency_stop_engaged_nothing_is_sent(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            _grant_live(session)
            set_emergency_stop(session, active=True, actor="test@example.com", reason="test")
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused) as raised:
                await adapter.submit(INTENT, risk_approved=True)
            self.assertIn("Emergency stop", str(raised.exception))
        self.assertEqual(connection.requests, [])

    async def test_an_expired_authorization_refuses(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.LIVE, granted_by="owner@example.com", hours=1
            )
            from datetime import UTC, datetime, timedelta

            later = datetime.now(UTC) + timedelta(hours=2)
            decision = modes.authorize(
                session,
                INTENT.as_execution_request(risk_approved=True),
                live_enabled=True,
                now=later,
            )
        self.assertFalse(decision.allowed)
        self.assertEqual(connection.requests, [])


class SubmissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        support.fresh_database()

    async def test_a_fully_authorized_intent_proposes_then_buys_the_quoted_contract(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            receipt = await adapter.submit(INTENT, risk_approved=True)

        self.assertEqual(connection.methods, ["proposal", "buy"])
        proposal_request_sent = connection.requests[0]
        self.assertEqual(proposal_request_sent["symbol"], "R_100")
        self.assertEqual(proposal_request_sent["contract_type"], "CALL")
        self.assertEqual(proposal_request_sent["amount"], "10.00")
        buy_sent = connection.requests[1]
        self.assertEqual(buy_sent["buy"], "c-123")
        self.assertEqual(buy_sent["price"], "10.0")
        self.assertEqual(receipt.contract_id, "98765")
        self.assertAlmostEqual(receipt.buy_price, 10.0)
        self.assertAlmostEqual(receipt.payout or 0, 19.5)

    async def test_the_buy_uses_the_quoted_price_not_one_computed_here(self) -> None:
        connection = FakeConnection(
            proposal={"proposal": {"id": "c-9", "ask_price": 10.37, "payout": 19.2}},
            buy={"buy": {"contract_id": 1, "buy_price": 10.37, "payout": 19.2, "longcode": ""}},
        )
        with SessionLocal() as session:
            _grant_live(session)
            await DerivExecutionAdapter(session, connection, live_enabled=True).submit(
                INTENT, risk_approved=True
            )
        self.assertEqual(connection.requests[1]["price"], "10.37")

    async def test_a_missing_proposal_stops_before_any_buy(self) -> None:
        connection = FakeConnection(proposal={})
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused) as raised:
                await adapter.submit(INTENT, risk_approved=True)
        self.assertIn("no proposal", str(raised.exception))
        self.assertEqual(connection.methods, ["proposal"])

    async def test_a_proposal_without_a_price_stops_before_any_buy(self) -> None:
        connection = FakeConnection(proposal={"proposal": {"id": "c-1"}})
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused):
                await adapter.submit(INTENT, risk_approved=True)
        self.assertEqual(connection.methods, ["proposal"])

    async def test_an_unconfirmed_buy_is_refused_rather_than_reported_as_a_trade(self) -> None:
        connection = FakeConnection(buy={"buy": {}})
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused) as raised:
                await adapter.submit(INTENT, risk_approved=True)
        self.assertIn("did not confirm", str(raised.exception))

    async def test_the_gate_can_be_inspected_without_contacting_the_provider(self) -> None:
        connection = FakeConnection()
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            decision = adapter.gate(INTENT, risk_approved=True)
        self.assertTrue(decision.allowed)
        self.assertTrue(decision.routes_to_broker)
        self.assertEqual(connection.requests, [])

    async def test_a_zero_stake_is_refused_by_the_gate(self) -> None:
        connection = FakeConnection()
        zero = DerivIntent(
            division="deriv",
            symbol="R_100",
            contract_type="CALL",
            stake=Decimal("0"),
            duration=5,
        )
        with SessionLocal() as session:
            _grant_live(session)
            adapter = DerivExecutionAdapter(session, connection, live_enabled=True)
            with self.assertRaises(ExecutionRefused):
                await adapter.submit(zero, risk_approved=True)
        self.assertEqual(connection.requests, [])


if __name__ == "__main__":
    unittest.main()
