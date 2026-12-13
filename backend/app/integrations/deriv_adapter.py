"""Deriv adapter.

The probe performs a real, unauthenticated WebSocket request against Deriv's
public ``active_symbols`` endpoint. It never reports ``connected`` on the basis
of configuration alone.
"""

from datetime import UTC, datetime
from time import perf_counter

from app.config import settings
from app.deriv import DerivAPIError, DerivConnection
from app.enums import CapabilityState, ConnectionState, MarketDivision
from app.health import AdapterHealth
from app.integrations.contracts import PROBE_CONTRACT_VERSION, AdapterDescriptor, IntegrationAdapter

RETRY_POLICY = "single attempt per probe; callers retry with backoff"


class DerivAdapter(IntegrationAdapter):
    provider = "deriv"

    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            provider=self.provider,
            display_name="Deriv",
            kind="market_data+execution",
            divisions=(MarketDivision.DERIV,),
            docs_url="https://api.deriv.com/",
            credential_requirements=("DERIV_APP_ID", "Deriv account API token (per user)"),
            capabilities={
                "websocket_connection": CapabilityState.IMPLEMENTED,
                "market_discovery": CapabilityState.IMPLEMENTED,
                "tick_history": CapabilityState.IMPLEMENTED,
                "proposal": CapabilityState.IMPLEMENTED,
                "contract_execution": CapabilityState.TESTED,
                "settlement_reconciliation": CapabilityState.IMPLEMENTED,
                "tick_subscription_stream": CapabilityState.EXPERIMENTAL,
            },
            probe_supported=True,
            notes=(
                "Public probe validates connectivity and market discovery. "
                "Authenticated capabilities require a user's Deriv token."
            ),
        )

    async def probe(self) -> AdapterHealth:
        """The descriptor advertises a probe, so the adapter must answer one.

        A probe is the same real request as ``health``; the separate name marks
        intent and keeps the registry contract honest.
        """

        return await self.health()

    async def health(self) -> AdapterHealth:
        checked_at = datetime.now(UTC)
        started = perf_counter()
        try:
            async with DerivConnection() as connection:
                symbols = await connection.active_symbols()
        except DerivAPIError as exc:
            return AdapterHealth(
                provider=self.provider,
                state=ConnectionState.DISCONNECTED,
                authenticated=False,
                permissions=(),
                data_freshness_seconds=None,
                last_error=str(exc),
                rate_limit="Deriv WebSocket request limits apply per connection.",
                retry_policy=RETRY_POLICY,
                checked_at=checked_at,
                detail={
                    "endpoint": settings.deriv_ws_url,
                    "latency_ms": round((perf_counter() - started) * 1000, 2),
                    "probe_version": PROBE_CONTRACT_VERSION,
                    "authenticated": False,
                },
            )
        return AdapterHealth(
            provider=self.provider,
            state=ConnectionState.CONNECTED,
            authenticated=False,
            permissions=("public_market_data",),
            data_freshness_seconds=round(perf_counter() - started, 3),
            last_error=None,
            rate_limit="Deriv WebSocket request limits apply per connection.",
            retry_policy=RETRY_POLICY,
            checked_at=checked_at,
            detail={
                "endpoint": settings.deriv_ws_url,
                "symbols": len(symbols),
                "latency_ms": round((perf_counter() - started) * 1000, 2),
                "probe_version": PROBE_CONTRACT_VERSION,
                "authenticated": False,
            },
        )
