"""Per-venue capability matrix: what each provider can actually do, and the evidence behind the claim.

Phase 7/8 carried this idea as `app/capabilities.py` (16 capabilities x 35 providers). Phase 4 already owns two things
that must not be duplicated: the capability *registry* (`app/capabilities/`, with its activation gate) and the venue
*catalogue* (`app/accounts/venues.py`, the authoritative `VENUES`). So this module adds nothing new to either - it
derives per-venue rows from the `VenueSpec` itself plus the test suite, and lists the catalogued-only providers that
neither line can reach.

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

#: Providers a directive names that neither line ships an adapter for. Kept here so the answer to "can we trade
#: KuCoin?" is a row, not a guess.
CATALOGUED_ONLY: tuple[tuple[str, str, str], ...] = (
    ("kucoin", "KuCoin", "exchange"),
    ("gate", "Gate.io", "exchange"),
    ("bitget", "Bitget", "exchange"),
    ("htx", "HTX", "exchange"),
    ("crypto_com", "Crypto.com", "exchange"),
    ("bingx", "BingX", "exchange"),
    ("deribit", "Deribit", "exchange"),
    ("bitfinex", "Bitfinex", "exchange"),
    ("whitebit", "WhiteBIT", "exchange"),
    ("phemex", "Phemex", "exchange"),
    ("fxcm", "FXCM", "broker"),
    ("xm", "XM", "broker"),
    ("fp_markets", "FP Markets", "broker"),
    ("tickmill", "Tickmill", "broker"),
    ("admirals", "Admirals", "broker"),
    ("hfm", "HFM", "broker"),
    ("avatrade", "AvaTrade", "broker"),
    ("roboforex", "RoboForex", "broker"),
)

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
    """Return provider-specific methods; never infer a method from a generic catalogue flag."""
    methods: dict[str, dict[str, object]] = {}
    terminal_text = spec.required_method.lower()
    terminal_supported = (
        spec.group == "terminal"
        or "mt5 bridge" in terminal_text
        or "terminal bridge" in terminal_text
        or "tws or ib gateway" in terminal_text
    )
    oauth_supported = "oauth2" in terminal_text or "oauth 2" in terminal_text
    sdk_supported = "sdk" in terminal_text
    for method in scopes.ConnectionMethod:
        if method is scopes.ConnectionMethod.API:
            rest_supported = bool(spec.implemented and spec.venue != "deriv")
            methods[method.value] = {
                "status": IMPLEMENTED if rest_supported else (NOT_IMPLEMENTED if spec.implemented else UNAVAILABLE),
                "detail": (
                    "REST account client is implemented"
                    if rest_supported
                    else "Deriv account authorization uses its WebSocket protocol, not REST"
                    if spec.venue == "deriv"
                    else (spec.blocker or "no REST client is implemented")
                ),
            }
        elif method is scopes.ConnectionMethod.WEBSOCKET:
            websocket_supported = spec.venue == "deriv" and spec.implemented
            methods[method.value] = {
                "status": IMPLEMENTED if websocket_supported else UNAVAILABLE,
                "detail": (
                    "Deriv authorization uses the existing WebSocket client"
                    if websocket_supported
                    else "no provider-specific WebSocket account connector is implemented"
                ),
            }
        elif method is scopes.ConnectionMethod.TERMINAL:
            methods[method.value] = {
                "status": NOT_IMPLEMENTED if terminal_supported else UNAVAILABLE,
                "detail": (
                    "provider documents a terminal/gateway route; its isolated production adapter is not implemented"
                    if terminal_supported
                    else "no provider-specific terminal route is documented in this catalogue"
                ),
            }
        elif method is scopes.ConnectionMethod.OAUTH2:
            methods[method.value] = {
                "status": NOT_IMPLEMENTED if oauth_supported else UNAVAILABLE,
                "detail": (
                    "provider requires an OAuth2 authorization/token lifecycle; it is not implemented"
                    if oauth_supported
                    else "no provider-specific OAuth2 path is documented"
                ),
            }
        elif method is scopes.ConnectionMethod.SDK:
            methods[method.value] = {
                "status": NOT_IMPLEMENTED if sdk_supported else UNAVAILABLE,
                "detail": (
                    "official provider SDK integration is not implemented"
                    if sdk_supported
                    else "no provider-specific SDK path is documented"
                ),
            }
        elif method is scopes.ConnectionMethod.NO_API:
            methods[method.value] = {
                "status": NOT_IMPLEMENTED if terminal_supported else UNAVAILABLE,
                "detail": (
                    "provider documents a terminal route; use only a broker-approved isolated terminal bridge"
                    if terminal_supported
                    else "no provider-approved no-API connection path is documented in this catalogue"
                ),
            }
        elif method is scopes.ConnectionMethod.MCP:
            methods[method.value] = {
                "status": NOT_IMPLEMENTED,
                "detail": "MCP servers are not implemented; a configured URL is not a client",
            }
        else:
            methods[method.value] = {
                "status": UNAVAILABLE,
                "detail": f"no provider-specific {method.value.lower()} connection route is documented",
            }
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
    # VenueSpec.supports_orders describes provider capability, not shipped execution code.
    # Only adapters wired through build_live_adapter may be counted as implemented here.
    execution_adapter = venue in {"binance"}
    execution_evidence = (
        "app/execution/providers/__init__.py BinanceAccountAdapter"
        if execution_adapter
        else "no provider-specific execution adapter is wired in build_live_adapter"
    )
    # Catalogue order support is not an execution adapter. Derive execution capabilities
    # from the exact gateway that would receive an order, not from VenueSpec.supports_orders.
    from app.execution.contracts import ExecutionCapability
    from app.execution.factory import describe_gateway

    gateway = describe_gateway()
    claims = set(gateway.get("capabilities", {}).get(venue, []))
    sandbox_submit = ExecutionCapability.VERIFIED_SANDBOX_SUBMISSION.value in claims
    live_submit = ExecutionCapability.VERIFIED_ORDER_SUBMISSION.value in claims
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
        "submit": (
            (VERIFIED, "gateway adapter claims verified_order_submission")
            if live_submit
            else (TESTED, "gateway adapter claims verified_sandbox_submission; live submission is not claimed")
            if sandbox_submit
            else (
                NOT_IMPLEMENTED,
                "catalogue order support is not proof; no provider gateway adapter currently claims verified submission",
            )
        ),
        "order_lookup": (VERIFIED, "gateway adapter claims verified_order_status")
        if ExecutionCapability.VERIFIED_ORDER_STATUS.value in claims
        else (NOT_IMPLEMENTED, "no provider gateway adapter claims verified order-status access"),
        "cancel": (NOT_IMPLEMENTED, "no provider-specific cancellation capability is registered in the execution gateway"),
        "balance": (IMPLEMENTED, "VenueClient balance")
        if spec.implemented
        else (NOT_IMPLEMENTED, "no client"),
        "executions": (VERIFIED, "gateway adapter claims verified_fill_capture")
        if ExecutionCapability.VERIFIED_FILL_CAPTURE.value in claims
        else (NOT_IMPLEMENTED, "no provider gateway adapter claims verified fill capture"),
        "positions": (VERIFIED, "gateway adapter claims verified_position_access")
        if ExecutionCapability.VERIFIED_POSITION_ACCESS.value in claims
        else (NOT_IMPLEMENTED, "no provider gateway adapter claims verified position access"),
        "reconciliation": (VERIFIED, "gateway adapter claims verified_reconciliation")
        if ExecutionCapability.VERIFIED_RECONCILIATION.value in claims
        else (NOT_IMPLEMENTED, "no provider gateway adapter claims verified reconciliation"),
        "fees": (NOT_IMPLEMENTED, "provider fill fee/commission parsing is not integrated"),
        "funding": (NOT_IMPLEMENTED, "funding data and funding-transfer integrations are not implemented; withdrawals remain disabled"),
    }
    return [_row(venue, capability, *statuses[capability]) for capability in CAPABILITIES]


def _catalogued_rows(provider_id: str, blocker: str) -> list[Capability]:
    rows: list[Capability] = []
    for capability in CAPABILITIES:
        if capability == "provider_listed":
            rows.append(_row(provider_id, capability, NOT_IMPLEMENTED, "not in VENUES; catalogued here only"))
        elif capability == "adapter_code":
            rows.append(_row(provider_id, capability, NOT_IMPLEMENTED, blocker))
        elif capability in ("sandbox_connection", "live_authentication"):
            rows.append(_row(provider_id, capability, DATA_REQUIRED, "no adapter, so nothing to probe"))
        elif capability == "funding":
            rows.append(
                _row(
                    provider_id,
                    capability,
                    NOT_IMPLEMENTED,
                    "no provider funding or transfer adapter is implemented; withdrawal remains prohibited",
                )
            )
        else:
            rows.append(_row(provider_id, capability, NOT_IMPLEMENTED, blocker))
    return rows


def matrix(provider_id: str) -> list[Capability]:
    for spec in VENUES.values():
        if spec.venue == provider_id:
            return _venue_rows(spec)
    for row_id, _title, _category in CATALOGUED_ONLY:
        if row_id == provider_id:
            return _catalogued_rows(row_id, f"catalogued only: {row_id} has no adapter in this repository")
    raise KeyError(provider_id)


def provider_ids() -> list[str]:
    return [spec.venue for spec in VENUES.values()] + [row_id for row_id, _t, _c in CATALOGUED_ONLY]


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
                "connection_methods": connection_methods(spec),
                "capabilities": [row.as_dict() for row in _venue_rows(spec)],
            }
        )
    for provider_id, title, category in CATALOGUED_ONLY:
        rows.append(
            {
                "provider_id": provider_id,
                "title": title,
                "category": category,
                "implemented": False,
                "supports_orders": False,
                "connection_methods": _catalogued_connection_methods(),
                "capabilities": [row.as_dict() for row in _catalogued_rows(provider_id, "no adapter")],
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
        "catalogued_only": len(CATALOGUED_ONLY),
        "counts": counts,
        "providers_with_verified_capability": sorted(verified),
    }
