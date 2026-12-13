"""Broker credential encryption.

Design notes (see docs/security/SECURITY_ARCHITECTURE.md):

* Existing releases stored bare Fernet tokens with no prefix. Those values are
  still readable: :func:`decrypt_token` falls back to the legacy path.
* New writes use a ``v1:`` envelope and a :class:`MultiFernet` built from the
  primary key plus optional rotation keys, so a key can be rotated without
  losing access to stored credentials.
* A future AES-256-GCM envelope can be introduced as ``v2:`` and dispatched on
  the prefix without touching existing rows.
"""

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import HTTPException, status

from app.config import settings

ENVELOPE_PREFIX = "v1:"


def _build_fernet() -> MultiFernet:
    keys = [settings.token_encryption_key, *settings.rotation_keys]
    fernets = []
    for key in keys:
        try:
            fernets.append(Fernet(key.encode()))
        except (ValueError, TypeError) as exc:
            raise ValueError("TOKEN_ENCRYPTION_KEY (or a rotation key) is not a valid Fernet key.") from exc
    return MultiFernet(fernets)


def encrypt_token(token: str) -> str:
    return ENVELOPE_PREFIX + _build_fernet().encrypt(token.encode()).decode()


def decrypt_token(token: str) -> str:
    payload = token[len(ENVELOPE_PREFIX) :] if token.startswith(ENVELOPE_PREFIX) else token
    try:
        return _build_fernet().decrypt(payload.encode()).decode()
    except (InvalidToken, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to decrypt the stored broker token; verify TOKEN_ENCRYPTION_KEY.",
        ) from exc


def needs_rotation(token: str) -> bool:
    """True when a stored value predates the current envelope/primary key."""

    if not token.startswith(ENVELOPE_PREFIX):
        return True
    payload = token[len(ENVELOPE_PREFIX) :].encode()
    try:
        Fernet(settings.token_encryption_key.encode()).decrypt(payload)
    except (InvalidToken, ValueError, TypeError):
        return True
    return False


def rotate_token(token: str) -> str | None:
    """Return a re-encrypted value, or ``None`` when the value is already current."""

    if not needs_rotation(token):
        return None
    return encrypt_token(decrypt_token(token))
