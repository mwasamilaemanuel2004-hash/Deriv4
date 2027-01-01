"""Super Agent API tests.

The API is where an entitlement either holds or leaks. These tests check the
parts a client can see: authentication, role separation, token-level gating, bot
ownership isolation, approval separation, and that a mode cannot be selected just
by naming it.
"""

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Bot, SuperAgentEntitlement, User, UserRole
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class SuperAgentApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    # -- helpers --------------------------------------------------------

    def register(self, email: str, role: str | None = None) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        if role:
            with SessionLocal() as db:
                user = db.query(User).filter(User.email == email).one()
                db.query(UserRole).filter(UserRole.user_id == user.id).delete()
                assign_role(db, user.id, role)
                db.commit()
        return token

    def user_id(self, email: str) -> int:
        with SessionLocal() as db:
            return int(db.query(User).filter(User.email == email).one().id)

    def grant(self, admin_token: str, user_id: int, **overrides: object) -> dict[str, object]:
        payload: dict[str, object] = {"user_id": user_id, "token_level": 3, "reason": "api test"}
        payload.update(overrides)
        response = self.client.post("/api/super-agent/entitlements", headers=auth(admin_token), json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    # -- authentication and roles --------------------------------------

    def test_every_endpoint_requires_authentication(self) -> None:
        for method, path in (
            ("get", "/api/super-agent/catalog"),
            ("post", "/api/super-agent/entitlements"),
            ("get", "/api/super-agent/objectives"),
            ("post", "/api/super-agent/objectives"),
            ("get", "/api/super-agent/bots"),
            ("post", "/api/super-agent/bots/1/review"),
            ("get", "/api/super-agent/buddy/route?q=hello"),
            ("get", "/api/super-agent/quantum/claims"),
            ("get", "/api/security/crypto-inventory"),
        ):
            with self.subTest(path=path):
                response = self.client.post(path, json={}) if method == "post" else self.client.get(path)
                self.assertEqual(response.status_code, 401)

    def test_a_viewer_cannot_grant_entitlements(self) -> None:
        viewer = self.register("viewer-sa@example.com", "viewer")
        response = self.client.post(
            "/api/super-agent/entitlements",
            headers=auth(viewer),
            json={"user_id": self.user_id("viewer-sa@example.com"), "token_level": 3},
        )
        self.assertEqual(response.status_code, 403)

    # -- catalogue and gating ------------------------------------------

    def test_a_user_without_an_entitlement_sees_every_mode_blocked(self) -> None:
        token = self.register("plain-sa@example.com")
        response = self.client.get("/api/super-agent/catalog", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["token_level"])
        self.assertTrue(all(mode["state"] == "blocked" for mode in body["modes"]))
        self.assertTrue(all(not mode["entitled"] for mode in body["modes"]))
        self.assertEqual(body["financial_permissions"], ["trade.live", "trade.write"])

    def test_catalog_exposes_structured_skill_contracts_without_granting_execution(self) -> None:
        token = self.register("structured-skills@example.com")
        response = self.client.get("/api/super-agent/catalog", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        skills = {item["domain"]: item for item in response.json()["skills"]}

        trading = skills["trading"]
        self.assertEqual(trading["execution_mode"], "review_only")
        self.assertTrue(trading["audit_required"])
        self.assertEqual(trading["failure_policy"], "fail_closed")
        self.assertIn("risk.guardian", trading["dependencies"])
        self.assertNotIn("trade.write", trading["permissions"])
        self.assertNotIn("trade.live", trading["permissions"])

        ecommerce = skills["ecommerce"]
        self.assertTrue(ecommerce["requires_approval"])
        self.assertIn("publishing", ecommerce["approval_policy"])
        self.assertFalse(ecommerce["route_enabled"])
        self.assertEqual(ecommerce["probe_state"], "not_configured")
        self.assertIsNone(ecommerce["probe_passed"])

        betting = skills["betting"]
        self.assertEqual(betting["state"], "blocked")
        self.assertEqual(betting["execution_mode"], "blocked")
        self.assertFalse(betting["route_enabled"])
        self.assertEqual(betting["failure_policy"], "fail_closed")

    def test_level_two_activates_the_market_mode_but_not_super_agent(self) -> None:
        admin = self.register("admin-sa@example.com", "admin")
        member = self.register("level2-sa@example.com")
        self.grant(admin, self.user_id("level2-sa@example.com"), token_level=2)
        body = self.client.get("/api/super-agent/catalog", headers=auth(member)).json()
        modes = {mode["mode"]: mode for mode in body["modes"]}
        # Degraded, not active: portfolio intelligence is partial, and the mode
        # state is derived from its weakest capability rather than its label.
        self.assertEqual(modes["market_x100"]["state"], "degraded")
        partial = {
            item["key"] for item in modes["market_x100"]["capabilities"] if item["state"] == "degraded"
        }
        self.assertEqual(partial, {"portfolio_intelligence"})
        self.assertEqual(modes["super_agent"]["state"], "blocked")
        self.assertEqual(body["token_level"], 2)

    def test_level_three_activates_super_agent_but_the_trader_needs_an_opt_in(self) -> None:
        admin = self.register("admin-sa2@example.com", "admin")
        member = self.register("level3-sa@example.com")
        self.grant(admin, self.user_id("level3-sa@example.com"), token_level=3)
        modes = {
            mode["mode"]: mode
            for mode in self.client.get("/api/super-agent/catalog", headers=auth(member)).json()["modes"]
        }
        self.assertIn(modes["super_agent"]["state"], {"active", "degraded"})
        self.assertEqual(modes["super_agent_trader"]["state"], "blocked")
        self.assertTrue(modes["super_agent_trader"]["opt_in_required"])

    def test_the_trader_mode_still_reports_execution_as_review_only(self) -> None:
        admin = self.register("admin-sa3@example.com", "admin")
        member = self.register("trader-sa@example.com")
        self.grant(
            admin,
            self.user_id("trader-sa@example.com"),
            token_level=3,
            opt_in_modes=["super_agent_trader"],
        )
        modes = {
            mode["mode"]: mode
            for mode in self.client.get("/api/super-agent/catalog", headers=auth(member)).json()["modes"]
        }
        trader = modes["super_agent_trader"]
        self.assertTrue(trader["entitled"])
        review = {item["key"]: item for item in trader["capabilities"]}["execution_review"]
        self.assertTrue(review["touches_execution"])
        # Review is a read of the gateway; no capability is a submission right.
        self.assertNotIn("submit", " ".join(item["key"] for item in trader["capabilities"]))

    # -- objectives -----------------------------------------------------

    def test_an_objective_needs_an_entitlement_and_a_permitted_mode(self) -> None:
        token = self.register("objective-sa@example.com")
        response = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(token),
            json={"mode": "super_agent", "goal": "research the regime"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "no_entitlement")

    def test_a_level_one_token_cannot_open_a_super_agent_objective(self) -> None:
        admin = self.register("admin-sa4@example.com", "admin")
        member = self.register("level1-sa@example.com")
        self.grant(admin, self.user_id("level1-sa@example.com"), token_level=1)
        response = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(member),
            json={"mode": "super_agent", "goal": "research the regime"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "mode_not_permitted")

    def test_an_unknown_mode_is_a_validation_error(self) -> None:
        admin = self.register("admin-sa5@example.com", "admin")
        member = self.register("mode-sa@example.com")
        self.grant(admin, self.user_id("mode-sa@example.com"), token_level=3)
        response = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(member),
            json={"mode": "god_mode", "goal": "research the regime"},
        )
        self.assertEqual(response.status_code, 422)

    def test_an_admin_cannot_approve_an_objective_they_own(self) -> None:
        admin = self.register("admin-sa6b@example.com", "admin")
        self.grant(admin, self.user_id("admin-sa6b@example.com"), token_level=3)
        created = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(admin),
            json={"mode": "super_agent", "goal": "research the regime"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        # The admin holds governance.operate, so the refusal comes from the
        # service-level separation of duties rather than from a missing role.
        own = self.client.post(
            f"/api/super-agent/objectives/{created.json()['id']}/approve", headers=auth(admin)
        )
        self.assertEqual(own.status_code, 403)
        self.assertEqual(own.json()["detail"]["code"], "self_approval")

    def test_a_created_objective_waits_for_a_second_person(self) -> None:
        admin = self.register("admin-sa6@example.com", "admin")
        member = self.register("owner-sa@example.com")
        self.grant(admin, self.user_id("owner-sa@example.com"), token_level=3)
        created = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(member),
            json={"mode": "super_agent", "goal": "improve the bot configuration"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(body["status"], "awaiting_approval")
        self.assertEqual(body["evidence"]["executor"], "none")

        # The owner cannot approve their own objective, even as an admin.
        own = self.client.post(f"/api/super-agent/objectives/{body['id']}/approve", headers=auth(member))
        self.assertEqual(own.status_code, 403)

        approved = self.client.post(f"/api/super-agent/objectives/{body['id']}/approve", headers=auth(admin))
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "approved")
        self.assertEqual(approved.json()["approved_by"], self.user_id("admin-sa6@example.com"))

    def test_a_financial_target_is_answered_with_feasibility_not_optimism(self) -> None:
        admin = self.register("admin-sa7@example.com", "admin")
        member = self.register("growth-sa@example.com")
        self.grant(admin, self.user_id("growth-sa@example.com"), token_level=3)
        response = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(member),
            json={
                "mode": "super_agent",
                "goal": "grow the account ten times",
                "target": {"capital": 1000, "target": 10000, "months": 12},
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        feasibility = response.json()["feasibility"]
        self.assertEqual(feasibility["verdict"], "unsupported_by_evidence")
        self.assertIsNone(feasibility["risk_of_ruin"])
        self.assertTrue(feasibility["reasons"])

    def test_an_unknown_request_field_is_refused(self) -> None:
        admin = self.register("admin-sa8@example.com", "admin")
        member = self.register("strict-sa@example.com")
        self.grant(admin, self.user_id("strict-sa@example.com"), token_level=3)
        response = self.client.post(
            "/api/super-agent/objectives",
            headers=auth(member),
            json={"mode": "super_agent", "goal": "research", "live_trading": True},
        )
        self.assertEqual(response.status_code, 422)

    def test_a_user_only_sees_their_own_objectives(self) -> None:
        admin = self.register("admin-sa9@example.com", "admin")
        first = self.register("first-sa@example.com")
        second = self.register("second-sa@example.com")
        self.grant(admin, self.user_id("first-sa@example.com"), token_level=3)
        self.grant(admin, self.user_id("second-sa@example.com"), token_level=3)
        self.client.post(
            "/api/super-agent/objectives",
            headers=auth(first),
            json={"mode": "super_agent", "goal": "research one"},
        )
        listed = self.client.get("/api/super-agent/objectives", headers=auth(second)).json()
        self.assertEqual(listed["objectives"], [])

    # -- bots -----------------------------------------------------------

    def test_a_bot_belonging_to_someone_else_is_not_visible(self) -> None:
        admin = self.register("admin-sa10@example.com", "admin")
        self.register("botowner-sa@example.com")
        intruder = self.register("intruder-sa@example.com")
        owner_id = self.user_id("botowner-sa@example.com")
        self.grant(admin, owner_id, token_level=3)
        self.grant(admin, self.user_id("intruder-sa@example.com"), token_level=3)
        with SessionLocal() as db:
            bot = Bot(user_id=owner_id, name="owner-bot", division="crypto", status="paused", config={})
            db.add(bot)
            db.commit()
            bot_id = bot.id

        response = self.client.post(f"/api/super-agent/bots/{bot_id}/review", headers=auth(intruder))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["code"], "bot_not_found")

    def test_a_delegated_bot_can_be_reviewed_and_the_review_is_honest(self) -> None:
        admin = self.register("admin-sa11@example.com", "admin")
        owner = self.register("reviewer-sa@example.com")
        owner_id = self.user_id("reviewer-sa@example.com")
        with SessionLocal() as db:
            bot = Bot(user_id=owner_id, name="my-bot", division="crypto", status="paused", config={})
            db.add(bot)
            db.commit()
            bot_id = bot.id
        self.grant(admin, owner_id, token_level=2, bot_ids=[bot_id])

        response = self.client.post(f"/api/super-agent/bots/{bot_id}/review", headers=auth(owner))
        self.assertEqual(response.status_code, 200, response.text)
        review = response.json()["review"]
        self.assertEqual(review["verdict"], "needs_operator")
        self.assertEqual(review["proposals"], [])
        self.assertIn("no_strategy_version", {finding["code"] for finding in review["findings"]})

    # -- buddy, quantum, security --------------------------------------

    def test_buddy_routing_explains_the_limitation(self) -> None:
        token = self.register("buddy-sa@example.com")
        response = self.client.get(
            "/api/super-agent/buddy/route", headers=auth(token), params={"q": "double my capital in a year"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["route"]["intent"], "financial_objective")
        self.assertTrue(body["route"]["requires_approval"])
        self.assertFalse(body["permitted"])
        self.assertIn("does not include", body["entitlement_note"])

    def test_buddy_route_names_the_capabilities_that_would_answer_the_question(self) -> None:
        token = self.register("buddy-chart@example.com")
        response = self.client.get(
            "/api/super-agent/buddy/route",
            headers=auth(token),
            params={"q": "what environment is this chart in"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        steps = body["capabilities"]
        self.assertTrue(steps, "the route must name at least one capability")
        self.assertIn("market.chart_reading", {step["capability_id"] for step in steps})
        for step in steps:
            with self.subTest(capability=step["capability_id"]):
                self.assertIn("available", step)
                self.assertIn("read_only", step)

    def test_a_question_with_no_known_capability_says_so_instead_of_inventing_one(self) -> None:
        token = self.register("buddy-unknown@example.com")
        response = self.client.get(
            "/api/super-agent/buddy/route",
            headers=auth(token),
            params={"q": "explain the meaning of life"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        for step in response.json()["capabilities"]:
            with self.subTest(capability=step["capability_id"]):
                self.assertIn("reason", step)

    def test_quantum_claims_report_no_advantage_without_records(self) -> None:
        token = self.register("quantum-sa@example.com")
        response = self.client.get("/api/super-agent/quantum/claims", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["benchmark_groups"], [])
        self.assertEqual(body["runs"]["total"], 0)
        self.assertIn("No quantum advantage", body["note"])

    def test_the_crypto_inventory_states_it_is_not_quantum_safe(self) -> None:
        token = self.register("crypto-sa@example.com")
        response = self.client.get("/api/security/crypto-inventory", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["summary"]["quantum_safe"])
        self.assertIn("not quantum-safe", body["summary"]["statement"])
        self.assertIn("ML-KEM", body["standard_note"])

    # -- revocation -----------------------------------------------------

    def test_revocation_takes_effect_immediately(self) -> None:
        admin = self.register("admin-sa12@example.com", "admin")
        member = self.register("revoked-sa@example.com")
        grant = self.grant(admin, self.user_id("revoked-sa@example.com"), token_level=3)
        self.assertEqual(
            self.client.get("/api/super-agent/catalog", headers=auth(member)).json()["token_level"], 3
        )
        revoked = self.client.post(f"/api/super-agent/entitlements/{grant['id']}/revoke", headers=auth(admin))
        self.assertEqual(revoked.status_code, 200, revoked.text)
        body = self.client.get("/api/super-agent/catalog", headers=auth(member)).json()
        self.assertIsNone(body["token_level"])
        self.assertTrue(all(mode["state"] == "blocked" for mode in body["modes"]))

    def test_an_expired_entitlement_is_blocked(self) -> None:
        admin = self.register("admin-sa13@example.com", "admin")
        member = self.register("expired-sa@example.com")
        user_id = self.user_id("expired-sa@example.com")
        self.grant(admin, user_id, token_level=3)
        with SessionLocal() as db:
            row = db.query(SuperAgentEntitlement).filter(SuperAgentEntitlement.user_id == user_id).one()
            row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
            db.commit()
        body = self.client.get("/api/super-agent/catalog", headers=auth(member)).json()
        self.assertIsNone(body["token_level"])
