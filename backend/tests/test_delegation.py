"""What a user's grant does and does not unlock.

The tests that matter are the refusals. A grant is easy to honour; the question is whether
the module stops an agent at the edge of its mandate, refuses money movement outright, and
keeps the risk gate in the path even when the user has waived approval.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.orchestration.delegation import (
    MAX_ELEVATION,
    AutonomyProfile,
    Delegation,
    Operation,
    Refusal,
    Request,
    authorize,
    profile_catalogue,
    revoke,
)

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)


def delegation(**overrides: object) -> Delegation:
    base: dict[str, object] = {
        "delegation_id": "dlg-1",
        "user_id": 7,
        "agent_id": "crypto-intelligence",
        "profile": AutonomyProfile.SEMI_AUTONOMOUS,
        "operations": frozenset(
            {Operation.READ_MARKET_DATA, Operation.PROPOSE_ORDER, Operation.CLOSE_POSITION}
        ),
        "venues": frozenset({"binance"}),
        "markets": frozenset({"BTCUSDT"}),
        "max_notional": Decimal("500"),
        "issued_at": NOW - timedelta(hours=1),
        "expires_at": NOW + timedelta(hours=8),
        "reason": "paper-trade the momentum study on one pair",
    }
    base.update(overrides)
    return Delegation(**base)  # type: ignore[arg-type]


def request(**overrides: object) -> Request:
    base: dict[str, object] = {
        "agent_id": "crypto-intelligence",
        "operation": Operation.PROPOSE_ORDER,
        "venue": "binance",
        "market": "BTCUSDT",
        "notional": Decimal("100"),
    }
    base.update(overrides)
    return Request(**base)  # type: ignore[arg-type]


class ConstructionTests(unittest.TestCase):
    def test_withdrawal_cannot_be_delegated_at_all(self) -> None:
        with self.assertRaises(ValueError) as caught:
            delegation(operations=frozenset({Operation.WITHDRAW}))
        self.assertIn("never be delegated", str(caught.exception))

    def test_a_fund_transfer_needs_a_separate_authorization_not_trading_permission(self) -> None:
        grant = delegation(operations=frozenset({Operation.READ_MARKET_DATA, Operation.TRANSFER_FUNDS}))
        decision = authorize(grant, request(operation=Operation.TRANSFER_FUNDS), now=NOW)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, Refusal.SEPARATELY_AUTHORIZED)

    def test_a_separately_authorized_transfer_is_evaluated_by_the_normal_policy(self) -> None:
        grant = delegation(operations=frozenset({Operation.READ_MARKET_DATA, Operation.TRANSFER_FUNDS}))
        decision = authorize(
            grant, request(operation=Operation.TRANSFER_FUNDS, separately_authorized=True), now=NOW
        )
        self.assertNotEqual(decision.code, Refusal.PROHIBITED_OPERATION)

    def test_research_only_cannot_grant_a_trade(self) -> None:
        with self.assertRaises(ValueError):
            delegation(profile=AutonomyProfile.RESEARCH_ONLY, operations=frozenset({Operation.PROPOSE_ORDER}))

    def test_an_empty_grant_or_empty_scope_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            delegation(operations=frozenset())
        with self.assertRaises(ValueError):
            delegation(venues=frozenset())
        with self.assertRaises(ValueError):
            delegation(markets=frozenset())
        with self.assertRaises(ValueError):
            delegation(reason="   ")

    def test_a_waiver_needs_a_waiving_profile_a_cap_and_an_expiry(self) -> None:
        with self.assertRaises(ValueError):
            delegation(waive_human_approval=True)  # SEMI_AUTONOMOUS may not waive
        with self.assertRaises(ValueError):
            delegation(
                profile=AutonomyProfile.AUTONOMOUS_WITHIN_APPROVED_SCOPE,
                waive_human_approval=True,
                max_notional=Decimal("0"),
                expires_at=None,
            )
        with self.assertRaises(ValueError):
            delegation(
                profile=AutonomyProfile.AUTONOMOUS_WITHIN_APPROVED_SCOPE,
                waive_human_approval=True,
                expires_at=None,
            )

    def test_a_temporary_elevation_is_bounded_in_time(self) -> None:
        with self.assertRaises(ValueError):
            delegation(
                profile=AutonomyProfile.TEMPORARY_ELEVATED_AUTHORIZATION,
                expires_at=NOW + MAX_ELEVATION + timedelta(minutes=1),
            )
        allowed = delegation(
            profile=AutonomyProfile.TEMPORARY_ELEVATED_AUTHORIZATION,
            expires_at=NOW + timedelta(hours=2),
        )
        self.assertTrue(allowed.active(NOW))

    def test_an_expiry_before_issue_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            delegation(expires_at=NOW - timedelta(hours=2))


class AuthorizeTests(unittest.TestCase):
    def test_a_request_inside_the_grant_is_allowed_but_still_needs_a_human(self) -> None:
        decision = authorize(delegation(), request(), now=NOW)
        self.assertTrue(decision.allowed)
        self.assertTrue(decision.requires_human_approval)
        self.assertFalse(decision.approval_waived_by_user)

    def test_the_risk_gate_and_the_execution_boundary_never_move(self) -> None:
        for grant in (
            delegation(profile=AutonomyProfile.SEMI_AUTONOMOUS),
            delegation(
                profile=AutonomyProfile.AUTONOMOUS_WITHIN_APPROVED_SCOPE,
                waive_human_approval=True,
            ),
            delegation(
                profile=AutonomyProfile.TEMPORARY_ELEVATED_AUTHORIZATION,
                waive_human_approval=True,
                expires_at=NOW + timedelta(hours=1),
            ),
        ):
            with self.subTest(profile=grant.profile.value):
                decision = authorize(grant, request(), now=NOW)
                self.assertTrue(decision.allowed)
                self.assertTrue(decision.risk_gate_required)
                self.assertFalse(decision.execution_permitted)

    def test_an_elevated_grant_with_a_stated_waiver_removes_only_the_approval(self) -> None:
        grant = delegation(
            profile=AutonomyProfile.AUTONOMOUS_WITHIN_APPROVED_SCOPE,
            waive_human_approval=True,
        )
        decision = authorize(grant, request(), now=NOW)
        self.assertTrue(decision.allowed)
        self.assertFalse(decision.requires_human_approval)
        self.assertTrue(decision.approval_waived_by_user)
        self.assertTrue(decision.risk_gate_required)

    def test_an_operation_outside_the_grant_is_refused(self) -> None:
        decision = authorize(delegation(), request(operation=Operation.ADJUST_STRATEGY), now=NOW)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, Refusal.OPERATION_NOT_GRANTED)

    def test_another_venue_is_refused(self) -> None:
        decision = authorize(delegation(), request(venue="okx"), now=NOW)
        self.assertEqual(decision.code, Refusal.VENUE_NOT_GRANTED)

    def test_another_market_is_refused(self) -> None:
        decision = authorize(delegation(), request(market="ETHUSDT"), now=NOW)
        self.assertEqual(decision.code, Refusal.MARKET_NOT_GRANTED)

    def test_a_wildcard_market_covers_every_symbol_on_the_named_venue(self) -> None:
        grant = delegation(markets=frozenset({"*"}))
        self.assertTrue(authorize(grant, request(market="SOLUSDT"), now=NOW).allowed)

    def test_a_notional_above_the_cap_is_refused(self) -> None:
        decision = authorize(delegation(), request(notional=Decimal("501")), now=NOW)
        self.assertEqual(decision.code, Refusal.NOTIONAL_ABOVE_LIMIT)

    def test_an_expired_grant_is_refused(self) -> None:
        decision = authorize(delegation(), request(), now=NOW + timedelta(hours=9))
        self.assertEqual(decision.code, Refusal.EXPIRED)

    def test_a_grant_that_has_not_started_is_refused(self) -> None:
        decision = authorize(delegation(issued_at=NOW + timedelta(hours=1)), request(), now=NOW)
        self.assertEqual(decision.code, Refusal.NOT_YET_VALID)

    def test_a_revoked_grant_is_refused_immediately(self) -> None:
        revoked = revoke(delegation(), now=NOW)
        self.assertFalse(revoked.active(NOW))
        self.assertEqual(authorize(revoked, request(), now=NOW).code, Refusal.REVOKED)

    def test_another_agent_cannot_use_this_grant(self) -> None:
        decision = authorize(delegation(), request(agent_id="forex-intelligence"), now=NOW)
        self.assertEqual(decision.code, Refusal.AGENT_MISMATCH)

    def test_a_research_grant_cannot_trade_even_if_asked(self) -> None:
        grant = delegation(
            profile=AutonomyProfile.RESEARCH_ONLY,
            operations=frozenset({Operation.READ_RESEARCH, Operation.PROPOSE_STRATEGY}),
        )
        decision = authorize(grant, request(operation=Operation.PROPOSE_ORDER), now=NOW)
        self.assertEqual(decision.code, Refusal.PROFILE_FORBIDS_TRADING)

    def test_a_withdrawal_request_is_refused_even_if_somehow_granted(self) -> None:
        grant = delegation()
        decision = authorize(grant, request(operation=Operation.WITHDRAW), now=NOW)
        self.assertEqual(decision.code, Refusal.PROHIBITED_OPERATION)

    def test_a_refusal_never_reports_execution(self) -> None:
        decision = authorize(delegation(), request(venue="okx"), now=NOW)
        self.assertTrue(decision.requires_human_approval)
        self.assertFalse(decision.execution_permitted)
        self.assertTrue(decision.risk_gate_required)


class CatalogueTests(unittest.TestCase):
    def test_every_profile_is_described_and_withdrawal_is_absent(self) -> None:
        catalogue = profile_catalogue()
        self.assertEqual(len(catalogue), len(AutonomyProfile))
        rendered = str(catalogue)
        self.assertNotIn("withdraw", rendered)
        self.assertNotIn("transfer", rendered)


if __name__ == "__main__":
    unittest.main()
