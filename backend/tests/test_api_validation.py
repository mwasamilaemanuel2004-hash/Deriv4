import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.data import datasets
from app.database import SessionLocal
from app.main import app
from app.models import AutomationJob, User
from app.research.series import PriceSeries
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class ValidationApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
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

    def test_reads_require_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/validation/summary").status_code, 401)
        self.assertEqual(self.client.get("/api/validation/runs").status_code, 401)
        self.assertEqual(self.client.get("/api/system/divisions").status_code, 401)

    def test_trader_can_read_but_cannot_run_validation(self) -> None:
        token = self.register("trader@example.com", "trader")
        self.assertEqual(self.client.get("/api/validation/summary", headers=auth(token)).status_code, 200)
        response = self.client.post("/api/validation/run", headers=auth(token), json={"kind": "security"})
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/validation/jobs/anything/cancel", headers=auth(token))
        self.assertEqual(response.status_code, 403)

    def test_summary_reports_absent_worker_and_seven_divisions(self) -> None:
        token = self.register("admin@example.com", "admin")
        response = self.client.get("/api/validation/summary", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["worker"]["state"], "absent")
        self.assertEqual(len(body["divisions"]["divisions"]), 7)
        self.assertEqual(body["queue"]["jobs"], 0)
        self.assertIn("blockers", body)
        self.assertEqual(body["hardware"]["quantum"], "unavailable")
        self.assertEqual(body["counts"]["validation_runs"], 0)
        for kind in ("risk_scenarios", "security", "replay", "quantum_scaling", "ops.report"):
            self.assertIn(kind, body["validation"])

    def test_summary_reports_stored_datasets(self) -> None:
        token = self.register("admin2@example.com", "admin")
        prices = tuple(1000.0 + index for index in range(64))
        stamps = tuple(float(1_700_000_000 + 60 * index) for index in range(64))
        series = PriceSeries("R_100", "deriv", "test.api", prices, stamps)
        with SessionLocal() as db:
            datasets.ingest(db, series)
        body = self.client.get("/api/validation/summary", headers=auth(token)).json()
        self.assertEqual(len(body["datasets"]), 1)
        self.assertEqual(body["datasets"][0]["symbol"], "R_100")
        self.assertEqual(body["datasets"][0]["versions"], 1)
        deriv = next(row for row in body["divisions"]["divisions"] if row["division"] == "deriv")
        self.assertEqual(deriv["status"], "verified")

    def test_enqueue_creates_a_job_and_writes_an_audit_event(self) -> None:
        token = self.register("admin3@example.com", "admin")
        response = self.client.post("/api/validation/run", headers=auth(token), json={"kind": "security"})
        self.assertEqual(response.status_code, 202, response.text)
        body = response.json()
        self.assertEqual(body["kind"], "validation.security")
        self.assertEqual(body["status"], "pending")
        with SessionLocal() as db:
            job = db.query(AutomationJob).filter(AutomationJob.name == "validation-security").one()
            self.assertEqual(job.kind, "validation.security")
            self.assertTrue(job.enabled)
        summary = self.client.get("/api/validation/summary", headers=auth(token)).json()
        self.assertEqual(summary["queue"]["jobs"], 1)

    def test_enqueue_rejects_an_unknown_kind(self) -> None:
        token = self.register("admin4@example.com", "admin")
        response = self.client.post("/api/validation/run", headers=auth(token), json={"kind": "nonsense"})
        self.assertEqual(response.status_code, 422)

    def test_cancel_marks_the_job_disabled(self) -> None:
        token = self.register("admin5@example.com", "admin")
        self.client.post("/api/validation/run", headers=auth(token), json={"kind": "risk_scenarios"})
        response = self.client.post(
            "/api/validation/jobs/validation-risk_scenarios/cancel", headers=auth(token)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "disabled")
        with SessionLocal() as db:
            job = db.query(AutomationJob).filter(AutomationJob.name == "validation-risk_scenarios").one()
            self.assertFalse(job.enabled)

    def test_cancel_unknown_job_is_404(self) -> None:
        token = self.register("admin6@example.com", "admin")
        response = self.client.post("/api/validation/jobs/missing/cancel", headers=auth(token))
        self.assertEqual(response.status_code, 404)

    def test_runs_list_is_empty_before_anything_runs(self) -> None:
        token = self.register("admin7@example.com", "admin")
        response = self.client.get("/api/validation/runs", headers=auth(token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        self.assertEqual(self.client.get("/api/validation/runs/999", headers=auth(token)).status_code, 404)

    def test_divisions_endpoint_reports_no_adapter_for_forex(self) -> None:
        token = self.register("admin8@example.com", "admin")
        response = self.client.get("/api/system/divisions", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        forex = next(row for row in body["divisions"] if row["division"] == "forex")
        self.assertEqual(forex["status"], "no_adapter")
        self.assertEqual(forex["adapter_state"], "unavailable")
        self.assertEqual(body["usable"], [])


if __name__ == "__main__":
    unittest.main()
