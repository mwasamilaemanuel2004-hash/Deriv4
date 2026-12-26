"""Shared HTTP plumbing for venue order clients.

Kept in one place so every venue gets the same timeout, retry-once-on-cold-TLS behaviour and error shape.
"""

import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_TIMEOUT = 10.0


class VenueHttpError(RuntimeError):
    """Transport failure or non-2xx answer, with the venue's own message when it sent one."""

    def __init__(self, message: str, status: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


def _once(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> Any:
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(
            request, timeout=timeout, context=ssl.create_default_context()
        ) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        raise VenueHttpError(f"HTTP {exc.code}: {payload}", status=exc.code, payload=payload) from exc
    except (urllib.error.URLError, socket.timeout, ssl.SSLError, OSError) as exc:
        raise VenueHttpError(f"unreachable: {exc}") from exc

    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VenueHttpError("answer was not JSON") from exc


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    body_text: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    """`body_text` lets a caller send exactly the bytes it signed (venues such as Bybit sign the raw body)."""
    if body_text is not None:
        body = body_text.encode()
    else:
        body = json.dumps(payload).encode() if payload is not None else None
    full_headers = {"User-Agent": "deriv4-venue", "Accept": "application/json"}
    if payload is not None or body_text is not None:
        full_headers["Content-Type"] = "application/json"
    full_headers.update(headers or {})
    try:
        return _once(method, url, full_headers, body, timeout)
    except VenueHttpError as exc:
        # The first TLS handshake out of a cold container can time out; one retry covers it.
        if exc.status is None and "timed out" in str(exc):
            time.sleep(0.5)
            return _once(method, url, full_headers, body, timeout)
        raise
