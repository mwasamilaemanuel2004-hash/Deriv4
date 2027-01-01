"""The HMACA endpoints: a registry anyone may read, recovery only for an operator."""

import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AgentTaskRun, Role, User, UserRole
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class HmacaApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str | None = None) -> str:
        """Register, then keep only ``role``. Every new account starts as a trader."""

        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            if role is None:
                return token
            for granted in db.query(UserRole).filter(UserRole.user_id == user.id).all():
                db.delete(granted)
            db.flush()
            assign_role(db, user.id, role)
            db.commit()
            names = {
                row.name
                for row in db.query(Role)
                .join(UserRole, UserRole.role_id == Role.id)
                .filter(UserRole.user_id == user.id)
            }
            self.assertEqual(names, {role})
        return token

    def test_the_registry_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/hmaca/teams").status_code, 401)

    def test_the_registry_lists_teams_with_their_evidence(self) -> None:
        token = self.register("hmaca-read@example.com", "viewer")
        response = self.client.get("/api/hmaca/teams", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertGreaterEqual(len(body["teams"]), 10)
        self.assertEqual(sum(body["counts"].values()), len(body["teams"]))
        for team in body["teams"]:
            self.assertIn(
                team["status"],
                {
                    "PLANNED",
                    "REGISTERED",
                    "IMPLEMENTED",
                    "ACTIVE",
                    "TESTED",
                    "VERIFIED",
                    "DEGRADED",
                    "BLOCKED",
                    "DISABLED",
                    "UNAVAILABLE",
                },
            )
            self.assertTrue(team["probes"], team["team_id"])
        self.assertIn("only the declared scope", body["note"])

    def test_one_team_can_be_read_and_an_unknown_one_is_404(self) -> None:
        token = self.register("hmaca-one@example.com", "viewer")
        found = self.client.get("/api/hmaca/teams/risk.guardian", headers=auth(token))
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json()["team_id"], "risk.guardian")

        missing = self.client.get("/api/hmaca/teams/nope", headers=auth(token))
        self.assertEqual(missing.status_code, 404)
        self.assertIn("unknown team", missing.json()["detail"])

    def test_a_viewer_cannot_delegate(self) -> None:
        token = self.register("hmaca-viewer@example.com", "viewer")
        response = self.client.post(
            "/api/hmaca/delegate",
            json={"plan": "market_review", "symbol": "R_100"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 403, response.text)
        with SessionLocal() as db:
            self.assertEqual(db.query(AgentTaskRun).count(), 0)

    def test_a_trader_can_delegate_a_fixed_plan(self) -> None:
        token = self.register("hmaca-ops@example.com", "trader")
        response = self.client.post(
            "/api/hmaca/delegate",
            json={"plan": "market_review", "symbol": "R_100"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["supervisor"], "market_supervisor")
        self.assertEqual(len(body["tasks"]), 1)
        self.assertEqual(body["refusals"], [])
        self.assertFalse(body["executed"])
        with SessionLocal() as db:
            runs = db.query(AgentTaskRun).all()
            self.assertEqual(len(runs), 1)
            self.assertIsNotNone(runs[0].user_id)

    def test_a_trader_can_request_a_coordinated_objective_review(self) -> None:
        token = self.register("hmaca-objective@example.com", "trader")
        response = self.client.post(
            "/api/hmaca/delegate/objective",
            json={
                "objective": "Comprehensive market, quant and capital risk review",
                "symbol": "R_100",
            },
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["supervisor"], "mother_brain")
        self.assertEqual(
            body["selected_supervisors"],
            ["market_supervisor", "quant_supervisor", "risk_supervisor"],
        )
        self.assertEqual(len(body["tasks"]), 3)
        self.assertFalse(body["executed"])
        self.assertFalse(body["execution_permitted"])
        self.assertTrue(body["correlation_id"])
        self.assertTrue(
            all(task["task_key"].startswith(body["correlation_id"][:12] + "-") for task in body["tasks"])
        )
        with SessionLocal() as db:
            runs = db.query(AgentTaskRun).all()
            self.assertEqual(len(runs), 3)
            self.assertTrue(all(run.correlation_id == body["correlation_id"] for run in runs))
            self.assertTrue(all(run.user_id is not None for run in runs))

    def test_a_user_can_retrieve_only_their_own_coordinated_trace(self) -> None:
        owner_token = self.register("hmaca-trace-owner@example.com", "trader")
        created = self.client.post(
            "/api/hmaca/delegate/objective",
            json={"objective": "Review market, quant and capital risk", "symbol": "R_100"},
            headers=auth(owner_token),
        )
        self.assertEqual(created.status_code, 200, created.text)
        correlation_id = created.json()["correlation_id"]

        owner_trace = self.client.get(
            f"/api/hmaca/traces/{correlation_id}",
            headers=auth(owner_token),
        )
        self.assertEqual(owner_trace.status_code, 200, owner_trace.text)
        self.assertEqual(owner_trace.json()["task_count"], 3)
        self.assertTrue(
            all(task["agent_id"] for task in owner_trace.json()["tasks"])
        )

        other_token = self.register("hmaca-trace-other@example.com", "viewer")
        foreign_trace = self.client.get(
            f"/api/hmaca/traces/{correlation_id}",
            headers=auth(other_token),
        )
        self.assertEqual(foreign_trace.status_code, 404, foreign_trace.text)

    def test_trace_endpoint_rejects_malformed_correlation_ids(self) -> None:
        token = self.register("hmaca-trace-invalid@example.com", "viewer")
        response = self.client.get("/api/hmaca/traces/not-a-trace", headers=auth(token))
        self.assertEqual(response.status_code, 422, response.text)

    def test_a_viewer_cannot_request_coordinated_objective_delegation(self) -> None:
        token = self.register("hmaca-objective-viewer@example.com", "viewer")
        response = self.client.post(
            "/api/hmaca/delegate/objective",
            json={"objective": "Review market and risk", "symbol": "R_100"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 403, response.text)
        with SessionLocal() as db:
            self.assertEqual(db.query(AgentTaskRun).count(), 0)

    def test_a_plan_name_outside_the_list_is_rejected(self) -> None:
        token = self.register("hmaca-bad@example.com", "trader")
        response = self.client.post(
            "/api/hmaca/delegate",
            json={"plan": "sell_everything", "symbol": "R_100"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 422, response.text)

    def test_the_capability_view_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/hmaca/capabilities").status_code, 401)

    def test_the_capability_view_labels_every_field_with_its_source(self) -> None:
        token = self.register("hmaca-cap@example.com", "viewer")
        response = self.client.get("/api/hmaca/capabilities", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["counts"]["fields_per_team"], 17)
        self.assertEqual(body["counts"]["teams_with_no_missing_field"], len(body["teams"]))
        for team in body["teams"]:
            self.assertEqual(team["missing"], [], team["team_id"])
            for name, field in team["fields"].items():
                self.assertIn(field["source"], {"measured", "declared", "not_tracked"}, name)

    def test_one_capability_record_can_be_read_and_an_unknown_one_is_404(self) -> None:
        token = self.register("hmaca-cap2@example.com", "viewer")
        found = self.client.get("/api/hmaca/capabilities/risk.guardian", headers=auth(token))
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json()["team_id"], "risk.guardian")
        missing = self.client.get("/api/hmaca/capabilities/nope.team", headers=auth(token))
        self.assertEqual(missing.status_code, 404)

    def test_recovery_assessment_is_readable_and_says_it_writes_nothing(self) -> None:
        token = self.register("hmaca-rec@example.com", "viewer")
        response = self.client.post("/api/hmaca/recovery/assess", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn("writes nothing", body["note"])
        self.assertIn("pending", body)

    def test_a_viewer_cannot_apply_recovery(self) -> None:
        token = self.register("hmaca-rec2@example.com", "viewer")
        response = self.client.post("/api/hmaca/recovery/apply", json={}, headers=auth(token))
        self.assertEqual(response.status_code, 403, response.text)

    def test_an_admin_can_apply_recovery_and_gets_the_scope_back(self) -> None:
        token = self.register("hmaca-rec3@example.com", "admin")
        response = self.client.post(
            "/api/hmaca/recovery/apply",
            json={"actions": ["reclaim_stale_runs"]},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual([step["action"] for step in body["actions"]], ["reclaim_stale_runs"])
        self.assertIn("place_order", body["forbidden"])

    def test_an_action_outside_the_allowlist_is_a_conflict_not_a_crash(self) -> None:
        token = self.register("hmaca-rec4@example.com", "admin")
        response = self.client.post(
            "/api/hmaca/recovery/apply",
            json={"actions": ["place_order"]},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("place_order", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
