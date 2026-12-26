"""Deriv order submission, behind the existing four-check execution gate.

The pipeline is ``DATA -> INTELLIGENCE -> STRATEGY -> HARD RISK -> EXECUTION``. This
module is the last arrow for Deriv: it turns an approved intent into a proposal, reads
the price the provider quotes, and only then buys that exact contract at that price.

It does not decide anything. ``app.execution.modes.authorize`` decides, and it requires
four independent agreements for live execution: ``LIVE_TRADING_ENABLED``, an unexpired
authorization for the scope, the Risk Guardian's approval of this intent, and a clear
emergency stop. This adapter asks the gate and obeys the answer; there is no branch that
skips it.

Two details make the difference between a real order and a plausible one:

* the contract is bought at the **quoted** price, not at a price computed here — a
  proposal can move, and buying at a stale price is how a fill is rejected;
* a proposal failure stops the flow. There is no fallback that guesses a contract id.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.deriv_requests import DerivRequestError, buy_request, proposal_request
from app.enums import ExecutionMode
from app.execution.modes import ExecutionRequest, authorize


class ExecutionRefused(RuntimeError):
    """The gate said no, or the provider could not price the contract."""

    def __init__(self, message: str, *, checks: dict[str, bool] | None = None) -> None:
        super().__init__(message)
        self.checks = checks or {}


class ProposalSource(Protocol):
    """The part of a Deriv connection this adapter needs."""

    async def call(self, request: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class DerivIntent:
    division: str
    symbol: str
    contract_type: str
    stake: Decimal
    duration: int
    duration_unit: str = "t"
    currency: str = "USD"
    scope: str = "global"

    def as_execution_request(self, *, risk_approved: bool) -> ExecutionRequest:
        return ExecutionRequest(
            mode=ExecutionMode.LIVE,
            division=self.division,
            symbol=self.symbol,
            size=self.stake,
            risk_approved=risk_approved,
            scope=self.scope,
        )


@dataclass(frozen=True)
class DerivReceipt:
    contract_id: str
    buy_price: float
    payout: float | None
    symbol: str
    contract_type: str
    stake: Decimal
    longcode: str

    def as_dict(self) -> dict[str, object]:
        return {
            "contract_id": self.contract_id,
            "buy_price": self.buy_price,
            "payout": self.payout,
            "symbol": self.symbol,
            "contract_type": self.contract_type,
            "stake": str(self.stake),
            "longcode": self.longcode,
        }


class DerivExecutionAdapter:
    """Propose, then buy. Every call passes through the execution gate first."""

    def __init__(self, session: Session, connection: ProposalSource, *, live_enabled: bool) -> None:
        self._session = session
        self._connection = connection
        self._live_enabled = live_enabled

    def gate(self, intent: DerivIntent, *, risk_approved: bool):
        """Ask the gate without touching the provider."""
        return authorize(
            self._session,
            intent.as_execution_request(risk_approved=risk_approved),
            live_enabled=self._live_enabled,
        )

    async def submit(self, intent: DerivIntent, *, risk_approved: bool) -> DerivReceipt:
        decision = self.gate(intent, risk_approved=risk_approved)
        if not decision.allowed:
            raise ExecutionRefused(decision.reason, checks=dict(decision.checks))

        try:
            proposal_payload = proposal_request(
                symbol=intent.symbol,
                contract_type=intent.contract_type,
                stake=str(intent.stake),
                duration=intent.duration,
                duration_unit=intent.duration_unit,
                currency=intent.currency,
            )
        except DerivRequestError as error:
            raise ExecutionRefused(f"the intent cannot be expressed as a Deriv proposal: {error}") from error

        proposal = await self._connection.call(proposal_payload)
        quote = proposal.get("proposal")
        if not isinstance(quote, dict):
            raise ExecutionRefused("Deriv returned no proposal, so no contract was priced")
        contract_id = quote.get("id")
        ask_price = quote.get("ask_price")
        if not contract_id or ask_price is None:
            raise ExecutionRefused("the proposal carried no contract id or no price")

        buy = await self._connection.call(buy_request(str(contract_id), price=str(ask_price)))
        purchased = buy.get("buy")
        if not isinstance(purchased, dict) or not purchased.get("contract_id"):
            raise ExecutionRefused("Deriv did not confirm a purchased contract")

        return DerivReceipt(
            contract_id=str(purchased["contract_id"]),
            buy_price=float(purchased.get("buy_price") or ask_price),
            payout=(float(purchased["payout"]) if purchased.get("payout") is not None else None),
            symbol=intent.symbol,
            contract_type=intent.contract_type,
            stake=intent.stake,
            longcode=str(purchased.get("longcode", "")),
        )
