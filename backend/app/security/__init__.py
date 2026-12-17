"""Security primitives for authentication, authorization and auditing.

The public names re-exported here are stable: earlier releases imported them
from ``app.security`` directly, and that import path still works.
"""

from app.security import mfa
from app.security.audit import record_audit
from app.security.crypto import decrypt_token, encrypt_token, needs_rotation, rotate_token
from app.security.headers import SecurityHeadersMiddleware
from app.security.mfa import MfaStatus, get_mfa_status
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import FixedWindowLimiter, RateLimitMiddleware
from app.security.rbac import (
    DEFAULT_ROLE,
    PERMISSION_DESCRIPTIONS,
    ROLE_PERMISSIONS,
    assign_role,
    ensure_default_roles,
    has_permission,
    require_permission,
    user_permissions,
    user_role_names,
)
from app.security.tokens import (
    MFA_CHALLENGE_MINUTES,
    bearer_scheme,
    create_access_token,
    create_mfa_challenge_token,
    decode_mfa_challenge_token,
    get_current_user,
)

__all__ = [
    "DEFAULT_ROLE",
    "FixedWindowLimiter",
    "MFA_CHALLENGE_MINUTES",
    "MfaStatus",
    "PERMISSION_DESCRIPTIONS",
    "ROLE_PERMISSIONS",
    "RateLimitMiddleware",
    "SecurityHeadersMiddleware",
    "assign_role",
    "bearer_scheme",
    "create_access_token",
    "create_mfa_challenge_token",
    "decode_mfa_challenge_token",
    "decrypt_token",
    "encrypt_token",
    "ensure_default_roles",
    "get_current_user",
    "get_mfa_status",
    "has_permission",
    "hash_password",
    "mfa",
    "needs_rotation",
    "record_audit",
    "require_permission",
    "rotate_token",
    "user_permissions",
    "user_role_names",
    "verify_password",
]
