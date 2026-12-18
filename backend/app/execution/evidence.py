"""Evidence the gateway needs before an order may leave the building.

Three facts decide whether Hard Risk can be trusted to speak for the account:

* is the operator's kill switch engaged,
* is the strategy that generated this intent the proven champion of its scope,
* and is the price the order was sized against recent enough to mean anything.

The gateway collects them from the database, never from the caller, and hands
them to the risk engine. The caller cannot set them, so no strategy, agent or
token can assert its own clearance.

A strict mode (``sandbox``, ``live``) fails closed: missing or stale evidence
becomes a risk breach. ``paper`` records the same evidence without blocking,
because paper is where the evidence is gathered in the first place. The record
is stored on the order either way, so a paper order can never look proven.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ExecutionMode
from app.governance.incidents import EMERGENCY_STOP_FLAG, emergency_stop_active, get_flag
from app.markets import quotes as quote_gate
from app.models import StrategyChampion

#: A strict mode refuses a quote older than this.
#: Re-exported from the quote gate so existing importers keep working.
MAX_QUOTE_AGE_SECONDS = quote_gate.MAX_QUOTE_AGE_SECONDS
#: Clock skew tolerated before a quote looks future-dated.
MAX_FUTURE_SKEW_SECONDS = quote_gate.MAX_FUTURE_SKEW_SECONDS

STRICT_MODES = (ExecutionMode.SANDBOX, ExecutionMode.LIVE)


@dataclass(frozen=True)
class Evidence:
    """What the gateway found, and whether the mode enforces it."""

    mode: ExecutionMode
    kill_switch: bool
    kill_reason: str
    strategy_status: str
    strategy_satisfied: bool
    champion_strategy: str | None
    quote_status: str
    quote_age_seconds: float | None
    quote_fresh: bool
    strict: bool
    quote_source: str | None = None
    quote_provenance: str = quote_gate.QuoteProvenance.UNKNOWN.value
    quote_issues: tuple[str, ...] = ()

    @property
    def strategy_approved(self) -> bool:
        """What Hard Risk is told. Paper records the fact without enforcing it."""

        return self.strategy_satisfied if self.strict else True

    @property
    def data_fresh(self) -> bool:
        return self.quote_fresh if self.strict else True

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "enforced": self.strict,
            "kill_switch": {"engaged": self.kill_switch, "reason": self.kill_reason},
            "strategy_proof": {
                "status": self.strategy_status,
                "satisfied": self.strategy_satisfied,
                "champion_strategy": self.champion_strategy,
                "enforced": self.strict,
            },
            "quote": {
                "status": self.quote_status,
                "age_seconds": self.quote_age_seconds,
                "fresh": self.quote_fresh,
                "max_age_seconds": MAX_QUOTE_AGE_SECONDS,
                "source": self.quote_source,
                "provenance": self.quote_provenance,
                "issues": list(self.quote_issues),
                "enforced": self.strict,
            },
        }


def _champion(session: Session, division: str, symbol: str) -> StrategyChampion | None:
    return session.execute(
        select(StrategyChampion).where(
            StrategyChampion.division == division,
            StrategyChampion.symbol == symbol,
            StrategyChampion.superseded_at.is_(None),
        )
    ).scalar_one_or_none()


def collect(
    session: Session,
    *,
    mode: ExecutionMode,
    division: str,
    symbol: str,
    strategy_key: str,
    quote_at: datetime | None,
    now: datetime,
    quote_source: str | None = None,
    quote_sequence: int | None = None,
    quote_provenance: quote_gate.QuoteProvenance = quote_gate.QuoteProvenance.UNKNOWN,
    quote_received_at: datetime | None = None,
    ordering_issues: tuple[str, ...] = (),
) -> Evidence:
    kill = emergency_stop_active(session)
    reason = ""
    if kill:
        flag = get_flag(session, EMERGENCY_STOP_FLAG) or {}
        reason = str(flag.get("reason", ""))[:256]

    champion = _champion(session, division, symbol)
    if champion is None:
        strategy_status, satisfied, champion_key = "no_champion", False, None
    elif champion.strategy_key == strategy_key:
        strategy_status, satisfied, champion_key = "champion", True, champion.strategy_key
    else:
        strategy_status, satisfied, champion_key = "not_champion", False, champion.strategy_key

    assessment = quote_gate.assess(
        quote_gate.QuoteStamp(
            symbol=symbol,
            source=quote_source,
            provider_time=quote_at,
            received_at=quote_received_at,
            sequence=quote_sequence,
            provenance=quote_provenance,
        ),
        symbol=symbol,
        expected_source=quote_source,
        now=now,
        ordering_issues=ordering_issues,
    )

    return Evidence(
        mode=mode,
        kill_switch=kill,
        kill_reason=reason,
        strategy_status=strategy_status,
        strategy_satisfied=satisfied,
        champion_strategy=champion_key,
        quote_status=assessment.status.value,
        quote_age_seconds=assessment.age_seconds,
        quote_fresh=assessment.fresh,
        strict=mode in STRICT_MODES,
        quote_source=quote_source,
        quote_provenance=quote_provenance.value,
        quote_issues=assessment.issues,
    )
