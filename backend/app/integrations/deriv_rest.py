"""Deriv's REST trading API, probed and used only where a path is proven to exist.

Deriv runs two transports:

* the WebSocket v3 API (``wss://ws.derivws.com/websockets/v3``), which the existing
  ``app.deriv.DerivConnection`` speaks;
* a REST API at ``https://api.derivws.com``, which serves the newer trading endpoints
  whose schemas reference ``POST /trading/v1/options/accounts/{accountId}/otp``.

On 2026-12-21 from this deployment the WebSocket host answered **HTTP 530** (Cloudflare
origin error) while ``GET /trading/v1/options/accounts`` answered **401** — the endpoint
exists and wants a credential. That distinction is the whole point of this module: a 401
is evidence of a live endpoint, a 530 is evidence of a dead one, and neither is a
connection.

Paths that were probed and answered 404 are listed in ``MISSING_PATHS`` rather than
guessed at. Inventing a plausible path is how a client ends up looking implemented while
every call fails.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

REST_BASE = "https://api.derivws.com"
ACCOUNTS_PATH = "/trading/v1/options/accounts"

#: Probed on 2026-12-21 and answered 404. Recorded so nobody re-invents them as if they
#: were documented endpoints.
MISSING_PATHS: dict[str, int] = {
    "/trading/v1/accounts": 404,
    "/trading/v1/options/contracts": 404,
    "/trading/v1/strategies": 404,
    "/partners/v1/analytics/overview": 404,
    "/payments/v1/agents/settings": 404,
}

Transport = Callable[[str, dict[str, str], float], tuple[int, bytes]]

RestState = Literal[
    "CONFIGURATION_REQUIRED",
    "CONNECTED_READ_ONLY",
    "RESTRICTED",
    "UNAVAILABLE",
    "DISCONNECTED",
]


class DerivRestError(RuntimeError):
    """The REST call could not be made."""


class DerivAuthRequired(DerivRestError):
    """The call needs an account token that was not supplied."""


def urllib_transport(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    """Default transport: a plain GET, returning the status instead of raising for 4xx."""
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        # the URL is built from REST_BASE, which is https
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310  # nosec B310 - https constant
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise DerivRestError(f"{url} did not answer: {type(error).__name__}: {error}") from error


@dataclass(frozen=True)
class RestProbe:
    url: str
    status: int | None
    state: RestState
    detail: str
    body_head: str

    def as_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "status": self.status,
            "state": self.state,
            "detail": self.detail,
            "body_head": self.body_head,
        }


def _classify(status: int | None) -> tuple[RestState, str]:
    if status is None:
        return "DISCONNECTED", "no HTTP answer: network, DNS or TLS failure before the provider replied"
    if status == 401 or status == 403:
        return (
            "CONFIGURATION_REQUIRED",
            "the endpoint exists and requires an account token; no token is configured",
        )
    if status == 200:
        return "CONNECTED_READ_ONLY", "the endpoint answered without a token"
    if status == 429:
        return "RESTRICTED", "rate limited"
    if 500 <= status <= 599:
        return "UNAVAILABLE", "provider-side failure"
    return "UNAVAILABLE", f"unexpected status {status}"


def probe_rest(
    path: str = ACCOUNTS_PATH,
    *,
    token: str | None = None,
    transport: Transport = urllib_transport,
    timeout: float = 12.0,
) -> RestProbe:
    """Ask whether the endpoint exists and what it wants, without claiming a connection."""
    url = f"{REST_BASE}{path}"
    headers = {"Accept": "application/json", "User-Agent": "esmh-trade/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        status, body = transport(url, headers, timeout)
    except DerivRestError as error:
        state, detail = _classify(None)
        return RestProbe(url=url, status=None, state=state, detail=f"{detail} ({error})", body_head="")
    state, detail = _classify(status)
    return RestProbe(
        url=url,
        status=status,
        state=state,
        detail=detail,
        body_head=body[:200].decode("utf-8", "replace"),
    )


@dataclass(frozen=True)
class DerivAccount:
    account_id: str
    currency: str | None
    account_type: str | None
    raw: dict[str, Any]

    def as_dict(self) -> dict[str, object]:
        return {
            "account_id": self.account_id,
            "currency": self.currency,
            "account_type": self.account_type,
        }


def parse_accounts(payload: Any) -> list[DerivAccount]:
    """Read whatever shape the endpoint returns, without inventing missing fields.

    The response schema was not available when this was written, so the parser accepts
    a list, a ``{"data": [...]}`` wrapper or a ``{"accounts": [...]}`` wrapper and maps
    only the fields it can see. A field that is absent stays ``None``.
    """
    rows: list[Any]
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("data") or payload.get("accounts") or []
        if isinstance(rows, dict):
            rows = [rows]
    else:
        raise DerivRestError(f"unexpected accounts payload of type {type(payload).__name__}")
    accounts: list[DerivAccount] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        identifier = row.get("account_id") or row.get("id") or row.get("loginid")
        if not identifier:
            continue
        accounts.append(
            DerivAccount(
                account_id=str(identifier),
                currency=row.get("currency"),
                account_type=row.get("account_type") or row.get("type"),
                raw=row,
            )
        )
    return accounts


class DerivRestClient:
    """Read-only REST client. It refuses to act without a token and has no order method."""

    def __init__(
        self,
        token: str | None = None,
        *,
        transport: Transport = urllib_transport,
        timeout: float = 12.0,
    ) -> None:
        self._token = token
        self._transport = transport
        self._timeout = timeout

    @property
    def authenticated(self) -> bool:
        return bool(self._token)

    def accounts(self) -> list[DerivAccount]:
        if not self._token:
            raise DerivAuthRequired(
                "Deriv requires an account token for /trading/v1/options/accounts; "
                "none is configured, so no account data is claimed"
            )
        url = f"{REST_BASE}{ACCOUNTS_PATH}"
        status, body = self._transport(
            url,
            {
                "Accept": "application/json",
                "Authorization": f"Bearer {self._token}",
                "User-Agent": "esmh-trade/1.0",
            },
            self._timeout,
        )
        if status != 200:
            raise DerivRestError(f"{url} answered {status}")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as error:
            raise DerivRestError(f"{url} did not return JSON: {error}") from error
        return parse_accounts(payload)

    def order_path(self) -> dict[str, object]:
        """The honest answer about order submission on this transport."""
        return {
            "implemented": False,
            "reason": (
                "no documented order path is available on this transport: the account and "
                "one-time-password endpoints are referenced by Deriv's own schemas, but no "
                "order endpoint was verified, and a guessed path would fail at the provider"
            ),
            "documented_endpoints": {
                "accounts": ACCOUNTS_PATH,
                "real_upgrade_otp": "POST /trading/v1/options/accounts/{accountId}/otp",
            },
            "probed_missing": dict(sorted(MISSING_PATHS.items())),
        }
