"""One translation from execution outcomes to HTTP, so no route invents its own.

The dangerous mistake this file exists to prevent is a bridge that reports SUBMISSION_UNKNOWN as a
400 "rejected". A rejection means the venue answered and refused, which licenses the caller to try
again. An unknown submission means an order may exist, so retrying it is how a position doubles.
Uncertainty therefore gets its own status and its own code, and ``retry_allowed`` says no.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.execution.live_gateway import Refusal
from app.venue_http import SubmissionState

UNCERTAIN = frozenset({SubmissionState.SUBMISSION_UNKNOWN, SubmissionState.RECONCILIATION_REQUIRED})


@dataclass(frozen=True)
class HttpOutcome:
    status: int
    code: str
    message: str


_STATES: dict[SubmissionState, HttpOutcome] = {
    SubmissionState.SUBMITTED: HttpOutcome(201, "submitted", "the venue acknowledged the order"),
    SubmissionState.NOT_SENT: HttpOutcome(422, "not_sent", "no request reached the venue"),
    SubmissionState.REJECTED: HttpOutcome(400, "rejected", "the venue refused the order"),
    SubmissionState.SUBMISSION_UNKNOWN: HttpOutcome(
        409, "submission_uncertain", "the venue may hold this order; reconcile before doing anything"
    ),
    SubmissionState.RECONCILIATION_REQUIRED: HttpOutcome(
        409, "reconciliation_required", "reconcile this order before doing anything"
    ),
}

_REFUSALS: dict[Refusal, HttpOutcome] = {
    Refusal.NOT_OWNER: HttpOutcome(404, "account_not_found", "no such account for this user"),
    Refusal.UNKNOWN_ACCOUNT: HttpOutcome(404, "account_not_found", "no such account"),
    Refusal.LIVE_DISABLED: HttpOutcome(409, "live_disabled", "live trading is disabled"),
    Refusal.HOURLY_CAP_REACHED: HttpOutcome(429, "hourly_cap_reached", "the hourly order cap is spent"),
    Refusal.INVALID_QUANTITY: HttpOutcome(422, "invalid_quantity", "quantity is not usable"),
    Refusal.INVALID_SYMBOL: HttpOutcome(422, "invalid_symbol", "symbol is not usable"),
    Refusal.DUPLICATE_ORDER: HttpOutcome(409, "duplicate_order", "an identical order is still unresolved"),
    Refusal.VENUE_NOT_PERMITTED: HttpOutcome(422, "venue_not_permitted", "venue or mode is not permitted"),
}


def for_state(state: SubmissionState) -> HttpOutcome:
    return _STATES[state]


def for_refusal(refusal: Refusal) -> HttpOutcome:
    return _REFUSALS[refusal]


def retry_allowed(state: SubmissionState) -> bool:
    """Only a request that provably never left may be sent again."""
    return state is SubmissionState.NOT_SENT


__all__ = ["HttpOutcome", "UNCERTAIN", "for_refusal", "for_state", "retry_allowed"]
