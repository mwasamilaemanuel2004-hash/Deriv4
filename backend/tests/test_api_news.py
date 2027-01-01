"""News API contract: authenticated, honest about sources, deterministic."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import support  # noqa: F401  (must be imported before app modules)

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, MarketEvent, User
from app.news.contracts import ConfirmationStatus, RawItem, SourceTier
from app.news.ecb_rss import EcbFeedError
from app.news.sec_edgar import SecEdgarError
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
        self.assertEqual(self.client.post("/api/news/collect/sec").status_code, 401)

    def test_sources_never_claim_a_connection(self) -> None:
        token = self.register()
        body = self.client.get("/api/news/sources", headers=auth(token)).json()
        self.assertEqual(body["summary"]["connected"], 0)
        for source in body["sources"]:
            self.assertFalse(source["connected"])
            self.assertIn(source["state"], {"unavailable", "credentials_missing"})
        self.assertIn("Only a successful, recent provider fetch", body["summary"]["note"])

    def test_configured_sec_source_stays_unverified_until_fetch(self) -> None:
        token = self.register()
        with (
            patch("app.api.news.settings.sec_user_agent", "MWASA contact ops@example.com"),
            patch("app.api.news.settings.sec_company_cik", "320193"),
        ):
            body = self.client.get("/api/news/sources", headers=auth(token)).json()
        sec = next(source for source in body["sources"] if source["key"] == "company_disclosures")
        self.assertEqual(sec["state"], "unavailable")
        self.assertFalse(sec["connected"])
        self.assertIn("not currently verified", sec["notes"])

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
        collect = self.client.post("/api/news/collect/sec", headers=auth(token))
        self.assertEqual(collect.status_code, 403)

    def test_sec_collection_requires_operator_configuration(self) -> None:
        token = self.admin_token()
        with (
            patch("app.api.news.settings.sec_user_agent", ""),
            patch("app.api.news.settings.sec_company_cik", ""),
        ):
            response = self.client.post("/api/news/collect/sec", headers=auth(token))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "SEC_EDGAR_NOT_CONFIGURED")

    def test_sec_collection_uses_existing_pipeline_and_store(self) -> None:
        token = self.admin_token()
        item = RawItem(
            source="sec_edgar",
            headline="SEC filing 8-K (0000123456-26-000001) submitted",
            body="Official SEC filing.",
            url="https://www.sec.gov/Archives/edgar/data/123456/000012345626000001/form8-k.htm",
            published_at=datetime(2026, 12, 30, tzinfo=UTC),
            tier=SourceTier.OFFICIAL,
            confirmation=ConfirmationStatus.OFFICIAL,
            symbols=("ACME",),
            divisions=("stocks",),
        )
        with (
            patch("app.api.news.settings.sec_user_agent", "MWASA contact ops@example.com"),
            patch("app.api.news.settings.sec_company_cik", "123456"),
            patch("app.api.news.fetch_company_submissions", return_value=[item]) as fetch,
        ):
            response = self.client.post("/api/news/collect/sec", headers=auth(token))
            source_status = self.client.get("/api/news/sources", headers=auth(token)).json()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items_received"], 1)
        self.assertEqual(response.json()["events_created"], 1)
        sec = next(source for source in source_status["sources"] if source["key"] == "company_disclosures")
        self.assertEqual(sec["state"], "connected")
        self.assertEqual(sec["freshness"], "fresh")
        self.assertIsNotNone(sec["last_success_at"])
        fetch.assert_called_once()
        with SessionLocal() as db:
            rows = db.execute(select(MarketEvent)).scalars().all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].source, "sec_edgar")

    def test_sec_rate_limit_is_exposed_as_provider_unavailable(self) -> None:
        token = self.admin_token()
        with (
            patch("app.api.news.settings.sec_user_agent", "MWASA contact ops@example.com"),
            patch("app.api.news.settings.sec_company_cik", "123456"),
            patch(
                "app.api.news.fetch_company_submissions",
                side_effect=SecEdgarError("SEC_HTTP_429"),
            ),
        ):
            response = self.client.post("/api/news/collect/sec", headers=auth(token))
            source_status = self.client.get("/api/news/sources", headers=auth(token)).json()

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], "SEC_HTTP_429")
        sec = next(source for source in source_status["sources"] if source["key"] == "company_disclosures")
        self.assertEqual(sec["state"], "unavailable")
        self.assertEqual(sec["last_error"], "SEC_HTTP_429")
        self.assertFalse(sec["connected"])

    def test_sec_source_becomes_stale_after_24_hours(self) -> None:
        token = self.admin_token()
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == "news-admin@example.com").one()
            db.add(
                AuditEvent(
                    actor_user_id=user.id,
                    action="news_source_collect",
                    resource_type="news_source",
                    resource_id="sec_edgar",
                    outcome="success",
                    detail={"items_received": 1},
                    created_at=datetime.now(UTC) - timedelta(hours=25),
                )
            )
            db.commit()

        with (
            patch("app.api.news.settings.sec_user_agent", "MWASA contact ops@example.com"),
            patch("app.api.news.settings.sec_company_cik", "123456"),
        ):
            body = self.client.get("/api/news/sources", headers=auth(token)).json()

        sec = next(source for source in body["sources"] if source["key"] == "company_disclosures")
        self.assertEqual(sec["state"], "unavailable")
        self.assertFalse(sec["connected"])
        self.assertEqual(sec["freshness"], "stale")
        self.assertIsNotNone(sec["last_success_at"])

    def test_sec_collection_failure_is_persisted_as_unavailable(self) -> None:
        token = self.admin_token()
        with (
            patch("app.api.news.settings.sec_user_agent", "MWASA contact ops@example.com"),
            patch("app.api.news.settings.sec_company_cik", "123456"),
            patch("app.api.news.fetch_company_submissions", side_effect=SecEdgarError("SEC_NETWORK_ERROR")),
        ):
            response = self.client.post("/api/news/collect/sec", headers=auth(token))
            source_status = self.client.get("/api/news/sources", headers=auth(token)).json()
        self.assertEqual(response.status_code, 502)
        sec = next(source for source in source_status["sources"] if source["key"] == "company_disclosures")
        self.assertEqual(sec["state"], "unavailable")
        self.assertEqual(sec["last_error"], "SEC_NETWORK_ERROR")
        self.assertEqual(sec["freshness"], "unverified")

    def test_correction_link_requires_existing_original_and_supersedes_it(self) -> None:
        token = self.admin_token()
        original = self.client.post(
            "/api/news/events",
            json={
                "source": "test.wire",
                "headline": "Federal Reserve announces emergency rate cut",
                "tier": "official",
                "confirmation": "official",
                "divisions": ["forex"],
                "event_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            },
            headers=auth(token),
        )
        self.assertEqual(original.status_code, 200, original.text)
        original_id = original.json()["record"]["event_id"]

        missing = self.client.post(
            "/api/news/events",
            json={
                "source": "test.wire",
                "headline": "Correction to missing source event",
                "correction_of": "does-not-exist",
            },
            headers=auth(token),
        )
        self.assertEqual(missing.status_code, 404)

        correction = self.client.post(
            "/api/news/events",
            json={
                "source": "test.wire",
                "headline": "Federal Reserve corrects its previous rate announcement",
                "tier": "official",
                "confirmation": "reported",
                "divisions": ["forex"],
                "correction_of": original_id,
            },
            headers=auth(token),
        )
        self.assertEqual(correction.status_code, 200, correction.text)
        self.assertEqual(correction.json()["record"]["correction_of"], original_id)
        assessment = self.client.get("/api/news/assessment?division=forex", headers=auth(token))
        self.assertEqual(assessment.status_code, 200, assessment.text)
        self.assertFalse(assessment.json()["hold"])
        assessed_ids = {event["event_id"] for event in assessment.json()["events"]}
        self.assertNotIn(original_id, assessed_ids)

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
        self.assertTrue(created.json()["stored"])
        listed = self.client.get("/api/news/events", headers=auth(token)).json()
        self.assertEqual(len(listed["events"]), 1)
        self.assertEqual(listed["events"][0]["category"], "supply_disruption")

    def test_ingest_persists_and_collapses_a_duplicate(self) -> None:
        token = self.admin_token()
        item = {
            "source": "test.wire",
            "headline": "ECB raises rates by 25 basis points",
            "tier": "primary_news",
            "confirmation": "reported",
        }
        first = self.client.post("/api/news/events", json=item, headers=auth(token))
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.post(
            "/api/news/events",
            json={**item, "confirmation": "official"},
            headers=auth(token),
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["duplicate"])
        self.assertFalse(second.json()["stored"])
        self.assertEqual(second.json()["record"]["event_id"], first.json()["record"]["event_id"])

        with SessionLocal() as db:
            rows = db.execute(select(MarketEvent)).scalars().all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].confirmation, "official")

    def test_a_stored_event_drives_the_assessment(self) -> None:
        token = self.admin_token()
        event_at = datetime.now(UTC) + timedelta(minutes=5)
        self.client.post(
            "/api/news/events",
            json={
                "source": "test.wire",
                "headline": "Federal Reserve announces emergency rate cut",
                "tier": "official",
                "confirmation": "official",
                "divisions": ["forex"],
                "event_at": event_at.isoformat(),
            },
            headers=auth(token),
        )
        body = self.client.get("/api/news/assessment?division=forex", headers=auth(token)).json()
        self.assertTrue(body["hold"], body)
        self.assertIn("release window", body["reason"])
        unrelated = self.client.get("/api/news/assessment?division=metals", headers=auth(token)).json()
        self.assertFalse(unrelated["hold"])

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


    def test_ecb_collection_records_events_and_recent_source_health(self) -> None:
        token = self.admin_token("ecb-news-admin@example.com")
        item = RawItem(
            source="ecb_press",
            headline="ECB monetary policy decisions",
            body="Official policy statement.",
            url="https://www.ecb.europa.eu/press/example",
            published_at=datetime.now(UTC) - timedelta(minutes=2),
            tier=SourceTier.OFFICIAL,
            confirmation=ConfirmationStatus.OFFICIAL,
            divisions=("forex", "stocks"),
        )
        with patch("app.api.news.fetch_press_releases", return_value=[item]):
            response = self.client.post("/api/news/collect/ecb", headers=auth(token))
            status = self.client.get("/api/news/sources", headers=auth(token)).json()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["source"], "ecb_press")
        self.assertEqual(response.json()["events_created"], 1)
        ecb = next(source for source in status["sources"] if source["key"] == "macro_official")
        self.assertEqual(ecb["state"], "connected")
        self.assertTrue(ecb["connected"])
        self.assertEqual(ecb["freshness"], "fresh")

    def test_ecb_collection_failure_is_audited_and_not_connected(self) -> None:
        token = self.admin_token("ecb-failure-admin@example.com")
        with patch(
            "app.api.news.fetch_press_releases",
            side_effect=EcbFeedError("ECB_HTTP_429"),
        ):
            response = self.client.post("/api/news/collect/ecb", headers=auth(token))
            status = self.client.get("/api/news/sources", headers=auth(token)).json()
        self.assertEqual(response.status_code, 502)
        ecb = next(source for source in status["sources"] if source["key"] == "macro_official")
        self.assertEqual(ecb["state"], "unavailable")
        self.assertFalse(ecb["connected"])
        self.assertEqual(ecb["last_error"], "ECB_HTTP_429")

    def test_openapi_exposes_the_news_routes(self) -> None:
        schema = self.client.get("/api/openapi.json").json()
        for path in (
            "/api/news/sources",
            "/api/news/categories",
            "/api/news/collect/sec",
            "/api/news/collect/ecb",
            "/api/news/analyze",
            "/api/news/events",
            "/api/news/assessment",
        ):
            self.assertIn(path, schema["paths"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
