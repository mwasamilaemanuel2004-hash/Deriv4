"""News API contract: authenticated, honest about sources, deterministic."""

from __future__ import annotations

import unittest

import support  # noqa: F401  (must be imported before app modules)

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import User
from app.security import assign_role


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class NewsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)

    def admin_token(self, email: str = "news-admin@example.com") -> str:
        token = self.register(email)
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            assign_role(db, user.id, "admin")
            db.commit()
        return token

    def register(self, email: str = "news@example.com") -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": "password1234"})
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def test_every_news_route_requires_authentication(self) -> None:
        for path in ("/api/news/sources", "/api/news/categories", "/api/news/events"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        self.assertEqual(self.client.post("/api/news/analyze", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/news/events", json={}).status_code, 401)

    def test_sources_never_claim_a_connection(self) -> None:
        token = self.register()
        body = self.client.get("/api/news/sources", headers=auth(token)).json()
        self.assertEqual(body["summary"]["connected"], 0)
        for source in body["sources"]:
            self.assertFalse(source["connected"])
            self.assertIn(source["state"], {"unavailable", "credentials_missing"})
        self.assertIn("No news adapter is authenticated", body["summary"]["note"])

    def test_categories_are_complete_and_mapped(self) -> None:
        token = self.register()
        body = self.client.get("/api/news/categories", headers=auth(token)).json()
        names = {entry["category"] for entry in body["categories"]}
        self.assertIn("monetary_policy", names)
        self.assertIn("supply_disruption", names)
        self.assertIn("other", names)
        self.assertGreater(body["hold_materiality"], 0)

    def test_analysis_is_deterministic_and_explains_itself(self) -> None:
        token = self.register()
        payload = {
            "source": "test.wire",
            "headline": "Federal Reserve cuts interest rate by 25 basis points",
            "tier": "official",
            "confirmation": "official",
            "divisions": ["forex"],
        }
        first = self.client.post("/api/news/analyze", json=payload, headers=auth(token))
        second = self.client.post("/api/news/analyze", json=payload, headers=auth(token))
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["record"]["event_id"], second.json()["record"]["event_id"])
        record = first.json()["record"]
        self.assertEqual(record["category"], "monetary_policy")
        self.assertGreaterEqual(len(record["scenarios"]), 2)
        self.assertIn("not forecasts", first.json()["disclaimer"])

    def test_an_unclassifiable_item_says_so(self) -> None:
        token = self.register()
        body = self.client.post(
            "/api/news/analyze",
            json={"source": "test.wire", "headline": "Local bakery wins a regional award"},
            headers=auth(token),
        ).json()
        self.assertEqual(body["record"]["category"], "other")
        self.assertTrue(any("no directional prior" in note for note in body["record"]["notes"]))

    def test_a_trader_cannot_ingest_an_event(self) -> None:
        token = self.register()
        response = self.client.post(
            "/api/news/events",
            json={"source": "test.wire", "headline": "Crude oil pipeline outage"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 403)

    def test_ingest_and_read_back(self) -> None:
        token = self.admin_token()
        created = self.client.post(
            "/api/news/events",
            json={
                "source": "test.wire",
                "headline": "Crude oil pipeline outage disrupts supply",
                "tier": "primary_news",
                "confirmation": "confirmed",
            },
            headers=auth(token),
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertFalse(created.json()["duplicate"])
        listed = self.client.get("/api/news/events", headers=auth(token)).json()
        self.assertEqual(len(listed["events"]), 1)
        self.assertEqual(listed["events"][0]["category"], "supply_disruption")

    def test_assessment_requires_a_known_division(self) -> None:
        token = self.register()
        self.assertEqual(self.client.get("/api/news/assessment", headers=auth(token)).status_code, 422)
        self.assertEqual(
            self.client.get("/api/news/assessment?division=bonds", headers=auth(token)).status_code,
            422,
        )
        ok = self.client.get("/api/news/assessment?division=forex", headers=auth(token))
        self.assertEqual(ok.status_code, 200)
        self.assertIn("hold", ok.json())

    def test_openapi_exposes_the_news_routes(self) -> None:
        schema = self.client.get("/api/openapi.json").json()
        for path in (
            "/api/news/sources",
            "/api/news/categories",
            "/api/news/analyze",
            "/api/news/events",
            "/api/news/assessment",
        ):
            self.assertIn(path, schema["paths"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
