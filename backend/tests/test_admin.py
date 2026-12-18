"""Administration routes: the administrator sees everything, and only they see this.

Two claims are checked here rather than assumed: that the ``admin`` role holds
every permission the system defines, and that a non-administrator cannot reach
the administration routes at all.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

import support  # noqa: F401

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, User
from app.security import totp
from app.security.rbac import PERMISSION_DESCRIPTIONS, assign_role, user_permissions

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class AdminAccessTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        self.admin_token = self._register("admin@example.com")
        with SessionLocal() as session:
            admin = session.scalar(select(User).where(User.email == "admin@example.com"))
            assert admin is not None
            assign_role(session, admin.id, "admin")
            session.commit()
            self.admin_id = admin.id
        self.trader_token = self._register("trader@example.com")

    def _register(self, email: str) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def test_the_admin_role_holds_every_defined_permission(self) -> None:
        with SessionLocal() as session:
            granted = user_permissions(session, self.admin_id)
        self.assertEqual(granted, set(PERMISSION_DESCRIPTIONS))

    def test_a_trader_cannot_reach_administration(self) -> None:
        for path in ["/api/admin/users", "/api/admin/roles"]:
            response = self.client.get(path, headers=auth(self.trader_token))
            self.assertEqual(response.status_code, 403, path)

    def test_administration_requires_a_token(self) -> None:
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)

    def test_the_administrator_lists_users_with_roles_and_mfa_state(self) -> None:
        response = self.client.get("/api/admin/users", headers=auth(self.admin_token))
        self.assertEqual(response.status_code, 200, response.text)
        rows = {row["email"]: row for row in response.json()}
        # Registration grants the default role, so the administrator holds both.
        self.assertIn("admin", rows["admin@example.com"]["roles"])
        self.assertEqual(rows["admin@example.com"]["permission_count"], len(PERMISSION_DESCRIPTIONS))
        self.assertEqual(rows["trader@example.com"]["roles"], ["trader"])
        self.assertFalse(rows["trader@example.com"]["mfa_verified"])

    def test_the_administrator_lists_roles_and_the_admin_role_is_complete(self) -> None:
        response = self.client.get("/api/admin/roles", headers=auth(self.admin_token))
        self.assertEqual(response.status_code, 200, response.text)
        roles = {row["name"]: row for row in response.json()}
        self.assertEqual(set(roles["admin"]["permissions"]), set(PERMISSION_DESCRIPTIONS))
        self.assertIn("trade.read", roles["viewer"]["permissions"])

    def test_roles_can_be_reassigned_and_take_effect(self) -> None:
        with SessionLocal() as session:
            trader = session.scalar(select(User).where(User.email == "trader@example.com"))
            assert trader is not None
            trader_id = trader.id
        response = self.client.put(
            f"/api/admin/users/{trader_id}/roles",
            headers=auth(self.admin_token),
            json={"roles": ["viewer"]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["roles"], ["viewer"])
        with SessionLocal() as session:
            granted = user_permissions(session, trader_id)
        self.assertIn("trade.read", granted)
        self.assertNotIn("trade.write", granted)

    def test_an_unknown_role_is_refused(self) -> None:
        with SessionLocal() as session:
            trader = session.scalar(select(User).where(User.email == "trader@example.com"))
            assert trader is not None
            trader_id = trader.id
        response = self.client.put(
            f"/api/admin/users/{trader_id}/roles",
            headers=auth(self.admin_token),
            json={"roles": ["wizard"]},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("wizard", response.json()["detail"])

    def test_an_administrator_cannot_remove_their_own_role(self) -> None:
        response = self.client.put(
            f"/api/admin/users/{self.admin_id}/roles",
            headers=auth(self.admin_token),
            json={"roles": ["trader"]},
        )
        self.assertEqual(response.status_code, 409)
        with SessionLocal() as session:
            self.assertIn("admin.users", user_permissions(session, self.admin_id))

    def test_an_administrator_can_reset_a_lost_second_factor(self) -> None:
        with SessionLocal() as session:
            trader = session.scalar(select(User).where(User.email == "trader@example.com"))
            assert trader is not None
            trader_id = trader.id

        enrolment = self.client.post("/api/auth/mfa/enroll", headers=auth(self.trader_token))
        self.assertEqual(enrolment.status_code, 200, enrolment.text)
        secret = enrolment.json()["secret"]
        confirmed = self.client.post(
            "/api/auth/mfa/confirm",
            headers=auth(self.trader_token),
            json={"code": totp.code_at(secret, datetime.now(UTC))},
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)

        blocked = self.client.post(
            "/api/auth/login", json={"email": "trader@example.com", "password": PASSWORD}
        ).json()
        self.assertTrue(blocked["mfa_required"])

        reset = self.client.post(f"/api/admin/users/{trader_id}/mfa/reset", headers=auth(self.admin_token))
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertTrue(reset.json()["mfa_removed"])

        recovered = self.client.post(
            "/api/auth/login", json={"email": "trader@example.com", "password": PASSWORD}
        ).json()
        self.assertFalse(recovered["mfa_required"])
        self.assertTrue(recovered["access_token"])

        with SessionLocal() as session:
            actions = {event.action for event in session.scalars(select(AuditEvent)).all()}
        self.assertIn("admin.mfa.reset", actions)

    def test_a_reset_on_an_account_without_a_factor_says_so(self) -> None:
        with SessionLocal() as session:
            trader = session.scalar(select(User).where(User.email == "trader@example.com"))
            assert trader is not None
            trader_id = trader.id
        response = self.client.post(f"/api/admin/users/{trader_id}/mfa/reset", headers=auth(self.admin_token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["mfa_removed"])

    def test_an_unknown_user_is_a_404(self) -> None:
        self.assertEqual(
            self.client.post("/api/admin/users/9999/mfa/reset", headers=auth(self.admin_token)).status_code,
            404,
        )

    def test_role_changes_are_audited(self) -> None:
        with SessionLocal() as session:
            trader = session.scalar(select(User).where(User.email == "trader@example.com"))
            assert trader is not None
            trader_id = trader.id
        self.client.put(
            f"/api/admin/users/{trader_id}/roles",
            headers=auth(self.admin_token),
            json={"roles": ["researcher"]},
        )
        with SessionLocal() as session:
            event = session.scalar(select(AuditEvent).where(AuditEvent.action == "admin.roles.update"))
        assert event is not None
        self.assertEqual(event.actor_user_id, self.admin_id)
        self.assertEqual(event.detail["after"], ["researcher"])


class AdminSeesEveryWorkspaceTests(unittest.TestCase):
    """The administrator reaches the other workspaces with the same token."""

    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        response = self.client.post(
            "/api/auth/register", json={"email": "admin@example.com", "password": PASSWORD}
        )
        self.token = str(response.json()["access_token"])
        with SessionLocal() as session:
            admin = session.scalar(select(User).where(User.email == "admin@example.com"))
            assert admin is not None
            assign_role(session, admin.id, "admin")
            session.commit()

    def test_the_access_route_reports_the_roles_and_permissions(self) -> None:
        response = self.client.get("/api/auth/access", headers=auth(self.token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn("admin", body["roles"])
        self.assertIn("admin.users", body["permissions"])
        self.assertEqual(len(body["permissions"]), len(PERMISSION_DESCRIPTIONS))

    def test_every_read_workspace_answers_the_administrator(self) -> None:
        for path in [
            "/api/system/health",
            "/api/system/integrations",
            "/api/system/audit-events",
            "/api/research/labs",
            "/api/governance/incidents",
            "/api/agents/policies",
            "/api/admin/users",
        ]:
            response = self.client.get(path, headers=auth(self.token))
            self.assertEqual(response.status_code, 200, f"{path}: {response.text[:200]}")
