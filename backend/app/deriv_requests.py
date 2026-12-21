"""Request builders for the Deriv WebSocket API, checked against Deriv's own schemas.

Deriv publishes a JSON Schema for every call. The builders here produce the request
payloads, and ``tests/test_deriv_schemas.py`` validates them against the schema files
Deriv served, so a payload that Deriv would reject fails a test instead of failing at
runtime against a live socket with an opaque error.

The builders are deliberately data-only: they return a dict and never touch a socket.
"""

from __future__ import annotations

from typing import Any

#: Granularities Deriv accepts for ``style: candles``, from
#: ``ticks_history_request.schema.json``. Anything else is rejected by the API.
GRANULARITIES: tuple[int, ...] = (
    60,
    120,
    180,
    300,
    600,
    900,
    1800,
    3600,
    7200,
    14400,
    28800,
    86400,
)

#: Seconds per granularity, so a caller does not have to restate it.
GRANULARITY_SECONDS: dict[int, int] = {value: value for value in GRANULARITIES}


class DerivRequestError(ValueError):
    """The requested payload cannot be expressed in Deriv's API."""


def ticks_history_ticks(symbol: str, *, count: int = 500) -> dict[str, Any]:
    """The request behind ``DerivConnection.ticks_history``."""
    if count <= 0:
        raise DerivRequestError("count must be positive")
    return {
        "ticks_history": symbol,
        "end": "latest",
        "count": count,
        "style": "ticks",
    }


def ticks_history_candles(
    symbol: str,
    *,
    granularity: int = 60,
    count: int = 500,
) -> dict[str, Any]:
    """OHLC candles for ``symbol`` at ``granularity`` seconds.

    ``granularity`` is restricted to Deriv's own enum rather than passed through,
    because the API answers a generic ``InputValidationFailed`` for anything else and
    the caller would have no way to tell a wrong interval from a wrong symbol.
    """
    if granularity not in GRANULARITY_SECONDS:
        raise DerivRequestError(
            f"granularity must be one of {sorted(GRANULARITY_SECONDS)}, got {granularity}"
        )
    if count <= 0:
        raise DerivRequestError("count must be positive")
    return {
        "ticks_history": symbol,
        "end": "latest",
        "count": count,
        "style": "candles",
        "granularity": granularity,
    }


def active_symbols_request(landing_company: str = "svg") -> dict[str, Any]:
    return {"active_symbols": "brief", "landing_company": landing_company}


def authorize_request(token: str) -> dict[str, Any]:
    if not token:
        raise DerivRequestError("an authorize request needs a token")
    return {"authorize": token}


def proposal_request(
    *,
    symbol: str,
    contract_type: str,
    stake: str,
    duration: int,
    duration_unit: str = "t",
    basis: str = "stake",
    currency: str = "USD",
) -> dict[str, Any]:
    """A price proposal. This only asks for a quote; it does not buy anything."""
    if not symbol or not contract_type:
        raise DerivRequestError("a proposal needs a symbol and a contract type")
    if duration <= 0:
        raise DerivRequestError("duration must be positive")
    return {
        "proposal": 1,
        "amount": stake,
        "basis": basis,
        "contract_type": contract_type,
        "currency": currency,
        "duration": duration,
        "duration_unit": duration_unit,
        "symbol": symbol,
    }


def buy_request(contract_id: str, *, price: str) -> dict[str, Any]:
    """The request that actually buys a contract, and therefore needs authorization."""
    if not contract_id:
        raise DerivRequestError("a buy request needs a contract id")
    return {"buy": contract_id, "price": price}
