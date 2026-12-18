"""The data-coverage endpoint reports licences, not connections."""

import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import User
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class DataSourceApiTests(unittest.TestCase):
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

    def test_the_listing_requires_authentication(self) -> None:
        response = self.client.get("/api/research/data-sources")
        self.assertEqual(response.status_code, 401, response.text)

    def test_the_listing_reports_every_division_and_source(self) -> None:
        token = self.register("coverage@example.com", "researcher")
        response = self.client.get("/api/research/data-sources", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()

        self.assertEqual(
            set(body["divisions"]),
            {"deriv", "forex", "crypto", "stocks", "commodities", "indices", "metals"},
        )
        self.assertEqual(body["divisions"]["forex"], ["hf_yllvar_fx"])
        self.assertEqual(body["divisions"]["deriv"], [])
        self.assertIn("is a live connection", body["note"])

        ids = {entry["id"] for entry in body["sources"]}
        self.assertIn("hf_yllvar_fx", ids)
        self.assertIn("deriv_synthetic_history", ids)

    def test_a_restricted_source_is_reported_as_restricted(self) -> None:
        token = self.register("coverage2@example.com", "researcher")
        response = self.client.get("/api/research/data-sources/hf_garyliuwen_syncster", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "LICENSE_RESTRICTED")
        self.assertNotIn("decision", body["usage"])

    def test_an_unknown_source_is_a_404_with_a_reason(self) -> None:
        token = self.register("coverage3@example.com", "researcher")
        response = self.client.get("/api/research/data-sources/nope", headers=auth(token))
        self.assertEqual(response.status_code, 404, response.text)
        self.assertIn("unknown data source", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
