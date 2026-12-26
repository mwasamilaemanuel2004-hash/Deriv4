"""Time-based one-time passwords (RFC 6238), without a third-party dependency.

Six digits, SHA-1, thirty-second steps, which is what every standard
authenticator application assumes. Verification accepts the previous and next
step so a client whose clock drifts by under thirty seconds still works, and
returns the matched step so the caller can refuse a replay.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

DIGITS = 6
STEP_SECONDS = 30
DRIFT_STEPS = 1
_SECRET_BYTES = 20


def generate_secret() -> str:
    """A fresh 160-bit secret, base32 encoded the way authenticator apps expect."""

    return base64.b32encode(secrets.token_bytes(_SECRET_BYTES)).decode("ascii").rstrip("=")


def _decode(secret: str) -> bytes:
    padding = "=" * (-len(secret) % 8)
    try:
        return base64.b32decode(secret.upper() + padding, casefold=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("TOTP secret is not valid base32") from exc


def step_at(moment: datetime) -> int:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp()) // STEP_SECONDS


def code_for_step(secret: str, step: int, *, digits: int = DIGITS) -> str:
    key = _decode(secret)
    digest = hmac.new(key, step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(truncated % (10**digits)).zfill(digits)


def code_at(secret: str, moment: datetime, *, digits: int = DIGITS) -> str:
    return code_for_step(secret, step_at(moment), digits=digits)


def verify(secret: str, code: str, moment: datetime, *, drift: int = DRIFT_STEPS) -> int | None:
    """Return the step the code belongs to, or ``None`` when it does not match.

    A caller that stores the returned step can refuse the same code twice inside
    its validity window: that is the replay defence, and it lives in the caller
    because only the caller knows what was already accepted.
    """

    candidate = code.strip().replace(" ", "")
    if not candidate.isdigit() or len(candidate) != DIGITS:
        return None
    centre = step_at(moment)
    for offset in range(-drift, drift + 1):
        step = centre + offset
        if hmac.compare_digest(code_for_step(secret, step), candidate):
            return step
    return None


def provisioning_uri(secret: str, account: str, *, issuer: str = "MWASA AI") -> str:
    """An ``otpauth://`` URI an authenticator application can scan."""

    label = quote(f"{issuer}:{account}", safe="")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"
