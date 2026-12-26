"""The generalist layer: what it answers, what it refuses, and what it refuses to claim.

The tests are about honesty as much as behaviour:

* an objective routes to the capabilities that can answer it;
* a capability that can act is refused, whatever its name looks like;
* a missing source is reported as empty or unavailable, never as a calm zero;
* every report says ``agi_claim: false`` and carries the scope that explains why.
"""

import unittest
from datetime import UTC, datetime

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.accounts import connections
from app.capabilities.registry import SKILLS
from app.database import SessionLocal
from app.intelligence import generalist
from app.main import app
from app.models import User

PASSWORD = "password1234"
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


class ClassificationTests(unittest.TestCase):
    def test_capital_questions_route_to_capital(self) -> None:
        for objective in (
            "How much money do I have at my exchanges?",
            "Nina hela ngapi kwenye broker?",
            "Show my account balance",
        ):
            self.assertEqual(generalist.classify(objective), generalist.Intent.CAPITAL, objective)

    def test_connectivity_questions_route_to_connectivity(self) -> None:
        self.assertEqual(
            generalist.classify("Which exchanges are connected and is market data fresh?"),
            generalist.Intent.CONNECTIVITY,
        )

    def test_an_edge_question_routes_to_the_edge_policy(self) -> None:
        self.assertEqual(
            generalist.classify("Can I beat the synthetic indices?"),
            generalist.Intent.EDGE,
        )

    def test_an_empty_objective_is_unknown(self) -> None:
        self.assertEqual(generalist.classify("   "), generalist.Intent.UNKNOWN)

    def test_an_unrelated_objective_still_gets_an_overview(self) -> None:
        self.assertEqual(generalist.classify("Tell me what this system is"), generalist.Intent.OVERVIEW)


class PlanTests(unittest.TestCase):
    def test_the_capital_plan_uses_the_connection_vault(self) -> None:
        steps = generalist.plan("How much capital do I have?")
        self.assertEqual([step.capability_id for step in steps], ["execution.connection_vault"])
        self.assertTrue(steps[0].available)

    def test_a_capability_that_can_act_is_refused(self) -> None:
        step = generalist.resolve("execution.submit_order")
        self.assertFalse(step.read_only)
        self.assertFalse(step.available)
        self.assertIn("registry", step.reason)

    def test_every_registered_skill_outside_the_allowlist_is_refused(self) -> None:
        for entry in SKILLS:
            if entry.skill_id in generalist.READ_ONLY_CAPABILITIES:
                continue
            step = generalist.resolve(entry.skill_id)
            self.assertFalse(step.available, entry.skill_id)
            self.assertIn("read-only allowlist", step.reason, entry.skill_id)

    def test_the_allowlist_contains_only_capabilities_the_registry_knows(self) -> None:
        known = {entry.skill_id for entry in SKILLS}
        self.assertEqual(generalist.READ_ONLY_CAPABILITIES - known, set())

    def test_an_unwired_capability_is_planned_but_not_run(self) -> None:
        saved = generalist.EXECUTORS
        try:
            generalist.EXECUTORS = tuple(executor for executor in saved if executor != "market.edge_evidence")
            step = generalist.resolve("market.edge_evidence")
        finally:
            generalist.EXECUTORS = saved
        self.assertTrue(step.read_only)
        self.assertFalse(step.available)
        self.assertIn("no executor", step.reason)


class ExecuteTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="generalist@example.com", password_hash="x")
            db.add(user)
            db.commit()
            self.user_id = user.id

    def test_an_overview_composes_several_capabilities(self) -> None:
        with SessionLocal() as db:
            report = generalist.execute(
                "Give me an overview of the platform", session=db, user_id=self.user_id, now=NOW
            )
        self.assertEqual(report.intent, generalist.Intent.OVERVIEW)
        self.assertGreaterEqual(len(report.findings), 4)
        statuses = {finding.capability_id: finding.status for finding in report.findings}
        self.assertEqual(statuses["platform.capability_inventory"], "ok")
        self.assertEqual(statuses["execution.connector_coverage"], "ok")
        self.assertEqual(statuses["market.edge_evidence"], "ok")

    def test_no_connection_is_empty_not_zero(self) -> None:
        with SessionLocal() as db:
            report = generalist.execute(
                "How much money do I have?", session=db, user_id=self.user_id, now=NOW
            )
        finding = report.findings[0]
        self.assertEqual(finding.status, "empty")
        self.assertIn("not connected", finding.note.lower())
        self.assertEqual(finding.detail["funded_capital"]["totals"], [])

    def test_an_unverified_connection_is_still_not_capital(self) -> None:
        with SessionLocal() as db:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="binance",
                credentials={"api_key": "key-abcd", "api_secret": "secret-abcd"},
                now=NOW,
            )
            report = generalist.execute(
                "How much money do I have?", session=db, user_id=self.user_id, now=NOW
            )
        finding = report.findings[0]
        self.assertEqual(finding.status, "empty")
        self.assertIn("not evidence of money", finding.note)
        self.assertEqual(finding.detail["funded_capital"]["verified_connections"], 0)

    def test_a_verified_connection_produces_capital(self) -> None:
        from tests.test_connections import API_KEY, SECRET, _serve, _VenueHandler

        server, base_url = _serve(_VenueHandler)
        try:
            with SessionLocal() as db:
                connections.connect(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    credentials={"api_key": API_KEY, "api_secret": SECRET},
                    now=NOW,
                )
                connections.verify(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    base_url=base_url,
                    now=NOW,
                )
                report = generalist.execute(
                    "How much money do I have?", session=db, user_id=self.user_id, now=NOW
                )
        finally:
            server.shutdown()
            server.server_close()
        finding = report.findings[0]
        self.assertEqual(finding.status, "ok")
        totals = {total["asset"]: total["amount"] for total in finding.detail["funded_capital"]["totals"]}
        self.assertEqual(totals["BTC"], "0.60000000")

    def test_risk_posture_is_empty_rather_than_falsely_calm(self) -> None:
        with SessionLocal() as db:
            report = generalist.execute("What is my risk posture?", session=db, user_id=self.user_id, now=NOW)
        finding = next(item for item in report.findings if item.capability_id == "risk.temperament")
        self.assertEqual(finding.status, "empty")
        self.assertIn("better than a calm one", finding.note)

    def test_every_report_disclaims_agi(self) -> None:
        with SessionLocal() as db:
            report = generalist.execute("Do anything", session=db, user_id=self.user_id, now=NOW)
        self.assertFalse(report.agi_claim)
        payload = report.as_dict()
        self.assertFalse(payload["agi_claim"])
        self.assertIn("not an artificial general intelligence", payload["scope"])
        self.assertIn("no world model", payload["scope"])

    def test_the_report_is_json_serialisable(self) -> None:
        import json

        with SessionLocal() as db:
            report = generalist.execute("Give me an overview", session=db, user_id=self.user_id, now=NOW)
        encoded = json.dumps(report.as_dict())
        self.assertIn('"agi_claim": false', encoded)

    def test_the_report_is_deterministic_for_the_same_input(self) -> None:
        with SessionLocal() as db:
            first = generalist.execute(
                "Give me an overview", session=db, user_id=self.user_id, now=NOW
            ).as_dict()
            second = generalist.execute(
                "Give me an overview", session=db, user_id=self.user_id, now=NOW
            ).as_dict()
        self.assertEqual(first, second)


class GeneralistApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def token(self) -> str:
        response = self.client.post(
            "/api/auth/register",
            json={"email": "generalist-api@example.com", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def test_the_endpoint_answers_and_disclaims_agi(self) -> None:
        token = self.token()
        response = self.client.post(
            "/api/intelligence/generalist",
            headers={"Authorization": f"Bearer {token}"},
            json={"objective": "How much capital do I have at my venues?"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["intent"], "capital")
        self.assertFalse(body["agi_claim"])
        self.assertIn("scope", body)

    def test_an_empty_objective_is_rejected(self) -> None:
        token = self.token()
        response = self.client.post(
            "/api/intelligence/generalist",
            headers={"Authorization": f"Bearer {token}"},
            json={"objective": ""},
        )
        self.assertEqual(response.status_code, 422)

    def test_the_endpoint_requires_authentication(self) -> None:
        response = self.client.post("/api/intelligence/generalist", json={"objective": "How much capital?"})
        self.assertIn(response.status_code, (401, 403))


class EvidenceIntentTests(unittest.TestCase):
    def test_backtest_and_taught_questions_route_to_evidence(self) -> None:
        for objective in (
            "Which taught skills survive a backtest on real data?",
            "Validate the golden cross rule with real data",
            "Nionyeshe ushahidi wa majaribio ya data halisi",
        ):
            self.assertEqual(generalist.classify(objective), generalist.Intent.EVIDENCE, objective)

    def test_the_evidence_plan_names_the_surface_and_the_edge_policy(self) -> None:
        steps = generalist.plan("Which taught rules survive a backtest?")
        self.assertEqual(
            [step.capability_id for step in steps],
            ["research.evidence_surface", "market.edge_evidence"],
        )
        self.assertTrue(all(step.available for step in steps))

    def test_the_surface_maps_sources_and_claims_without_claiming_a_result(self) -> None:
        finding = generalist._evidence_surface()
        self.assertEqual(finding.status, "ok")
        self.assertEqual(finding.detail["study_results_claimed"], 0)
        self.assertIn("crypto", finding.detail["divisions_with_a_licensed_source"])
        claims = finding.detail["taught_claims_awaiting_a_verdict"]
        self.assertTrue(claims)
        self.assertTrue(all(entry["state"] == "UNVALIDATED" for entry in claims))
        self.assertIn("not a measurement", finding.note)


if __name__ == "__main__":
    unittest.main()
