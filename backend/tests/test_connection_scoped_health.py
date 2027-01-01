"""Health records must resolve one exact, owner-scoped broker connection."""

import unittest

import support  # noqa: F401
from app.accounts import health
from app.database import SessionLocal
from app.models import BrokerConnection, LiveActivation, User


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
            self.assertIsNone(
                db.query(LiveActivation).filter_by(connection_id=self.second_id).first()
            )

    def test_another_users_connection_cannot_be_selected(self) -> None:
        with SessionLocal() as db, self.assertRaises(health.ConnectionSelectionRequired):
            health._selected_connection(
                db,
                user_id=self.user_id + 999,
                venue="binance",
                environment="live",
                connection_id=self.second_id,
            )


if __name__ == "__main__":
    unittest.main()
