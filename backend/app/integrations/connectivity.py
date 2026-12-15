"""Recorded provider connectivity.

Two rules drive this module:

1. A provider is never described as connected without a recorded probe or a
   successful request.
2. A backfill is not retried against a provider that is recorded as unreachable;
   the platform verifies connectivity first, then collects data.

The single source of truth is ``system_health_snapshots`` with
``component = "integration:<provider>"``. The probe endpoint, the worker's
provider check and the backfill failure path all write there, so an operator and
the research director read the same evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ConnectionState, IncidentSeverity, IncidentStatus
from app.governance.incidents import raise_incident, resolve_incident
from app.models import Incident, SystemHealthSnapshot

BLOCKED_STATES = frozenset(
    {
        ConnectionState.DISCONNECTED.value,
        ConnectionState.UNAVAILABLE.value,
    }
)
DIVISION_PROVIDERS: dict[str, str] = {"deriv": "deriv", "crypto": "coinbase"}


@dataclass(frozen=True)
class Connectivity:
    provider: str
    state: str
    error: str | None
    observed_at: datetime

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "state": self.state,
            "error": self.error,
            "observed_at": self.observed_at.isoformat(),
            "retry_allowed": not is_blocked(self.state),
        }


def provider_for(division: str) -> str | None:
    return DIVISION_PROVIDERS.get(division)


def is_blocked(state: str | None) -> bool:
    return state in BLOCKED_STATES


def incident_key(provider: str) -> str:
    return f"provider:{provider}:unreachable"


def record(
    session: Session,
    provider: str,
    state: str,
    *,
    error: str | None = None,
    detail: dict[str, object] | None = None,
    now: datetime | None = None,
) -> Connectivity:
    """Append a connectivity observation. History is kept, never overwritten."""

    moment = now or datetime.now(UTC)
    session.add(
        SystemHealthSnapshot(
            component=f"integration:{provider}",
            status=state,
            detail={"state": state, "error": error, **(detail or {})},
            created_at=moment,
        )
    )
    session.commit()
    return Connectivity(provider=provider, state=state, error=error, observed_at=moment)


def latest(session: Session, provider: str) -> Connectivity | None:
    row = session.scalar(
        select(SystemHealthSnapshot)
        .where(SystemHealthSnapshot.component == f"integration:{provider}")
        .order_by(SystemHealthSnapshot.id.desc())
        .limit(1)
    )
    if row is None:
        return None
    detail = row.detail if isinstance(row.detail, dict) else {}
    error = detail.get("error")
    return Connectivity(
        provider=provider,
        state=row.status,
        error=str(error) if error else None,
        observed_at=row.created_at,
    )


def open_unreachable_incident(
    session: Session,
    provider: str,
    error: str,
    *,
    source: str,
    now: datetime | None = None,
) -> Incident:
    """Open the incident for a provider already recorded as unreachable.

    Callers that have written the snapshot themselves use this, so one probe
    leaves one observation row and one incident rather than a duplicate pair.
    """

    moment = now or datetime.now(UTC)
    return raise_incident(
        session,
        key=incident_key(provider),
        source=source,
        severity=IncidentSeverity.CRITICAL,
        title=f"{provider} is unreachable; data collection is paused",
        detail={"provider": provider, "error": error, "paused_at": moment.isoformat()},
        now=moment,
    )


def record_unreachable(
    session: Session,
    provider: str,
    error: str,
    *,
    source: str,
    detail: dict[str, object] | None = None,
    now: datetime | None = None,
) -> Incident:
    """Record the connectivity failure and the incident that carries the error.

    The provider error is stored verbatim so a later reader can tell a provider
    outage from a credential problem without re-running the request.
    """

    moment = now or datetime.now(UTC)
    record(
        session,
        provider,
        ConnectionState.DISCONNECTED.value,
        error=error,
        detail={"source": source, **(detail or {})},
        now=moment,
    )
    return open_unreachable_incident(session, provider, error, source=source, now=moment)


def resolve_unreachable(
    session: Session,
    provider: str,
    *,
    note: str,
    now: datetime | None = None,
) -> Incident | None:
    """Close the open unreachable incident after a probe succeeds."""

    row = session.scalar(
        select(Incident).where(
            Incident.key == incident_key(provider),
            Incident.status.in_((IncidentStatus.OPEN.value, IncidentStatus.ACKNOWLEDGED.value)),
        )
    )
    if row is None:
        return None
    return resolve_incident(session, row.id, actor="ops.provider_check", note=note, now=now)
