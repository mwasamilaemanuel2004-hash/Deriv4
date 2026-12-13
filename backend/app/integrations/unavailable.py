"""Adapters for providers that are declared but not implemented.

These exist so the registry can list the intended integration surface without
ever presenting an unimplemented provider as connected.
"""

from datetime import UTC, datetime

from app.enums import CapabilityState, ConnectionState, MarketDivision
from app.health import AdapterHealth
from app.integrations.contracts import AdapterDescriptor, IntegrationAdapter, ProbeNotSupported

NOT_IMPLEMENTED = "No adapter, credentials or verification exist in Phase 1."


class UnavailableAdapter(IntegrationAdapter):
    def __init__(
        self,
        *,
        provider: str,
        display_name: str,
        kind: str,
        divisions: tuple[MarketDivision, ...],
        docs_url: str,
        credential_requirements: tuple[str, ...],
        notes: str = NOT_IMPLEMENTED,
    ) -> None:
        self.provider = provider
        self._display_name = display_name
        self._kind = kind
        self._divisions = divisions
        self._docs_url = docs_url
        self._credential_requirements = credential_requirements
        self._notes = notes

    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            provider=self.provider,
            display_name=self._display_name,
            kind=self._kind,
            divisions=self._divisions,
            docs_url=self._docs_url,
            credential_requirements=self._credential_requirements,
            capabilities={
                "connection": CapabilityState.UNAVAILABLE,
                "market_data": CapabilityState.UNAVAILABLE,
                "execution": CapabilityState.UNAVAILABLE,
            },
            probe_supported=False,
            notes=self._notes,
        )

    async def health(self) -> AdapterHealth:
        return AdapterHealth(
            provider=self.provider,
            state=ConnectionState.UNAVAILABLE,
            authenticated=None,
            permissions=(),
            data_freshness_seconds=None,
            last_error=None,
            rate_limit=None,
            retry_policy="not applicable",
            checked_at=datetime.now(UTC),
            detail={"reason": self._notes},
        )

    async def probe(self) -> AdapterHealth:
        raise ProbeNotSupported(f"{self.provider} has no implemented adapter to probe.")
