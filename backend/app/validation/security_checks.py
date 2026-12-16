"""Security checks that can be executed in-process.

Each check reports what it actually inspected. A check that needs a tool this
process cannot run (a dependency audit) is reported as ``unverified`` with the
reason, never as a pass. The HTTP behaviours these settings protect are exercised
by the test suite; the check names the test module so a reader can follow it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import settings
from app.security.crypto import decrypt_token, encrypt_token
from app.security.passwords import hash_password


@dataclass(frozen=True)
class SecurityCheck:
    check_id: str
    title: str
    severity: str
    status: str  # passed | failed | unverified
    evidence: str
    coverage: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.check_id,
            "title": self.title,
            "severity": self.severity,
            "status": self.status,
            "evidence": self.evidence,
            "coverage": self.coverage,
        }


def _check(
    check_id: str,
    title: str,
    severity: str,
    ok: bool,
    evidence: str,
    coverage: str = "",
) -> SecurityCheck:
    return SecurityCheck(
        check_id=check_id,
        title=title,
        severity=severity,
        status="passed" if ok else "failed",
        evidence=evidence,
        coverage=coverage,
    )


def check_live_trading_disabled() -> SecurityCheck:
    enabled = bool(settings.live_trading_enabled)
    return _check(
        "SEC-01",
        "Live trading is disabled by default",
        "critical",
        not enabled,
        f"LIVE_TRADING_ENABLED={enabled} in this process",
        "tests/test_api_trades.py",
    )


def check_password_hashing() -> SecurityCheck:
    hashed = hash_password("correct horse battery staple")
    strong = hashed.startswith(("$argon2", "$2b$", "$scrypt"))
    return _check(
        "SEC-02",
        "Passwords are hashed with a memory-hard scheme",
        "critical",
        strong,
        f"hash scheme prefix: {hashed.split('$')[1] if '$' in hashed else 'unknown'}",
        "tests/test_security_passwords.py",
    )


def check_jwt_secret() -> SecurityCheck:
    secret = settings.jwt_secret or ""
    long_enough = len(secret) >= 32
    not_example = "change-me" not in secret.lower() and secret not in {"secret", "test"}
    return _check(
        "SEC-03",
        "JWT signing secret is long and not a placeholder",
        "critical",
        long_enough and not_example,
        f"length={len(secret)}, placeholder={not not_example}",
        "tests/test_security_tokens.py",
    )


def check_credential_encryption() -> SecurityCheck:
    try:
        envelope = encrypt_token("probe-value")
        roundtrip = decrypt_token(envelope) == "probe-value"
        prefixed = envelope.startswith("v1:")
    except (ValueError, TypeError) as error:
        return _check(
            "SEC-04",
            "Broker credentials encrypt and decrypt",
            "critical",
            False,
            f"encryption unavailable: {error}",
        )
    return _check(
        "SEC-04",
        "Broker credentials encrypt and decrypt",
        "critical",
        roundtrip and prefixed,
        f"roundtrip={roundtrip}, envelope_prefix={prefixed}",
        "tests/test_security_crypto.py",
    )


def _middleware_names() -> list[str]:
    from app.main import app

    names = []
    for middleware in app.user_middleware:
        target = getattr(middleware, "cls", None)
        names.append(getattr(target, "__name__", str(target)))
    return names


def check_security_headers() -> SecurityCheck:
    names = _middleware_names()
    present = "SecurityHeadersMiddleware" in names
    return _check(
        "SEC-05",
        "Security headers middleware is installed",
        "high",
        present,
        f"middleware: {', '.join(names) or 'none'}",
        "tests/test_api_system.py",
    )


def check_rate_limiting() -> SecurityCheck:
    names = _middleware_names()
    present = "RateLimitMiddleware" in names
    return _check(
        "SEC-06",
        "Rate limiting middleware is installed",
        "high",
        present,
        f"auth={settings.rate_limit_auth_per_minute}/min, default={settings.rate_limit_default_per_minute}/min",
        "tests/test_security_rate_limit.py",
    )


def check_cors() -> SecurityCheck:
    origins = settings.cors_origin_list
    wildcard = "*" in origins
    return _check(
        "SEC-07",
        "CORS is not open to every origin",
        "high",
        not wildcard,
        f"allowed origins: {len(origins)} configured, wildcard={wildcard}",
        "tests/test_api_system.py",
    )


def check_permission_separation() -> SecurityCheck:
    from app.security.rbac import ROLE_PERMISSIONS

    admin = set(ROLE_PERMISSIONS.get("admin", ()))
    trader = set(ROLE_PERMISSIONS.get("trader", ()))
    separated = "system.operate" in admin and "system.operate" not in trader
    return _check(
        "SEC-08",
        "Trader role cannot perform system operations",
        "critical",
        separated,
        f"admin_permissions={len(admin)}, trader_permissions={len(trader)}",
        "tests/test_security_rbac.py",
    )


def check_secret_redaction() -> SecurityCheck:
    from app.security.redaction import redact

    probe = "token=abc123 rejected; Authorization: Bearer eyJhbGciOi.payload.sig"
    cleaned = redact(probe)
    redacted = "abc123" not in cleaned and "eyJhbGciOi.payload.sig" not in cleaned
    return _check(
        "SEC-09",
        "Provider errors redact credentials before surfacing",
        "high",
        redacted,
        f"probe message retained credential: {not redacted}",
        "tests/test_security_redaction.py",
    )


def check_dependency_audit() -> SecurityCheck:
    return SecurityCheck(
        check_id="SEC-10",
        title="Dependencies have no known vulnerabilities",
        severity="high",
        status="unverified",
        evidence=(
            "CI runs `pip-audit -r requirements.txt` as a blocking gate in the backend job; "
            "this process cannot query the advisory database itself, so the result is not "
            "re-verified here."
        ),
        coverage=".github/workflows/ci.yml (backend job, Dependency audit step)",
    )


def check_secret_scanning() -> SecurityCheck:
    return SecurityCheck(
        check_id="SEC-11",
        title="No secrets are committed to the repository",
        severity="critical",
        status="unverified",
        evidence=(
            "No secret-scan gate is configured: CI has no history scan, and this process "
            "cannot inspect git history. .env is gitignored, which is not evidence."
        ),
        coverage="none — no secret-scan job exists in .github/workflows/ci.yml",
    )


CHECKS = (
    check_live_trading_disabled,
    check_password_hashing,
    check_jwt_secret,
    check_credential_encryption,
    check_security_headers,
    check_rate_limiting,
    check_cors,
    check_permission_separation,
    check_secret_redaction,
    check_dependency_audit,
    check_secret_scanning,
)


def run_security_checks() -> list[SecurityCheck]:
    return [check() for check in CHECKS]


def summarise(results: list[SecurityCheck]) -> dict[str, object]:
    passed = [check for check in results if check.status == "passed"]
    failed = [check for check in results if check.status == "failed"]
    unverified = [check for check in results if check.status == "unverified"]
    status = "failed" if failed else ("partial" if unverified else "passed")
    return {
        "status": status,
        "total": len(results),
        "passed": len(passed),
        "failed": len(failed),
        "unverified": len(unverified),
        "generated_at": datetime.now(UTC).isoformat(),
        "findings": [check.as_dict() for check in failed],
        "unverified_checks": [check.as_dict() for check in unverified],
        "results": [check.as_dict() for check in results],
    }


__all__ = ["SecurityCheck", "run_security_checks", "summarise"]
