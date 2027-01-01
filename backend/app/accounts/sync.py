"""Account state synchronisation.

One job: read the provider's account, return what it actually said, and never write a placeholder when the provider fails.
A risk snapshot is persisted only when cash, provider equity and gross exposure can be expressed in one quote currency
without inventing a conversion. Crypto spot snapshots require quote-currency cash only; MT5 margin snapshots require
provider equity plus complete positions whose profit currency matches the account currency. Other balances remain
visible to the caller but the risk engine stays DATA_REQUIRED until pricing/positions are available.

Spot holdings are balances, not derivative positions. This module therefore writes balances and deliberately does not
invent `positions` rows for spot: a holding with no average price is not a position, and recording it as one would feed
wrong numbers to the risk engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import venues
from app.enums import MarketDivision
from app.execution.context import resolve_account_context
from app.execution.credentials import CredentialUnavailable
from app.execution.contracts import ExecutionContractError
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
    account_details: dict[str, object] = field(default_factory=dict)
    positions: tuple[dict[str, object], ...] | None = None
    positions_status: str = "UNSUPPORTED"
    orders: tuple[dict[str, object], ...] | None = None
    orders_status: str = "UNSUPPORTED"
    risk_snapshot_complete: bool = False
    risk_snapshot_reason: str = "DATA_REQUIRED"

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
            "account_details": dict(self.account_details),
            "positions": None if self.positions is None else list(self.positions),
            "positions_status": self.positions_status,
            "orders": None if self.orders is None else list(self.orders),
            "orders_status": self.orders_status,
            "risk_snapshot_complete": self.risk_snapshot_complete,
            "risk_snapshot_reason": self.risk_snapshot_reason,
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
    quote_asset: str | None = None,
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
    details = venue_adapter.account_summary() if hasattr(venue_adapter, "account_summary") else {}
    positions: tuple[dict[str, object], ...] | None = None
    positions_status = "UNSUPPORTED"
    if hasattr(venue_adapter, "account_positions"):
        try:
            positions = tuple(venue_adapter.account_positions())
            positions_status = "ACTIVE"
        except (CredentialUnavailable, ExecutionContractError):
            positions_status = "UNAVAILABLE"
    orders: tuple[dict[str, object], ...] | None = None
    orders_status = "UNSUPPORTED"
    if hasattr(venue_adapter, "account_orders"):
        try:
            orders = tuple(venue_adapter.account_orders())
            orders_status = "ACTIVE"
        except (CredentialUnavailable, ExecutionContractError):
            orders_status = "UNAVAILABLE"
    captured_at = now or datetime.now(UTC)

    account = _trading_account(
        session,
        user_id=user_id,
        connection_id=scoped.context.connection_id,
    )
    selected_quote_asset = quote_asset or (
        "USDT" if venues.spec_for(venue).division is MarketDivision.CRYPTO else account.currency or "USD"
    )
    quote_free, quote_locked = balances.get(
        selected_quote_asset, (Decimal("0"), Decimal("0"))
    )
    non_quote_assets = {
        asset: free + locked
        for asset, (free, locked) in balances.items()
        if asset != selected_quote_asset and free + locked > 0
    }
    # Never sum unlike assets or assume margin is cash. A risk snapshot is written only
    # when equity, cash and gross exposure are all expressed in the account's quote currency.
    division = venues.spec_for(venue).division
    snapshot_complete = False
    snapshot_reason = "provider_risk_snapshot_not_implemented"
    snapshot_equity = Decimal("0")
    snapshot_cash = Decimal("0")
    snapshot_exposure = Decimal("0")
    snapshot_currency = selected_quote_asset
    if division is MarketDivision.CRYPTO:
        if orders is None or orders_status != "ACTIVE":
            snapshot_reason = "crypto_open_orders_unavailable"
        elif orders:
            snapshot_reason = "crypto_open_orders_require_quote_valuation"
        elif quote_locked > 0:
            snapshot_reason = "quote_balance_locked_funds_require_reconciliation"
        elif not non_quote_assets and quote_free > 0:
            snapshot_complete = True
            snapshot_reason = "cash_only_quote_asset_no_open_orders"
            snapshot_equity = quote_free
            snapshot_cash = quote_free
        elif non_quote_assets:
            snapshot_reason = "non_quote_assets_require_pricing"
        else:
            snapshot_reason = "quote_balance_missing"
    elif venue == "mt5":
        try:
            account_currency = str(details.get("currency") or account.currency)
            equity = Decimal(str(details.get("equity")))
            cash = Decimal(str(details.get("balance")))
            if not equity.is_finite() or not cash.is_finite() or equity <= 0 or cash < 0:
                raise ValueError("invalid account equity or balance")
            if positions is None or positions_status != "ACTIVE":
                raise ValueError("MT5 positions are unavailable")
            if orders is None or orders_status != "ACTIVE":
                raise ValueError("MT5 pending orders are unavailable")
            exposure = Decimal("0")
            for position in positions:
                profit_currency = str(position.get("currency_profit") or "")
                volume = Decimal(str(position.get("volume")))
                contract_size = Decimal(str(position.get("contract_size")))
                price_current = Decimal(str(position.get("price_current")))
                if (
                    profit_currency != account_currency
                    or not volume.is_finite()
                    or not contract_size.is_finite()
                    or not price_current.is_finite()
                    or volume < 0
                    or contract_size <= 0
                    or price_current <= 0
                ):
                    raise ValueError("position notional cannot be valued in account currency")
                exposure += abs(volume) * contract_size * price_current
            for pending in orders:
                profit_currency = str(pending.get("currency_profit") or "")
                volume = Decimal(str(pending.get("volume_current")))
                contract_size = Decimal(str(pending.get("contract_size")))
                price_open = Decimal(str(pending.get("price_open")))
                if (
                    profit_currency != account_currency
                    or not volume.is_finite()
                    or not contract_size.is_finite()
                    or not price_open.is_finite()
                    or volume < 0
                    or contract_size <= 0
                    or price_open <= 0
                ):
                    raise ValueError("pending-order notional cannot be valued in account currency")
                exposure += abs(volume) * contract_size * price_open
            snapshot_complete = True
            snapshot_reason = "mt5_equity_positions_and_pending_orders_in_account_currency"
            snapshot_equity = equity
            snapshot_cash = cash
            snapshot_exposure = exposure
            snapshot_currency = account_currency
        except (InvalidOperation, TypeError, ValueError):
            snapshot_reason = "mt5_equity_position_or_pending_order_currency_data_incomplete"
    else:
        snapshot_reason = "derivative_or_margin_account_requires_provider_risk_model"
    if snapshot_complete:
        session.add(
            PortfolioSnapshot(
                account_id=account.id,
                equity=snapshot_equity,
                cash=snapshot_cash,
                gross_exposure=snapshot_exposure,
                drawdown=Decimal("0"),
                currency=snapshot_currency,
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
        quote_asset=selected_quote_asset,
        captured_at=captured_at,
        source=f"provider:{venue}",
        account_details=details,
        positions=positions,
        positions_status=positions_status,
        orders=orders,
        orders_status=orders_status,
        risk_snapshot_complete=snapshot_complete,
        risk_snapshot_reason=snapshot_reason,
    )


def _trading_account(
    session: Session, *, user_id: int, connection_id: int
) -> TradingAccount:
    """Return only the TradingAccount mapped to this exact connection; never borrow a user's other account."""
    account = session.execute(
        select(TradingAccount).where(
            TradingAccount.user_id == user_id,
            TradingAccount.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if account is None:
        raise CredentialUnavailable(
            "trading_account_unmapped",
            "verify the selected broker connection before synchronising its account state",
        )
    return account


def _sync_mode(environment: str):
    from app.execution.contracts import ExecutionMode

    return ExecutionMode.SANDBOX if environment in {"demo", "sandbox"} else ExecutionMode.LIVE
