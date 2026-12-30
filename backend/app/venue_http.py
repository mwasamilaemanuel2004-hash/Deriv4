"""Shared HTTP plumbing for venue clients, with submission states instead of hopeful retries.

The old behaviour retried a timed-out request once, including POST /v5/order/create. A venue can accept
an order and lose the response, so a blind retry is a second order. Here a transport failure on a
non-idempotent request is reported as SUBMISSION_UNKNOWN and is never retried: the caller must reconcile
against the venue before it considers another submission.
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from enum import StrEnum
from typing import Any

DEFAULT_TIMEOUT = 10.0
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SubmissionState(StrEnum):
    NOT_SENT = "NOT_SENT"
    SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
    SUBMITTED = "SUBMITTED"
    REJECTED = "REJECTED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


class VenueHttpError(RuntimeError):
    """Transport failure or non-2xx answer, carrying what is known about the request's fate."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        payload: Any = None,
        submission_state: SubmissionState = SubmissionState.NOT_SENT,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload
        self.submission_state = submission_state

    @property
    def may_have_reached_venue(self) -> bool:
        return self.submission_state in {
            SubmissionState.SUBMISSION_UNKNOWN,
            SubmissionState.RECONCILIATION_REQUIRED,
        }


_ALLOWED_SCHEMES = ("https://", "http://")


def _once(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> Any:
    # Every venue URL is provider-supplied configuration, and requests to a user-supplied base_url in tests are
    # http. Refuse anything that is not http(s) so urllib cannot be pointed at file:// or ftp://.
    if not url.lower().startswith(_ALLOWED_SCHEMES):
        raise VenueHttpError(f"refusing a non-http(s) venue URL: {url.split(':', 1)[0]}")
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(  # nosec B310 - _ALLOWED_SCHEMES rejects everything but http(s)
            request, timeout=timeout, context=ssl.create_default_context()
        ) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        # 4xx (except 408/429) means the venue decided; 5xx and throttling may have reached the book.
        reached = exc.code >= 500 or exc.code in {408, 429}
        state = SubmissionState.RECONCILIATION_REQUIRED if reached else SubmissionState.REJECTED
        raise VenueHttpError(
            f"HTTP {exc.code}: {payload}", status=exc.code, payload=payload, submission_state=state
        ) from exc
    except (TimeoutError, urllib.error.URLError, ssl.SSLError, OSError) as exc:
        raise VenueHttpError(
            f"unreachable: {exc}",
            submission_state=SubmissionState.SUBMISSION_UNKNOWN,
        ) from exc

    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VenueHttpError(
            "answer was not JSON", submission_state=SubmissionState.RECONCILIATION_REQUIRED
        ) from exc


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    body_text: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    idempotent: bool | None = None,
) -> Any:
    """``idempotent`` defaults to the method: only those requests are ever retried.

    ``body_text`` sends exactly the bytes the caller signed, because venues such as Bybit sign the raw
    body and any re-serialisation would break the signature.
    """
    body: bytes | None
    if body_text is not None:
        body = body_text.encode()
    else:
        body = json.dumps(payload).encode() if payload is not None else None
    full_headers = {"User-Agent": "deriv4-venue", "Accept": "application/json"}
    if payload is not None or body_text is not None:
        full_headers["Content-Type"] = "application/json"
    full_headers.update(headers or {})
    retryable = method.upper() in IDEMPOTENT_METHODS if idempotent is None else idempotent
    try:
        return _once(method, url, full_headers, body, timeout)
    except VenueHttpError as exc:
        # Only a request that cannot have changed venue state may be repeated.
        if retryable and exc.status is None:
            time.sleep(0.5)
            return _once(method, url, full_headers, body, timeout)
        raise


__all__ = ["DEFAULT_TIMEOUT", "SubmissionState", "VenueHttpError", "request_json"]
