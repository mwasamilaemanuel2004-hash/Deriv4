"""Alert delivery contracts.

An alert is a claim that something needs attention, plus the evidence that
produced it. Delivery is recorded, not assumed: a channel that is not configured
says so, and a failed attempt stays failed until the retry budget is spent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class AlertSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {"info": 1, "warning": 2, "critical": 3}[self.value]


class AlertKind(StrEnum):
    """What produced the alert. A kind is a source, never a severity."""

    STALE_DATA = "stale_data"
    INCIDENT = "incident"
    SECURITY = "security"
    MATERIAL_EVENT = "material_event"
    EXECUTION = "execution"
    SYSTEM = "system"


class ChannelState(StrEnum):
    AVAILABLE = "available"
    UNCONFIGURED = "unconfigured"
    UNAVAILABLE = "unavailable"


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    SUPPRESSED = "suppressed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Alert:
    kind: AlertKind
    severity: AlertSeverity
    subject: str
    body: str
    dedupe_key: str
    source: str
    detail: dict[str, object] = field(default_factory=dict)
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.subject.strip():
            raise ValueError("alert subject must not be empty")
        if not self.dedupe_key.strip():
            raise ValueError("alert dedupe_key must not be empty")

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "severity": self.severity.value,
            "subject": self.subject,
            "body": self.body,
            "dedupe_key": self.dedupe_key,
            "source": self.source,
            "detail": self.detail,
            "observed_at": (self.observed_at or datetime.now(UTC)).isoformat(),
        }


@dataclass(frozen=True)
class ChannelReceipt:
    channel: str
    state: ChannelState
    delivered: bool
    detail: dict[str, object] = field(default_factory=dict)
    error: str | None = None

    @property
    def status(self) -> DeliveryStatus:
        if self.delivered:
            return DeliveryStatus.DELIVERED
        if self.state is not ChannelState.AVAILABLE:
            return DeliveryStatus.UNAVAILABLE
        return DeliveryStatus.FAILED


@dataclass(frozen=True)
class DeliveryResult:
    alert: Alert
    channel: str
    status: DeliveryStatus
    attempts: int
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "dedupe_key": self.alert.dedupe_key,
            "channel": self.channel,
            "status": self.status.value,
            "attempts": self.attempts,
            "error": self.error,
        }
