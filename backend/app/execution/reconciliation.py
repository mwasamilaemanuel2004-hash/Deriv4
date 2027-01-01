"""One reconciliation path, on top of the gateway's existing comparison.

`ExecutionGateway.reconcile` already compares local fills with the venue's execution reports. This module adds what a
scheduler needs around it: an account-scoped run record, typed incidents for critical discrepancies, and the rule that a
failed provider call is a failure - never a zero balance and never a clean reconciliation.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.execution.contracts import Discrepancy
from app.execution.gateway import ExecutionGateway
from app.models import ExecutionReconciliation, Incident

CRITICAL_SEVERITIES = {"critical", "high"}


@dataclass(frozen=True)
class ReconciliationOutcome:
    run_id: int
    status: str
    orders_checked: int
    fills_checked: int
    discrepancies: tuple[dict[str, object], ...]
    incidents: int
    error_class: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "orders_checked": self.orders_checked,
            "fills_checked": self.fills_checked,
            "discrepancies": list(self.discrepancies),
            "incidents": self.incidents,
            "error_class": self.error_class,
        }


def reconcile_account(
    session: Session,
    *,
    scoped,
    gateway: ExecutionGateway | None = None,
    now: datetime | None = None,
    account_id: int | None = None,
) -> ReconciliationOutcome:
    """Reconcile one account's orders and fills against the venue.

    `scoped` is a :class:`app.execution.context.ScopedAccount`, so the venue call carries that account's credential and
    nothing else.
    """
    moment = now or datetime.now(UTC)
    context = scoped.context
    engine = gateway or ExecutionGateway(adapters=(scoped.adapter,))
    run = ExecutionReconciliation(
        account_id=account_id,
        provider=context.venue,
        status="running",
        user_id=context.user_id,
        environment=context.environment,
        connection_id=context.connection_id,
        started_at=moment,
        discrepancies=[],
    )
    session.add(run)
    session.commit()

    try:
        report = engine.reconcile(
            session, provider=context.venue, account_id=account_id, now=moment, adapter=scoped.adapter
        )
    except Exception as exc:  # noqa: BLE001 - any failure is a failed run, never an empty match
        error_class = str(getattr(exc, "kind", "") or type(exc).__name__)
        session.rollback()
        return _fail(session, run, moment, error_class, str(exc))

    typed = _as_dicts(report.discrepancies)
    open_incidents = 0
    for entry in typed:
        if str(entry.get("severity")) in CRITICAL_SEVERITIES:
            open_incidents += _incident(session, run, entry, moment)

    run.status = "discrepancies" if typed else "matched"
    run.orders_checked = int(getattr(report, "orders_checked", 0))
    run.fills_checked = int(getattr(report, "fills_checked", 0))
    run.discrepancies = typed
    run.incidents = open_incidents
    run.finished_at = datetime.now(UTC)
    session.commit()
    return ReconciliationOutcome(
        run_id=run.id,
        status=run.status,
        orders_checked=run.orders_checked,
        fills_checked=run.fills_checked,
        discrepancies=tuple(typed),
        incidents=open_incidents,
    )


def _as_dicts(discrepancies: Iterable[object] | None) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for item in discrepancies or ():
        if isinstance(item, Discrepancy):
            out.append({"kind": item.code, "detail": item.detail, "severity": item.severity})
        elif isinstance(item, dict):
            out.append({str(key): value for key, value in item.items()})
        else:
            out.append({"kind": "unclassified", "detail": repr(item)[:256], "severity": "warning"})
    return out


def _incident(
    session: Session, run: ExecutionReconciliation, entry: dict[str, object], moment: datetime
) -> int:
    key = f"reconcile:{run.provider}:{run.connection_id}:{str(entry.get('kind'))}:{moment.date().isoformat()}"
    existing = session.execute(select(Incident).where(Incident.key == key)).scalar_one_or_none()
    if existing is not None:
        existing.detail = {**(existing.detail or {}), "latest": entry, "run_id": run.id}
        session.commit()
        return 0
    session.add(
        Incident(
            key=key,
            source="execution.reconciliation",
            severity=str(entry.get("severity") or "warning"),
            title=f"{run.provider} reconciliation discrepancy: {entry.get('kind')}",
            detail={"entry": entry, "run_id": run.id, "connection_id": run.connection_id},
            opened_at=moment,
        )
    )
    session.commit()
    return 1


def _fail(
    session: Session, run: ExecutionReconciliation, moment: datetime, error_class: str, detail: str
) -> ReconciliationOutcome:
    run.status = "failed"
    run.error_class = error_class
    run.finished_at = datetime.now(UTC)
    run.discrepancies = [{"kind": "reconciliation_failed", "detail": detail[:512], "severity": "critical"}]
    run.incidents = _incident(
        session,
        run,
        {"kind": "reconciliation_failed", "detail": detail[:512], "severity": "critical"},
        moment,
    )
    session.commit()
    return ReconciliationOutcome(
        run_id=run.id,
        status="failed",
        orders_checked=0,
        fills_checked=0,
        discrepancies=tuple(run.discrepancies),
        incidents=run.incidents,
        error_class=error_class,
    )
