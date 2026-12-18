"""The sweep: collect what is wrong, deliver it, record what happened.

One function is used by the worker handler and by the operator endpoint, so a
manual sweep and a scheduled one cannot drift apart.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import service, sources
from app.alerts.channels import AlertChannel, default_channels
from app.alerts.contracts import Alert, AlertKind, AlertSeverity, DeliveryResult, DeliveryStatus
from app.alerts.policy import AlertPolicy
from app.config import settings
from app.governance.incidents import open_incidents, raise_incident
from app.models import AuditEvent
from app.news import store as news_store
from app.news.contracts import EventRecord
from app.news.pipeline import MONITOR_WINDOW

#: How far back the security source looks.
SECURITY_LOOKBACK = timedelta(hours=1)


@dataclass
class SweepOutcome:
    alerts: list[Alert] = field(default_factory=list)
    results: list[DeliveryResult] = field(default_factory=list)
    escalated: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for result in self.results:
            counts[result.status.value] = counts.get(result.status.value, 0) + 1
        return counts

    def as_dict(self) -> dict[str, object]:
        return {
            "alerts": len(self.alerts),
            "deliveries": self.counts(),
            "escalated": self.escalated,
            "by_kind": _tally(alert.kind.value for alert in self.alerts),
            "by_severity": _tally(alert.severity.value for alert in self.alerts),
        }


def _tally(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def health_components(session: Session) -> list[sources.HealthComponent]:
    """Read the live health contract without going through HTTP."""

    from app.api.system import system_health

    report = system_health(session)
    return [
        sources.HealthComponent(
            name=component.name,
            status=component.status,
            detail=component.detail,
            required=component.required,
        )
        for component in report.components
    ]


def collect(
    session: Session,
    *,
    now: datetime,
    components: Sequence[sources.HealthComponent] | None = None,
) -> list[Alert]:
    security_events = list(
        session.scalars(
            select(AuditEvent)
            .where(AuditEvent.created_at >= now - SECURITY_LOOKBACK)
            .order_by(AuditEvent.created_at.desc())
            .limit(500)
        )
    )
    events = [event for event in news_store.recent(session, now=now) if _in_monitor(event, now)]

    observed = list(components) if components is not None else health_components(session)
    alerts = [
        *sources.from_health(observed),
        *sources.from_incidents(open_incidents(session)),
        *sources.from_security(security_events, now=now),
        *sources.from_events(events, now=now),
    ]
    # One alert per dedupe key per sweep, keeping the most severe reading.
    by_key: dict[str, Alert] = {}
    for alert in alerts:
        current = by_key.get(alert.dedupe_key)
        if current is None or alert.severity.rank > current.severity.rank:
            by_key[alert.dedupe_key] = alert
    return sorted(by_key.values(), key=lambda alert: (-alert.severity.rank, alert.dedupe_key))


def _in_monitor(event: EventRecord, now: datetime) -> bool:
    when = event.event_at or event.published_at or event.retrieved_at
    if when.tzinfo is None:
        when = when.replace(tzinfo=now.tzinfo)
    return now - MONITOR_WINDOW <= when <= now + MONITOR_WINDOW


def run(
    session: Session,
    *,
    now: datetime,
    channels: Sequence[AlertChannel] | None = None,
    policy: AlertPolicy | None = None,
    components: Sequence[sources.HealthComponent] | None = None,
) -> SweepOutcome:
    active_channels = (
        list(channels) if channels is not None else default_channels(webhook_url=settings.alert_webhook_url)
    )
    alerts = collect(session, now=now, components=components)
    results = service.deliver(session, alerts, channels=active_channels, now=now, policy=policy)
    outcome = SweepOutcome(alerts=alerts, results=results)
    outcome.escalated = escalate(session, results, now=now)
    session.commit()
    return outcome


def escalate(session: Session, results: Sequence[DeliveryResult], *, now: datetime) -> list[str]:
    """An undeliverable critical alert becomes an incident.

    Alerts that are themselves incident notifications are excluded, so the
    escalation cannot feed itself.
    """

    escalated: list[str] = []
    for result in results:
        if result.status not in {DeliveryStatus.FAILED, DeliveryStatus.UNAVAILABLE}:
            continue
        if result.alert.severity is not AlertSeverity.CRITICAL:
            continue
        if result.alert.kind is AlertKind.INCIDENT:
            continue
        raise_incident(
            session,
            key=f"alert:{result.alert.dedupe_key}",
            source="alerts.sweep",
            title=f"Critical alert could not be delivered: {result.alert.subject}"[:200],
            severity=AlertSeverity.CRITICAL.value,
            detail={
                "channel": result.channel,
                "status": result.status.value,
                "error": result.error,
                "dedupe_key": result.alert.dedupe_key,
                "observed_at": now.isoformat(),
            },
            now=now,
        )
        escalated.append(f"alert:{result.alert.dedupe_key}")
    return escalated
