"""Order lifecycle.

The state machine is deliberately narrow. ``UNKNOWN`` exists because a submission
that timed out may have reached the venue; it is only left after reconciliation
says what actually happened. ``FILLED`` is only reachable from a state that
already knows about fills, so an order can never be reported filled without fill
evidence.
"""

from __future__ import annotations

from app.enums import OrderState

S = OrderState

#: Every legal edge. Anything not listed here is a bug, not a variant.
ALLOWED_TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    S.CREATED: frozenset({S.VALIDATING, S.REJECTED}),
    S.VALIDATING: frozenset({S.RISK_APPROVED, S.REJECTED}),
    S.RISK_APPROVED: frozenset({S.ROUTING, S.REJECTED}),
    S.ROUTING: frozenset({S.READY_TO_SUBMIT, S.REJECTED}),
    S.READY_TO_SUBMIT: frozenset({S.SUBMITTED, S.FAILED, S.UNKNOWN, S.REJECTED}),
    S.SUBMITTED: frozenset({S.ACKNOWLEDGED, S.REJECTED, S.UNKNOWN, S.EXPIRED, S.FAILED}),
    S.ACKNOWLEDGED: frozenset(
        {S.PARTIALLY_FILLED, S.FILLED, S.CANCEL_PENDING, S.CANCELLED, S.REJECTED, S.EXPIRED, S.UNKNOWN}
    ),
    S.PARTIALLY_FILLED: frozenset({S.PARTIALLY_FILLED, S.FILLED, S.CANCEL_PENDING, S.EXPIRED, S.UNKNOWN}),
    S.CANCEL_PENDING: frozenset(
        {S.CANCELLED, S.PARTIALLY_FILLED, S.FILLED, S.ACKNOWLEDGED, S.REJECTED, S.UNKNOWN}
    ),
    S.UNKNOWN: frozenset({S.ACKNOWLEDGED, S.PARTIALLY_FILLED, S.FILLED, S.CANCELLED, S.REJECTED, S.FAILED}),
    S.FILLED: frozenset(),
    S.CANCELLED: frozenset(),
    S.REJECTED: frozenset(),
    S.EXPIRED: frozenset(),
    S.FAILED: frozenset(),
}

TERMINAL_STATES = frozenset(state for state, edges in ALLOWED_TRANSITIONS.items() if not edges)

#: States in which the venue may still hold a working order.
WORKING_STATES = frozenset({S.SUBMITTED, S.ACKNOWLEDGED, S.PARTIALLY_FILLED, S.CANCEL_PENDING, S.UNKNOWN})


class InvalidTransition(ValueError):
    """The order cannot move from one state to the other."""

    def __init__(self, current: OrderState, target: OrderState) -> None:
        super().__init__(f"{current.value} -> {target.value} is not a legal transition")
        self.current = current
        self.target = target


def can_transition(current: OrderState, target: OrderState) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def require_transition(current: OrderState, target: OrderState) -> OrderState:
    """Return ``target`` when legal, raise otherwise."""

    if current == target:
        return target
    if not can_transition(current, target):
        raise InvalidTransition(current, target)
    return target


def is_terminal(state: OrderState) -> bool:
    return state in TERMINAL_STATES


def is_working(state: OrderState) -> bool:
    return state in WORKING_STATES
