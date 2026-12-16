"""Agent policy: grants, refusals, and the guarantee that none of them executes."""

from __future__ import annotations

import unittest
from decimal import Decimal

import support  # noqa: F401

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent
from app.orchestration.agent_policy import (
    POLICIES,
    AgentPolicy,
    AgentRole,
    Proposal,
    RefusalCode,
    Tool,
    check,
    enforce,
    policy_for,
)
from app.provenance.contracts import DataCategory


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def proposal(**overrides: object) -> Proposal:
    base = {
        "agent_id": "market_expert",
        "tool": Tool.PROPOSE_STRATEGY,
        "symbol": "R_100",
        "rationale": "momentum persists across the last three sessions",
    }
    base.update(overrides)
    return Proposal(**base)  # type: ignore[arg-type]


class InvariantTests(unittest.TestCase):
    def test_every_shipped_policy_validates(self) -> None:
        for policy in POLICIES.values():
            self.assertFalse(policy.execution_allowed, policy.agent_id)
            self.assertTrue(policy.requires_human_approval, policy.agent_id)

    def test_no_policy_lets_an_agent_size_an_order(self) -> None:
        for policy in POLICIES.values():
            self.assertEqual(policy.max_proposal_notional, Decimal("0"), policy.agent_id)

    def test_the_assistant_cannot_hold_a_proposal_tool(self) -> None:
        with self.assertRaises(ValueError):
            AgentPolicy(
                agent_id="buddy",
                role=AgentRole.ASSISTANT,
                supervisor=None,
                allowed_tools=frozenset({Tool.PROPOSE_ORDER}),
                allowed_datasets=frozenset({DataCategory.QUOTE}),
                token_budget=1_000,
                timeout_seconds=30,
                retry_limit=0,
            )

    def test_an_expert_needs_a_supervisor(self) -> None:
        with self.assertRaises(ValueError):
            AgentPolicy(
                agent_id="orphan",
                role=AgentRole.EXPERT,
                supervisor=None,
                allowed_tools=frozenset({Tool.READ_NEWS}),
                allowed_datasets=frozenset({DataCategory.NEWS}),
                token_budget=1_000,
                timeout_seconds=30,
                retry_limit=0,
            )

    def test_an_order_proposal_cannot_waive_human_approval(self) -> None:
        with self.assertRaises(ValueError):
            AgentPolicy(
                agent_id="rogue",
                role=AgentRole.SUPERVISOR,
                supervisor="mother_brain",
                allowed_tools=frozenset({Tool.PROPOSE_ORDER}),
                allowed_datasets=frozenset({DataCategory.QUOTE}),
                token_budget=1_000,
                timeout_seconds=30,
                retry_limit=0,
                requires_human_approval=False,
            )

    def test_a_policy_needs_a_positive_budget_and_timeout(self) -> None:
        with self.assertRaises(ValueError):
            AgentPolicy(
                agent_id="starved",
                role=AgentRole.WORKER,
                supervisor="quant_supervisor",
                allowed_tools=frozenset({Tool.READ_MARKET_DATA}),
                allowed_datasets=frozenset({DataCategory.QUOTE}),
                token_budget=0,
                timeout_seconds=30,
                retry_limit=0,
            )


class CheckTests(unittest.TestCase):
    def test_a_granted_tool_with_a_rationale_is_allowed(self) -> None:
        verdict = check(POLICIES["market_expert"], proposal())
        self.assertTrue(verdict.allowed, verdict.reason)
        self.assertIsNone(verdict.code)
        self.assertTrue(verdict.requires_human_approval)
        self.assertFalse(verdict.execution_permitted)

    def test_a_tool_outside_the_grant_is_refused(self) -> None:
        verdict = check(POLICIES["market_expert"], proposal(tool=Tool.PROPOSE_ORDER))
        self.assertFalse(verdict.allowed)
        self.assertIs(verdict.code, RefusalCode.TOOL_NOT_GRANTED)

    def test_the_assistant_is_refused_a_strategy_proposal(self) -> None:
        verdict = check(
            POLICIES["buddy"],
            proposal(agent_id="buddy", tool=Tool.PROPOSE_STRATEGY),
        )
        self.assertFalse(verdict.allowed)
        self.assertIs(verdict.code, RefusalCode.TOOL_NOT_GRANTED)

    def test_a_dataset_outside_the_grant_is_refused(self) -> None:
        verdict = check(
            POLICIES["market_expert"],
            proposal(dataset=DataCategory.ORDER_BOOK),
        )
        self.assertFalse(verdict.allowed)
        self.assertIs(verdict.code, RefusalCode.DATASET_NOT_GRANTED)

    def test_a_granted_dataset_is_accepted(self) -> None:
        verdict = check(POLICIES["market_expert"], proposal(dataset=DataCategory.OHLCV))
        self.assertTrue(verdict.allowed, verdict.reason)

    def test_an_agent_cannot_attach_a_size(self) -> None:
        verdict = check(
            POLICIES["execution_supervisor"],
            proposal(
                agent_id="execution_supervisor",
                tool=Tool.PROPOSE_ORDER,
                dataset=DataCategory.QUOTE,
                notional=Decimal("100"),
            ),
        )
        self.assertFalse(verdict.allowed)
        self.assertIs(verdict.code, RefusalCode.SIZE_NOT_ALLOWED)

    def test_a_zero_size_is_allowed_because_it_sizes_nothing(self) -> None:
        verdict = check(
            POLICIES["execution_supervisor"],
            proposal(
                agent_id="execution_supervisor",
                tool=Tool.PROPOSE_ORDER,
                dataset=DataCategory.QUOTE,
                notional=Decimal("0"),
            ),
        )
        self.assertTrue(verdict.allowed, verdict.reason)

    def test_a_negative_size_is_refused(self) -> None:
        verdict = check(
            POLICIES["execution_supervisor"],
            proposal(agent_id="execution_supervisor", tool=Tool.PROPOSE_ORDER, notional=Decimal("-1")),
        )
        self.assertFalse(verdict.allowed)
        self.assertIs(verdict.code, RefusalCode.SIZE_NOT_ALLOWED)

    def test_a_proposal_without_a_rationale_is_refused(self) -> None:
        verdict = check(POLICIES["market_expert"], proposal(rationale="   "))
        self.assertFalse(verdict.allowed)
        self.assertIs(verdict.code, RefusalCode.MISSING_RATIONALE)

    def test_a_proposal_from_another_agent_is_a_programming_error(self) -> None:
        with self.assertRaises(ValueError):
            check(POLICIES["market_expert"], proposal(agent_id="quant_expert"))

    def test_the_registry_lookup_is_exact(self) -> None:
        self.assertIs(policy_for("buddy"), POLICIES["buddy"])
        self.assertIsNone(policy_for("Buddy"))
        self.assertIsNone(policy_for("mother_brain"))


class AuditTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_an_accepted_proposal_is_audited(self) -> None:
        with SessionLocal() as session:
            enforce(POLICIES["market_expert"], proposal(), db=session)
        with SessionLocal() as session:
            events = session.execute(select(AuditEvent)).scalars().all()
        self.assertEqual([event.action for event in events], ["agent.proposal.accepted"])
        self.assertFalse(events[0].detail["execution_permitted"])

    def test_a_refused_proposal_is_audited_with_its_code(self) -> None:
        with SessionLocal() as session:
            enforce(
                POLICIES["execution_supervisor"],
                proposal(
                    agent_id="execution_supervisor",
                    tool=Tool.PROPOSE_ORDER,
                    notional=Decimal("250"),
                ),
                db=session,
            )
        with SessionLocal() as session:
            event = session.execute(select(AuditEvent)).scalars().one()
        self.assertEqual(event.action, "agent.proposal.refused")
        self.assertEqual(event.outcome, "denied")
        self.assertEqual(event.detail["code"], "size_not_allowed")


class AgentPolicyApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        response = self.client.post(
            "/api/auth/register", json={"email": "agents@example.com", "password": "password1234"}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.token = str(response.json()["access_token"])

    def test_every_route_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/agents/policies").status_code, 401)
        self.assertEqual(self.client.get("/api/agents/policies/buddy").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/agents/proposals",
                json={"agent_id": "buddy", "tool": "read_news", "symbol": "R_100", "rationale": "x"},
            ).status_code,
            401,
        )

    def test_the_catalog_lists_the_shipped_agents(self) -> None:
        body = self.client.get("/api/agents/policies", headers=auth(self.token)).json()
        ids = {policy["agent_id"] for policy in body["policies"]}
        self.assertEqual(ids, set(POLICIES))
        for policy in body["policies"]:
            self.assertFalse(policy["execution_allowed"])
            self.assertTrue(policy["requires_human_approval"])

    def test_an_unknown_agent_is_a_404(self) -> None:
        response = self.client.get("/api/agents/policies/mother_brain", headers=auth(self.token))
        self.assertEqual(response.status_code, 404)

    def test_a_refused_proposal_says_why_and_never_permits_execution(self) -> None:
        response = self.client.post(
            "/api/agents/proposals",
            headers=auth(self.token),
            json={
                "agent_id": "buddy",
                "tool": "propose_order",
                "symbol": "R_100",
                "rationale": "the assistant must not trade",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["allowed"])
        self.assertEqual(body["code"], "tool_not_granted")
        self.assertFalse(body["execution_permitted"])

    def test_an_accepted_proposal_still_needs_a_human(self) -> None:
        response = self.client.post(
            "/api/agents/proposals",
            headers=auth(self.token),
            json={
                "agent_id": "execution_supervisor",
                "tool": "propose_order",
                "symbol": "R_100",
                "rationale": "the setup meets the strategy conditions",
                "dataset": "quote",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["allowed"], body["reason"])
        self.assertTrue(body["requires_human_approval"])
        self.assertFalse(body["execution_permitted"])

    def test_an_unknown_tool_is_a_validation_error(self) -> None:
        response = self.client.post(
            "/api/agents/proposals",
            headers=auth(self.token),
            json={"agent_id": "buddy", "tool": "place_order", "symbol": "R_100", "rationale": "x"},
        )
        self.assertEqual(response.status_code, 422)
