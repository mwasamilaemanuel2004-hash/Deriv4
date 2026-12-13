"""API surface for intelligence and governance."""

import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, AutomationJob, ExecutionModeEvent, Incident, ResearchTask, User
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


class ChampionGovernanceApiTests(unittest.TestCase):
    """Demotion is a human governance decision with evidence attached."""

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

    def seed_champion(self) -> None:
        from datetime import UTC, datetime, timedelta

        from app.intelligence import champion
        from app.models import DriftObservation, StrategyEvaluation

        # The demotion window is measured against the real clock in the API.
        now = datetime.now(UTC) - timedelta(minutes=5)
        with SessionLocal() as db:
            row = StrategyEvaluation(
                strategy_key="trend.sma_cross",
                fingerprint="f1",
                division="deriv",
                symbol="R_100",
                dataset_version=1,
                dataset_hash="abc",
                sample_size=400,
                status="validated",
                in_sample_return=0.10,
                out_of_sample_return=0.08,
                walk_forward_positive=0.8,
                trades=20,
                gates={},
                reasons={},
                evidence={},
                created_at=now,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            champion.promote_if_eligible(db, row, now=now)
            for days in (2, 1):
                db.add(
                    DriftObservation(
                        division="deriv",
                        symbol="R_100",
                        strategy_key="trend.sma_cross",
                        metric="return",
                        baseline=0.2,
                        observed=-0.05,
                        delta=-0.25,
                        threshold=0.5,
                        verdict="degrading",
                        detail={},
                        created_at=now - timedelta(days=days),
                    )
                )
            db.commit()

    def test_researcher_cannot_demote_a_champion(self) -> None:
        self.seed_champion()
        token = self.register("researcher-demote@example.com", "researcher")
        response = self.client.post(
            "/api/intelligence/champions/deriv/R_100/demote",
            headers=auth(token),
            json={"reason": "I do not like the shape of the curve"},
        )
        self.assertEqual(response.status_code, 403)

    def test_demotion_with_evidence_is_recorded(self) -> None:
        self.seed_champion()
        token = self.register("risk-demote@example.com", "risk_operator")
        response = self.client.post(
            "/api/intelligence/champions/deriv/R_100/demote",
            headers=auth(token),
            json={"reason": "two degrading windows in the last fortnight"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["demoted"])
        self.assertEqual(body["degrading_observations"], 2)
        self.assertFalse(body["live_eligible"])

        history = self.client.get("/api/intelligence/champions/deriv/R_100/history", headers=auth(token))
        self.assertEqual(history.status_code, 200)
        actions = [event["action"] for event in history.json()["events"]]
        self.assertEqual(actions, ["demoted", "promoted"])

        with SessionLocal() as db:
            audit = db.query(AuditEvent).filter(AuditEvent.action == "intelligence.champion.demoted").one()
            self.assertEqual(audit.detail["division"], "deriv")

    def test_demoted_champion_is_reported_with_its_status(self) -> None:
        self.seed_champion()
        token = self.register("viewer-demote@example.com", "viewer")
        self.client.post(
            "/api/intelligence/champions/deriv/R_100/demote",
            headers=auth(self.register("risk-demote2@example.com", "risk_operator")),
            json={"reason": "two degrading windows in the last fortnight"},
        )
        response = self.client.get("/api/intelligence/champions/deriv/R_100", headers=auth(token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "demoted")
        self.assertFalse(response.json()["live_eligible"])

    def test_demotion_without_evidence_is_a_conflict(self) -> None:
        self.seed_champion()
        with SessionLocal() as db:
            db.query(__import__("app.models", fromlist=["DriftObservation"]).DriftObservation).delete()
            db.commit()
        token = self.register("risk-demote3@example.com", "risk_operator")
        response = self.client.post(
            "/api/intelligence/champions/deriv/R_100/demote",
            headers=auth(token),
            json={"reason": "removing it because I said so"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("degrading observation", response.json()["detail"])

    def test_force_requires_admin(self) -> None:
        self.seed_champion()
        operator = self.register("risk-force@example.com", "risk_operator")
        response = self.client.post(
            "/api/intelligence/champions/deriv/R_100/demote",
            headers=auth(operator),
            json={"reason": "operator override during an incident", "force": True},
        )
        self.assertEqual(response.status_code, 403)

        admin = self.register("admin-force@example.com", "admin")
        response = self.client.post(
            "/api/intelligence/champions/deriv/R_100/demote",
            headers=auth(admin),
            json={"reason": "operator override during an incident", "force": True},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["forced"])

    def test_summary_reports_data_integrity_and_unverified_providers(self) -> None:
        token = self.register("viewer-integrity@example.com", "viewer")
        body = self.client.get("/api/intelligence/summary", headers=auth(token)).json()
        integrity = body["data_integrity"]
        self.assertEqual(integrity["datasets"], 0)
        self.assertEqual(integrity["champion_events"], 0)
        providers = {row["provider"]: row for row in integrity["providers"]}
        self.assertEqual(providers["deriv"]["state"], "unverified")
        self.assertFalse(providers["deriv"]["retry_allowed"])
