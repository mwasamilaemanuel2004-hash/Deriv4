"""Connection-scoped account synchronisation and risk snapshot evidence."""

from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import support  # noqa: F401

from app.accounts.sync import sync_account_state
from app.execution.credentials import CredentialUnavailable
from app.database import SessionLocal
from app.models import BrokerConnection, PortfolioSnapshot, TradingAccount, User


class _Adapter:
    def __init__(
        self,
        *,
        currency_profit: str = "USD",
        pending_orders: list[dict[str, object]] | None = None,
        balances: dict[str, tuple[Decimal, Decimal]] | None = None,
    ) -> None:
        self.currency_profit = currency_profit
        self.pending_orders = pending_orders or []
        self.balances = balances or {"USD": (Decimal("1000"), Decimal("0"))}

    def account_balances(self):
        return self.balances

    def account_summary(self):
        return {
            "balance": "1000",
            "equity": "1025",
            "margin": "25",
            "free_margin": "1000",
            "currency": "USD",
        }

    def account_positions(self):
        return [
            {
                "ticket": "1001",
                "symbol": "EURUSD",
                "volume": "0.10",
                "contract_size": "100000",
                "price_current": "1.10",
                "currency_profit": self.currency_profit,
            }
        ]

    def account_orders(self):
        return self.pending_orders


class AccountSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="sync-owner@example.com", password_hash="fixture")
            db.add(user)
            db.flush()
            connection = BrokerConnection(
                user_id=user.id,
                provider="mt5",
                environment="live",
                label="sync-mt5",
                status="connected",
                encrypted_credentials="encrypted-fixture",
            )
            db.add(connection)
            db.flush()
            account = TradingAccount(
                user_id=user.id,
                connection_id=connection.id,
                account_type="LIVE",
                login_id="mt5:123456@Broker-Live",
                currency="USD",
                encrypted_token="",
            )
            db.add(account)
            db.commit()
            self.user_id = user.id
            self.connection_id = connection.id

    def test_mt5_snapshot_uses_provider_equity_and_account_currency_positions(self):
        scoped = SimpleNamespace(
            context=SimpleNamespace(connection_id=self.connection_id),
            adapter=_Adapter(currency_profit="USD"),
        )
        with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                state = sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="mt5",
                    environment="live",
                    strategy_key="test",
                )
                self.assertTrue(state.risk_snapshot_complete)
                self.assertEqual(state.risk_snapshot_reason, "mt5_equity_positions_and_pending_orders_in_account_currency")
                self.assertEqual(state.positions_status, "ACTIVE")
                self.assertEqual(state.orders_status, "ACTIVE")
                self.assertEqual(state.account_details["equity"], "1025")
                account = db.query(TradingAccount).filter_by(connection_id=self.connection_id).one()
                snapshot = db.query(PortfolioSnapshot).filter_by(account_id=account.id).one()
                self.assertEqual(snapshot.equity, Decimal("1025"))
                self.assertEqual(snapshot.cash, Decimal("1000"))
                self.assertEqual(snapshot.gross_exposure, Decimal("11000"))
                self.assertEqual(snapshot.currency, "USD")

    def test_mt5_pending_order_remaining_volume_is_included_in_gross_exposure(self):
        pending = [
            {
                "ticket": "2001",
                "symbol": "EURUSD",
                "volume_current": "0.05",
                "contract_size": "100000",
                "price_open": "1.20",
                "currency_profit": "USD",
            }
        ]
        scoped = SimpleNamespace(
            context=SimpleNamespace(connection_id=self.connection_id),
            adapter=_Adapter(pending_orders=pending),
        )
        with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="mt5",
                    environment="live",
                    strategy_key="test",
                )
                account = db.query(TradingAccount).filter_by(connection_id=self.connection_id).one()
                snapshot = db.query(PortfolioSnapshot).filter_by(account_id=account.id).one()
                self.assertEqual(snapshot.gross_exposure, Decimal("17000"))

    def test_mt5_cross_currency_position_does_not_create_a_false_risk_snapshot(self):
        scoped = SimpleNamespace(
            context=SimpleNamespace(connection_id=self.connection_id),
            adapter=_Adapter(currency_profit="JPY"),
        )
        with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                state = sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="mt5",
                    environment="live",
                    strategy_key="test",
                )
                self.assertFalse(state.risk_snapshot_complete)
                self.assertEqual(state.risk_snapshot_reason, "mt5_equity_position_or_pending_order_currency_data_incomplete")
                self.assertEqual(db.query(PortfolioSnapshot).count(), 0)

    def _seed_binance_account(self) -> int:
        with SessionLocal() as db:
            connection = BrokerConnection(
                user_id=self.user_id,
                provider="binance",
                environment="live",
                label="sync-binance",
                status="connected",
                encrypted_credentials="encrypted-binance-fixture",
            )
            db.add(connection)
            db.flush()
            account = TradingAccount(
                user_id=self.user_id,
                connection_id=connection.id,
                account_type="LIVE",
                login_id="binance:sync-owner",
                currency="USD",
                encrypted_token="",
            )
            db.add(account)
            db.commit()
            return connection.id

    def test_crypto_cash_snapshot_requires_a_verified_empty_open_order_list(self):
        connection_id = self._seed_binance_account()
        scoped = SimpleNamespace(
            context=SimpleNamespace(connection_id=connection_id),
            adapter=_Adapter(balances={"USDT": (Decimal("1000"), Decimal("0"))}),
        )
        with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                state = sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    strategy_key="test",
                )
                self.assertTrue(state.risk_snapshot_complete)
                self.assertEqual(state.risk_snapshot_reason, "cash_only_quote_asset_no_open_orders")

    def test_crypto_locked_quote_balance_blocks_cash_only_snapshot(self):
        connection_id = self._seed_binance_account()
        scoped = SimpleNamespace(
            context=SimpleNamespace(connection_id=connection_id),
            adapter=_Adapter(balances={"USDT": (Decimal("990"), Decimal("10"))}),
        )
        with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                state = sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    strategy_key="test",
                )
                self.assertFalse(state.risk_snapshot_complete)
                self.assertEqual(state.risk_snapshot_reason, "quote_balance_locked_funds_require_reconciliation")
                self.assertEqual(db.query(PortfolioSnapshot).count(), 0)

    def test_crypto_open_orders_block_cash_only_risk_snapshot_until_valued(self):
        connection_id = self._seed_binance_account()
        scoped = SimpleNamespace(
            context=SimpleNamespace(connection_id=connection_id),
            adapter=_Adapter(
                balances={"USDT": (Decimal("1000"), Decimal("0"))},
                pending_orders=[{"symbol": "BTCUSDT", "origQty": "0.01", "price": "60000"}],
            ),
        )
        with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
            with SessionLocal() as db:
                state = sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    strategy_key="test",
                )
                self.assertFalse(state.risk_snapshot_complete)
                self.assertEqual(state.risk_snapshot_reason, "crypto_open_orders_require_quote_valuation")
                self.assertEqual(db.query(PortfolioSnapshot).count(), 0)

    def test_sync_refuses_to_borrow_another_connection_accounts_snapshot(self):
        with SessionLocal() as db:
            other = BrokerConnection(
                user_id=self.user_id,
                provider="mt5",
                environment="live",
                label="other-mt5",
                status="connected",
                encrypted_credentials="other-encrypted-fixture",
            )
            db.add(other)
            db.commit()
            scoped = SimpleNamespace(
                context=SimpleNamespace(connection_id=other.id),
                adapter=_Adapter(currency_profit="USD"),
            )
            with patch("app.accounts.sync.resolve_account_context", return_value=scoped):  # noqa: SIM117 - preserve explicit context lifetime
                with self.assertRaises(CredentialUnavailable) as caught:
                    sync_account_state(
                        db,
                        user_id=self.user_id,
                        venue="mt5",
                        environment="live",
                        strategy_key="test",
                    )
        self.assertEqual(getattr(caught.exception, "code", None), "trading_account_unmapped")


if __name__ == "__main__":
    unittest.main()
