"""MFA end to end: enrolment, activation, sign-in, replay, recovery, disablement.

The clock is injected at the service layer so a replay, a drift and a lockout are
deterministic rather than timing-dependent. The API tests use the real clock and
compute the code the same way an authenticator application would.
"""

from __future__ import annotations

import base64
import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, MfaCredential, User
from app.security import mfa, totp
from app.security.crypto import decrypt_token

PASSWORD = "password1234"
NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def code_at(secret: str, moment: datetime) -> str:
    return totp.code_at(secret, moment)


def fresh_code(secret: str) -> str:
    """A code for the next step.

    Activation consumes the current step, so a sign-in that follows immediately
    must use the next one; that is the replay rule working, not a bug.
    """

    return totp.code_at(secret, datetime.now(UTC) + timedelta(seconds=30))


class TotpPrimitiveTests(unittest.TestCase):
    def test_the_implementation_matches_the_rfc_6238_vectors(self) -> None:
        # RFC 6238 appendix B, SHA-1 rows.
        secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
        for timestamp, expected in [
            (59, "287082"),
            (1111111109, "081804"),
            (1234567890, "005924"),
            (2000000000, "279037"),
        ]:
            moment = datetime.fromtimestamp(timestamp, UTC)
            self.assertEqual(code_at(secret, moment), expected, timestamp)

    def test_a_secret_is_base32_and_long_enough(self) -> None:
        secret = totp.generate_secret()
        self.assertEqual(len(secret), 32)
        self.assertTrue(set(secret) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"))

    def test_the_window_accepts_one_step_of_drift_and_refuses_two(self) -> None:
        secret = totp.generate_secret()
        previous = code_at(secret, NOW - timedelta(seconds=30))
        self.assertIsNotNone(totp.verify(secret, previous, NOW))
        stale = code_at(secret, NOW - timedelta(seconds=120))
        self.assertIsNone(totp.verify(secret, stale, NOW))

    def test_a_malformed_code_is_refused_without_raising(self) -> None:
        secret = totp.generate_secret()
        for bad in ["", "12345", "abcdef", "1234567"]:
            self.assertIsNone(totp.verify(secret, bad, NOW))

    def test_the_provisioning_uri_is_scannable(self) -> None:
        uri = totp.provisioning_uri("ABCDEF234567", "trader@example.com")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn("secret=ABCDEF234567", uri)
        self.assertIn("issuer=MWASA", uri)
        self.assertIn("period=30", uri)


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as session:
            user = User(email="mfa@example.com", password_hash="x")
            session.add(user)
            session.commit()
            self.user_id = user.id

    def _enrol(self) -> str:
        with SessionLocal() as session:
            return mfa.enroll(session, self.user_id, "mfa@example.com").secret

    def _activate(self, secret: str, moment: datetime = NOW) -> tuple[str, ...]:
        with SessionLocal() as session:
            return mfa.confirm(session, self.user_id, code_at(secret, moment), now=moment).recovery_codes

    def test_verification_is_declared_implemented(self) -> None:
        self.assertTrue(mfa.VERIFICATION_IMPLEMENTED)

    def test_the_secret_is_encrypted_at_rest(self) -> None:
        secret = self._enrol()
        with SessionLocal() as session:
            stored = session.scalar(select(MfaCredential).where(MfaCredential.user_id == self.user_id))
        assert stored is not None
        self.assertNotIn(secret, stored.secret_encrypted)
        self.assertEqual(decrypt_token(stored.secret_encrypted), secret)

    def test_a_pending_enrolment_is_not_enough_to_sign_in(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            self.assertFalse(mfa.is_required(session, self.user_id))
            with self.assertRaises(mfa.MfaNotEnrolled):
                mfa.verify(session, self.user_id, "123456", now=NOW)

    def test_confirmation_activates_and_issues_ten_recovery_codes(self) -> None:
        secret = self._enrol()
        codes = self._activate(secret)
        self.assertEqual(len(codes), 10)
        self.assertEqual(len(set(codes)), 10)
        with SessionLocal() as session:
            self.assertTrue(mfa.is_required(session, self.user_id))
            status = mfa.get_mfa_status(session, self.user_id)
        self.assertEqual(status.recovery_codes_remaining, 10)
        self.assertTrue(status.verified)

    def test_a_wrong_confirmation_code_does_not_activate(self) -> None:
        self._enrol()
        with SessionLocal() as session:
            with self.assertRaises(mfa.MfaCodeRejected):
                mfa.confirm(session, self.user_id, "000000", now=NOW)
            self.assertFalse(mfa.is_required(session, self.user_id))

    def test_a_second_enrolment_is_refused_once_confirmed(self) -> None:
        secret = self._enrol()
        self._activate(secret)
        with SessionLocal() as session, self.assertRaises(mfa.MfaAlreadyEnrolled):
            mfa.enroll(session, self.user_id, "mfa@example.com")

    def test_a_restarted_pending_enrolment_replaces_the_secret(self) -> None:
        first = self._enrol()
        second = self._enrol()
        self.assertNotEqual(first, second)
        with SessionLocal() as session:
            rows = session.scalars(select(MfaCredential).where(MfaCredential.user_id == self.user_id)).all()
        self.assertEqual(len(rows), 1)

    def test_an_accepted_code_cannot_be_replayed(self) -> None:
        secret = self._enrol()
        self._activate(secret)
        moment = NOW + timedelta(seconds=30)
        code = code_at(secret, moment)
        with SessionLocal() as session:
            mfa.verify(session, self.user_id, code, now=moment)
            with self.assertRaises(mfa.MfaCodeRejected) as caught:
                mfa.verify(session, self.user_id, code, now=moment)
        self.assertIn("already used", caught.exception.detail)

    def test_the_next_step_is_accepted_after_a_successful_one(self) -> None:
        secret = self._enrol()
        self._activate(secret)
        first = NOW + timedelta(seconds=30)
        second = NOW + timedelta(seconds=60)
        with SessionLocal() as session:
            mfa.verify(session, self.user_id, code_at(secret, first), now=first)
            result = mfa.verify(session, self.user_id, code_at(secret, second), now=second)
        self.assertEqual(result.method, "totp")

    def test_five_failures_lock_verification_and_the_lock_expires(self) -> None:
        secret = self._enrol()
        self._activate(secret)
        with SessionLocal() as session:
            for _ in range(mfa.MAX_FAILED_ATTEMPTS):
                with self.assertRaises(mfa.MfaCodeRejected):
                    mfa.verify(session, self.user_id, "000000", now=NOW)
            with self.assertRaises(mfa.MfaLocked) as caught:
                mfa.verify(session, self.user_id, code_at(secret, NOW), now=NOW)
        self.assertGreater(caught.exception.retry_after, 0)

        later = NOW + timedelta(seconds=mfa.LOCKOUT_SECONDS + 1)
        with SessionLocal() as session:
            result = mfa.verify(session, self.user_id, code_at(secret, later), now=later)
        self.assertEqual(result.method, "totp")

    def test_a_success_clears_the_failure_counter(self) -> None:
        secret = self._enrol()
        self._activate(secret)
        with SessionLocal() as session:
            for _ in range(3):
                with self.assertRaises(mfa.MfaCodeRejected):
                    mfa.verify(session, self.user_id, "000000", now=NOW)
            later = NOW + timedelta(seconds=30)
            mfa.verify(session, self.user_id, code_at(secret, later), now=later)
            credential = session.scalar(select(MfaCredential).where(MfaCredential.user_id == self.user_id))
        assert credential is not None
        self.assertEqual(credential.failed_attempts, 0)
        self.assertIsNone(credential.locked_until)

    def test_a_recovery_code_works_once(self) -> None:
        secret = self._enrol()
        codes = self._activate(secret)
        with SessionLocal() as session:
            result = mfa.verify(session, self.user_id, codes[0], now=NOW)
            self.assertEqual(result.method, "recovery")
            self.assertEqual(mfa.get_mfa_status(session, self.user_id).recovery_codes_remaining, 9)
            with self.assertRaises(mfa.MfaCodeRejected):
                mfa.verify(session, self.user_id, codes[0], now=NOW)

    def test_a_recovery_code_is_accepted_with_or_without_dashes(self) -> None:
        secret = self._enrol()
        codes = self._activate(secret)
        with SessionLocal() as session:
            result = mfa.verify(session, self.user_id, codes[1].replace("-", "").lower(), now=NOW)
        self.assertEqual(result.method, "recovery")

    def test_regenerating_recovery_codes_invalidates_the_old_set(self) -> None:
        secret = self._enrol()
        old_codes = self._activate(secret)
        rotate_at = NOW + timedelta(seconds=30)
        with SessionLocal() as session:
            fresh = mfa.regenerate_recovery_codes(
                session, self.user_id, code_at(secret, rotate_at), now=rotate_at
            ).recovery_codes
        self.assertEqual(len(fresh), 10)
        self.assertFalse(set(old_codes) & set(fresh))
        later = NOW + timedelta(seconds=60)
        with SessionLocal() as session:
            with self.assertRaises(mfa.MfaCodeRejected):
                mfa.verify(session, self.user_id, old_codes[0], now=later)
            result = mfa.verify(session, self.user_id, fresh[0], now=later)
        self.assertEqual(result.method, "recovery")

    def test_disable_removes_the_factor_and_its_recovery_codes(self) -> None:
        secret = self._enrol()
        codes = self._activate(secret)
        with SessionLocal() as session:
            mfa.disable(session, self.user_id)
            self.assertFalse(mfa.is_required(session, self.user_id))
            self.assertEqual(mfa.get_mfa_status(session, self.user_id).recovery_codes_remaining, 0)
            with self.assertRaises(mfa.MfaNotEnrolled):
                mfa.verify(session, self.user_id, codes[0], now=NOW)

    def test_an_administrative_reset_removes_the_enrolment(self) -> None:
        secret = self._enrol()
        self._activate(secret)
        with SessionLocal() as session:
            self.assertTrue(mfa.reset_for_user(session, self.user_id))
            self.assertFalse(mfa.is_required(session, self.user_id))
            self.assertFalse(mfa.reset_for_user(session, self.user_id))


class LoginFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        response = self.client.post(
            "/api/auth/register", json={"email": "mfa@example.com", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.token = str(response.json()["access_token"])

    def _enrol_and_activate(self) -> tuple[str, list[str]]:
        enrolment = self.client.post("/api/auth/mfa/enroll", headers=auth(self.token))
        self.assertEqual(enrolment.status_code, 200, enrolment.text)
        secret = enrolment.json()["secret"]
        confirmed = self.client.post(
            "/api/auth/mfa/confirm",
            headers=auth(self.token),
            json={"code": code_at(secret, datetime.now(UTC))},
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        return secret, confirmed.json()["recovery_codes"]

    def test_a_user_without_mfa_signs_in_exactly_as_before(self) -> None:
        response = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["mfa_required"])
        self.assertTrue(body["access_token"])
        self.assertEqual(body["user"]["email"], "mfa@example.com")

    def test_enrolment_returns_the_secret_once_and_a_scannable_uri(self) -> None:
        response = self.client.post("/api/auth/mfa/enroll", headers=auth(self.token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn("otpauth://totp/", body["provisioning_uri"])
        self.assertIn(body["secret"], body["provisioning_uri"])
        status = self.client.get("/api/auth/mfa/status", headers=auth(self.token)).json()
        self.assertTrue(status["pending_enrolment"])
        self.assertFalse(status["verified"])
        self.assertNotIn("secret", status)

    def test_password_alone_stops_at_the_challenge(self) -> None:
        self._enrol_and_activate()
        response = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["mfa_required"])
        self.assertIsNone(body["access_token"])
        self.assertIsNone(body["user"])
        self.assertGreater(body["expires_in"], 0)

    def test_a_challenge_token_cannot_call_the_api(self) -> None:
        self._enrol_and_activate()
        challenge = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()["challenge_token"]
        self.assertEqual(self.client.get("/api/auth/me", headers=auth(challenge)).status_code, 401)

    def test_an_access_token_cannot_be_used_as_a_challenge(self) -> None:
        self._enrol_and_activate()
        response = self.client.post(
            "/api/auth/mfa/challenge",
            json={"challenge_token": self.token, "code": "123456"},
        )
        self.assertEqual(response.status_code, 401)

    def test_a_valid_code_completes_the_sign_in(self) -> None:
        secret, _ = self._enrol_and_activate()
        challenge = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()["challenge_token"]
        response = self.client.post(
            "/api/auth/mfa/challenge",
            json={"challenge_token": challenge, "code": fresh_code(secret)},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["method"], "totp")
        self.assertEqual(self.client.get("/api/auth/me", headers=auth(body["access_token"])).status_code, 200)

    def test_the_same_code_cannot_complete_a_second_challenge(self) -> None:
        secret, _ = self._enrol_and_activate()
        code = fresh_code(secret)
        first = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()["challenge_token"]
        self.assertEqual(
            self.client.post(
                "/api/auth/mfa/challenge", json={"challenge_token": first, "code": code}
            ).status_code,
            200,
        )
        second = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()["challenge_token"]
        replay = self.client.post("/api/auth/mfa/challenge", json={"challenge_token": second, "code": code})
        self.assertEqual(replay.status_code, 401, replay.text)

    def test_a_wrong_code_is_refused_and_audited(self) -> None:
        self._enrol_and_activate()
        challenge = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()["challenge_token"]
        response = self.client.post(
            "/api/auth/mfa/challenge", json={"challenge_token": challenge, "code": "000000"}
        )
        self.assertEqual(response.status_code, 401)
        with SessionLocal() as session:
            actions = [
                event.action
                for event in session.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(3)).all()
            ]
        self.assertIn("auth.mfa.challenge", actions)

    def test_a_recovery_code_completes_the_sign_in(self) -> None:
        _, codes = self._enrol_and_activate()
        challenge = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()["challenge_token"]
        response = self.client.post(
            "/api/auth/mfa/challenge", json={"challenge_token": challenge, "code": codes[0]}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["method"], "recovery")

    def test_disable_needs_the_password_and_a_code(self) -> None:
        secret, _ = self._enrol_and_activate()
        wrong_password = self.client.post(
            "/api/auth/mfa/disable",
            headers=auth(self.token),
            json={"password": "not-the-password", "code": fresh_code(secret)},
        )
        self.assertEqual(wrong_password.status_code, 401)

        wrong_code = self.client.post(
            "/api/auth/mfa/disable",
            headers=auth(self.token),
            json={"password": PASSWORD, "code": "000000"},
        )
        self.assertEqual(wrong_code.status_code, 401)
        status = self.client.get("/api/auth/mfa/status", headers=auth(self.token)).json()
        self.assertTrue(status["verified"])

        disabled = self.client.post(
            "/api/auth/mfa/disable",
            headers=auth(self.token),
            json={"password": PASSWORD, "code": fresh_code(secret)},
        )
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()["verified"])

        sign_in = self.client.post(
            "/api/auth/login", json={"email": "mfa@example.com", "password": PASSWORD}
        ).json()
        self.assertFalse(sign_in["mfa_required"])
        self.assertTrue(sign_in["access_token"])

    def test_no_route_returns_the_secret_after_enrolment(self) -> None:
        secret, _ = self._enrol_and_activate()
        for path in ["/api/auth/mfa/status", "/api/auth/me"]:
            body = self.client.get(path, headers=auth(self.token)).text
            self.assertNotIn(secret, body)

    def test_every_mfa_route_requires_an_access_token(self) -> None:
        self.assertEqual(self.client.get("/api/auth/mfa/status").status_code, 401)
        for path in [
            "/api/auth/mfa/enroll",
            "/api/auth/mfa/confirm",
            "/api/auth/mfa/recovery-codes",
            "/api/auth/mfa/disable",
        ]:
            response = self.client.post(path, json={"code": "123456", "password": "x"})
            self.assertEqual(response.status_code, 401, path)

    def test_the_audit_trail_records_the_lifecycle(self) -> None:
        secret, _ = self._enrol_and_activate()
        rotated = self.client.post(
            "/api/auth/mfa/recovery-codes",
            headers=auth(self.token),
            json={"code": fresh_code(secret)},
        )
        self.assertEqual(rotated.status_code, 200, rotated.text)
        with SessionLocal() as session:
            actions = {event.action for event in session.scalars(select(AuditEvent)).all()}
        for expected in {
            "auth.mfa.enroll",
            "auth.mfa.confirm",
            "auth.mfa.recovery.regenerate",
        }:
            self.assertIn(expected, actions)
        for event in session.scalars(select(AuditEvent)).all():
            self.assertNotIn(secret, str(event.detail))
