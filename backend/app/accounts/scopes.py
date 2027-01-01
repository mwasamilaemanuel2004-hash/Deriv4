"""Permission scopes and connection methods, derived from the one venue catalogue.

This module adds vocabulary, not a second registry: every provider fact is read from ``VenueSpec``.
Two rules it exists to enforce: a scope is granted only when the provider is declared to support it,
and one scope never implies another. Trading does not imply withdrawal, and nothing here implies
funding — no funding adapter exists in this repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.accounts.venues import VenueSpec


class Scope(StrEnum):
    READ_ACCOUNT = "READ_ACCOUNT"
    READ_BALANCE = "READ_BALANCE"
    READ_POSITIONS = "READ_POSITIONS"
    READ_ORDERS = "READ_ORDERS"
    READ_TRANSACTIONS = "READ_TRANSACTIONS"
    TRADE = "TRADE"
    MODIFY_ORDERS = "MODIFY_ORDERS"
    CANCEL_ORDERS = "CANCEL_ORDERS"
    CLOSE_POSITIONS = "CLOSE_POSITIONS"
    INTERNAL_TRANSFER = "INTERNAL_TRANSFER"
    DEPOSIT = "DEPOSIT"
    WITHDRAW = "WITHDRAW"
    ACCOUNT_MANAGEMENT = "ACCOUNT_MANAGEMENT"

    @property
    def group(self) -> str:
        return ACCESS_GROUPS[self]


READ_SCOPES: frozenset[Scope] = frozenset(
    {
        Scope.READ_ACCOUNT,
        Scope.READ_BALANCE,
        Scope.READ_POSITIONS,
        Scope.READ_ORDERS,
        Scope.READ_TRANSACTIONS,
    }
)
TRADING_SCOPES: frozenset[Scope] = frozenset(
    {
        Scope.TRADE,
        Scope.MODIFY_ORDERS,
        Scope.CANCEL_ORDERS,
        Scope.CLOSE_POSITIONS,
    }
)
FUNDING_SCOPES: frozenset[Scope] = frozenset(
    {
        Scope.INTERNAL_TRANSFER,
        Scope.DEPOSIT,
        Scope.WITHDRAW,
    }
)
ACCESS_GROUPS: dict[Scope, str] = {
    **dict.fromkeys(READ_SCOPES, "read"),
    **dict.fromkeys(TRADING_SCOPES, "trading"),
    **dict.fromkeys(FUNDING_SCOPES, "funding"),
    Scope.ACCOUNT_MANAGEMENT: "account",
}


class ConnectionMethod(StrEnum):
    API = "API"
    OAUTH2 = "OAUTH2"
    SDK = "SDK"
    MCP = "MCP"
    BROWSER = "BROWSER"
    TERMINAL = "TERMINAL"
    FIX = "FIX"
    WEBSOCKET = "WEBSOCKET"
    STREAM = "STREAM"
    MANUAL = "MANUAL"
    NO_API = "NO_API"


@dataclass(frozen=True)
class ProviderAccountCapabilities:
    venue: str
    title: str
    methods: tuple[ConnectionMethod, ...]
    supported: frozenset[Scope]
    environments: tuple[str, ...]
    blocked_reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "title": self.title,
            "connection_methods": [method.value for method in self.methods],
            "supported_scopes": sorted(scope.value for scope in self.supported),
            "environments": list(self.environments),
            "blocked_reason": self.blocked_reason or None,
        }


@dataclass(frozen=True)
class Grant:
    granted: frozenset[Scope]
    refused: dict[Scope, str]

    @property
    def ok(self) -> bool:
        return not self.refused

    def as_dict(self) -> dict[str, object]:
        return {
            "granted": sorted(scope.value for scope in self.granted),
            "refused": {scope.value: reason for scope, reason in self.refused.items()},
        }


def _methods(spec: VenueSpec) -> tuple[ConnectionMethod, ...]:
    """Expose every provider-specific route named by the authoritative catalogue."""
    required = spec.required_method.lower()
    if spec.venue == "mt4":
        return (ConnectionMethod.MANUAL,)
    if spec.venue == "deriv":
        return (ConnectionMethod.WEBSOCKET,)

    methods: list[ConnectionMethod] = []
    if "oauth2" in required or "oauth 2" in required:
        methods.append(ConnectionMethod.OAUTH2)
    if "sdk" in required:
        methods.append(ConnectionMethod.SDK)
    if "mt5" in required or "metatrader 5" in required or "metatrader5" in required:
        methods.extend((ConnectionMethod.TERMINAL, ConnectionMethod.NO_API))
    elif "terminal" in required:
        methods.append(ConnectionMethod.TERMINAL)
    if "rest" in required or (
        "api" in required and "oauth2" not in required and "oauth 2" not in required
    ) or (spec.implemented and spec.group != "terminal"):
        methods.append(ConnectionMethod.API)
    if "websocket" in required:
        methods.append(ConnectionMethod.WEBSOCKET)
    if "stream" in required:
        methods.append(ConnectionMethod.STREAM)
    if "sdk" in required:
        methods.append(ConnectionMethod.SDK)
    if "fix" in required:
        methods.append(ConnectionMethod.FIX)
    return tuple(dict.fromkeys(methods)) or (ConnectionMethod.MANUAL,)


def capabilities_for(spec: VenueSpec) -> ProviderAccountCapabilities:
    """What this provider can do today, read from its single catalogue row.

    Funding scopes are never supported: the repository has no funding adapter, so claiming one
    would be the exact falsehood this module is meant to prevent.
    """
    supported: set[Scope] = set()
    if spec.implemented:
        supported |= READ_SCOPES - {Scope.READ_TRANSACTIONS}
        if spec.execution_adapter:
            supported.add(Scope.TRADE)
            if spec.supports_orders:
                supported.add(Scope.CANCEL_ORDERS)
            if spec.supports_position_close:
                supported.add(Scope.CLOSE_POSITIONS)
    return ProviderAccountCapabilities(
        venue=spec.venue,
        title=spec.title,
        methods=_methods(spec),
        supported=frozenset(supported),
        environments=spec.environments,
        blocked_reason=spec.blocker if not spec.implemented else "",
    )


def grant(requested: set[Scope] | frozenset[Scope], supported: frozenset[Scope]) -> Grant:
    """Grant scope by scope. An unsupported scope is refused with its reason, never widened.

    Every scope is decided on its own: asking for TRADE says nothing about WITHDRAW, and asking for
    everything grants only what the provider actually exposes.
    """
    granted = {scope for scope in requested if scope in supported}
    refused = {scope: _reason(scope, supported) for scope in requested if scope not in supported}
    return Grant(granted=frozenset(granted), refused=refused)


def _reason(scope: Scope, supported: frozenset[Scope]) -> str:
    if scope in FUNDING_SCOPES:
        return "no funding adapter exists for this provider"
    if scope is Scope.ACCOUNT_MANAGEMENT:
        return "account settings are not exposed by any adapter yet"
    if scope is Scope.MODIFY_ORDERS:
        return "order modification is not implemented"
    if scope in TRADING_SCOPES:
        return "provider has no working order adapter"
    if not supported:
        return "provider is not implemented"
    return "provider does not expose this scope"


__all__ = [
    "ACCESS_GROUPS",
    "ConnectionMethod",
    "FUNDING_SCOPES",
    "Grant",
    "ProviderAccountCapabilities",
    "READ_SCOPES",
    "Scope",
    "TRADING_SCOPES",
    "capabilities_for",
    "grant",
]
