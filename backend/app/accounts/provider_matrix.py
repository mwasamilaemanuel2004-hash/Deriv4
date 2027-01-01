"""Per-venue capability matrix: what each provider can actually do, and the evidence behind the claim.

Phase 7/8 carried this idea as `app/capabilities.py` (16 capabilities x 35 providers). Phase 4 already owns two things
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
    "reconciliation",
    "fees",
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


def _test_evidence(venue: str) -> str:
    """The test file that mentions this venue, if one does. Cheap, and never claims more than a mention."""
    if not TESTS_DIR.is_dir():
        return ""
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        try:
            body = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if f'"{venue}"' in body or f"'{venue}'" in body:
            return f"tests/{path.name}"
    return ""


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
            detail = "platform MCP client/server integration is not implemented"
        elif method not in supported:
            status = UNAVAILABLE
            detail = "no provider-specific route for this method is declared in the authoritative catalogue"
        elif implemented.get(method, False):
            status = IMPLEMENTED
            detail = (
                "existing Deriv WebSocket account authorization client"
                if method is scopes.ConnectionMethod.WEBSOCKET
                else "signed per-account MT5 Windows terminal bridge; account verification is implemented, execution lifecycle is not"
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
                detail += "; provider WebSocket authentication and reconnect lifecycle are required"
        methods[method.value] = {"status": status, "detail": detail}
    return methods

def _catalogued_connection_methods() -> dict[str, dict[str, object]]:
    """Catalogued-only providers have no verified provider-specific connection implementation."""
    return {
        method.value: {
            "status": (
                UNAVAILABLE
                if method
                in (
                    scopes.ConnectionMethod.NO_API,
                    scopes.ConnectionMethod.OAUTH2,
                    scopes.ConnectionMethod.SDK,
                )
                else NOT_IMPLEMENTED
            ),
            "detail": "catalogued only; provider-specific connection method is not verified",
        }
        for method in scopes.ConnectionMethod
    }


def _venue_rows(spec) -> list[Capability]:
    venue = spec.venue
    tests = _test_evidence(venue)
    adapter = IMPLEMENTED if spec.implemented else NOT_IMPLEMENTED
    adapter_evidence = (
        f"app/accounts/venues.py VenueSpec({venue})" if spec.implemented else (spec.blocker or "no client")
    )
    # Catalogue order support is separate from a shipped account-scoped adapter.
    execution_adapter = bool(spec.execution_adapter)
    execution_evidence = (
        "app/execution/providers/__init__.py BinanceAccountAdapter"
        if execution_adapter
        else "no provider-specific account-scoped execution adapter is wired"
    )
    statuses: dict[str, tuple[str, str]] = {
        "provider_listed": (IMPLEMENTED, "app/accounts/venues.py"),
        "adapter_code": (adapter, adapter_evidence),
        "fake_server_tests": (TESTED, tests) if tests else (NOT_IMPLEMENTED, "no test names this venue"),
        "sandbox_connection": (DATA_REQUIRED, "no owner credentials; nothing probed"),
        "live_authentication": (DATA_REQUIRED, "no owner credentials; nothing probed"),
        "market_data": (IMPLEMENTED, "keyless market data")
        if spec.keyless_market_data
        else (NOT_IMPLEMENTED, "market data needs credentials or an adapter this venue lacks"),
        "instruments": (
            (IMPLEMENTED, f"{instruments.PUBLIC_ONLY_EVIDENCE}; public filters parsed, freshness tracked")
            if instruments.cached(venue)
            else (DATA_REQUIRED, "public metadata not fetched yet; POST /health/check cannot provide it")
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
        "positions": (NOT_IMPLEMENTED, "provider positions are not synchronised by a venue adapter"),
        "reconciliation": (IMPLEMENTED, "app/execution/reconciliation.py; provider order/fill data required")
        if execution_adapter
        else (NOT_IMPLEMENTED, "provider order/fill adapter is not wired"),
        "fees": (IMPLEMENTED, execution_evidence) if execution_adapter else (
            NOT_IMPLEMENTED, "provider fee/fill adapter is not wired"
        ),
        "funding": (NOT_IMPLEMENTED, "funding data and funding-transfer integrations are not implemented; withdrawals remain disabled"),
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
