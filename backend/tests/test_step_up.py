"""Step-up authentication: a recent proof for actions that outlive a session.

The tests use the real TOTP implementation and a real database. Time is passed in
explicitly, so "the proof expired" is a fact about the code, not a race against the
clock.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, MfaCredential, User
from app.security import mfa, step_up, totp
from app.security.rbac import assign_role

PASSWORD = "password1234"
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def current_code(secret: str, moment: datetime | None = None) -> str:
    return totp.code_at(secret, moment or datetime.now(UTC))


class StepUpServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        response = self.client.post(
            "/api/auth/register", json={"email": "trader@example.com", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.user_id = int(response.json()["user"]["id"])

    def _enrol(self) -> str:
        with SessionLocal() as session:
            enrolment = mfa.enroll(session, self.user_id, "trader@example.com")
            mfa.confirm(session, self.user_id, totp.code_at(enrolment.secret, NOW), now=NOW)
        return enrolment.secret

    def test_an_account_without_a_factor_has_nothing_to_prove(self) -> None:
        with SessionLocal() as session:
            user = session.get(User, self.user_id)
            assert user is not None
            state = step_up.state(session, user.id, now=NOW)
            self.assertFalse(state.required)
            self.assertTrue(state.satisfied)
            step_up.require(session, user, action="live order submission", now=NOW)

    def test_a_fresh_proof_satisfies_the_requirement(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            state = step_up.state(session, self.user_id, now=NOW)
            self.assertTrue(state.required)
            self.assertTrue(state.satisfied)
            self.assertEqual(state.expires_at, NOW + timedelta(seconds=step_up.STEP_UP_WINDOW_SECONDS))

    def test_an_expired_proof_is_refused_and_audited(self) -> None:
        self._enrol()
        later = NOW + timedelta(seconds=step_up.STEP_UP_WINDOW_SECONDS + 1)
        with SessionLocal() as session:
            user = session.get(User, self.user_id)
            assert user is not None
            self.assertFalse(step_up.state(session, user.id, now=later).satisfied)
            with self.assertRaises(HTTPException) as caught:
                step_up.require(session, user, action="live order submission", now=later)
        self.assertEqual(caught.exception.status_code, 403)
        detail = caught.exception.detail
        assert isinstance(detail, dict)
        self.assertEqual(detail["code"], "step_up_required")

    def test_the_denial_is_written_to_the_audit_trail(self) -> None:
        self._enrol()
        later = NOW + timedelta(seconds=step_up.STEP_UP_WINDOW_SECONDS + 60)
        with SessionLocal() as session:
            user = session.get(User, self.user_id)
            assert user is not None
            with self.assertRaises(HTTPException):
                step_up.require(session, user, action="live order submission", now=later)
        with SessionLocal() as session:
            events = session.scalars(
                select(AuditEvent).where(AuditEvent.action == "auth.step_up.denied")
            ).all()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].actor_user_id, self.user_id)

    def test_a_confirmed_factor_with_no_proof_yet_is_unsatisfied(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            credential = session.scalar(
                select(MfaCredential).where(MfaCredential.user_id == self.user_id)
            )
            assert credential is not None
            credential.last_verified_at = None
            session.commit()
            self.assertFalse(step_up.state(session, self.user_id, now=NOW).satisfied)


class StepUpRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        self.token = self._register("trader@example.com")

    def _register(self, email: str) -> str:
        response = self.client.post(
            "/api/auth/register", json={"email": email, "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def _enrol(self) -> str:
        enrolled = self.client.post("/api/auth/mfa/enroll", headers=auth(self.token))
        self.assertEqual(enrolled.status_code, 200, enrolled.text)
        secret = str(enrolled.json()["secret"])
        confirmed = self.client.post(
            "/api/auth/mfa/confirm", headers=auth(self.token), json={"code": current_code(secret)}
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        return secret

    def test_the_status_reports_whether_a_proof_is_needed(self) -> None:
        before = self.client.get("/api/auth/mfa/status", headers=auth(self.token))
        self.assertEqual(before.status_code, 200, before.text)
        self.assertFalse(before.json()["step_up_required"])

        self._enrol()
        after = self.client.get("/api/auth/mfa/status", headers=auth(self.token))
        self.assertFalse(after.json()["step_up_required"])
        self.assertIsNotNone(after.json()["step_up_expires_at"])

    def test_step_up_refreshes_a_stale_proof(self) -> None:
        secret = self._enrol()
        with SessionLocal() as session:
            credential = session.scalar(
                select(MfaCredential).where(MfaCredential.last_verified_at.is_not(None))
            )
            assert credential is not None
            credential.last_verified_at = datetime.now(UTC) - timedelta(hours=3)
            credential.last_used_step = None
            session.commit()

        stale = self.client.get("/api/auth/mfa/status", headers=auth(self.token))
        self.assertTrue(stale.json()["step_up_required"])

        refreshed = self.client.post(
            "/api/auth/mfa/step-up", headers=auth(self.token), json={"code": current_code(secret)}
        )
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["method"], "totp")

        fresh = self.client.get("/api/auth/mfa/status", headers=auth(self.token))
        self.assertFalse(fresh.json()["step_up_required"])

    def test_a_wrong_code_does_not_refresh_the_proof(self) -> None:
        secret = self._enrol()
        with SessionLocal() as session:
            credential = session.scalar(
                select(MfaCredential).where(MfaCredential.last_verified_at.is_not(None))
            )
            assert credential is not None
            credential.last_verified_at = datetime.now(UTC) - timedelta(hours=3)
            session.commit()

        response = self.client.post(
            "/api/auth/mfa/step-up", headers=auth(self.token), json={"code": "000000"}
        )
        self.assertEqual(response.status_code, 401, response.text)

        still_stale = self.client.get("/api/auth/mfa/status", headers=auth(self.token))
        self.assertTrue(still_stale.json()["step_up_required"])

    def test_a_live_order_needs_a_fresh_proof(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            credential = session.scalar(
                select(MfaCredential).where(MfaCredential.last_verified_at.is_not(None))
            )
            assert credential is not None
            credential.last_verified_at = datetime.now(UTC) - timedelta(hours=3)
            session.commit()

        response = self.client.post(
            "/api/execution/orders",
            headers=auth(self.token),
            json={
                "division": "crypto",
                "symbol": "BTCUSD",
                "side": "buy",
                "order_type": "market",
                "quantity": "1",
                "mode": "live",
                "strategy_key": "momentum_v1",
                "agent_id": "market_expert",
                "risk_approval_ref": "risk-1",
                "idempotency_key": "step-up-live-1",
            },
        )
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "step_up_required")

    def test_a_paper_order_does_not_need_a_fresh_proof(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            credential = session.scalar(
                select(MfaCredential).where(MfaCredential.last_verified_at.is_not(None))
            )
            assert credential is not None
            credential.last_verified_at = datetime.now(UTC) - timedelta(hours=3)
            session.commit()

        response = self.client.post(
            "/api/execution/orders",
            headers=auth(self.token),
            json={
                "division": "crypto",
                "symbol": "BTCUSD",
                "side": "buy",
                "order_type": "market",
                "quantity": "1",
                "mode": "paper",
                "strategy_key": "momentum_v1",
                "agent_id": "market_expert",
                "risk_approval_ref": "risk-1",
                "idempotency_key": "step-up-paper-1",
            },
        )
        # Refused later by Hard Risk, which proves the step-up gate let it through.
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["code"], "risk_input_unavailable")


class StepUpOnPrivilegeChangeTests(unittest.TestCase):
    """Changing roles is a privilege change, so it takes a fresh proof too."""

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
        self.trader_id = self._register_user("trader@example.com")

    def _register_user(self, email: str) -> int:
        response = self.client.post(
            "/api/auth/register", json={"email": email, "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return int(response.json()["user"]["id"])

    def _register(self, email: str) -> str:
        response = self.client.post(
            "/api/auth/register", json={"email": email, "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def _enrol(self) -> None:
        enrolled = self.client.post("/api/auth/mfa/enroll", headers=auth(self.admin_token))
        secret = str(enrolled.json()["secret"])
        confirmed = self.client.post(
            "/api/auth/mfa/confirm",
            headers=auth(self.admin_token),
            json={"code": totp.code_at(secret, datetime.now(UTC))},
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)

    def test_a_stale_proof_blocks_a_role_change(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            credential = session.scalar(
                select(MfaCredential).where(MfaCredential.user_id == self.admin_id)
            )
            assert credential is not None
            credential.last_verified_at = datetime.now(UTC) - timedelta(hours=2)
            session.commit()

        response = self.client.put(
            f"/api/admin/users/{self.trader_id}/roles",
            headers=auth(self.admin_token),
            json={"roles": ["viewer"]},
        )
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "step_up_required")

    def test_a_fresh_proof_allows_the_change(self) -> None:
        self._enrol()
        response = self.client.put(
            f"/api/admin/users/{self.trader_id}/roles",
            headers=auth(self.admin_token),
            json={"roles": ["viewer"]},
        )
        self.assertEqual(response.status_code, 200, response.text)


if __name__ == "__main__":
    unittest.main()
