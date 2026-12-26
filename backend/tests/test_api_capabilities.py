"""The capability endpoints: anyone may read, only an operator may activate."""

import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, CapabilityActivation, Role, User, UserRole
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class CapabilityApiTests(unittest.TestCase):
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

    def test_the_report_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/capabilities").status_code, 401)

    def test_a_viewer_reads_the_registry_and_nothing_is_active(self) -> None:
        token = self.register("cap-read@example.com", "viewer")
        response = self.client.get("/api/capabilities", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertGreaterEqual(len(body["skills"]), 10)
        self.assertIn("APPROVAL_REQUIRED", body["counts"])
        self.assertNotIn("ACTIVE", body["counts"])
        for skill in body["skills"]:
            self.assertIn("markets_detail", skill)
            self.assertTrue(skill["purpose"])

    def test_one_skill_can_be_read_and_an_unknown_one_is_404(self) -> None:
        token = self.register("cap-read2@example.com", "viewer")
        found = self.client.get("/api/capabilities/quant.indicators", headers=auth(token))
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json()["skill_id"], "quant.indicators")
        missing = self.client.get("/api/capabilities/nope", headers=auth(token))
        self.assertEqual(missing.status_code, 404)

    def test_the_activation_history_starts_empty(self) -> None:
        token = self.register("cap-read3@example.com", "viewer")
        response = self.client.get("/api/capabilities/activations", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), [])

    def test_a_viewer_cannot_activate(self) -> None:
        token = self.register("cap-viewer@example.com", "viewer")
        response = self.client.post(
            "/api/capabilities/quant.indicators/activate",
            json={"market": "forex", "scope": "read"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 403, response.text)
        with SessionLocal() as db:
            self.assertEqual(db.query(CapabilityActivation).count(), 0)

    def test_an_admin_activates_and_the_state_becomes_active(self) -> None:
        token = self.register("cap-admin@example.com", "admin")
        response = self.client.post(
            "/api/capabilities/quant.indicators/activate",
            json={"market": "forex", "scope": "read", "note": "read use in research"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["market"], "forex")
        report = self.client.get("/api/capabilities/quant.indicators", headers=auth(token)).json()
        states = {row["market"]: row["state"] for row in report["markets_detail"]}
        self.assertEqual(states["forex"], "ACTIVE")
        self.assertEqual(states["metals"], "APPROVAL_REQUIRED")
        with SessionLocal() as db:
            actions = {event.action for event in db.query(AuditEvent).all()}
        self.assertIn("capability.activated", actions)

    def test_live_scope_is_refused_over_http(self) -> None:
        token = self.register("cap-admin2@example.com", "admin")
        response = self.client.post(
            "/api/capabilities/quant.indicators/activate",
            json={"market": "forex", "scope": "live"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("live trading is disabled", response.json()["detail"])

    def test_an_admin_can_revoke_and_the_history_keeps_the_row(self) -> None:
        token = self.register("cap-admin3@example.com", "admin")
        self.client.post(
            "/api/capabilities/quant.indicators/activate",
            json={"market": "forex", "scope": "read"},
            headers=auth(token),
        )
        response = self.client.post(
            "/api/capabilities/quant.indicators/revoke",
            json={"market": "forex", "scope": "read"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNotNone(response.json()["revoked_at"])
        history = self.client.get("/api/capabilities/activations", headers=auth(token)).json()
        self.assertEqual(len(history), 1)
        report = self.client.get("/api/capabilities/quant.indicators", headers=auth(token)).json()
        states = {row["market"]: row["state"] for row in report["markets_detail"]}
        self.assertEqual(states["forex"], "APPROVAL_REQUIRED")

    def test_a_data_required_skill_is_refused_over_http(self) -> None:
        token = self.register("cap-admin4@example.com", "admin")
        response = self.client.post(
            "/api/capabilities/options.live_chain/activate",
            json={"market": "indices", "scope": "research"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("DATA_REQUIRED", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
