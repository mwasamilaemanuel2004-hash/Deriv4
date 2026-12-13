"""Incidents and system flags.

An incident is raised by evidence, not by an operator's opinion: every caller
supplies the observation that produced it. The key is deterministic, so a
recurring condition updates one incident instead of flooding the table.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import IncidentSeverity, IncidentStatus
from app.models import Incident, SystemFlag

EMERGENCY_STOP_FLAG = "emergency_stop"
EXECUTION_MODE_FLAG = "execution_mode"


class IncidentError(ValueError):
    """The incident request is not valid."""


def _now(moment: datetime | None) -> datetime:
    return moment or datetime.now(UTC)


def raise_incident(
    session: Session,
    *,
    key: str,
    source: str,
    title: str,
    severity: IncidentSeverity | str = IncidentSeverity.WARNING,
    detail: dict[str, object] | None = None,
    now: datetime | None = None,
) -> Incident:
    if not key or len(key) > 160:
        raise IncidentError("incident key must be 1-160 characters")
    moment = _now(now)
    row = session.scalar(select(Incident).where(Incident.key == key))
    if row is None:
        row = Incident(
            key=key,
            source=source,
            severity=str(severity),
            status=IncidentStatus.OPEN.value,
            title=title[:200],
            detail=dict(detail or {}),
            opened_at=moment,
        )
        session.add(row)
    else:
        previous = dict(row.detail or {})
        history = cast(list[dict[str, object]], previous.pop("history", []) or [])
        if previous:
            history.append(previous)
        row.severity = str(severity)
        row.title = title[:200]
        row.detail = {**(detail or {}), "history": history[-5:]}
        if row.status == IncidentStatus.RESOLVED.value:
            row.status = IncidentStatus.OPEN.value
            row.opened_at = moment
            row.resolved_at = None
            row.resolved_by = None
            row.acknowledged_at = None
    session.commit()
    session.refresh(row)
    return row


def acknowledge_incident(
    session: Session, incident_id: int, *, actor: str, now: datetime | None = None
) -> Incident:
    row = session.get(Incident, incident_id)
    if row is None:
        raise IncidentError(f"no incident {incident_id}")
    if row.status == IncidentStatus.RESOLVED.value:
        raise IncidentError("a resolved incident cannot be acknowledged")
    row.status = IncidentStatus.ACKNOWLEDGED.value
    row.acknowledged_at = _now(now)
    session.commit()
    session.refresh(row)
    return row


def resolve_incident(
    session: Session,
    incident_id: int,
    *,
    actor: str,
    note: str = "",
    now: datetime | None = None,
) -> Incident:
    row = session.get(Incident, incident_id)
    if row is None:
        raise IncidentError(f"no incident {incident_id}")
    row.status = IncidentStatus.RESOLVED.value
    row.resolved_at = _now(now)
    row.resolved_by = actor
    if note:
        row.detail = {**row.detail, "resolution": note}
    session.commit()
    session.refresh(row)
    return row


def open_incidents(session: Session) -> list[Incident]:
    return list(
        session.scalars(
            select(Incident)
            .where(Incident.status != IncidentStatus.RESOLVED.value)
            .order_by(Incident.opened_at.desc())
        )
    )


def incident_summary(session: Session) -> dict[str, object]:
    rows = list(session.scalars(select(Incident)))
    by_status: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for row in rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
        if row.status != IncidentStatus.RESOLVED.value:
            by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
    return {
        "total": len(rows),
        "by_status": by_status,
        "open_by_severity": by_severity,
        "open": [
            {
                "id": row.id,
                "key": row.key,
                "source": row.source,
                "severity": row.severity,
                "status": row.status,
                "title": row.title,
                "opened_at": row.opened_at.isoformat(),
            }
            for row in open_incidents(session)
        ],
    }


def get_flag(session: Session, key: str) -> dict[str, object] | None:
    row = session.scalar(select(SystemFlag).where(SystemFlag.key == key))
    return dict(row.value) if row is not None else None


def set_flag(
    session: Session,
    key: str,
    value: dict[str, object],
    *,
    actor: str,
    now: datetime | None = None,
) -> SystemFlag:
    moment = _now(now)
    row = session.scalar(select(SystemFlag).where(SystemFlag.key == key))
    if row is None:
        row = SystemFlag(key=key, value=dict(value), updated_at=moment, updated_by=actor)
        session.add(row)
    else:
        row.value = dict(value)
        row.updated_at = moment
        row.updated_by = actor
    session.commit()
    session.refresh(row)
    return row


def emergency_stop_active(session: Session) -> bool:
    value = get_flag(session, EMERGENCY_STOP_FLAG) or {}
    return bool(value.get("active", False))


def set_emergency_stop(
    session: Session,
    *,
    active: bool,
    actor: str,
    reason: str,
    now: datetime | None = None,
) -> SystemFlag:
    moment = _now(now)
    flag = set_flag(
        session,
        EMERGENCY_STOP_FLAG,
        {"active": active, "reason": reason[:256], "changed_at": moment.isoformat(), "changed_by": actor},
        actor=actor,
        now=moment,
    )
    severity = IncidentSeverity.CRITICAL if active else IncidentSeverity.INFO
    raise_incident(
        session,
        key=f"emergency_stop:{'engaged' if active else 'released'}",
        source="governance",
        title=("Emergency stop engaged" if active else "Emergency stop released"),
        severity=severity,
        detail={"reason": reason, "actor": actor},
        now=moment,
    )
    return flag
