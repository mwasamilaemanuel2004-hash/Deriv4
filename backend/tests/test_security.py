import unittest

import jwt

import support  # noqa: F401  (must be imported before app modules)
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.config import settings
from app.database import SessionLocal
from app.models import AuditEvent, User
from app.security import crypto
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import FixedWindowLimiter
from app.security.rbac import (
    DEFAULT_ROLE,
    ROLE_PERMISSIONS,
    assign_role,
    has_permission,
    require_permission,
    user_permissions,
    user_role_names,
)
from app.security.tokens import create_access_token, decode_access_token


class PasswordTests(unittest.TestCase):
    def test_hash_roundtrip(self) -> None:
        hashed = hash_password("correct-horse-battery")

        self.assertNotEqual(hashed, "correct-horse-battery")
        self.assertTrue(verify_password("correct-horse-battery", hashed))
        self.assertFalse(verify_password("wrong-password", hashed))

    def test_invalid_hash_is_rejected_without_raising(self) -> None:
        self.assertFalse(verify_password("anything", "not-a-hash"))


class CryptoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_key = settings.token_encryption_key
        self.original_rotation = settings.token_encryption_rotation_keys

    def tearDown(self) -> None:
        settings.token_encryption_key = self.original_key
        settings.token_encryption_rotation_keys = self.original_rotation

    def test_roundtrip_uses_versioned_envelope(self) -> None:
        encrypted = crypto.encrypt_token("deriv-secret")

        self.assertTrue(encrypted.startswith("v1:"))
        self.assertNotIn("deriv-secret", encrypted)
        self.assertEqual(crypto.decrypt_token(encrypted), "deriv-secret")

    def test_legacy_unprefixed_token_still_decrypts(self) -> None:
        legacy = Fernet(settings.token_encryption_key.encode()).encrypt(b"legacy").decode()

        self.assertEqual(crypto.decrypt_token(legacy), "legacy")
        self.assertTrue(crypto.needs_rotation(legacy))

    def test_current_envelope_needs_no_rotation(self) -> None:
        self.assertFalse(crypto.needs_rotation(crypto.encrypt_token("value")))

    def test_rotation_key_allows_decryption_and_reencryption(self) -> None:
        old_key = Fernet.generate_key().decode()
        new_key = Fernet.generate_key().decode()
        settings.token_encryption_key = old_key
        encrypted_with_old = crypto.encrypt_token("rotate-me")

        settings.token_encryption_key = new_key
        settings.token_encryption_rotation_keys = old_key

        self.assertEqual(crypto.decrypt_token(encrypted_with_old), "rotate-me")
        self.assertTrue(crypto.needs_rotation(encrypted_with_old))
        rotated = crypto.rotate_token(encrypted_with_old)
        self.assertIsNotNone(rotated)

        settings.token_encryption_rotation_keys = ""
        self.assertEqual(crypto.decrypt_token(rotated or ""), "rotate-me")
        self.assertFalse(crypto.needs_rotation(rotated or ""))

    def test_corrupt_token_raises_http_error(self) -> None:
        with self.assertRaises(HTTPException):
            crypto.decrypt_token("v1:not-a-real-token")


class TokenTests(unittest.TestCase):
    def test_access_token_roundtrip(self) -> None:
        token = create_access_token(42)

        self.assertEqual(decode_access_token(token), 42)

    def test_tampered_token_is_rejected(self) -> None:
        token = create_access_token(42)

        with self.assertRaises(jwt.InvalidTokenError):
            decode_access_token(token + "tampered")


class RateLimiterTests(unittest.TestCase):
    def test_limiter_blocks_after_limit(self) -> None:
        limiter = FixedWindowLimiter(window_seconds=60)

        allowed = [limiter.check("auth", "1.2.3.4", 3)[0] for _ in range(3)]
        blocked, retry_after = limiter.check("auth", "1.2.3.4", 3)

        self.assertEqual(allowed, [True, True, True])
        self.assertFalse(blocked)
        self.assertGreater(retry_after, 0)

    def test_limiter_is_per_identity_and_bucket(self) -> None:
        limiter = FixedWindowLimiter(window_seconds=60)

        limiter.check("auth", "1.2.3.4", 1)
        blocked_same, _ = limiter.check("auth", "1.2.3.4", 1)
        other_identity, _ = limiter.check("auth", "5.6.7.8", 1)
        other_bucket, _ = limiter.check("api", "1.2.3.4", 1)

        self.assertFalse(blocked_same)
        self.assertTrue(other_identity)
        self.assertTrue(other_bucket)


class RbacTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def _create_user(self, email: str) -> int:
        with SessionLocal() as db:
            user = User(email=email, password_hash=hash_password("password1234"))
            db.add(user)
            db.commit()
            db.refresh(user)
            return user.id

    def test_user_without_role_gets_default_permissions(self) -> None:
        user_id = self._create_user("norole@example.com")

        with SessionLocal() as db:
            self.assertEqual(user_role_names(db, user_id), {DEFAULT_ROLE})
            self.assertEqual(user_permissions(db, user_id), ROLE_PERMISSIONS[DEFAULT_ROLE])

    def test_assigned_role_grants_admin_permissions(self) -> None:
        user_id = self._create_user("admin@example.com")

        with SessionLocal() as db:
            assign_role(db, user_id, "admin")
            db.commit()
            user = db.get(User, user_id)
            self.assertIn("admin", user_role_names(db, user_id))
            self.assertTrue(has_permission(db, user, "audit.read"))

    def test_trader_lacks_audit_permission(self) -> None:
        user_id = self._create_user("trader@example.com")

        with SessionLocal() as db:
            assign_role(db, user_id, "trader")
            db.commit()
            user = db.get(User, user_id)
            self.assertFalse(has_permission(db, user, "audit.read"))

    def test_require_permission_raises_403(self) -> None:
        user_id = self._create_user("blocked@example.com")
        dependency = require_permission("audit.read")

        with SessionLocal() as db:
            user = db.get(User, user_id)
            with self.assertRaises(HTTPException) as raised:
                dependency(user=user, db=db)
        self.assertEqual(raised.exception.status_code, 403)

    def test_audit_redacts_sensitive_detail(self) -> None:
        with SessionLocal() as db:
            from app.security.audit import record_audit

            record_audit(
                action="test.redaction",
                detail={"token": "super-secret", "symbol": "R_100"},
                db=db,
            )
            event = (
                db.query(AuditEvent)
                .filter(AuditEvent.action == "test.redaction")
                .order_by(AuditEvent.id.desc())
                .first()
            )
            self.assertIsNotNone(event)
            self.assertEqual(event.detail["token"], "[redacted]")
            self.assertEqual(event.detail["symbol"], "R_100")


if __name__ == "__main__":
    unittest.main()
