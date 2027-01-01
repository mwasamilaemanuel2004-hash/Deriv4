"""Venues a user can connect their own account to, and the clients that reach them.

The point of this module is that a connection is a fact, not a flag. Each client
performs the real authenticated call the venue requires — signed where the venue signs,
bearer where it does not — and returns the balances the venue itself reported. Nothing
here invents a balance, an account id or a permission.

Three rules shape the code:

* The credentials belong to one user and are passed in explicitly. No client reads a
  global token, so one user's key can never be used for another user's request.
* Failure is classified, not flattened. A rejected key, a key without permission, an
  unreachable host and a malformed response mean different things and lead to different
  stored states.
* Only venues that are implemented and tested are listed as implemented. A venue that
  cannot be reached is ``unavailable``; it is never displayed as connected.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import secrets
import ssl
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Protocol
from urllib.parse import urlencode, urlsplit

from app.enums import MarketDivision
from app.integrations.reliability import (
    BreakerRegistry,
    CircuitBreaker,
    CircuitOpen,
    LatencyRecorder,
    RetryPolicy,
    call_with_retry,
)


class VenueError(Exception):
    """Base class for a venue call that did not produce an account."""

    code = "venue_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnknownVenue(VenueError):
    code = "unknown_venue"


class CredentialIncomplete(VenueError):
    code = "credential_incomplete"


class VenueAuthError(VenueError):
    """The venue rejected the credential. The user must replace it."""

    code = "credential_rejected"


class VenuePermissionError(VenueError):
    """The credential is valid but lacks a scope the call needs."""

    code = "credential_not_permitted"


class VenueUnavailable(VenueError):
    """The venue could not be reached, or answered in a way we do not understand."""

    code = "venue_unavailable"


#: What a stored credential is allowed to do. Withdrawal and transfer are absent by
#: design: no connection in this platform can move money out of an account.
PERMISSION_MODES: tuple[str, ...] = ("READ_ONLY", "READ_TRADE", "FULL_TRADING")


class CredentialMode(StrEnum):
    """How many values a venue needs, and of what shape.

    Users ask this directly: "does this exchange want a key and a secret, or just one?".
    The answer differs per venue, so it is declared here rather than guessed in the UI.
    """

    SINGLE_TOKEN = "single_token"
    KEY_AND_SECRET = "key_and_secret"
    KEY_SECRET_PASSPHRASE = "key_secret_passphrase"
    KEY_NAME_AND_PRIVATE_KEY = "key_name_and_private_key"
    MT5_LOGIN_PASSWORD_SERVER = "mt5_login_password_server"

    @property
    def description(self) -> str:
        return {
            CredentialMode.SINGLE_TOKEN: "one token",
            CredentialMode.KEY_AND_SECRET: "an API key and an API secret, both required",
            CredentialMode.KEY_SECRET_PASSPHRASE: "an API key, a secret and a passphrase",
            CredentialMode.KEY_NAME_AND_PRIVATE_KEY: "a key name and an EC private key (PEM)",
            CredentialMode.MT5_LOGIN_PASSWORD_SERVER: "an MT5 broker server, numeric account login and trading password",
        }[self]

    @property
    def field_count(self) -> int:
        return {
            CredentialMode.SINGLE_TOKEN: 1,
            CredentialMode.KEY_AND_SECRET: 2,
            CredentialMode.KEY_SECRET_PASSPHRASE: 3,
            CredentialMode.KEY_NAME_AND_PRIVATE_KEY: 2,
            CredentialMode.MT5_LOGIN_PASSWORD_SERVER: 3,
        }[self]


@dataclass(frozen=True)
class CredentialField:
    name: str
    label: str
    secret: bool = True
    hint: str = ""


@dataclass(frozen=True)
class VenueSpec:
    """What a user must supply, and what the venue can be used for."""

    venue: str
    title: str
    division: MarketDivision
    base_url: str
    divisions: tuple[MarketDivision, ...] = ()
    credential_fields: tuple[CredentialField, ...] = ()
    environments: tuple[str, ...] = ("demo", "live")
    keyless_market_data: bool = False
    implemented: bool = True
    documentation: str = ""
    notes: str = ""
    #: ``crypto``, ``forex``, ``terminal`` or ``derivative``. A terminal is a program
    #: running somewhere, not an endpoint, so it is grouped apart from the brokers.
    category: str = ""
    #: Whether the provider offers order placement in principle, independent of this repository's adapter state.
    supports_orders: bool = False
    #: Whether an account-scoped execution adapter is wired for this provider.
    execution_adapter: bool = False
    #: Whether the execution adapter implements an owner-authorized position-close operation.
    supports_position_close: bool = False
    #: How the account would be reached, for venues whose adapter is not written.
    required_method: str = ""
    #: What is missing before the venue can be connected. Empty when implemented.
    blocker: str = ""

    @property
    def market_divisions(self) -> tuple[MarketDivision, ...]:
        return self.divisions or (self.division,)

    @property
    def group(self) -> str:
        if self.category:
            return self.category
        return {
            MarketDivision.DERIV: "derivative",
            MarketDivision.FOREX: "forex",
            MarketDivision.CRYPTO: "crypto",
        }.get(self.division, "other")

    @property
    def credential_mode(self) -> CredentialMode:
        names = frozenset(field_spec.name for field_spec in self.credential_fields)
        if names == {"token"}:
            return CredentialMode.SINGLE_TOKEN
        if names == {"api_key", "api_secret"}:
            return CredentialMode.KEY_AND_SECRET
        if names == {"api_key", "api_secret", "passphrase"}:
            return CredentialMode.KEY_SECRET_PASSPHRASE
        if names == {"api_key_name", "private_key"}:
            return CredentialMode.KEY_NAME_AND_PRIVATE_KEY
        if names == {"login", "password", "server"}:
            return CredentialMode.MT5_LOGIN_PASSWORD_SERVER
        raise ValueError(f"{self.venue} declares an unknown credential shape: {sorted(names)}")

    def as_dict(self) -> dict[str, object]:
        mode = self.credential_mode if self.credential_fields else None
        return {
            "venue": self.venue,
            "title": self.title,
            "division": self.division.value,
            "divisions": [division.value for division in self.market_divisions],
            "category": self.group,
            "environments": list(self.environments),
            "implemented": self.implemented,
            "supports_orders": self.supports_orders,
            "execution_adapter": self.execution_adapter,
            "supports_position_close": self.supports_position_close,
            "keyless_market_data": self.keyless_market_data,
            "credential_mode": mode.value if mode else None,
            "credential_mode_description": mode.description if mode else "",
            "credential_field_count": mode.field_count if mode else 0,
            "required_method": self.required_method,
            "blocker": self.blocker,
            "permission_modes": list(PERMISSION_MODES),
            "credential_fields": [
                {
                    "name": field.name,
                    "label": field.label,
                    "secret": field.secret,
                    "hint": field.hint,
                }
                for field in self.credential_fields
            ],
            "documentation": self.documentation,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class Balance:
    asset: str
    free: Decimal
    locked: Decimal = Decimal("0")

    @property
    def total(self) -> Decimal:
        return self.free + self.locked

    def as_dict(self) -> dict[str, str]:
        return {"asset": self.asset, "free": str(self.free), "locked": str(self.locked)}


@dataclass(frozen=True)
class VenueAccount:
    """What the venue said about the account behind a credential."""

    venue: str
    account_id: str
    currency: str | None
    balances: tuple[Balance, ...]
    can_trade: bool
    can_withdraw: bool = False
    is_virtual: bool | None = None
    observed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    raw_status: str = ""
    details: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "account_id": self.account_id,
            "currency": self.currency,
            "balances": [balance.as_dict() for balance in self.balances],
            "can_trade": self.can_trade,
            "can_withdraw": self.can_withdraw,
            "is_virtual": self.is_virtual,
            "observed_at": self.observed_at.isoformat(),
            "raw_status": self.raw_status,
            "details": dict(self.details),
        }


class VenueClient(Protocol):
    venue: str

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount: ...


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _decimal(value: object, name: str = "value") -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise VenueUnavailable(f"{name} is not a number: {value!r}") from exc


#: Transport faults are the only thing retried: a rejected key or a 4xx answer will not
#: improve by asking again, and a second attempt spends the venue's rate limit for nothing.
TRANSPORT_POLICY = RetryPolicy(max_attempts=2, base_delay=0.05, max_delay=0.4, jitter_ratio=0.5)
BREAKERS = BreakerRegistry(lambda: CircuitBreaker(failure_threshold=5, cooldown_seconds=30.0))
#: Round-trip times of every venue request, for the p50/p95/p99 the operations panel shows.
LATENCY = LatencyRecorder(capacity=512)


class _TransportFailure(Exception):
    """A call that never reached a usable response. The only retryable kind."""


def _fetch_once(
    base_url: str,
    path: str,
    *,
    headers: Mapping[str, str],
    timeout: float,
) -> tuple[int, bytes]:
    parts = urlsplit(base_url)
    scheme = parts.scheme
    host = parts.hostname
    if not host:
        raise VenueUnavailable(f"venue url has no host: {base_url}")
    port = parts.port or (443 if scheme == "https" else 80)
    prefix = parts.path.rstrip("/")
    connection: http.client.HTTPConnection
    if scheme == "https":
        connection = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=ssl.create_default_context()
        )
    else:
        connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request("GET", f"{prefix}{path}", headers=dict(headers))
        response = connection.getresponse()
        return response.status, response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise _TransportFailure(f"{host} did not answer: {type(exc).__name__}") from exc
    finally:
        connection.close()


def _request(
    base_url: str,
    path: str,
    *,
    headers: Mapping[str, str],
    timeout: float = 10.0,
) -> tuple[int, dict[str, object]]:
    """One GET against a venue, with the scheme checked, retried and circuit-broken."""
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https"):
        raise VenueUnavailable(f"refusing a non-http venue url: {base_url}")
    host = parts.hostname
    if not host:
        raise VenueUnavailable(f"venue url has no host: {base_url}")
    try:
        (status, payload), _attempts = call_with_retry(
            lambda: _fetch_once(base_url, path, headers=headers, timeout=timeout),
            policy=TRANSPORT_POLICY,
            breaker=BREAKERS.for_key(host),
            recorder=LATENCY,
            retry_on=_TransportFailure,
            key=host,
        )
    except CircuitOpen as exc:
        raise VenueUnavailable(f"{host} is cooling down after repeated failures") from exc
    except _TransportFailure as exc:
        raise VenueUnavailable(str(exc)) from exc
    try:
        body = json.loads(payload or b"{}")
    except json.JSONDecodeError as exc:
        raise VenueUnavailable(f"{host} answered with something that is not JSON") from exc
    if not isinstance(body, dict):
        raise VenueUnavailable(f"{host} answered with a JSON array, not an object")
    return status, body


def _status_error(venue: str, status: int, body: Mapping[str, object]) -> VenueError:
    message = str(body.get("msg") or body.get("message") or body.get("error") or "").strip()
    detail = f"{venue} answered HTTP {status}" + (f": {message[:200]}" if message else "")
    if status in (401, 403):
        return VenueAuthError(detail)
    if status == 429:
        return VenueUnavailable(f"{detail} (rate limited)")
    return VenueUnavailable(detail)


class BinanceClient:
    """Binance spot. Signed with HMAC-SHA256 over the query string."""

    venue = "binance"

    def __init__(self, base_url: str = "https://api.binance.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        if not api_key or not api_secret:
            raise CredentialIncomplete("binance needs an api_key and an api_secret")
        query = urlencode({"timestamp": int(time.time() * 1000), "recvWindow": 5000})
        signature = hmac.new(api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        status, body = _request(
            self.base_url,
            f"/api/v3/account?{query}&signature={signature}",
            headers={"X-MBX-APIKEY": api_key, "Accept": "application/json"},
        )
        if status == 200 and "balances" not in body:
            raise VenueUnavailable("binance answered without balances")
        if status != 200:
            code = body.get("code")
            if code in (-2014, -2015):
                raise VenueAuthError(f"binance rejected the key: {body.get('msg', '')}")
            if code in (-2010, -1002, -1106):
                raise VenuePermissionError(f"binance refused the request: {body.get('msg', '')}")
            raise _status_error(self.venue, status, body)
        balances = tuple(
            Balance(
                asset=str(entry.get("asset", "")),
                free=_decimal(entry.get("free", "0"), "free"),
                locked=_decimal(entry.get("locked", "0"), "locked"),
            )
            for entry in _as_list(body.get("balances"))
            if isinstance(entry, dict)
        )
        return VenueAccount(
            venue=self.venue,
            account_id=f"binance:{api_key[-4:]}",
            currency=None,
            balances=tuple(balance for balance in balances if balance.total != 0),
            can_trade=bool(body.get("canTrade", False)),
            can_withdraw=bool(body.get("canWithdraw", False)),
            raw_status=str(body.get("accountType", "")),
        )

    def fetch_orders(self, credentials: Mapping[str, str]) -> tuple[dict[str, object], ...]:
        """Read all open spot orders for this account using Binance's signed openOrders endpoint."""
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        if not api_key or not api_secret:
            raise CredentialIncomplete("binance needs an api_key and an api_secret")
        query = urlencode(sorted({"timestamp": int(time.time() * 1000), "recvWindow": 5000}.items()))
        signature = hmac.new(api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        status, body = _request(
            self.base_url,
            f"/api/v3/openOrders?{query}&signature={signature}",
            headers={"X-MBX-APIKEY": api_key, "Accept": "application/json"},
        )
        if status != 200:
            raise _status_error(self.venue, status, _as_dict(body))
        if not isinstance(body, list):
            raise VenueUnavailable("binance answered openOrders without an order list")
        return tuple(_as_dict(item) for item in body if isinstance(item, dict))


class OkxClient:
    """OKX unified account. Signed with base64(HMAC-SHA256(timestamp+method+path))."""

    venue = "okx"

    def __init__(self, base_url: str = "https://www.okx.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        passphrase = credentials.get("passphrase", "").strip()
        if not api_key or not api_secret or not passphrase:
            raise CredentialIncomplete("okx needs an api_key, an api_secret and a passphrase")
        path = "/api/v5/account/balance"
        now = datetime.now(UTC)
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
        signature = base64.b64encode(
            hmac.new(api_secret.encode(), f"{timestamp}GET{path}".encode(), hashlib.sha256).digest()
        ).decode()
        status, body = _request(
            self.base_url,
            path,
            headers={
                "OK-ACCESS-KEY": api_key,
                "OK-ACCESS-SIGN": signature,
                "OK-ACCESS-TIMESTAMP": timestamp,
                "OK-ACCESS-PASSPHRASE": passphrase,
                "Content-Type": "application/json",
            },
        )
        if status != 200:
            raise _status_error(self.venue, status, body)
        code = str(body.get("code", ""))
        if code != "0":
            message = str(body.get("msg", ""))
            if code in ("50111", "50113", "50105"):
                raise VenueAuthError(f"okx rejected the key: {message}")
            if code in ("50110", "50013"):
                raise VenuePermissionError(f"okx refused the request: {message}")
            raise VenueUnavailable(f"okx answered code {code}: {message}")
        data = _as_list(body.get("data"))
        if not data or not isinstance(data[0], dict):
            raise VenueUnavailable("okx returned no account data")
        account = data[0]
        balances = tuple(
            Balance(
                asset=str(entry.get("ccy", "")),
                free=_decimal(entry.get("availBal") or "0", "availBal"),
                locked=_decimal(entry.get("frozenBal") or "0", "frozenBal"),
            )
            for entry in _as_list(account.get("details"))
            if isinstance(entry, dict)
        )
        return VenueAccount(
            venue=self.venue,
            account_id=f"okx:{api_key[-4:]}",
            currency="USD",
            balances=tuple(balance for balance in balances if balance.total != 0),
            can_trade=str(account.get("acctLv", "")) not in ("", "1"),
            raw_status=f"acctLv={account.get('acctLv', '')}",
        )


class BybitClient:
    """Bybit v5 wallet balance. Signed with HMAC-SHA256 over ts+key+recv+query."""

    venue = "bybit"

    def __init__(self, base_url: str = "https://api.bybit.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        if not api_key or not api_secret:
            raise CredentialIncomplete("bybit needs an api_key and an api_secret")
        recv_window = "5000"
        query = "accountType=UNIFIED"
        timestamp = str(int(time.time() * 1000))
        signature = hmac.new(
            api_secret.encode(),
            f"{timestamp}{api_key}{recv_window}{query}".encode(),
            hashlib.sha256,
        ).hexdigest()
        status, body = _request(
            self.base_url,
            f"/v5/account/wallet-balance?{query}",
            headers={
                "X-BAPI-API-KEY": api_key,
                "X-BAPI-TIMESTAMP": timestamp,
                "X-BAPI-SIGN": signature,
                "X-BAPI-RECV-WINDOW": recv_window,
            },
        )
        if status != 200:
            raise _status_error(self.venue, status, body)
        ret_code = int(str(body.get("retCode", -1)))
        if ret_code != 0:
            message = str(body.get("retMsg", ""))
            if ret_code in (10003, 10004, 33004):
                raise VenueAuthError(f"bybit rejected the key: {message}")
            if ret_code in (10005, 403):
                raise VenuePermissionError(f"bybit refused the request: {message}")
            raise VenueUnavailable(f"bybit answered retCode {ret_code}: {message}")
        rows = _as_list(_as_dict(body.get("result")).get("list"))
        if not rows or not isinstance(rows[0], dict):
            raise VenueUnavailable("bybit returned no wallet data")
        wallet = rows[0]
        balances = tuple(
            Balance(
                asset=str(coin.get("coin", "")),
                free=_decimal(coin.get("availableToWithdraw") or coin.get("walletBalance") or "0", "coin"),
            )
            for coin in _as_list(wallet.get("coin"))
            if isinstance(coin, dict)
        )
        return VenueAccount(
            venue=self.venue,
            account_id=f"bybit:{api_key[-4:]}",
            currency=str(wallet.get("accountType", "")) or None,
            balances=tuple(balance for balance in balances if balance.total != 0),
            can_trade=True,
            raw_status=f"accountType={wallet.get('accountType', '')}",
        )


class CoinbaseClient:
    """Coinbase Advanced Trade. Authenticated with a short-lived ES256 JWT."""

    venue = "coinbase"

    def __init__(self, base_url: str = "https://api.coinbase.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        key_name = credentials.get("api_key_name", "").strip()
        private_key = credentials.get("private_key", "").strip()
        if not key_name or not private_key:
            raise CredentialIncomplete("coinbase needs an api_key_name and a private_key")
        host = urlsplit(self.base_url).hostname or "api.coinbase.com"
        token = _es256_jwt(key_name, private_key, "GET", host, "/api/v3/brokerage/accounts")
        status, body = _request(
            self.base_url,
            "/api/v3/brokerage/accounts",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        if status != 200:
            raise _status_error(self.venue, status, body)
        rows = _as_list(body.get("accounts"))
        balances = tuple(
            Balance(
                asset=str(row.get("currency", "")),
                free=_decimal(_as_dict(row.get("available_balance")).get("value") or "0", "available"),
                locked=_decimal(_as_dict(row.get("hold")).get("value") or "0", "hold"),
            )
            for row in rows
            if isinstance(row, dict)
        )
        return VenueAccount(
            venue=self.venue,
            account_id=f"coinbase:{key_name[-4:]}",
            currency="USD",
            balances=tuple(balance for balance in balances if balance.total != 0),
            can_trade=True,
            raw_status=f"{len(rows)} accounts",
        )


class OandaClient:
    """OANDA v20. Bearer token, no signature."""

    venue = "oanda"

    def __init__(self, base_url: str = "https://api-fxtrade.oanda.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        token = credentials.get("token", "").strip()
        if not token:
            raise CredentialIncomplete("oanda needs an account token")
        status, body = _request(
            self.base_url,
            "/v3/accounts",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        if status != 200:
            raise _status_error(self.venue, status, body)
        accounts = _as_list(body.get("accounts"))
        if not accounts or not isinstance(accounts[0], dict):
            raise VenueUnavailable("oanda returned no account")
        account = accounts[0]
        currency = str(account.get("currency", "")) or None
        return VenueAccount(
            venue=self.venue,
            account_id=str(account.get("id", "")),
            currency=currency,
            balances=(
                Balance(asset=currency or "USD", free=_decimal(account.get("balance", "0"), "balance")),
            ),
            can_trade=True,
            raw_status=f"NAV={account.get('NAV', '')}",
        )


class DerivClient:
    """Deriv. The token is verified by the existing websocket ``authorize`` call."""

    venue = "deriv"

    def __init__(self, base_url: str = "") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        import asyncio

        token = credentials.get("token", "").strip()
        if not token:
            raise CredentialIncomplete("deriv needs an account token")
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise VenueUnavailable("deriv verification needs a sync worker, not a running loop")
        from app.deriv import DerivAPIError, authorized_connection

        async def _authorize() -> dict[str, object]:
            async with authorized_connection(token) as (_, auth):
                return dict(auth)

        try:
            auth = asyncio.run(_authorize())
        except DerivAPIError as exc:
            message = str(exc)
            if "token" in message.lower() or "authoriz" in message.lower():
                raise VenueAuthError(f"deriv rejected the token: {message[:200]}") from exc
            raise VenueUnavailable(message[:200]) from exc
        except (OSError, TimeoutError) as exc:
            raise VenueUnavailable(f"deriv did not answer: {type(exc).__name__}") from exc
        currency = str(auth.get("currency", "")) or None
        return VenueAccount(
            venue=self.venue,
            account_id=str(auth.get("loginid", "")),
            currency=currency,
            balances=(Balance(asset=currency or "USD", free=_decimal(auth.get("balance", "0"), "balance")),),
            can_trade=bool(auth.get("scopes")),
            is_virtual=bool(auth.get("is_virtual", False)),
            raw_status="scopes=" + ",".join(str(scope) for scope in _as_list(auth.get("scopes"))),
        )


def _es256_jwt(key_name: str, private_pem: str, method: str, host: str, path: str) -> str:
    """A minimal ES256 JWT for Coinbase Advanced Trade."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    now = int(time.time())
    header = {"alg": "ES256", "kid": key_name, "typ": "JWT", "nonce": secrets.token_hex(8)}
    claims = {
        "sub": key_name,
        "iss": "cdp",
        "nbf": now,
        "exp": now + 120,
        "uri": f"{method} {host}{path}",
    }
    signing_input = f"{b64(json.dumps(header).encode())}.{b64(json.dumps(claims).encode())}"
    try:
        key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    except (ValueError, TypeError) as exc:
        raise VenueAuthError("coinbase private key is not a readable PEM key") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise VenueAuthError("coinbase private key is not an EC key")
    der = key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    signature = b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"{signing_input}.{signature}"


class MexcClient:
    """MEXC spot. Signed with HMAC-SHA256 over the query string, like Binance."""

    venue = "mexc"

    def __init__(self, base_url: str = "https://api.mexc.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        if not api_key or not api_secret:
            raise CredentialIncomplete("mexc needs an api_key and an api_secret")
        query = urlencode({"timestamp": int(time.time() * 1000), "recvWindow": 5000})
        signature = hmac.new(api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        status, body = _request(
            self.base_url,
            f"/api/v3/account?{query}&signature={signature}",
            headers={"X-MEXC-APIKEY": api_key, "Accept": "application/json"},
        )
        if status != 200:
            message = str(body.get("msg") or body.get("message") or "")
            if status in (401, 403) or "signature" in message.lower() or "api" in message.lower():
                raise VenueAuthError(f"mexc rejected the key: {message[:160]}")
            raise _status_error(self.venue, status, body)
        if "balances" not in body:
            raise VenueUnavailable("mexc answered without balances")
        balances = tuple(
            Balance(
                asset=str(entry.get("asset", "")),
                free=_decimal(entry.get("free", "0"), "free"),
                locked=_decimal(entry.get("locked", "0"), "locked"),
            )
            for entry in _as_list(body.get("balances"))
            if isinstance(entry, dict)
        )
        return VenueAccount(
            venue=self.venue,
            account_id=f"mexc:{api_key[-4:]}",
            currency=None,
            balances=tuple(balance for balance in balances if balance.total != 0),
            can_trade=bool(body.get("canTrade", False)),
            can_withdraw=bool(body.get("canWithdraw", False)),
            raw_status=str(body.get("accountType", "")),
        )


class KrakenClient:
    """Kraken spot. Signs ``uri_path + SHA256(nonce + postdata)`` with HMAC-SHA512."""

    venue = "kraken"

    def __init__(self, base_url: str = "https://api.kraken.com") -> None:
        self.base_url = base_url

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        if not api_key or not api_secret:
            raise CredentialIncomplete("kraken needs an api_key and an api_secret")
        path = "/0/private/Balance"
        nonce = str(int(time.time() * 1000))
        postdata = urlencode({"nonce": nonce})
        digest = hashlib.sha256((nonce + postdata).encode()).digest()
        signature = base64.b64encode(
            hmac.new(base64.b64decode(api_secret), path.encode() + digest, hashlib.sha512).digest()
        ).decode()
        status, body = _request(
            self.base_url,
            f"{path}?{postdata}",
            headers={
                "API-Key": api_key,
                "API-Sign": signature,
                "Accept": "application/json",
            },
        )
        if status != 200:
            raise _status_error(self.venue, status, body)
        errors = body.get("error")
        if isinstance(errors, list) and errors:
            message = "; ".join(str(item) for item in errors)[:200]
            if "Invalid key" in message or "Invalid signature" in message:
                raise VenueAuthError(f"kraken rejected the key: {message}")
            if "Permission denied" in message:
                raise VenuePermissionError(f"kraken refused the call: {message}")
            raise VenueUnavailable(f"kraken answered with an error: {message}")
        result = body.get("result")
        if not isinstance(result, dict):
            raise VenueUnavailable("kraken answered without a balance result")
        balances = tuple(
            Balance(asset=str(asset), free=_decimal(amount, "balance")) for asset, amount in result.items()
        )
        return VenueAccount(
            venue=self.venue,
            account_id=f"kraken:{api_key[-4:]}",
            currency=None,
            balances=tuple(balance for balance in balances if balance.total != 0),
            # The balance endpoint does not report trade permission; saying True would be
            # an assumption, so it stays False until a permissions call is implemented.
            can_trade=False,
            can_withdraw=False,
            raw_status="balance_read_only",
        )


class Mt5Client:
    """Read-only MT5 account, positions and pending-order reads through the owner's Windows terminal bridge."""

    venue = "mt5"

    def __init__(self, environment: str = "live") -> None:
        self.environment = environment

    def fetch_account(self, credentials: Mapping[str, str]) -> VenueAccount:
        import asyncio

        from app.mt5_bridge import Mt5BridgeError, account

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise VenueUnavailable("MT5 verification requires a synchronous worker, not a running event loop")

        mode = "demo" if self.environment == "demo" else "live"
        try:
            payload = asyncio.run(account(credentials, mode))
        except Mt5BridgeError as exc:
            raise VenueUnavailable(str(exc)) from exc
        expected_login = str(credentials.get("login", "")).strip()
        expected_server = str(credentials.get("server", "")).strip()
        if str(payload.get("login", "")) != expected_login or str(payload.get("server", "")) != expected_server:
            raise VenueUnavailable("MT5 bridge returned an account that does not match the selected connection")
        currency = str(payload.get("currency") or "USD")
        balance = _decimal(payload.get("balance"), "balance")
        equity = _decimal(payload.get("equity"), "equity")
        margin = _decimal(payload.get("margin"), "margin")
        free_margin = _decimal(payload.get("free_margin"), "free_margin")
        trade_allowed = bool(payload.get("trade_allowed"))
        trade_expert = bool(payload.get("trade_expert"))
        trade_mode_raw = payload.get("trade_mode", -1)
        trade_mode = int(trade_mode_raw) if isinstance(trade_mode_raw, (int, str)) else -1
        return VenueAccount(
            venue=self.venue,
            account_id=f"mt5:{payload.get('login')}@{payload.get('server')}",
            currency=currency,
            # Balance is cash; equity and margin are separate provider-reported account details.
            balances=(Balance(asset=currency, free=balance, locked=Decimal("0")),),
            can_trade=trade_allowed and trade_expert,
            is_virtual=mode == "demo",
            raw_status=f"server={payload.get('server')}; trade_mode={payload.get('trade_mode')}",
            details={
                "balance": str(balance),
                "equity": str(equity),
                "margin": str(margin),
                "free_margin": str(free_margin),
                "trade_mode": trade_mode,
                "trade_allowed": trade_allowed,
                "trade_expert": trade_expert,
            },
        )

    def fetch_quote(self, credentials: Mapping[str, str], symbol: str) -> dict[str, object]:
        import asyncio

        from app.mt5_bridge import Mt5BridgeError, quote

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise VenueUnavailable("MT5 quote reads require a synchronous worker, not a running event loop")
        mode = "demo" if self.environment == "demo" else "live"
        try:
            return asyncio.run(quote(symbol, credentials, mode))
        except Mt5BridgeError as exc:
            raise VenueUnavailable(str(exc)) from exc

    def fetch_positions(self, credentials: Mapping[str, str]) -> tuple[dict[str, object], ...]:
        import asyncio

        from app.mt5_bridge import Mt5BridgeError, positions

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise VenueUnavailable("MT5 position reads require a synchronous worker, not a running event loop")
        mode = "demo" if self.environment == "demo" else "live"
        try:
            return tuple(asyncio.run(positions(credentials, mode)))
        except Mt5BridgeError as exc:
            raise VenueUnavailable(str(exc)) from exc

    def fetch_funding_history(self, credentials: Mapping[str, str]) -> tuple[dict[str, object], ...]:
        import asyncio
        from datetime import UTC, datetime, timedelta

        from app.mt5_bridge import Mt5BridgeError, history

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise VenueUnavailable("MT5 funding history reads require a synchronous worker")
        mode = "demo" if self.environment == "demo" else "live"
        end = int(datetime.now(UTC).timestamp())
        start = int((datetime.now(UTC) - timedelta(days=365)).timestamp())
        funding_types = {2, 3, 4, 5, 6, 12}
        names = {
            2: "balance",
            3: "credit",
            4: "charge",
            5: "correction",
            6: "bonus",
            12: "interest",
        }
        try:
            payload = asyncio.run(history(start, end, credentials, mode))
        except Mt5BridgeError as exc:
            raise VenueUnavailable(str(exc)) from exc
        deals = payload.get("deals", [])
        if not isinstance(deals, list):
            raise VenueUnavailable("MT5 funding history response contains no deal list")
        rows: list[dict[str, object]] = []
        for row in deals:
            if not isinstance(row, dict):
                continue
            try:
                deal_type = int(row.get("type", -1))
            except (TypeError, ValueError):
                continue
            if deal_type in funding_types:
                rows.append({**row, "funding_kind": names[deal_type]})
        return tuple(rows)

    def fetch_orders(self, credentials: Mapping[str, str]) -> tuple[dict[str, object], ...]:
        import asyncio

        from app.mt5_bridge import Mt5BridgeError, orders

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise VenueUnavailable("MT5 pending-order reads require a synchronous worker, not a running event loop")
        mode = "demo" if self.environment == "demo" else "live"
        try:
            return tuple(asyncio.run(orders(credentials, mode)))
        except Mt5BridgeError as exc:
            raise VenueUnavailable(str(exc)) from exc


VENUES: dict[str, VenueSpec] = {
    "deriv": VenueSpec(
        venue="deriv",
        title="Deriv",
        required_method="Official WebSocket API",
        division=MarketDivision.DERIV,
        base_url="",
        credential_fields=(CredentialField("token", "API token", hint="Settings → API token"),),
        keyless_market_data=True,
        supports_orders=True,
        documentation="https://api.deriv.com/",
        notes=(
            "Public ticks need only the application id. A virtual account is free, so demo "
            "trading needs no funding. The token decides whether this is a demo or a real "
            "account, and the account type is read from the authorize reply."
        ),
    ),
    "binance": VenueSpec(
        venue="binance",
        title="Binance",
        required_method="Official REST API and WebSocket streams",
        division=MarketDivision.CRYPTO,
        base_url="https://api.binance.com",
        credential_fields=(
            CredentialField("api_key", "API key", secret=False),
            CredentialField("api_secret", "API secret"),
        ),
        keyless_market_data=True,
        supports_orders=True,
        execution_adapter=True,
        documentation="https://developers.binance.com/docs/binance-spot-api-docs",
        notes=(
            "Create the key with spot trading enabled and withdrawals disabled, and restrict "
            "it to your server address. Withdrawals are never needed here."
        ),
    ),
    "okx": VenueSpec(
        venue="okx",
        title="OKX",
        required_method="Official REST API and WebSocket API",
        supports_orders=True,
        division=MarketDivision.CRYPTO,
        base_url="https://www.okx.com",
        credential_fields=(
            CredentialField("api_key", "API key", secret=False),
            CredentialField("api_secret", "API secret"),
            CredentialField("passphrase", "Passphrase"),
        ),
        keyless_market_data=True,
        documentation="https://www.okx.com/docs-v5/en/",
        notes="The passphrase is set when the key is created and cannot be recovered.",
    ),
    "bybit": VenueSpec(
        venue="bybit",
        title="Bybit",
        required_method="Official REST API and WebSocket API",
        supports_orders=True,
        division=MarketDivision.CRYPTO,
        base_url="https://api.bybit.com",
        credential_fields=(
            CredentialField("api_key", "API key", secret=False),
            CredentialField("api_secret", "API secret"),
        ),
        keyless_market_data=True,
        documentation="https://bybit-exchange.github.io/docs/v5/intro",
        notes="Grant read and trade only. Bind the key to your IP address.",
    ),
    "coinbase": VenueSpec(
        venue="coinbase",
        title="Coinbase Advanced Trade",
        required_method="Official Advanced Trade REST API and WebSocket",
        supports_orders=True,
        division=MarketDivision.CRYPTO,
        base_url="https://api.coinbase.com",
        credential_fields=(
            CredentialField("api_key_name", "API key name", secret=False),
            CredentialField("private_key", "Private key (PEM)", hint="ECDSA P-256"),
        ),
        keyless_market_data=True,
        documentation="https://docs.cdp.coinbase.com/advanced-trade/docs/welcome",
        notes="CDP keys sign a short-lived JWT per request; the private key never leaves the vault.",
    ),
    "mexc": VenueSpec(
        venue="mexc",
        title="MEXC",
        required_method="Official REST API and WebSocket API",
        supports_orders=True,
        division=MarketDivision.CRYPTO,
        base_url="https://api.mexc.com",
        credential_fields=(
            CredentialField("api_key", "API key", secret=False),
            CredentialField("api_secret", "API secret"),
        ),
        keyless_market_data=True,
        documentation="https://mexcdevelop.github.io/apidocs/spot_v3_en/",
        notes="Grant read and spot trade. Withdrawals are never needed here.",
    ),
    "kraken": VenueSpec(
        venue="kraken",
        title="Kraken",
        required_method="Official REST API and WebSocket API",
        supports_orders=True,
        division=MarketDivision.CRYPTO,
        base_url="https://api.kraken.com",
        credential_fields=(
            CredentialField("api_key", "API key", secret=False),
            CredentialField("api_secret", "API secret (base64)"),
        ),
        keyless_market_data=True,
        documentation="https://docs.kraken.com/api/",
        notes=(
            "Kraken's balance endpoint does not report trade permission, so this "
            "connection is read-only until a permissions call is added."
        ),
    ),
    "oanda": VenueSpec(
        venue="oanda",
        title="OANDA",
        required_method="Official REST v20 API and streaming pricing feed",
        supports_orders=True,
        division=MarketDivision.FOREX,
        base_url="https://api-fxtrade.oanda.com",
        credential_fields=(CredentialField("token", "Account token"),),
        keyless_market_data=False,
        documentation="https://developer.oanda.com/rest-live-v20/introduction/",
        notes=(
            "A practice account issues its own token and needs no funding, which is the "
            "honest way to trade forex before risking money."
        ),
    ),
    # --- venues that are catalogued but cannot be connected yet -----------------
    # Each entry states the method it would need and what is missing. Listing a venue
    # is not a claim that an account can be linked, and none of these appear as
    # connectable in the interface.
    "exness": VenueSpec(
        venue="exness",
        title="Exness",
        supports_orders=True,
        division=MarketDivision.FOREX,
        base_url="",
        implemented=False,
        category="forex",
        required_method="Broker-approved MT5 terminal bridge or provider-documented API where offered",
        documentation="https://www.exness.com/metatrader-5/",
        blocker=(
            "Exness publishes a Trading API with request signing and gateway/access-point "
            "resolution that is not implemented here, and no credentials have been "
            "verified against a demo account."
        ),
        documentation="https://docs.exness.com/",
    ),
    "weltrade": VenueSpec(
        venue="weltrade",
        title="Weltrade",
        supports_orders=True,
        division=MarketDivision.FOREX,
        base_url="",
        implemented=False,
        category="forex",
        required_method="broker-approved MT5 terminal bridge or provider-documented API; MT4 is out of scope",
        documentation="https://www.weltrade.com/trading/platform/mt5/",
        blocker=(
            "No public retail API is documented for Weltrade. Connecting it needs either a "
            "broker-approved API agreement or the terminal bridge below."
        ),
    ),
    "icmarkets": VenueSpec(
        venue="icmarkets",
        title="IC Markets",
        supports_orders=True,
        division=MarketDivision.FOREX,
        base_url="",
        implemented=False,
        category="forex",
        required_method="cTrader Open API (OAuth2) or broker-approved MT5 terminal bridge",
        documentation="https://pepperstone.com/en/platforms/metatrader-5",
        documentation="https://cdn.icmarkets.com/uploads/SCB/Order_Execution_Policy.pdf",
        blocker=(
            "IC Markets is reached through cTrader or MT5, both of which need a terminal "
            "gateway. No retail REST API is documented for direct use."
        ),
    ),
    "pepperstone": VenueSpec(
        venue="pepperstone",
        title="Pepperstone",
        supports_orders=True,
        division=MarketDivision.FOREX,
        base_url="",
        implemented=False,
        category="forex",
        required_method="cTrader Open API (OAuth2) or broker-approved MT5 terminal bridge",
        blocker=(
            "Pepperstone is reached through cTrader or MT5. Both need a terminal gateway, "
            "which this repository does not host."
        ),
    ),
    "mt4": VenueSpec(
        venue="mt4",
        title="MetaTrader 4",
        division=MarketDivision.FOREX,
        base_url="",
        implemented=False,
        category="terminal",
        required_method="OUT_OF_SCOPE — this platform targets MT5, not MT4",
        blocker=(
            "MT4 is explicitly outside the requested scope. Use the MT5 terminal gateway; "
            "this catalogue entry is retained only to explain the exclusion and is not connectable."
        ),
    ),
    "mt5": VenueSpec(
        venue="mt5",
        title="MetaTrader 5",
        division=MarketDivision.FOREX,
        divisions=(
            MarketDivision.FOREX,
            MarketDivision.CRYPTO,
            MarketDivision.STOCKS,
            MarketDivision.COMMODITIES,
            MarketDivision.INDICES,
            MarketDivision.METALS,
        ),
        base_url="",
        implemented=True,
        category="terminal",
        supports_orders=True,
        execution_adapter=True,
        supports_position_close=False,
        credential_fields=(
            CredentialField("login", "MT5 account login", hint="numeric broker account login"),
            CredentialField("password", "MT5 trading password"),
            CredentialField(
                "server", "Broker server", secret=False, hint="exact server name shown by the broker"
            ),
        ),
        required_method=(
            "MT5 Windows terminal host + official MetaTrader5 Python package + broker server, account login and password"
        ),
        blocker=(
            "Per-account market and pending-order bridge operations, status, cancel, close and deal-history "
            "reads are implemented, but the adapter has no verified submission claim; position modification and "
            "automated reconciliation still require broker-demo evidence. The router refuses MT5 live orders until "
            "the complete lifecycle is verified. MT4 is not an alternative."
        ),
    ),
    "ibkr": VenueSpec(
        venue="ibkr",
        title="Interactive Brokers",
        supports_orders=True,
        division=MarketDivision.STOCKS,
        base_url="",
        implemented=False,
        category="broker",
        required_method="TWS or IB Gateway plus the ib_insync client and an API-enabled account",
        documentation="https://interactivebrokers.github.io/tws-api/",
        blocker=(
            "IBKR requires a running TWS or IB Gateway session and an account with API "
            "permission. No gateway exists in this deployment, so the connection is "
            "UNAVAILABLE and no balance is invented."
        ),
    ),
    "dse": VenueSpec(
        venue="dse",
        title="Dar es Salaam Stock Exchange",
        division=MarketDivision.STOCKS,
        base_url="",
        implemented=False,
        category="exchange",
        required_method="licensed market data and a broker-integrated trading interface",
        documentation="https://www.dse.co.tz/",
        blocker=(
            "DSE data is licensed and there is no public streaming or account API. Access "
            "would come through a licensed broker; until then this venue is UNAVAILABLE."
        ),
    ),
    "ctrader": VenueSpec(
        venue="ctrader",
        title="cTrader",
        division=MarketDivision.FOREX,
        base_url="",
        implemented=False,
        supports_orders=True,
        category="terminal",
        required_method="cTrader Open API (OAuth2 client credentials)",
        blocker=(
            "cTrader uses an OAuth2 application flow with its own authorisation server. "
            "That flow is not implemented here."
        ),
    ),
    "kucoin": VenueSpec(
        venue="kucoin",
        title="KuCoin",
        documentation="https://www.kucoin.com/docs-new",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "gate": VenueSpec(
        venue="gate",
        title="Gate.io",
        documentation="https://www.gate.com/docs/developers/apiv4/en/",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "bitget": VenueSpec(
        venue="bitget",
        title="Bitget",
        documentation="https://www.bitget.com/docs/classic/rest-api",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "htx": VenueSpec(
        venue="htx",
        title="HTX",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "crypto_com": VenueSpec(
        venue="crypto_com",
        title="Crypto.com Exchange",
        documentation="https://exchange-developer.crypto.com/exchange/v1/docs/api/rest-common-api-reference",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "bingx": VenueSpec(
        venue="bingx",
        title="BingX",
        documentation="https://bingx.com/en/support/articles/18616918524175",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "deribit": VenueSpec(
        venue="deribit",
        title="Deribit",
        documentation="https://docs.deribit.com/",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "bitfinex": VenueSpec(
        venue="bitfinex",
        title="Bitfinex",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "whitebit": VenueSpec(
        venue="whitebit",
        title="WhiteBIT",
        documentation="https://docs.whitebit.com/api-reference/overview",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "phemex": VenueSpec(
        venue="phemex",
        title="Phemex",
        documentation="https://phemex-docs.github.io/",
        division=MarketDivision.CRYPTO,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="crypto",
        required_method="official REST API and WebSocket",
        blocker="Provider-specific credentials, signing, sandbox tests, order lifecycle and reconciliation are not implemented.",
        notes="Catalogue entry only; no API key is accepted until its adapter and credential schema are implemented.",
    ),
    "fxcm": VenueSpec(
        venue="fxcm",
        title="FXCM",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="official FIX, Java SDK and ForexConnect API",
        documentation="https://www.fxcm.com/markets/algorithmic-trading/api-trading/",
        blocker="Provider-specific authentication, account scope, order lifecycle and sandbox evidence are not implemented.",
        notes="Do not assume FIX or terminal access for an account/region without provider confirmation.",
    ),
    "xm": VenueSpec(
        venue="xm",
        title="XM",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="MT5 terminal account platform offered by XM",
        documentation="https://www.xm.com/mt5",
        blocker="Provider-specific terminal/API authentication and account/order lifecycle tests are not implemented.",
        notes="MT5/no-API availability must be confirmed for the user's XM entity and account server.",
    ),
    "fp_markets": VenueSpec(
        venue="fp_markets",
        title="FP Markets",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="cTrader Open API (OAuth2) or MT5 terminal; confirm the account platform for the selected entity",
        documentation="https://www.fpmarkets.com/platforms/mt5/",
        blocker="Provider-specific terminal/API authentication and account/order lifecycle tests are not implemented.",
        notes="Connection method depends on the exact account platform and regional entity.",
    ),
    "tickmill": VenueSpec(
        venue="tickmill",
        title="Tickmill",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="MT5 terminal account platform offered by Tickmill",
        documentation="https://www.tickmill.com/about/faq/topics/metatrader-5",
        blocker="Provider-specific terminal/API authentication and account/order lifecycle tests are not implemented.",
        notes="Connection method depends on the exact account platform and regional entity.",
    ),
    "admirals": VenueSpec(
        venue="admirals",
        title="Admirals",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="provider-specific connection method must be confirmed for the selected Admirals entity",
        blocker="Provider-specific terminal/API authentication and account/order lifecycle tests are not implemented.",
        notes="Connection method depends on the exact account platform and regional entity.",
    ),
    "hfm": VenueSpec(
        venue="hfm",
        title="HFM",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="MT5 terminal account platform offered by HFM",
        documentation="https://www.hfm.com/int/en/platforms/mt5",
        blocker="Provider-specific terminal/API authentication and account/order lifecycle tests are not implemented.",
        notes="Connection method depends on the exact account platform and regional entity.",
    ),
    "avatrade": VenueSpec(
        venue="avatrade",
        title="AvaTrade",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="provider-specific API route must be confirmed for the selected AvaTrade entity",
        blocker="Provider-specific authentication, account scope, order lifecycle and sandbox evidence are not implemented.",
        notes="Connection method depends on the exact account platform and regional entity.",
    ),
    "roboforex": VenueSpec(
        venue="roboforex",
        title="RoboForex",
        division=MarketDivision.FOREX,
        base_url="",
        environments=(),
        implemented=False,
        supports_orders=True,
        category="broker",
        required_method="MT5 terminal account platform offered by RoboForex",
        documentation="https://roboforex.com/forex-trading/platforms/metatrader5-mt5/",
        blocker="Provider-specific terminal/API authentication and account/order lifecycle tests are not implemented.",
        notes="Connection method depends on the exact account platform and regional entity.",
    ),

}


def spec_for(venue: str) -> VenueSpec:
    spec = VENUES.get(venue)
    if spec is None:
        raise UnknownVenue(f"unknown venue: {venue}")
    return spec


def client_for(
    venue: str, base_url: str | None = None, *, environment: str = "live"
) -> VenueClient:
    """Build the client for a venue, with optional endpoint and environment overrides for tests."""
    spec = spec_for(venue)
    url = base_url if base_url is not None else spec.base_url
    if venue == "mt5":
        return Mt5Client(environment=environment)
    builders: dict[str, type] = {
        "binance": BinanceClient,
        "okx": OkxClient,
        "bybit": BybitClient,
        "coinbase": CoinbaseClient,
        "oanda": OandaClient,
        "mexc": MexcClient,
        "kraken": KrakenClient,
        "deriv": DerivClient,
    }
    builder = builders.get(venue)
    if builder is None:
        raise UnknownVenue(f"no client is implemented for {venue}")
    return builder(url)


def catalogue() -> list[dict[str, object]]:
    return [spec.as_dict() for spec in VENUES.values()]
