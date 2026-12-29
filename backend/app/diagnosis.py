"""Trade failure diagnosis: why did this order not do what it was supposed to do?

The classifier reads what the system actually recorded — the append-only order audit, reconciliation events and
settled trades — and names a cause only when the record supports it. When it does not, the incident is
`unclassified` with the evidence that is missing. A guessed cause is worse than no cause: it sends the desk to
fix the wrong thing.

Each incident carries: cause, severity, evidence, financial impact, whether it is recurring, and one
recommendation. Nothing here retries an order or moves money; it explains and suggests.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Sequence

# Causes are fixed strings so a dashboard, a test and an agent all speak the same vocabulary.
MARKET_REGIME_CHANGED = "market_regime_changed"
STRATEGY_ASSUMPTIONS_INVALID = "strategy_assumptions_invalid"
POOR_ENTRY = "poor_entry"
POOR_EXIT = "poor_exit"
POSITION_SIZING = "position_sizing"
SPREAD_EXPANSION = "spread_expansion"
SLIPPAGE = "slippage"
STALE_DATA = "stale_data"
MODEL_PREDICTION_FAILURE = "model_prediction_failure"
BROKER_REJECTION = "broker_rejection"
AUTHENTICATION_FAILURE = "authentication_failure"
CONNECTION_FAILURE = "connection_failure"
PARTIAL_FILL = "partial_fill"
DUPLICATE_ORDER = "duplicate_order"
UNKNOWN_ORDER_STATUS = "unknown_order_status"
UNCLASSIFIED = "unclassified"

SEVERE_CAUSES = {
    DUPLICATE_ORDER,
    UNKNOWN_ORDER_STATUS,
    AUTHENTICATION_FAILURE,
    CONNECTION_FAILURE,
}


@dataclass
class Incident:
    cause: str
    subject: str
    severity: str
    evidence: dict
    impact: Decimal = Decimal(0)
    recurring: int = 1
    recommendation: str = ""
    order_audit_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "cause": self.cause,
            "subject": self.subject,
            "severity": self.severity,
            "evidence": self.evidence,
            "impact": str(self.impact),
            "recurring": self.recurring,
            "recommendation": self.recommendation,
            "order_audit_ids": self.order_audit_ids,
        }


def _severity(cause: str) -> str:
    return "severe" if cause in SEVERE_CAUSES else "warning"


def classify_audit(row: object) -> Incident | None:
    """One order attempt -> at most one incident. `None` means the record shows nothing wrong."""
    outcome = (getattr(row, "outcome", "") or "").lower()
    reason = (getattr(row, "reason", "") or "").lower()
    stake = Decimal(getattr(row, "stake", 0) or 0)
    subject = f"{getattr(row, 'symbol', '?')}:{getattr(row, 'contract_type', '?')}"
    audit_id = int(getattr(row, "id", 0) or 0)

    if outcome in {"filled", "settled", "won"} or outcome.startswith("closed"):
        return None

    if "duplicate" in reason:
        return Incident(
            cause=DUPLICATE_ORDER,
            subject=subject,
            severity="severe",
            evidence={"reason": getattr(row, "reason", None), "outcome": outcome},
            impact=stake,
            recommendation="Block the duplicate at submission; confirm the original at the venue before anything else.",
            order_audit_ids=[audit_id],
        )

    if any(token in reason for token in ("401", "403", "unauthorized", "invalid signature", "api key")):
        return Incident(
            cause=AUTHENTICATION_FAILURE,
            subject=subject,
            severity="severe",
            evidence={"reason": getattr(row, "reason", None), "outcome": outcome},
            impact=stake,
            recommendation="Rotate the credential for this provider, then test the connection before trading again.",
            order_audit_ids=[audit_id],
        )

    if any(token in reason for token in ("unreachable", "timed out", "timeout", "connection")):
        return Incident(
            cause=CONNECTION_FAILURE,
            subject=subject,
            severity="severe",
            evidence={"reason": getattr(row, "reason", None), "outcome": outcome},
            impact=stake,
            recommendation="Reconcile the venue state first; do not resubmit an order whose fate is unknown.",
            order_audit_ids=[audit_id],
        )

    if outcome in {"rejected", "error", "failed"}:
        return Incident(
            cause=BROKER_REJECTION,
            subject=subject,
            severity="warning",
            evidence={"reason": getattr(row, "reason", None), "outcome": outcome},
            impact=stake,
            recommendation="Read the provider's own rejection text; it is the only reliable cause.",
            order_audit_ids=[audit_id],
        )

    if outcome in {"unknown", "unconfirmed", "submitted"} and getattr(row, "venue_order_id", None):
        return Incident(
            cause=UNKNOWN_ORDER_STATUS,
            subject=subject,
            severity="severe",
            evidence={
                "venue_order_id": getattr(row, "venue_order_id", None),
                "outcome": outcome,
                "age_note": "still open after the settle window",
            },
            impact=stake,
            recommendation="Reconcile against the venue; an unknown order must never be retried.",
            order_audit_ids=[audit_id],
        )

    return Incident(
        cause=UNCLASSIFIED,
        subject=subject,
        severity="info",
        evidence={
            "reason": getattr(row, "reason", None),
            "outcome": outcome,
            "missing": "no provider message and no reconciliation event explain this outcome",
        },
        impact=stake,
        recommendation="Preserve the record and add provider evidence; do not guess a cause.",
        order_audit_ids=[audit_id],
    )


def classify_reconciliation(row: object) -> Incident | None:
    kind = (getattr(row, "kind", "") or "").lower()
    subject = f"audit:{getattr(row, 'order_audit_id', '?')}"
    audit_id = int(getattr(row, "order_audit_id", 0) or 0)
    if kind in {"missing_at_venue", "missing_order"}:
        return Incident(
            cause=UNKNOWN_ORDER_STATUS,
            subject=subject,
            severity="severe",
            evidence={"kind": kind, "detail": getattr(row, "detail", None)},
            recommendation="Treat the order as lost at the venue and investigate the submission path.",
            order_audit_ids=[audit_id],
        )
    if kind in {"duplicate", "duplicate_order"}:
        return Incident(
            cause=DUPLICATE_ORDER,
            subject=subject,
            severity="severe",
            evidence={"kind": kind, "detail": getattr(row, "detail", None)},
            recommendation="Cancel the extra order at the venue before any further submission.",
            order_audit_ids=[audit_id],
        )
    if kind in {"partial", "partial_fill"}:
        return Incident(
            cause=PARTIAL_FILL,
            subject=subject,
            severity="warning",
            evidence={"kind": kind, "detail": getattr(row, "detail", None)},
            recommendation="Track the residual quantity; do not assume the order finished.",
            order_audit_ids=[audit_id],
        )
    return None


def diagnose(
    *,
    audits: Sequence[object],
    reconciliations: Sequence[object] = (),
    now: datetime | None = None,
    stale_minutes: int = 15,
    recurring_window_hours: int = 24,
) -> list[dict]:
    """Incidents for one user, deduplicated by (cause, subject) with the count kept as `recurring`."""
    moment = now or datetime.now(timezone.utc)
    incidents: list[Incident] = []

    for row in audits:
        created = getattr(row, "created_at", None)
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created is not None and moment - created < timedelta(minutes=stale_minutes):
            # Too young to call a failure: the venue may still be answering.
            continue
        incident = classify_audit(row)
        if incident is not None:
            incidents.append(incident)

    for row in reconciliations:
        incident = classify_reconciliation(row)
        if incident is not None:
            incidents.append(incident)

    grouped: dict[tuple[str, str], Incident] = {}
    for incident in incidents:
        key = (incident.cause, incident.subject)
        if key in grouped:
            kept = grouped[key]
            kept.recurring += 1
            kept.impact += incident.impact
            kept.order_audit_ids.extend(incident.order_audit_ids)
        else:
            grouped[key] = incident

    window_start = moment - timedelta(hours=recurring_window_hours)
    recent_causes = Counter(
        (getattr(row, "reason", "") or "").split(":")[0]
        for row in audits
        if getattr(row, "created_at", None) is None
        or (row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=timezone.utc))
        >= window_start
    )

    ordered = sorted(
        grouped.values(),
        key=lambda item: (item.severity == "severe", item.recurring, item.impact),
        reverse=True,
    )
    result = []
    for incident in ordered:
        payload = incident.as_dict()
        payload["recent_attempts_in_window"] = sum(recent_causes.values())
        result.append(payload)
    return result


def summarise(incidents: Sequence[dict]) -> dict:
    """One line for the desk: how many, how bad, how much is exposed."""
    if not incidents:
        return {"total": 0, "severe": 0, "impact": "0", "worst_cause": None}
    severe = [item for item in incidents if item["severity"] == "severe"]
    impact = sum((Decimal(item["impact"]) for item in incidents), Decimal(0))
    return {
        "total": len(incidents),
        "severe": len(severe),
        "impact": str(impact),
        "worst_cause": (severe or list(incidents))[0]["cause"],
    }
