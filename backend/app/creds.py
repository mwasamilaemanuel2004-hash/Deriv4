"""Credential bag passed into venue clients.

Kept in its own module so `app/connections.py` (which builds it from encrypted storage) and the venue
clients (which consume it) do not import each other.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Creds:
    """Values keyed by lower-case settings name, e.g. `binance_api_key`."""

    values: dict[str, str] = field(default_factory=dict)

    def get(self, name: str, default: str = "") -> str:
        return self.values.get(name.lower()) or default
