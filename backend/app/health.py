"""Cross-cutting runtime contracts.

``AdapterHealth`` is shared by market-data adapters and integration adapters, so
it lives here rather than in either package. Keeping it here also prevents a
circular import between ``app.markets`` and ``app.integrations``.
"""

from dataclasses import dataclass, field
from datetime import datetime

from app.enums import ConnectionState


@dataclass(frozen=True)
class AdapterHealth:
    provider: str
    state: ConnectionState
    authenticated: bool | None
    permissions: tuple[str, ...]
    data_freshness_seconds: float | None
    last_error: str | None
    rate_limit: str | None
    retry_policy: str
    checked_at: datetime
    detail: dict[str, object] = field(default_factory=dict)
