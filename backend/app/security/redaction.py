"""Redaction of credentials before a message leaves the process.

Provider and library errors occasionally embed the request they failed on. Any
string that is about to be returned to a client or written to a log passes
through :func:`redact` first, so a token or password cannot reach a user, a log
line or an audit row by accident.
"""

from __future__ import annotations

import re

_LABELLED = re.compile(r"(?i)\b(token|password|secret|api[_-]?key|authorization)(\s*[=:]\s*)(\S+)")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_LONG_TOKEN = re.compile(r"\b[A-Za-z0-9]{32,}\b")

REDACTED = "[redacted]"


def redact(message: str) -> str:
    """Replace anything that looks like a credential with a marker."""

    if not message:
        return message
    # Bearer first: the labelled pattern would otherwise consume the word
    # "Bearer" and leave the credential itself in place.
    cleaned = _BEARER.sub(f"Bearer {REDACTED}", message)
    cleaned = _LABELLED.sub(lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", cleaned)
    return _LONG_TOKEN.sub(REDACTED, cleaned)
