"""Per-venue capability matrix: what each provider can actually do, and the evidence behind the claim.

Phase 7/8 carried this idea as `app/capabilities.py` (20 capabilities x 35 catalogue entries). Phase 4 already owns two things
that must not be duplicated: the capability *registry* (`app/capabilities/`, with its activation gate) and the venue
*catalogue* (`app/accounts/venues.py`, the authoritative `VENUES`). This module derives per-venue rows from that single
catalogue and the execution gateway; it does not maintain a second provider list.

Rules kept in code:
  * `VERIFIED` and `ACTIVE` require evidence, and `validate()` refuses them without it.
  * Anything never exercised against a provider sandbox is `DATA_REQUIRED`, never `VERIFIED`.
  * A missing adapter is named as missing, with the blocker the venue already declares.
"""

from dataclasses import dataclass
from pathlib import Path

from app.accounts import instruments, scopes
from app.accounts.venues import VENUES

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
    "cancel",
    "balance",
    "executions",
    "positions",
    "pending_orders",
    "reconciliation",
    "fees",
    "funding_costs",
    "funding_rates",
    "account_funding_history",
    "funding",
)

#: Provider identity and connection requirements come only from app/accounts/venues.py VENUES.


TESTS_DIR = Path(__file__).resolve().parents[2] / "tests"


@dataclass(frozen=True)
class Capability:
    provider_id: str
    capability: str
    status: str
    evidence: str

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "capability": self.capability,
            "status": self.status,
            "evidence": self.evidence,
        }


#: Exact fake-server fixtures; ordinary catalogue assertions and mocked terminal calls do not count as fake-server evidence.
FAKE_SERVER_EVIDENCE = {
    "binance": "test_stage3_1_risk_enforcement.py",
}


def _test_evidence(venue: str) -> str:
    """Return evidence only when a provider has a dedicated fake-server fixture."""
    filename = FAKE_SERVER_EVIDENCE.get(venue)
    if not filename:
        return ""
    path = TESTS_DIR / filename
    if not path.is_file():
        return ""
    try:
        body = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    if f'"{venue}"' not in body and f"'{venue}'" not in body:
        return ""
    if "ThreadingHTTPServer" not in body or "_FakeVenue" not in body:
        return ""
    return f"tests/{path.name}"


def _row(venue: str, capability: str, status: str, evidence: str) -> Capability:
    return Capability(venue, capability, status, evidence)


def connection_methods(spec) -> dict[str, dict[str, object]]:
    """Classify only methods declared by the authoritative provider catalogue."""
    methods: dict[str, dict[str, object]] = {}
    supported = set(scopes.capabilities_for(spec).methods)
    implemented = {
        scopes.ConnectionMethod.API: spec.implemented and spec.venue != "deriv",
        scopes.ConnectionMethod.WEBSOCKET: spec.implemented and spec.venue == "deriv",
        scopes.ConnectionMethod.TERMINAL: spec.implemented and spec.venue == "mt5",
        scopes.ConnectionMethod.NO_API: spec.implemented and spec.venue == "mt5",
    }
    for method in scopes.ConnectionMethod:
        if method is scopes.ConnectionMethod.MCP:
            status = NOT_IMPLEMENTED
            detail = "no provider-specific MCP server/client is implemented; require a trusted server, explicit tool allowlist, scoped credentials, approval gates and audit. A URL alone is not a connection."
        elif method not in supported:
            status = UNAVAILABLE
            detail = (
                "no provider-approved no-API route is declared for this provider"
                if method is scopes.ConnectionMethod.NO_API
                else "no provider-specific route for this method is declared in the authoritative catalogue"
            )
        elif implemented.get(method, False):
            status = IMPLEMENTED
            detail = (
                "existing Deriv WebSocket account authorization client"
                if method is scopes.ConnectionMethod.WEBSOCKET
                else "signed per-account MT5 Windows terminal bridge; account verification and order lifecycle handlers are implemented but not broker-demo verified"
                if method in (scopes.ConnectionMethod.TERMINAL, scopes.ConnectionMethod.NO_API)
                else "existing authenticated REST account client"
            )
        else:
            status = NOT_IMPLEMENTED
            detail = "provider-specific connection method is documented but its production adapter is not implemented"
            if method in (scopes.ConnectionMethod.TERMINAL, scopes.ConnectionMethod.NO_API):
                detail += "; requires an isolated, broker-approved terminal gateway"
            elif method is scopes.ConnectionMethod.OAUTH2:
                detail += "; OAuth2 authorization, token refresh and revocation lifecycle are required"
            elif method is scopes.ConnectionMethod.FIX:
                detail += "; FIX session, certification and broker credentials are required"
            elif method is scopes.ConnectionMethod.WEBSOCKET:
                detail += "; provider WebSocket authentication, heartbeat and reconnect lifecycle are required"
            elif method is scopes.ConnectionMethod.SDK:
                detail += "; pin the official SDK/runtime version and implement credential scope, health and lifecycle tests"
            elif method is scopes.ConnectionMethod.BROWSER:
                detail += "; use only a provider-approved browser workflow with explicit user consent and audit; no scraping or security bypass"
            elif method is scopes.ConnectionMethod.STREAM:
                detail += "; streaming session, heartbeat and reconnect lifecycle are required"
        methods[method.value] = {"status": status, "detail": detail}
    return methods

def _venue_rows(spec) -> list[Capability]:
    venue = spec.venue
    tests = _test_evidence(venue)
    adapter = IMPLEMENTED if spec.implemented else NOT_IMPLEMENTED
    adapter_evidence = (
        f"app/accounts/venues.py VenueSpec({venue})" if spec.implemented else (spec.blocker or "no client")
    )
    # Catalogue order support is separate from a shipped account-scoped adapter.
    execution_adapter = bool(spec.execution_adapter)
    execution_evidence = {
        "binance": "app/execution/providers/__init__.py BinanceAccountAdapter; provider evidence not yet accepted",
        "mt5": "app/execution/providers/__init__.py Mt5AccountAdapter; capability claims are empty pending broker-demo acceptance",
    }.get(venue, "no provider-specific account-scoped execution adapter is wired")
    statuses: dict[str, tuple[str, str]] = {
        "provider_listed": (IMPLEMENTED, "app/accounts/venues.py"),
        "adapter_code": (adapter, adapter_evidence),
        "fake_server_tests": (TESTED, tests) if tests else (NOT_IMPLEMENTED, "no test names this venue"),
        "sandbox_connection": (DATA_REQUIRED, "no owner credentials; nothing probed")
        if spec.implemented
        else (NOT_IMPLEMENTED, spec.blocker or "provider adapter is not implemented"),
        "live_authentication": (DATA_REQUIRED, "no owner credentials; nothing probed")
        if spec.implemented
        else (NOT_IMPLEMENTED, spec.blocker or "provider adapter is not implemented"),
        "market_data": (IMPLEMENTED, "keyless public market data")
        if spec.keyless_market_data
        else (IMPLEMENTED, "app/accounts/venues.py Mt5Client.fetch_quote + owner-scoped GET /api/connections/{venue}/{environment}/quote")
        if venue == "mt5"
        else (NOT_IMPLEMENTED, "market data needs credentials or an adapter this venue lacks"),
        "instruments": (
            (IMPLEMENTED, "Mt5AccountAdapter._rules + signed MT5 symbols bridge")
            if venue == "mt5"
            else (
                (IMPLEMENTED, f"{instruments.PUBLIC_ONLY_EVIDENCE}; public filters parsed, freshness tracked")
                if instruments.cached(venue)
                else (DATA_REQUIRED, "public metadata not fetched yet; POST /health/check cannot provide it")
                if spec.implemented
                else (NOT_IMPLEMENTED, spec.blocker or "provider instrument metadata adapter is not implemented")
            )
        ),
        "submit": (IMPLEMENTED, execution_evidence) if execution_adapter else (
            NOT_IMPLEMENTED, "no provider-specific account-scoped execution adapter is wired"
        ),
        "order_lookup": (IMPLEMENTED, execution_evidence) if execution_adapter else (
            NOT_IMPLEMENTED, "no provider-specific order-status adapter is wired"
        ),
        "cancel": (IMPLEMENTED, execution_evidence) if execution_adapter else (
            NOT_IMPLEMENTED, "no provider-specific cancellation adapter is wired"
        ),
        "balance": (IMPLEMENTED, "VenueClient balance")
        if spec.implemented
        else (NOT_IMPLEMENTED, "no client"),
        "executions": (IMPLEMENTED, execution_evidence) if execution_adapter else (
            NOT_IMPLEMENTED, "no provider-specific fills adapter is wired"
        ),
        "positions": (
            (IMPLEMENTED, "Mt5Client.fetch_positions + owner-scoped positions read endpoint")
            if venue == "mt5"
            else (NOT_IMPLEMENTED, "no provider-specific positions reader is wired")
        ),
        "pending_orders": (
            (IMPLEMENTED, "Mt5Client.fetch_orders + owner-scoped pending-orders read endpoint")
            if venue == "mt5"
            else (
                (IMPLEMENTED, "BinanceClient.fetch_orders + signed owner-scoped openOrders read")
                if venue == "binance"
                else (NOT_IMPLEMENTED, "no provider-specific pending-order reader is wired")
            )
        ),
        "reconciliation": (IMPLEMENTED, "app/execution/reconciliation.py; provider order/fill data required")
        if execution_adapter
        else (NOT_IMPLEMENTED, "provider order/fill adapter is not wired"),
        "fees": (IMPLEMENTED, execution_evidence) if execution_adapter else (
            NOT_IMPLEMENTED, "provider fee/fill adapter is not wired"
        ),
        "funding_costs": (IMPLEMENTED, "app/execution/providers/__init__.py Mt5AccountAdapter._fills maps deal swap into fill funding")
        if venue == "mt5"
        else (NOT_IMPLEMENTED, "provider funding-cost history is not yet parsed"),
        "funding_rates": (
            NOT_IMPLEMENTED,
            "perpetual funding-rate market data is not fetched or freshness-validated",
        ),
        "account_funding_history": (IMPLEMENTED, "Mt5Client.fetch_funding_history + owner-scoped GET /api/connections/{venue}/{environment}/funding-history")
        if venue == "mt5"
        else (NOT_IMPLEMENTED, "provider account funding history is not yet parsed"),
"funding": (
            NOT_IMPLEMENTED,
            "account deposits, withdrawals and transfers are not integrated; withdrawals remain disabled",
        ),
    }
    return [_row(venue, capability, *statuses[capability]) for capability in CAPABILITIES]


def matrix(provider_id: str) -> list[Capability]:
    spec = VENUES.get(provider_id)
    if spec is None:
        raise KeyError(provider_id)
    return _venue_rows(spec)


def provider_ids() -> list[str]:
    return [spec.venue for spec in VENUES.values()]


def all_matrices() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for spec in VENUES.values():
        rows.append(
            {
                "provider_id": spec.venue,
                "title": spec.title,
                "category": spec.group,
                "implemented": spec.implemented,
                "supports_orders": spec.supports_orders,
                "execution_adapter": spec.execution_adapter,
                "supports_position_close": spec.supports_position_close,
                "connection_methods": connection_methods(spec),
                "capabilities": [row.as_dict() for row in _venue_rows(spec)],
            }
        )
    return rows


def validate() -> None:
    problems: list[str] = []
    for provider_id in provider_ids():
        for row in matrix(provider_id):
            if row.status not in STATUSES:
                problems.append(f"{provider_id}/{row.capability}: unknown status {row.status}")
            if row.status in EVIDENCE_REQUIRED and not row.evidence.strip():
                problems.append(f"{provider_id}/{row.capability}: {row.status} without evidence")
    if problems:
        raise ValueError("; ".join(problems))


def summary() -> dict[str, object]:
    counts: dict[str, int] = {}
    verified: set[str] = set()
    for provider_id in provider_ids():
        for row in matrix(provider_id):
            counts[row.status] = counts.get(row.status, 0) + 1
            if row.status == VERIFIED:
                verified.add(provider_id)
    return {
        "providers": len(provider_ids()),
        "from_venue_registry": len(VENUES),
        "catalogued_only": 0,
        "counts": counts,
        "providers_with_verified_capability": sorted(verified),
    }
