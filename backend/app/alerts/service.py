"""Delivery of alerts, with a record per channel.

The table is the truth: one row per (dedupe_key, channel) that keeps the attempt
count, the last error and the moment the condition was last delivered. A repeat
of the same condition inside the cooldown is suppressed, not re-sent, and a
channel that is not configured is recorded as ``unavailable`` rather than
quietly counted as delivered.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts.channels import AlertChannel
from app.alerts.contracts import Alert, ChannelState, DeliveryResult, DeliveryStatus
from app.alerts.policy import AlertPolicy
from app.models import AlertDelivery


def _row_for(session: Session, dedupe_key: str, channel: str) -> AlertDelivery | None:
    return session.scalar(
        select(AlertDelivery).where(AlertDelivery.dedupe_key == dedupe_key, AlertDelivery.channel == channel)
    )


def _apply(row: AlertDelivery, alert: Alert) -> None:
    row.kind = alert.kind.value
    row.severity = alert.severity.value
    row.subject = alert.subject[:255]
    row.body = alert.body
    row.source = alert.source
    row.detail = dict(alert.detail)
    row.observed_at = alert.observed_at


def _deliver_one(
    session: Session,
    alert: Alert,
    channel: AlertChannel,
    *,
    now: datetime,
    policy: AlertPolicy,
) -> DeliveryResult:
    row = _row_for(session, alert.dedupe_key, channel.name)
    if row is None:
        row = AlertDelivery(
            dedupe_key=alert.dedupe_key,
            channel=channel.name,
            status=DeliveryStatus.PENDING.value,
            attempts=0,
        )
        session.add(row)

    if row.status == DeliveryStatus.DELIVERED.value and row.delivered_at is not None:
        delivered_at = (
            row.delivered_at if row.delivered_at.tzinfo else row.delivered_at.replace(tzinfo=now.tzinfo)
        )
        if now - delivered_at < policy.cooldown:
            return DeliveryResult(alert, channel.name, DeliveryStatus.SUPPRESSED, row.attempts)

    if row.status == DeliveryStatus.FAILED.value and row.attempts >= policy.max_attempts:
        return DeliveryResult(alert, channel.name, DeliveryStatus.FAILED, row.attempts, row.last_error)

    if row.status == DeliveryStatus.PENDING.value and row.next_attempt_at is not None and row.attempts > 0:
        next_at = (
            row.next_attempt_at
            if row.next_attempt_at.tzinfo
            else row.next_attempt_at.replace(tzinfo=now.tzinfo)
        )
        if now < next_at:
            return DeliveryResult(alert, channel.name, DeliveryStatus.SUPPRESSED, row.attempts)

    _apply(row, alert)
    receipt = channel.deliver(alert)
    if receipt.status is DeliveryStatus.UNAVAILABLE:
        row.status = DeliveryStatus.UNAVAILABLE.value
        row.last_error = (receipt.error or "channel unavailable")[:255]
        return DeliveryResult(alert, channel.name, DeliveryStatus.UNAVAILABLE, row.attempts, row.last_error)

    row.attempts += 1
    if receipt.delivered:
        row.status = DeliveryStatus.DELIVERED.value
        row.delivered_at = now
        row.next_attempt_at = None
        row.last_error = None
        return DeliveryResult(alert, channel.name, DeliveryStatus.DELIVERED, row.attempts)

    row.last_error = (receipt.error or "delivery failed")[:255]
    if row.attempts >= policy.max_attempts:
        row.status = DeliveryStatus.FAILED.value
        row.next_attempt_at = None
        return DeliveryResult(alert, channel.name, DeliveryStatus.FAILED, row.attempts, row.last_error)
    row.status = DeliveryStatus.PENDING.value
    row.next_attempt_at = now + policy.retry_delay
    return DeliveryResult(alert, channel.name, DeliveryStatus.PENDING, row.attempts, row.last_error)


def deliver(
    session: Session,
    alerts: Sequence[Alert],
    *,
    channels: Sequence[AlertChannel],
    now: datetime,
    policy: AlertPolicy | None = None,
) -> list[DeliveryResult]:
    """Deliver every alert to every channel the policy selects.

    Alerts whose dedupe key is not due are reported as suppressed, so a caller
    can tell "nothing to send" from "sent" without inspecting rows.
    """

    active = AlertPolicy() if policy is None else policy
    by_name: Mapping[str, AlertChannel] = {channel.name: channel for channel in channels}
    results: list[DeliveryResult] = []
    for alert in alerts:
        for name in active.channels_for(alert):
            channel = by_name.get(name)
            if channel is None:
                results.append(
                    DeliveryResult(alert, name, DeliveryStatus.UNAVAILABLE, 0, "channel not registered")
                )
                continue
            results.append(_deliver_one(session, alert, channel, now=now, policy=active))
    session.flush()
    return results


def channel_states(channels: Sequence[AlertChannel]) -> list[dict[str, object]]:
    return [
        {
            "channel": channel.name,
            "state": channel.state().value,
            "configured": channel.state() is ChannelState.AVAILABLE,
        }
        for channel in channels
    ]


def list_deliveries(session: Session, *, limit: int = 50, status: str | None = None) -> list[AlertDelivery]:
    query = select(AlertDelivery).order_by(AlertDelivery.updated_at.desc(), AlertDelivery.id.desc())
    if status:
        query = query.where(AlertDelivery.status == status)
    return list(session.scalars(query.limit(limit)))


def summary(session: Session) -> dict[str, object]:
    rows = list(session.scalars(select(AlertDelivery)))
    by_status: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for row in rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
        by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
    undelivered = [row for row in rows if row.status != DeliveryStatus.DELIVERED.value]
    return {
        "total": len(rows),
        "by_status": by_status,
        "by_severity": by_severity,
        "undelivered": [
            {
                "dedupe_key": row.dedupe_key,
                "channel": row.channel,
                "status": row.status,
                "severity": row.severity,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in sorted(undelivered, key=lambda row: row.updated_at, reverse=True)[:20]
        ],
    }
