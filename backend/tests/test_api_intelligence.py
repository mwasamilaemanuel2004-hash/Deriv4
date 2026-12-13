"""API surface for intelligence and governance."""

import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AutomationJob, ExecutionModeEvent, Incident, ResearchTask, User
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class IntelligenceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str | None = None) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        if role:
            with SessionLocal() as db:
                user = db.query(User).filter(User.email == email).one()
                assign_role(db, user.id, role)
                db.commit()
        return token

    def test_endpoints_require_authentication(self) -> None:
        for path in (
            "/api/intelligence/summary",
            "/api/intelligence/tasks",
            "/api/intelligence/champions",
            "/api/governance/state",
            "/api/governance/incidents",
        ):
            self.assertEqual(self.client.get(path).status_code, 401, path)

    def test_viewer_reads_but_cannot_survey(self) -> None:
        token = self.register("viewer@example.com", "viewer")
        self.assertEqual(self.client.get("/api/intelligence/summary", headers=auth(token)).status_code, 200)
        self.assertEqual(self.client.post("/api/intelligence/survey", headers=auth(token)).status_code, 403)

    def test_researcher_survey_creates_tasks_and_jobs(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        response = self.client.post("/api/intelligence/survey", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["dispatched"], 5)
        with SessionLocal() as db:
            self.assertEqual(db.query(ResearchTask).count(), 5)
            self.assertEqual(db.query(AutomationJob).count(), 5)

        summary = self.client.get("/api/intelligence/summary", headers=auth(token)).json()
        self.assertEqual(summary["tasks"]["total"], 5)
        self.assertEqual(summary["live_eligible_champions"], 0)
        self.assertEqual(summary["champions"], [])

    def test_evaluate_enqueues_a_job(self) -> None:
        token = self.register("researcher2@example.com", "researcher")
        response = self.client.post(
            "/api/intelligence/evaluate",
            headers=auth(token),
            json={"division": "deriv", "symbol": "R_100", "strategy": "trend.sma_cross"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["queued"])
        with SessionLocal() as db:
            job = db.query(AutomationJob).one()
            self.assertEqual(job.kind, "intelligence.champion")
            self.assertEqual(job.priority, 40)

    def test_unknown_champion_is_404(self) -> None:
        token = self.register("viewer2@example.com", "viewer")
        response = self.client.get("/api/intelligence/champions/deriv/R_100", headers=auth(token))
        self.assertEqual(response.status_code, 404)

    def test_governance_state_reports_research_and_disabled_live(self) -> None:
        token = self.register("risk@example.com", "risk_operator")
        body = self.client.get("/api/governance/state", headers=auth(token)).json()
        self.assertEqual(body["execution_mode"], "research")
        self.assertFalse(body["live_trading_enabled"])
        self.assertFalse(body["emergency_stop"])

    def test_live_mode_change_is_refused(self) -> None:
        token = self.register("risk2@example.com", "risk_operator")
        response = self.client.post(
            "/api/governance/mode", headers=auth(token), json={"mode": "live", "reason": "attempt"}
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("live_trading_enabled", response.json()["detail"]["reason"])
        with SessionLocal() as db:
            event = db.query(ExecutionModeEvent).order_by(ExecutionModeEvent.id.desc()).first()
            assert event is not None
            self.assertFalse(event.allowed)

    def test_paper_mode_change_is_allowed_and_recorded(self) -> None:
        token = self.register("risk3@example.com", "risk_operator")
        response = self.client.post(
            "/api/governance/mode", headers=auth(token), json={"mode": "paper", "reason": "drill"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = self.client.get("/api/governance/state", headers=auth(token)).json()
        self.assertEqual(body["execution_mode"], "paper")

    def test_emergency_stop_requires_permission_and_records_an_incident(self) -> None:
        viewer = self.register("viewer3@example.com", "viewer")
        response = self.client.post(
            "/api/governance/emergency-stop",
            headers=auth(viewer),
            json={"active": True, "reason": "no rights"},
        )
        self.assertEqual(response.status_code, 403)

        operator = self.register("risk4@example.com", "risk_operator")
        response = self.client.post(
            "/api/governance/emergency-stop",
            headers=auth(operator),
            json={"active": True, "reason": "drill"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["emergency_stop"])
        with SessionLocal() as db:
            self.assertEqual(db.query(Incident).filter(Incident.key == "emergency_stop:engaged").count(), 1)

    def test_authorization_grant_requires_admin(self) -> None:
        operator = self.register("risk5@example.com", "risk_operator")
        response = self.client.post(
            "/api/governance/authorizations",
            headers=auth(operator),
            json={"mode": "live", "hours": 1, "reason": "attempt"},
        )
        self.assertEqual(response.status_code, 403)

        admin = self.register("admin2@example.com", "admin")
        response = self.client.post(
            "/api/governance/authorizations",
            headers=auth(admin),
            json={"mode": "live", "hours": 1, "reason": "review"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("does not enable it alone", response.json()["note"])

        # Even with an authorization the mode stays locked while the flag is off.
        response = self.client.post(
            "/api/governance/mode", headers=auth(admin), json={"mode": "live", "reason": "attempt"}
        )
        self.assertEqual(response.status_code, 409)

    def test_incident_lifecycle_endpoint(self) -> None:
        token = self.register("risk6@example.com", "risk_operator")
        created = self.client.post(
            "/api/governance/incidents",
            headers=auth(token),
            json={"key": "manual:1", "title": "Manual incident", "severity": "warning"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        incident_id = created.json()["id"]
        acknowledged = self.client.post(
            f"/api/governance/incidents/{incident_id}/acknowledge", headers=auth(token)
        )
        self.assertEqual(acknowledged.status_code, 200)
        resolved = self.client.post(
            f"/api/governance/incidents/{incident_id}/resolve",
            headers=auth(token),
            json={"note": "handled"},
        )
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(resolved.json()["status"], "resolved")
        listing = self.client.get("/api/governance/incidents", headers=auth(token)).json()
        self.assertEqual(listing["incidents"], [])
        with_history = self.client.get(
            "/api/governance/incidents?include_resolved=true", headers=auth(token)
        ).json()
        self.assertEqual(len(with_history["incidents"]), 1)


if __name__ == "__main__":
    unittest.main()
