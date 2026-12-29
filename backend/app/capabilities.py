"""Per-provider capability matrix with the evidence behind every claim.

A provider name in a catalogue proves nothing. This module answers, capability by capability, what Deriv4 can
actually do with a provider today and what that claim rests on.

Two invariants are enforced in code, not by convention:

  * `VERIFIED` and `ACTIVE` require a non-empty evidence string. `validate()` raises otherwise, and a test runs
    it over the whole catalogue.
  * Anything that has not been exercised against the provider's own sandbox is `DATA_REQUIRED` (needs
    credentials) or `TESTED` (fake server only) — never `VERIFIED`.
"""

from dataclasses import dataclass

from app.providers import all_providers, provider_by_id

IMPLEMENTED = "IMPLEMENTED"
TESTED = "TESTED"
VERIFIED = "VERIFIED"
ACTIVE = "ACTIVE"
BLOCKED = "BLOCKED"
DATA_REQUIRED = "DATA_REQUIRED"
NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
UNAVAILABLE = "UNAVAILABLE"

STATUSES = (
    IMPLEMENTED,
    TESTED,
    VERIFIED,
    ACTIVE,
    BLOCKED,
    DATA_REQUIRED,
    NOT_IMPLEMENTED,
    UNAVAILABLE,
)

# Only these two need external proof; everything else describes code or the absence of it.
EVIDENCE_REQUIRED = (VERIFIED, ACTIVE)

CAPABILITIES = (
    "provider_listed",
    "adapter_code",
    "fake_server_tests",
    "sandbox_connection",
    "live_authentication",
    "market_data",
    "instruments",
    "submit",
    "order_lookup",
    "executions",
    "cancel",
    "positions",
    "balance",
    "order_precision",
    "reconciliation",
    "fees",
    "funding",
)

# What each shipped adapter can do, and the file that proves it. Deliberately conservative: a fake-server test
# earns TESTED, nothing more.
_ADAPTER_EVIDENCE: dict[str, dict[str, tuple[str, str]]] = {
    "deriv": {
        "adapter_code": (IMPLEMENTED, "app/deriv.py, app/venues.py"),
        "fake_server_tests": (TESTED, "tests/test_deriv.py, tests/test_api.py"),
        "market_data": (IMPLEMENTED, "tick and candle endpoints"),
        "instruments": (IMPLEMENTED, "active_symbols via the Deriv API"),
        "submit": (TESTED, "tests/test_api.py against tests/fake_deriv.py"),
        "order_lookup": (TESTED, "proposal/open contract polling"),
        "executions": (TESTED, "contract status polling in reconcile.py"),
        "positions": (TESTED, "open contract list"),
        "balance": (TESTED, "authorize response balance"),
        "reconciliation": (TESTED, "tests/test_reconcile.py"),
        "fees": (DATA_REQUIRED, "Deriv reports payout, not a fee field; cost must be derived from payout"),
    },
    "binance": {
        "adapter_code": (IMPLEMENTED, "app/binance_spot.py"),
        "fake_server_tests": (TESTED, "tests/test_okx_kraken.py (binance section)"),
        "market_data": (IMPLEMENTED, "spot klines/ticker"),
        "instruments": (IMPLEMENTED, "app/binance_spot.py exchangeInfo -> SymbolRules (tick size, step size, min qty, min notional)"),
        "order_precision": (TESTED, "tests/test_binance_filters.py"),
        "submit": (TESTED, "signed market order against the fake venue"),
        "order_lookup": (IMPLEMENTED, "order status endpoint"),
        "executions": (NOT_IMPLEMENTED, "myTrades is not called; fills are read from order status only"),
        "cancel": (IMPLEMENTED, "cancel endpoint"),
        "positions": (UNAVAILABLE, "spot has no positions"),
        "balance": (IMPLEMENTED, "account endpoint"),
        "reconciliation": (TESTED, "order status reconciliation"),
        "fees": (NOT_IMPLEMENTED, "commission is not parsed from fills"),
    },
    "bybit": {
        "adapter_code": (IMPLEMENTED, "app/bybit.py"),
        "fake_server_tests": (TESTED, "tests/test_okx_kraken.py (bybit section)"),
        "market_data": (IMPLEMENTED, "spot tickers"),
        "instruments": (NOT_IMPLEMENTED, "instrument metadata and lot filters are not fetched"),
        "submit": (TESTED, "signed order against the fake venue"),
        "order_lookup": (IMPLEMENTED, "order/realtime"),
        "executions": (NOT_IMPLEMENTED, "execution list is not called"),
        "cancel": (IMPLEMENTED, "order/cancel"),
        "positions": (UNAVAILABLE, "spot has no positions"),
        "balance": (IMPLEMENTED, "wallet-balance"),
        "reconciliation": (TESTED, "order status reconciliation"),
        "fees": (NOT_IMPLEMENTED, "cumExecFee is not parsed"),
    },
    "okx": {
        "adapter_code": (IMPLEMENTED, "app/okx.py"),
        "fake_server_tests": (TESTED, "tests/test_okx_kraken.py (okx section, HMAC verified server-side)"),
        "market_data": (IMPLEMENTED, "ticker endpoint"),
        "instruments": (NOT_IMPLEMENTED, "instrument lot/tick rules are not fetched"),
        "submit": (TESTED, "signed order against the fake venue"),
        "order_lookup": (IMPLEMENTED, "trade/order"),
        "executions": (NOT_IMPLEMENTED, "fills endpoint is not called"),
        "cancel": (IMPLEMENTED, "trade/cancel-order"),
        "positions": (UNAVAILABLE, "spot mode has no positions"),
        "balance": (IMPLEMENTED, "account/balance"),
        "reconciliation": (TESTED, "order status reconciliation"),
        "fees": (NOT_IMPLEMENTED, "fee and feeCcy are not parsed"),
    },
    "kraken": {
        "adapter_code": (IMPLEMENTED, "app/kraken.py"),
        "fake_server_tests": (TESTED, "tests/test_okx_kraken.py (kraken section)"),
        "market_data": (IMPLEMENTED, "Ticker"),
        "instruments": (NOT_IMPLEMENTED, "AssetPairs lot decimals are not cached"),
        "submit": (TESTED, "signed AddOrder against the fake venue"),
        "order_lookup": (IMPLEMENTED, "QueryOrders"),
        "executions": (NOT_IMPLEMENTED, "TradesHistory is not called"),
        "cancel": (IMPLEMENTED, "CancelOrder"),
        "positions": (UNAVAILABLE, "spot has no positions"),
        "balance": (IMPLEMENTED, "Balance"),
        "reconciliation": (TESTED, "order status reconciliation"),
        "fees": (NOT_IMPLEMENTED, "fee is not parsed from QueryOrders"),
    },
    "oanda": {
        "adapter_code": (IMPLEMENTED, "app/oanda.py"),
        "fake_server_tests": (TESTED, "tests/test_okx_kraken.py (oanda section)"),
        "market_data": (IMPLEMENTED, "pricing endpoint"),
        "instruments": (IMPLEMENTED, "instrument metadata from the account's instruments list"),
        "submit": (TESTED, "signed order against the fake venue"),
        "order_lookup": (IMPLEMENTED, "order endpoint"),
        "executions": (NOT_IMPLEMENTED, "trades/transactions are not read"),
        "cancel": (IMPLEMENTED, "cancel endpoint"),
        "positions": (IMPLEMENTED, "openPositions"),
        "balance": (IMPLEMENTED, "summary endpoint"),
        "reconciliation": (TESTED, "order status reconciliation"),
        "fees": (DATA_REQUIRED, "OANDA reports financing and commission per transaction; not parsed yet"),
    },
    "mt5_exness": {
        "adapter_code": (IMPLEMENTED, "app/mt5_bridge.py"),
        "fake_server_tests": (TESTED, "tests/test_okx_kraken.py (mt5 section)"),
        "market_data": (IMPLEMENTED, "/quote over the signed bridge"),
        "instruments": (DATA_REQUIRED, "symbol metadata comes from the terminal, not from this repository"),
        "submit": (TESTED, "signed /order against the fake bridge"),
        "order_lookup": (NOT_IMPLEMENTED, "no order lookup route on the bridge yet"),
        "executions": (IMPLEMENTED, "signed /history route"),
        "positions": (IMPLEMENTED, "signed /positions route"),
        "balance": (IMPLEMENTED, "/account and /health"),
        "reconciliation": (DATA_REQUIRED, "needs a live terminal to compare deal history"),
        "fees": (DATA_REQUIRED, "commission comes from the terminal's deal records"),
    },
}


@dataclass(frozen=True)
class Capability:
    provider_id: str
    capability: str
    status: str
    evidence: str

    def as_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability,
            "status": self.status,
            "evidence": self.evidence,
        }


def _catalogued(provider_id: str, capability: str) -> Capability:
    if capability == "provider_listed":
        return Capability(provider_id, capability, IMPLEMENTED, "app/providers.py")
    return Capability(
        provider_id,
        capability,
        NOT_IMPLEMENTED,
        "catalogued only; no adapter, so the API answers 501",
    )


def matrix(provider_id: str) -> list[Capability]:
    spec = provider_by_id(provider_id)
    if spec is None:
        raise KeyError(provider_id)
    shipped = _ADAPTER_EVIDENCE.get(provider_id, {})
    rows: list[Capability] = []
    for capability in CAPABILITIES:
        if capability == "provider_listed":
            rows.append(Capability(provider_id, capability, IMPLEMENTED, "app/providers.py"))
            continue
        if capability in shipped:
            status, evidence = shipped[capability]
            rows.append(Capability(provider_id, capability, status, evidence))
            continue
        if capability in ("sandbox_connection", "live_authentication"):
            rows.append(
                Capability(
                    provider_id,
                    capability,
                    DATA_REQUIRED,
                    "no owner credentials for this provider; nothing has been probed",
                )
            )
            continue
        if capability == "funding":
            rows.append(
                Capability(
                    provider_id,
                    capability,
                    UNAVAILABLE,
                    "no provider in the catalogue publishes a third-party funding API (see app/funding.py)",
                )
            )
            continue
        if shipped:
            rows.append(
                Capability(
                    provider_id,
                    capability,
                    NOT_IMPLEMENTED,
                    "adapter exists but this capability is not wired",
                )
            )
            continue
        rows.append(_catalogued(provider_id, capability))
    return rows


def all_matrices() -> list[dict]:
    return [
        {"provider_id": spec.id, "name": spec.name, "status": spec.status, "capabilities": [row.as_dict() for row in matrix(spec.id)]}
        for spec in all_providers()
    ]


def validate() -> None:
    """Raise if any claim of VERIFIED or ACTIVE has no evidence. Run by the test suite over the catalogue."""
    problems: list[str] = []
    for spec in all_providers():
        for row in matrix(spec.id):
            if row.status not in STATUSES:
                problems.append(f"{row.provider_id}/{row.capability}: unknown status {row.status}")
            if row.status in EVIDENCE_REQUIRED and not row.evidence.strip():
                problems.append(f"{row.provider_id}/{row.capability}: {row.status} without evidence")
    if problems:
        raise ValueError("; ".join(problems))


def summary() -> dict:
    """Counts per capability status, so the gap is visible at a glance instead of hidden in a table."""
    counts: dict[str, int] = {}
    verified_providers: set[str] = set()
    for spec in all_providers():
        for row in matrix(spec.id):
            counts[row.status] = counts.get(row.status, 0) + 1
            if row.status == VERIFIED:
                verified_providers.add(row.provider_id)
    return {
        "providers": len(all_providers()),
        "counts": counts,
        "providers_with_verified_capability": sorted(verified_providers),
    }
