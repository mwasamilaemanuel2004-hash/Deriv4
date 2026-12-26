"""The pre-trade checklist, expressed as code.

This module does not decide trades and does not replace the Risk Guardian: it
reads the same hard limits and reports each rule's verdict so an operator can
see *why* a trade is refused before it is submitted. A failed checklist is
advisory only — the Guardian's veto remains the authority that stops an order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from app.capital import sessions
from app.enums import MarketDivision


class DailyLimitSource(Protocol):
    """What this module needs from the Guardian's limits — one attribute.

    A structural type keeps ``app.capital`` free of the settings import chain
    that ``app.orchestration`` pulls in; ``RiskLimits`` satisfies it as is.
    """

    @property
    def daily_loss_limit(self) -> Decimal | None: ...


#: A reward smaller than this multiple of the risk is a losing proposition at
#: any win rate below 1/(1+ratio).
MIN_REWARD_RATIO = Decimal("2")


class RuleVerdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RuleResult:
    rule: str
    verdict: RuleVerdict
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {"rule": self.rule, "verdict": self.verdict.value, "detail": self.detail}


@dataclass(frozen=True)
class ProposedTrade:
    division: MarketDivision
    risk_amount: Decimal
    reward_amount: Decimal
    trades_today: int = 0
    daily_loss: Decimal = Decimal(0)
    stake: Decimal | None = None
    previous_stake: Decimal | None = None


@dataclass(frozen=True)
class Checklist:
    results: tuple[RuleResult, ...]
    ready: bool
    blocking: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "ready": self.ready,
            "blocking": list(self.blocking),
            "rules": [result.as_dict() for result in self.results],
            "note": (
                "Advisory. The Risk Guardian veto and the execution gate remain the only "
                "things that can stop an order."
            ),
        }


def _rule(name: str, ok: bool | None, detail: str) -> RuleResult:
    if ok is None:
        return RuleResult(name, RuleVerdict.UNKNOWN, detail)
    return RuleResult(name, RuleVerdict.PASS if ok else RuleVerdict.FAIL, detail)


def evaluate(
    trade: ProposedTrade,
    *,
    equity: Decimal,
    limits: DailyLimitSource,
    now: datetime,
    max_trades_per_day: int = 3,
) -> Checklist:
    if equity <= 0:
        raise ValueError("equity must be positive")

    results: list[RuleResult] = []

    risk_pct = trade.risk_amount / equity if equity else Decimal(0)
    results.append(
        _rule(
            "risk_per_trade",
            risk_pct <= Decimal("0.01"),
            f"risk is {risk_pct:.2%} of equity; the rule is at most 1.00%",
        )
    )

    if limits.daily_loss_limit is None:
        results.append(
            _rule("daily_stop", None, "no daily loss limit is configured, so this rule cannot be checked")
        )
    else:
        results.append(
            _rule(
                "daily_stop",
                trade.daily_loss < limits.daily_loss_limit,
                f"today's loss {trade.daily_loss} against the limit {limits.daily_loss_limit}",
            )
        )

    results.append(
        _rule(
            "reward_to_risk",
            trade.reward_amount >= trade.risk_amount * MIN_REWARD_RATIO,
            f"reward {trade.reward_amount} against risk {trade.risk_amount}; "
            f"the minimum multiple is {MIN_REWARD_RATIO}",
        )
    )

    results.append(
        _rule(
            "trades_per_day",
            trade.trades_today < max_trades_per_day,
            f"{trade.trades_today} trades already taken today; the limit is {max_trades_per_day}",
        )
    )

    if trade.stake is not None and trade.previous_stake is not None:
        escalated = trade.stake > trade.previous_stake
        results.append(
            _rule(
                "no_martingale",
                not escalated,
                f"stake {trade.stake} against the previous {trade.previous_stake}; "
                "stake must not increase after a loss",
            )
        )

    market = next((item for item in sessions.MARKETS if item.division is trade.division), None)
    if market is None:
        results.append(_rule("session", None, f"no session window is defined for {trade.division.value}"))
    else:
        state = sessions.state_for(market, now)
        results.append(
            _rule(
                "session",
                state in {sessions.SessionState.PREFERRED, sessions.SessionState.ALWAYS_OPEN},
                f"{market.label} is {state.value} at {now.isoformat()}",
            )
        )

    blocking = tuple(result.rule for result in results if result.verdict is RuleVerdict.FAIL)
    return Checklist(results=tuple(results), ready=not blocking, blocking=blocking)
