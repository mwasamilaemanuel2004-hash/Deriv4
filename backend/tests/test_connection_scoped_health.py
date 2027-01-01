"""Health records must resolve one exact, owner-scoped broker connection."""

import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import support  # noqa: F401
from app.accounts import health
from app.config import settings
from app.execution import readiness
from app.execution.context import resolve_account_context
from app.execution.gateway import ExecutionGateway, GatewayError
from app.execution.contracts import ExecutionCapability, VenueHealth
from app.database import SessionLocal
from app.models import BrokerConnection, ConnectionHealth, LiveActivation, User


class ConnectionScopedHealthTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="health-scope@example.com", password_hash="fixture-hash")
            db.add(user)
            db.flush()
            self.user_id = user.id
            first = BrokerConnection(
                user_id=user.id,
                provider="binance",
                environment="live",
                label="primary",
                status="configured_unverified",
                encrypted_credentials="fixture-only",
            )
            second = BrokerConnection(
                user_id=user.id,
                provider="binance",
                environment="live",
                label="secondary",
                status="configured_unverified",
                encrypted_credentials="fixture-only",
            )
            db.add_all([first, second])
            db.flush()
            self.first_id = first.id
            self.second_id = second.id
            db.commit()

    def test_provider_only_health_selection_refuses_multiple_accounts(self) -> None:
        with SessionLocal() as db, self.assertRaises(health.ConnectionSelectionRequired):
            health._selected_connection(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                connection_id=None,
            )

    def test_explicit_connection_id_selects_only_the_owned_matching_account(self) -> None:
        with SessionLocal() as db:
            selected = health._selected_connection(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                connection_id=self.second_id,
            )
        self.assertEqual(selected.id, self.second_id)
        self.assertNotEqual(selected.id, self.first_id)

    def test_deleting_a_connection_cascades_its_live_activation(self) -> None:
        with SessionLocal() as db:
            db.add(
                LiveActivation(
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    connection_id=self.second_id,
                    active=True,
                )
            )
            db.commit()
            connection = db.get(BrokerConnection, self.second_id)
            self.assertIsNotNone(connection)
            db.delete(connection)
            db.commit()
            self.assertIsNone(db.query(LiveActivation).filter_by(connection_id=self.second_id).first())

    def test_readiness_uses_the_selected_connection_adapter_claims(self) -> None:
        class SelectedAdapter:
            def capabilities(self):
                return (SimpleNamespace(capability=ExecutionCapability.VERIFIED_ORDER_SUBMISSION),)

        old_live = settings.live_trading_enabled
        settings.__dict__["live_trading_enabled"] = True
        try:
            with SessionLocal() as db, patch(
                "app.execution.readiness.live_adapter_available", return_value=True
            ), patch(
                "app.execution.readiness.build_live_adapter", return_value=SelectedAdapter()
            ) as build:
                result = readiness.evaluate(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    connection_id=self.second_id,
                )
            build.assert_called_once()
            self.assertEqual(build.call_args.kwargs["connection_id"], self.second_id)
            self.assertTrue(result["gates"]["order_submission_verified"]["passed"])
            self.assertEqual(
                result["capabilities"], [ExecutionCapability.VERIFIED_ORDER_SUBMISSION.value]
            )
        finally:
            settings.__dict__["live_trading_enabled"] = old_live

    def test_context_carries_fresh_health_for_the_selected_connection(self) -> None:
        class SelectedAdapter:
            def __init__(self):
                self.observed = VenueHealth(connected=False, reason="not probed")

            def update_health(self, health: VenueHealth) -> None:
                self.observed = health

            def health(self) -> VenueHealth:
                return self.observed

        adapter = SelectedAdapter()
        with SessionLocal() as db:
            db.add(
                ConnectionHealth(
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    connection_id=self.second_id,
                    status=health.CONNECTED,
                    checked_at=datetime.now(UTC),
                )
            )
            db.commit()
            credential = SimpleNamespace(
                connection_id=self.second_id,
                label="secondary",
                permission="FULL_TRADING",
                values={"api_key": "fixture", "api_secret": "fixture"},
            )
            with patch("app.execution.context.trading_credential", return_value=credential), patch(
                "app.execution.context.build_live_adapter", return_value=adapter
            ):
                scoped = resolve_account_context(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    strategy_key="test",
                    connection_id=self.second_id,
                )
        self.assertEqual(scoped.context.connection_id, self.second_id)
        self.assertTrue(scoped.adapter.health().connected)

    def test_live_context_refuses_missing_connection_health(self) -> None:
        credential = SimpleNamespace(
            connection_id=self.second_id,
            label="secondary",
            permission="FULL_TRADING",
            values={"api_key": "fixture", "api_secret": "fixture"},
        )
        with SessionLocal() as db, patch(  # noqa: SIM117 - preserve explicit context lifetime
            "app.execution.context.trading_credential", return_value=credential
        ), patch("app.execution.context.build_live_adapter"):
            with self.assertRaisesRegex(GatewayError, "fresh successful provider health probe"):
                resolve_account_context(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    strategy_key="test",
                    connection_id=self.second_id,
                )

    def test_order_follow_up_resolves_adapter_from_its_stored_connection(self) -> None:
        selected_adapter = object()
        order = SimpleNamespace(
            connection_id=self.second_id,
            execution_mode="live",
            user_id=self.user_id,
            provider="binance",
            strategy_key="breakout",
        )
        with SessionLocal() as db, patch(
            "app.execution.context.resolve_account_context",
            return_value=SimpleNamespace(adapter=selected_adapter),
        ) as resolve:
            adapter = ExecutionGateway(adapters=())._adapter_for_order(db, order)
        self.assertIs(adapter, selected_adapter)
        self.assertEqual(resolve.call_args.kwargs["connection_id"], self.second_id)
        self.assertEqual(resolve.call_args.kwargs["user_id"], self.user_id)

    def test_health_probe_verifies_the_exact_connection_id(self) -> None:
        fake_view = SimpleNamespace(verified=True, as_dict=lambda: {"status": "connected"})
        with SessionLocal() as db, patch(
            "app.accounts.health.connection_service.verify", return_value=fake_view
        ) as verify:
            result = health.probe(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                connection_id=self.second_id,
            )
        verify.assert_called_once()
        self.assertEqual(verify.call_args.kwargs["connection_id"], self.second_id)
        self.assertEqual(result["connection_id"], self.second_id)
        self.assertEqual(result["status"], health.CONNECTED)

    def test_another_users_connection_cannot_be_selected(self) -> None:
        with SessionLocal() as db, self.assertRaises(health.ConnectionSelectionRequired):
            health._selected_connection(
                db,
                user_id=self.user_id + 999,
                venue="binance",
                environment="live",
                connection_id=self.second_id,
            )

    def test_readiness_rejects_a_missing_connection_as_an_invalid_selection(self) -> None:
        old_live = settings.live_trading_enabled
        settings.__dict__["live_trading_enabled"] = True
        try:
            with SessionLocal() as db:
                result = readiness.evaluate(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                )
            self.assertEqual(result["matching_connections"], 0)
            self.assertFalse(result["gates"]["connection_selection_unambiguous"]["passed"])
            self.assertIn("connection_selection_unambiguous", result["blocking_gates"])
            self.assertEqual(result["state"], readiness.LIVE_BLOCKED)
        finally:
            settings.__dict__["live_trading_enabled"] = old_live


if __name__ == "__main__":
    unittest.main()
