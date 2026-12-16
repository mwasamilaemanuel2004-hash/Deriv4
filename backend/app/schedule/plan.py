"""The shutdown plan: what would happen to each position, and why.

This module assesses and never submits. A close is reported as ``close_ready``
only when the venue is open *and* the execution gate says a request would be
permitted; otherwise the row carries the accurate blocking reason. Long-term
positions are preserved, and unclassified ones are never touched.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from app.enums import MarketDivision
from app.schedule.policy import Horizon, WeeklyPolicy
from app.schedule.sessions import market_is_open


class Action(StrEnum):
    CLOSE_READY = "close_ready"
    MARKET_CLOSED = "market_closed"
    NOT_PERMITTED = "not_permitted"
    PRESERVED = "preserved"
    NEEDS_CLASSIFICATION = "needs_classification"
    ALREADY_CLOSED = "already_closed"


@dataclass(frozen=True)
class PositionView:
    position_id: int
    symbol: str
    division: MarketDivision
    horizon: Horizon
    quantity: Decimal
    unrealized_pnl: Decimal = Decimal(0)
    closed: bool = False


@dataclass(frozen=True)
class Assessment:
    position_id: int
    symbol: str
    horizon: Horizon
    action: Action
    detail: str
    flags: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "position_id": self.position_id,
            "symbol": self.symbol,
            "horizon": self.horizon.value,
            "action": self.action.value,
            "detail": self.detail,
            "flags": list(self.flags),
        }


#: Returns (permitted, reason) for a close request. Wired to the execution gate
#: by the caller so this module never decides permissions itself.
PermitCheck = Callable[[PositionView], tuple[bool, str]]


def build(
    positions: list[PositionView],
    *,
    now: datetime,
    policy: WeeklyPolicy,
    permit: PermitCheck,
) -> list[Assessment]:
    rows: list[Assessment] = []
    for position in positions:
        if position.closed:
            rows.append(
                Assessment(
                    position.position_id,
                    position.symbol,
                    position.horizon,
                    Action.ALREADY_CLOSED,
                    "the position is already closed; nothing to do",
                )
            )
            continue

        if position.horizon is Horizon.UNCLASSIFIED:
            rows.append(
                Assessment(
                    position.position_id,
                    position.symbol,
                    position.horizon,
                    Action.NEEDS_CLASSIFICATION,
                    "no horizon is recorded, so the position is not closed automatically",
                    ("classify_before_next_shutdown",),
                )
            )
            continue

        if position.horizon is Horizon.LONG_TERM:
            flags: list[str] = ["preserved_by_policy"]
            if position.unrealized_pnl < 0:
                flags.append("open_loss_over_the_weekend")
            rows.append(
                Assessment(
                    position.position_id,
                    position.symbol,
                    position.horizon,
                    Action.PRESERVED,
                    "long-term positions are preserved; review weekend gap, margin and funding exposure",
                    tuple(flags),
                )
            )
            continue

        # Short term: the only class the shutdown closes, and only when allowed.
        if not policy.close_short_term:
            rows.append(
                Assessment(
                    position.position_id,
                    position.symbol,
                    position.horizon,
                    Action.PRESERVED,
                    "the policy is configured not to close short-term positions",
                )
            )
            continue
        if not market_is_open(position.division, now):
            rows.append(
                Assessment(
                    position.position_id,
                    position.symbol,
                    position.horizon,
                    Action.MARKET_CLOSED,
                    "the venue is closed at this hour, so a close cannot be confirmed",
                )
            )
            continue
        permitted, reason = permit(position)
        if not permitted:
            rows.append(
                Assessment(
                    position.position_id, position.symbol, position.horizon, Action.NOT_PERMITTED, reason
                )
            )
            continue
        rows.append(
            Assessment(
                position.position_id,
                position.symbol,
                position.horizon,
                Action.CLOSE_READY,
                "a close request would be permitted by the execution gate; nothing was submitted",
            )
        )
    return rows


def summarise(rows: list[Assessment]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.action.value] = counts.get(row.action.value, 0) + 1
    return counts
