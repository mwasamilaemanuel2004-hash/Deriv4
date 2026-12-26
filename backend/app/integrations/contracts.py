"""Integration adapter contract.

Every adapter must be able to answer, truthfully: is the connection up, is the
credential accepted, which permissions were granted, how fresh is the data, what
is the last provider error, what rate limits apply, what retry policy is in use,
and what is the overall health. An adapter that has no implementation reports
``unavailable`` rather than an optimistic default.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.enums import CapabilityState, MarketDivision
from app.health import AdapterHealth

# Recorded with every probe so a stored result can be read against the contract
# that produced it. Bump when the fields a probe reports change.
PROBE_CONTRACT_VERSION = "probe.v1"


class ProbeNotSupported(RuntimeError):
    """Raised when an adapter cannot be probed in this deployment."""


@dataclass(frozen=True)
class AdapterDescriptor:
    provider: str
    display_name: str
    kind: str  # market_data | execution | automation
    divisions: tuple[MarketDivision, ...]
    docs_url: str
    credential_requirements: tuple[str, ...]
    capabilities: dict[str, CapabilityState] = field(default_factory=dict)
    probe_supported: bool = False
    notes: str = ""
    #: False when this deployment has evidence the provider refuses it (a recorded
    #: 451 or 403, for example). None means "not known", never "assume it works".
    reachable: bool | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "display_name": self.display_name,
            "kind": self.kind,
            "divisions": [division.value for division in self.divisions],
            "docs_url": self.docs_url,
            "credential_requirements": list(self.credential_requirements),
            "capabilities": {name: state.value for name, state in sorted(self.capabilities.items())},
            "probe_supported": self.probe_supported,
            "reachable": self.reachable,
            "notes": self.notes,
        }


class IntegrationAdapter(ABC):
    provider: str

    @abstractmethod
    def descriptor(self) -> AdapterDescriptor: ...

    @abstractmethod
    async def health(self) -> AdapterHealth: ...
