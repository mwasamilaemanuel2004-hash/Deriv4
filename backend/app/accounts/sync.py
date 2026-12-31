"""Account state synchronisation.

One job: read the provider's account, store what it actually said, and never write a placeholder when the provider fails.
Balances are persisted through the existing `portfolio_snapshots` table with provenance, so a later reconciliation can
compare like with like.

Spot holdings are balances, not derivative positions. This module therefore writes balances and deliberately does not
invent `positions` rows for spot: a holding with no average price is not a position, and recording it as one would feed
wrong numbers to the risk engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.execution.context import resolve_account_context
from app.execution.credentials import CredentialUnavailable
from app.models import PortfolioSnapshot, TradingAccount


@dataclass(frozen=True)
class AccountState:
    user_id: int
    venue: str
    environment: str
    connection_id: int
    balances: dict[str, tuple[Decimal, Decimal]]
    quote_asset: str
    captured_at: datetime
    source: str

    def as_dict(self) -> dict[str, object]:
        return {
            "user_id": self.user_id,
            "venue": self.venue,
            "environment": self.environment,
            "connection_id": self.connection_id,
            "balances": {asset: [str(free), str(locked)] for asset, (free, locked) in self.balances.items()},
            "quote_asset": self.quote_asset,
            "captured_at": self.captured_at.isoformat(),
            "source": self.source,
        }


def sync_account_state(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str | None = None,
    connection_id: int | None = None,
    strategy_key: str = "account-sync",
    adapter=None,
    quote_asset: str = "USDT",
    now: datetime | None = None,
) -> AccountState:
    """Read balances and store a provenance-stamped snapshot. A provider failure raises and writes nothing."""
    scoped = resolve_account_context(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        strategy_key=strategy_key,
        label=label,
        connection_id=connection_id,
        mode=_sync_mode(environment),
    )
    venue_adapter = adapter or scoped.adapter
    if not hasattr(venue_adapter, "account_balances"):
        raise CredentialUnavailable(
            "balance_unsupported", f"{venue} does not expose balances through this connector"
        )
    balances = venue_adapter.account_balances()
    captured_at = now or datetime.now(UTC)

    account = _trading_account(session, user_id=user_id, venue=venue, environment=environment)
    holdings = sum((free + locked for free, locked in balances.values()), Decimal("0"))
    quote_free = balances.get(quote_asset, (Decimal("0"), Decimal("0")))[0]
    session.add(
        PortfolioSnapshot(
            account_id=account.id,
            equity=quote_free,
            cash=quote_free,
            gross_exposure=holdings,
            drawdown=Decimal("0"),
            currency=quote_asset,
            taken_at=captured_at,
            provenance=f"provider:{venue}:{scoped.context.connection_id}",
        )
    )
    session.commit()
    return AccountState(
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=scoped.context.connection_id,
        balances=balances,
        quote_asset=quote_asset,
        captured_at=captured_at,
        source=f"provider:{venue}",
    )


def _trading_account(session: Session, *, user_id: int, venue: str, environment: str) -> TradingAccount:
    """The account row a snapshot belongs to. Created once per user, never borrowed from another user."""
    account = session.execute(
        select(TradingAccount).where(TradingAccount.user_id == user_id)
    ).scalar_one_or_none()
    if account is None:
        account = TradingAccount(
            user_id=user_id,
            account_type="SIM" if environment in {"demo", "sandbox"} else "LIVE",
            login_id=f"{venue}:{user_id}",
            currency="USD",
            encrypted_token="",
        )
        session.add(account)
        session.commit()
    return account


def _sync_mode(environment: str):
    from app.execution.contracts import ExecutionMode

    return ExecutionMode.SANDBOX if environment in {"demo", "sandbox"} else ExecutionMode.LIVE
