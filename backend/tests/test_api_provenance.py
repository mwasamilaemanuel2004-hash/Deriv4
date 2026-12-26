"""Provenance API: authenticated, honest about categories, validates on write."""

from __future__ import annotations

import unittest

import support  # noqa: F401

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import User
from app.security import assign_role


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class ProvenanceApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)

    def operator_token(self, email: str = "prov@example.com") -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": "password1234"})
        self.assertEqual(response.status_code, 201, response.text)
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            assign_role(db, user.id, "admin")
            db.commit()
        return str(response.json()["access_token"])

    def payload(self, **overrides: object) -> dict[str, object]:
        body: dict[str, object] = {
            "source_id": "fred",
            "provider": "fred",
            "source_type": "statistical_agency",
            "data_category": "macro",
            "value": "3.4",
            "unit": "percent",
            "instrument": "US_CPI_YOY",
            "event_time": "2026-12-16T11:00:00Z",
            "retrieved_at": "2026-12-16T11:05:00Z",
        }
        body.update(overrides)
        return body

    def test_every_route_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/provenance/categories").status_code, 401)
        self.assertEqual(self.client.get("/api/provenance/readiness").status_code, 401)
        self.assertEqual(self.client.get("/api/provenance/observations").status_code, 401)
        self.assertEqual(self.client.post("/api/provenance/observations", json={}).status_code, 401)

    def test_the_matrix_answers_all_fourteen_categories(self) -> None:
        response = self.client.get("/api/provenance/categories", headers=auth(self.operator_token()))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(len(body["categories"]), 14)
        states = {row["category"]: row["state"] for row in body["categories"]}
        self.assertEqual(states["quote"], "active")
        self.assertEqual(states["ohlcv"], "active")
        self.assertEqual(states["macro"], "data_required")
        self.assertEqual(states["order_book"], "data_required")
        self.assertGreaterEqual(body["summary"]["data_required"], 8)
        self.assertIn("not a category with a supplier", body["note"])

    def test_readiness_refuses_to_invent_numbers(self) -> None:
        response = self.client.get("/api/provenance/readiness", headers=auth(self.operator_token()))
        self.assertEqual(response.status_code, 200, response.text)
        modules = {row["module"]: row for row in response.json()["modules"]}
        self.assertEqual(set(modules), {"macro", "options", "order_flow"})
        for row in modules.values():
            self.assertEqual(row["status"], "data_required")
            self.assertTrue(row["missing"])

    def test_a_valid_observation_is_stored_and_verified(self) -> None:
        token = self.operator_token()
        response = self.client.post("/api/provenance/observations", json=self.payload(), headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["stored"])
        self.assertFalse(body["duplicate"])
        self.assertEqual(body["validation"]["quality_status"], "verified")

    def test_a_missing_value_is_stored_as_null_and_marked_missing(self) -> None:
        token = self.operator_token()
        response = self.client.post(
            "/api/provenance/observations", json=self.payload(value=None), headers=auth(token)
        )
        body = response.json()
        self.assertIsNone(body["observation"]["value"])
        self.assertEqual(body["validation"]["quality_status"], "missing")

    def test_a_bad_unit_is_refused_by_the_validator_but_recorded(self) -> None:
        token = self.operator_token()
        response = self.client.post(
            "/api/provenance/observations", json=self.payload(unit="furlongs"), headers=auth(token)
        )
        body = response.json()
        self.assertEqual(body["validation"]["quality_status"], "invalid")
        self.assertTrue(any("unit_not_allowed" in issue for issue in body["validation"]["issues"]))

    def test_a_negative_price_is_invalid(self) -> None:
        token = self.operator_token()
        response = self.client.post(
            "/api/provenance/observations",
            json=self.payload(data_category="quote", unit="price", value="-5"),
            headers=auth(token),
        )
        self.assertIn("price_not_positive", response.json()["validation"]["issues"])

    def test_the_list_reflects_what_was_stored(self) -> None:
        token = self.operator_token()
        self.client.post("/api/provenance/observations", json=self.payload(), headers=auth(token))
        listing = self.client.get("/api/provenance/observations", headers=auth(token)).json()
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["observations"][0]["data_category"], "macro")

    def test_unknown_quality_filter_returns_nothing_not_everything(self) -> None:
        token = self.operator_token()
        self.client.post("/api/provenance/observations", json=self.payload(), headers=auth(token))
        listing = self.client.get(
            "/api/provenance/observations", params={"quality": "invalid"}, headers=auth(token)
        ).json()
        self.assertEqual(listing["count"], 0)

    def test_latency_is_exposed_and_measured(self) -> None:
        token = self.operator_token()
        self.client.get("/api/system/health")
        response = self.client.get("/api/system/latency", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn("this process only", body["scope"])
        http = next(row for row in body["stages"] if row["stage"] == "http")
        self.assertGreater(http["samples"], 0)


if __name__ == "__main__":
    unittest.main()
