"""What becomes an alert.

Every function here turns an observed record into an :class:`Alert` that cites
it. Nothing is invented: if health is fine, no incident is open and no event is
material, the sweep produces an empty list and says so.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.alerts.contracts import Alert, AlertKind, AlertSeverity
from app.news.contracts import ConfirmationStatus, EventRecord
from app.news.pipeline import HOLD_MATERIALITY

#: A component in this state means data is not arriving as expected.
STALE_STATES = {"stale", "degraded", "down"}

#: Denied logins inside the window that justify one security alert.
DENIED_LOGIN_THRESHOLD = 5
DENIED_LOGIN_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True)
class HealthComponent:
    name: str
    status: str
    detail: str
    required: bool = True


def from_health(components: Iterable[HealthComponent]) -> list[Alert]:
    """One alert per unhealthy component, with the component's own explanation."""

    alerts: list[Alert] = []
    for component in components:
        if component.status not in STALE_STATES:
            continue
        severity = AlertSeverity.CRITICAL if component.status == "down" else AlertSeverity.WARNING
        kind = AlertKind.STALE_DATA if component.name.startswith("integration:") else AlertKind.SYSTEM
        alerts.append(
            Alert(
                kind=kind,
                severity=severity,
                subject=f"{component.name} is {component.status}",
                body=component.detail,
                dedupe_key=f"health:{component.name}",
                source="ops.health",
                detail={
                    "component": component.name,
                    "status": component.status,
                    "required": component.required,
                    "explanation": component.detail,
                },
            )
        )
    return alerts


def from_incidents(incidents: Iterable[object]) -> list[Alert]:
    """Open incidents become alerts; a resolved one is not re-raised here."""

    alerts: list[Alert] = []
    for incident in incidents:
        severity_value = str(getattr(incident, "severity", "warning"))
        try:
            severity = AlertSeverity(severity_value)
        except ValueError:
            severity = AlertSeverity.WARNING
        key = str(getattr(incident, "key", ""))
        if not key:
            continue
        opened_at = getattr(incident, "opened_at", None)
        alerts.append(
            Alert(
                kind=AlertKind.INCIDENT,
                severity=severity,
                subject=f"Incident {key}: {getattr(incident, 'title', '')}"[:255],
                body=f"Source {getattr(incident, 'source', 'unknown')} opened this incident.",
                dedupe_key=f"incident:{key}",
                source=str(getattr(incident, "source", "incident")),
                detail={
                    "incident_key": key,
                    "status": getattr(incident, "status", None),
                    "opened_at": opened_at.isoformat() if isinstance(opened_at, datetime) else None,
                },
                observed_at=opened_at if isinstance(opened_at, datetime) else None,
            )
        )
    return alerts


def from_security(events: Iterable[object], *, now: datetime) -> list[Alert]:
    """Denied logins above the threshold, plus failed security actions.

    A single wrong password is not an alert; five inside fifteen minutes is a
    pattern worth telling someone about.
    """

    denied: list[object] = []
    failures: dict[str, list[object]] = {}
    for event in events:
        action = str(getattr(event, "action", ""))
        outcome = str(getattr(event, "outcome", "success"))
        if action == "auth.login" and outcome == "denied":
            denied.append(event)
            continue
        if action.startswith("security.") and outcome != "success":
            failures.setdefault(action, []).append(event)

    alerts: list[Alert] = []
    if len(denied) >= DENIED_LOGIN_THRESHOLD:
        alerts.append(
            Alert(
                kind=AlertKind.SECURITY,
                severity=AlertSeverity.WARNING,
                subject=f"{len(denied)} denied logins in {int(DENIED_LOGIN_WINDOW.total_seconds() // 60)} minutes",
                body="Repeated authentication failures. Review the audit trail for source addresses.",
                dedupe_key="security:denied-login",
                source="audit",
                detail={
                    "count": len(denied),
                    "window_minutes": int(DENIED_LOGIN_WINDOW.total_seconds() // 60),
                    "threshold": DENIED_LOGIN_THRESHOLD,
                    "last_seen_at": now.isoformat(),
                },
                observed_at=now,
            )
        )
    for action, rows in failures.items():
        alerts.append(
            Alert(
                kind=AlertKind.SECURITY,
                severity=AlertSeverity.WARNING,
                subject=f"Security check failed: {action}",
                body=f"{len(rows)} failed audit events for {action}.",
                dedupe_key=f"security:{action}",
                source="audit",
                detail={"action": action, "count": len(rows)},
                observed_at=now,
            )
        )
    return alerts


def from_events(events: Sequence[EventRecord], *, now: datetime) -> list[Alert]:
    """Material, confirmed events. A rumour is never worth waking someone for."""

    alerts: list[Alert] = []
    for event in events:
        if event.materiality < HOLD_MATERIALITY:
            continue
        if event.confirmation not in {ConfirmationStatus.CONFIRMED, ConfirmationStatus.OFFICIAL}:
            continue
        severity = AlertSeverity.CRITICAL if event.materiality >= 0.85 else AlertSeverity.WARNING
        alerts.append(
            Alert(
                kind=AlertKind.MATERIAL_EVENT,
                severity=severity,
                subject=event.headline[:255],
                body=(
                    f"{event.category.value} event from {event.source} ({event.confirmation.value}). "
                    f"Materiality {event.materiality:.2f}."
                ),
                dedupe_key=f"event:{event.event_id}",
                source=event.source,
                detail={
                    "event_id": event.event_id,
                    "category": event.category.value,
                    "confirmation": event.confirmation.value,
                    "materiality": round(event.materiality, 4),
                    "divisions": list(event.divisions),
                    "url": event.url,
                },
                observed_at=now,
            )
        )
    return alerts
