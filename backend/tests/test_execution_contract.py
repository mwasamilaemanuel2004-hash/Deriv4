"""The mapping must be total and must never make uncertainty look retryable."""

from __future__ import annotations

import support  # noqa: F401

import pytest

from app.execution import contract
from app.execution.live_gateway import Refusal
from app.venue_http import SubmissionState


def test_every_submission_state_has_an_outcome():
    unmapped = [state for state in SubmissionState if state not in contract._STATES]
    assert unmapped == [], f"a new state needs a decision, not a default: {unmapped}"


def test_every_refusal_has_an_outcome():
    unmapped = [refusal for refusal in Refusal if refusal not in contract._REFUSALS]
    assert unmapped == [], f"a new refusal needs a decision, not a default: {unmapped}"


@pytest.mark.parametrize("state", sorted(contract.UNCERTAIN))
def test_uncertainty_is_a_conflict_not_a_rejection(state):
    outcome = contract.for_state(state)
    assert outcome.status == 409
    assert outcome.code in {"submission_uncertain", "reconciliation_required"}
    assert contract.retry_allowed(state) is False


def test_only_an_unsent_request_may_be_retried():
    retryable = {state for state in SubmissionState if contract.retry_allowed(state)}
    assert retryable == {SubmissionState.NOT_SENT}


def test_a_rejection_is_not_retryable():
    assert contract.retry_allowed(SubmissionState.REJECTED) is False
    assert contract.for_state(SubmissionState.REJECTED).status == 400


def test_a_refusal_never_reports_success():
    for refusal in Refusal:
        assert contract.for_refusal(refusal).status >= 400


def test_ownership_failure_is_not_found_not_forbidden():
    outcome = contract.for_refusal(Refusal.NOT_OWNER)
    assert outcome.status == 404
    assert outcome.code == "account_not_found"


def test_the_hourly_cap_is_a_rate_limit():
    assert contract.for_refusal(Refusal.HOURLY_CAP_REACHED).status == 429


def test_a_duplicate_is_a_conflict():
    assert contract.for_refusal(Refusal.DUPLICATE_ORDER).status == 409
