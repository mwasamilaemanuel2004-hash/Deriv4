"""The agent runtime routes: permissions, honest statuses and no execution.

The route is a thin wrapper over the runtime, so these tests check the parts the
service tests cannot see: who may call it, what the response says, and that a
refusal comes back as a 201 with a refused status rather than an error that hides
the reason.
"""

from __future__ import annotations

import unittest

import support  # noqa: F401

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.database import SessionLocal
from app.main import app
from app.models import Order, User, UserRole
from app.security.rbac import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class AgentRuntimeRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        self.token = self._register("trader@example.com")

    def _register(self, email: str) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def _run(self, **overrides: object) -> dict[str, object]:
        payload = {
            "agent_id": "market_expert",
            "objective": "Review R_100",
            "steps": [
                {
                    "tool": "propose_strategy",
                    "symbol": "R_100",
                    "rationale": "volatility is inside its normal band",
                    "dataset": "ohlcv",
                }
            ],
        }
        payload.update(overrides)
        response = self.client.post("/api/agents/tasks", headers=auth(self.token), json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_a_task_runs_and_reports_a_waiting_proposal(self) -> None:
        body = self._run()
        self.assertEqual(body["status"], "awaiting_approval")
        self.assertEqual(body["pending_approvals"], 1)
        self.assertFalse(body["executed"])
        self.assertIn("human", str(body["note"]).lower())
        self.assertEqual(body["steps"][0]["outcome"], "proposed")

    def test_the_record_can_be_read_back(self) -> None:
        body = self._run()
        single = self.client.get(f"/api/agents/tasks/{body['task_key']}", headers=auth(self.token))
        self.assertEqual(single.status_code, 200, single.text)
        self.assertEqual(single.json()["task_key"], body["task_key"])

        listing = self.client.get("/api/agents/tasks", headers=auth(self.token))
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(len(listing.json()), 1)

    def test_task_history_and_detail_are_scoped_to_the_requesting_user(self) -> None:
        body = self._run()
        other_token = self._register("other-trader@example.com")

        foreign_list = self.client.get("/api/agents/tasks", headers=auth(other_token))
        self.assertEqual(foreign_list.status_code, 200, foreign_list.text)
        self.assertEqual(foreign_list.json(), [])

        foreign_detail = self.client.get(
            f"/api/agents/tasks/{body['task_key']}",
            headers=auth(other_token),
        )
        self.assertEqual(foreign_detail.status_code, 404, foreign_detail.text)

        owner_detail = self.client.get(
            f"/api/agents/tasks/{body['task_key']}",
            headers=auth(self.token),
        )
        self.assertEqual(owner_detail.status_code, 200, owner_detail.text)
        self.assertEqual(owner_detail.json()["correlation_id"], body["correlation_id"])

    def test_the_listing_can_be_filtered_by_status(self) -> None:
        self._run()
        self._run(
            agent_id="buddy",
            objective="Place an order",
            steps=[{"tool": "propose_order", "symbol": "R_100", "rationale": "looks good"}],
        )
        refused = self.client.get("/api/agents/tasks", params={"status": "refused"}, headers=auth(self.token))
        self.assertEqual(refused.status_code, 200, refused.text)
        self.assertEqual(len(refused.json()), 1)
        self.assertEqual(refused.json()[0]["agent_id"], "buddy")

    def test_a_refusal_is_reported_with_its_reason(self) -> None:
        body = self._run(
            agent_id="buddy",
            steps=[{"tool": "propose_order", "symbol": "R_100", "rationale": "looks good"}],
        )
        self.assertEqual(body["status"], "refused")
        self.assertEqual(body["steps"][0]["code"], "tool_not_granted")
        self.assertFalse(body["executed"])

    def test_an_unknown_status_filter_is_a_422(self) -> None:
        response = self.client.get("/api/agents/tasks", params={"status": "done"}, headers=auth(self.token))
        self.assertEqual(response.status_code, 422)

    def test_an_unknown_task_is_a_404(self) -> None:
        response = self.client.get("/api/agents/tasks/nope", headers=auth(self.token))
        self.assertEqual(response.status_code, 404)

    def test_an_unknown_agent_is_reported_not_hidden(self) -> None:
        body = self._run(agent_id="intruder")
        self.assertEqual(body["status"], "rejected")
        self.assertIn("unknown agent", str(body["error"]))

    def test_no_order_is_created_by_any_run(self) -> None:
        self._run()
        self._run(
            agent_id="execution_supervisor",
            steps=[
                {
                    "tool": "propose_order",
                    "symbol": "R_100",
                    "rationale": "momentum",
                    "notional": "25",
                }
            ],
        )
        with SessionLocal() as session:
            self.assertEqual(session.scalars(select(Order)).all(), [])

    def test_reading_needs_a_token(self) -> None:
        self.assertEqual(self.client.get("/api/agents/tasks").status_code, 401)

    def test_a_viewer_may_read_but_not_run(self) -> None:
        viewer_token = self._register("viewer@example.com")
        with SessionLocal() as session:
            viewer = session.scalar(select(User).where(User.email == "viewer@example.com"))
            assert viewer is not None
            # Registration grants the default role; a pure viewer holds only viewer.
            session.execute(delete(UserRole).where(UserRole.user_id == viewer.id))
            assign_role(session, viewer.id, "viewer")
            session.commit()

        read = self.client.get("/api/agents/tasks", headers=auth(viewer_token))
        self.assertEqual(read.status_code, 200, read.text)
        write = self.client.post(
            "/api/agents/tasks",
            headers=auth(viewer_token),
            json={
                "agent_id": "market_expert",
                "objective": "Review",
                "steps": [{"tool": "propose_strategy", "symbol": "R_100", "rationale": "x"}],
            },
        )
        self.assertEqual(write.status_code, 403)
        self.assertIn("agents.write", write.json()["detail"])

    def test_a_step_list_over_the_ceiling_is_a_422(self) -> None:
        response = self.client.post(
            "/api/agents/tasks",
            headers=auth(self.token),
            json={
                "agent_id": "market_expert",
                "objective": "Too many steps",
                "steps": [
                    {"tool": "propose_strategy", "symbol": "R_100", "rationale": "x"} for _ in range(13)
                ],
            },
        )
        self.assertEqual(response.status_code, 422)
