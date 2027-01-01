"""The execution gate: modes, authorizations and the live lock."""

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.enums import ExecutionMode
from app.execution import modes
from app.governance.incidents import emergency_stop_active, set_emergency_stop
from app.models import ExecutionModeEvent

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def request(mode: ExecutionMode, *, approved: bool = True, size: str = "10") -> modes.ExecutionRequest:
    return modes.ExecutionRequest(
        mode=mode, division="deriv", symbol="R_100", size=Decimal(size), risk_approved=approved
    )


class ExecutionModeTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_default_mode_is_research(self) -> None:
        with SessionLocal() as session:
            self.assertIs(modes.current_mode(session), ExecutionMode.RESEARCH)

    def test_research_and_backtest_never_route_orders(self) -> None:
        with SessionLocal() as session:
            for mode in (ExecutionMode.RESEARCH, ExecutionMode.BACKTEST):
                decision = modes.authorize(session, request(mode), live_enabled=False, now=NOW)
                self.assertFalse(decision.allowed, mode)
                self.assertFalse(decision.routes_to_broker, mode)
                self.assertIn("evidence, not orders", decision.reason)

    def test_paper_requires_risk_approval_and_authorization(self) -> None:
        with SessionLocal() as session:
            decision = modes.authorize(
                session, request(ExecutionMode.PAPER, approved=False), live_enabled=False, now=NOW
            )
            self.assertFalse(decision.allowed)
            self.assertIn("Risk Guardian approval", decision.reason)

            decision = modes.authorize(
                session, request(ExecutionMode.PAPER, approved=True), live_enabled=False, now=NOW
            )
            self.assertFalse(decision.allowed)
            self.assertIn("requires an authorization", decision.reason)

            modes.grant_authorization(
                session, mode=ExecutionMode.PAPER, granted_by="admin@example.com", hours=1, now=NOW
            )
            decision = modes.authorize(
                session, request(ExecutionMode.PAPER, approved=True), live_enabled=False, now=NOW
            )
            self.assertTrue(decision.allowed)
            self.assertFalse(decision.routes_to_broker)

    def test_sandbox_requires_authorization_and_routes_to_provider(self) -> None:
        with SessionLocal() as session:
            decision = modes.authorize(
                session, request(ExecutionMode.SANDBOX), live_enabled=False, now=NOW
            )
            self.assertFalse(decision.allowed)
            self.assertIn("requires an authorization", decision.reason)

            modes.grant_authorization(
                session, mode=ExecutionMode.SANDBOX, granted_by="admin@example.com", hours=1, now=NOW
            )
            decision = modes.authorize(
                session, request(ExecutionMode.SANDBOX), live_enabled=False, now=NOW
            )
            self.assertTrue(decision.allowed)
            self.assertTrue(decision.routes_to_broker)
            self.assertIn("provider sandbox", decision.reason)

    def test_sandbox_refuses_zero_size(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.SANDBOX, granted_by="admin@example.com", hours=1, now=NOW
            )
            decision = modes.authorize(
                session, request(ExecutionMode.SANDBOX, size="0"), live_enabled=False, now=NOW
            )
            self.assertFalse(decision.allowed)
            self.assertIn("positive size", decision.reason)

    def test_paper_authorization_expires(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.PAPER, granted_by="admin@example.com", hours=1, now=NOW
            )
            decision = modes.authorize(
                session,
                request(ExecutionMode.PAPER),
                live_enabled=False,
                now=NOW + timedelta(hours=2),
            )
            self.assertFalse(decision.allowed)
            self.assertIn("requires an authorization", decision.reason)

    def test_revoked_authorization_stops_execution(self) -> None:
        with SessionLocal() as session:
            grant = modes.grant_authorization(
                session, mode=ExecutionMode.SANDBOX, granted_by="admin@example.com", hours=4, now=NOW
            )
            modes.revoke_authorization(session, grant.id, actor="admin@example.com", now=NOW)
            decision = modes.authorize(session, request(ExecutionMode.SANDBOX), live_enabled=False, now=NOW)
            self.assertFalse(decision.allowed)

    def test_live_is_refused_when_the_operator_flag_is_off(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.LIVE, granted_by="admin@example.com", hours=4, now=NOW
            )
            decision = modes.authorize(session, request(ExecutionMode.LIVE), live_enabled=False, now=NOW)
            self.assertFalse(decision.allowed)
            self.assertFalse(decision.routes_to_broker)
            self.assertIn("live_trading_enabled", decision.reason)

    def test_live_is_refused_without_risk_approval(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.LIVE, granted_by="admin@example.com", hours=4, now=NOW
            )
            decision = modes.authorize(
                session, request(ExecutionMode.LIVE, approved=False), live_enabled=True, now=NOW
            )
            self.assertFalse(decision.allowed)
            self.assertIn("Risk Guardian approval", decision.reason)

    def test_live_is_refused_without_authorization(self) -> None:
        with SessionLocal() as session:
            decision = modes.authorize(session, request(ExecutionMode.LIVE), live_enabled=True, now=NOW)
            self.assertFalse(decision.allowed)
            self.assertIn("authorization", decision.reason)

    def test_live_is_refused_during_an_emergency_stop(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.LIVE, granted_by="admin@example.com", hours=4, now=NOW
            )
            set_emergency_stop(session, active=True, actor="ops@example.com", reason="drill", now=NOW)
            decision = modes.authorize(session, request(ExecutionMode.LIVE), live_enabled=True, now=NOW)
            self.assertFalse(decision.allowed)
            self.assertIn("Emergency stop", decision.reason)

    def test_live_allows_only_when_every_gate_agrees(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.LIVE, granted_by="admin@example.com", hours=4, now=NOW
            )
            decision = modes.authorize(session, request(ExecutionMode.LIVE), live_enabled=True, now=NOW)
            self.assertTrue(decision.allowed)
            self.assertTrue(decision.routes_to_broker)

    def test_zero_size_is_refused_for_live(self) -> None:
        with SessionLocal() as session:
            modes.grant_authorization(
                session, mode=ExecutionMode.LIVE, granted_by="admin@example.com", hours=4, now=NOW
            )
            decision = modes.authorize(
                session, request(ExecutionMode.LIVE, size="0"), live_enabled=True, now=NOW
            )
            self.assertFalse(decision.allowed)
            self.assertIn("size_positive", decision.reason)

    def test_set_mode_to_live_is_refused_by_default(self) -> None:
        with SessionLocal() as session:
            decision = modes.set_mode(
                session,
                ExecutionMode.LIVE,
                actor="ops@example.com",
                reason="attempt",
                live_enabled=False,
                now=NOW,
            )
            self.assertFalse(decision.allowed)
            self.assertIs(modes.current_mode(session), ExecutionMode.RESEARCH)

    def test_set_mode_records_the_change(self) -> None:
        with SessionLocal() as session:
            decision = modes.set_mode(
                session,
                ExecutionMode.PAPER,
                actor="ops@example.com",
                reason="drill",
                live_enabled=False,
                now=NOW,
            )
            self.assertTrue(decision.allowed)
            self.assertIs(modes.current_mode(session), ExecutionMode.PAPER)
            events = session.query(ExecutionModeEvent).all()
            self.assertTrue(any(event.mode == "paper" and event.allowed for event in events))

    def test_every_decision_is_recorded(self) -> None:
        with SessionLocal() as session:
            modes.authorize(session, request(ExecutionMode.RESEARCH), live_enabled=False, now=NOW)
            modes.authorize(session, request(ExecutionMode.LIVE), live_enabled=False, now=NOW)
            self.assertEqual(session.query(ExecutionModeEvent).count(), 2)

    def test_authorization_bounds_are_enforced(self) -> None:
        with SessionLocal() as session:
            with self.assertRaises(modes.ExecutionError):
                modes.grant_authorization(
                    session, mode=ExecutionMode.PAPER, granted_by="a@b.c", hours=0, now=NOW
                )
            with self.assertRaises(modes.ExecutionError):
                modes.grant_authorization(
                    session, mode=ExecutionMode.PAPER, granted_by="a@b.c", hours=200, now=NOW
                )
            with self.assertRaises(modes.ExecutionError):
                modes.grant_authorization(
                    session, mode=ExecutionMode.RESEARCH, granted_by="a@b.c", hours=1, now=NOW
                )

    def test_emergency_stop_flag_is_independent_of_mode(self) -> None:
        with SessionLocal() as session:
            self.assertFalse(emergency_stop_active(session))
            set_emergency_stop(session, active=True, actor="ops@example.com", reason="drill", now=NOW)
            self.assertTrue(emergency_stop_active(session))


if __name__ == "__main__":
    unittest.main()
