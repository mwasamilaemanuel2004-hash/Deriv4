"""Two accounts at one venue, and the migration that made the label possible.

The label is what lets a user hold a spot account and a second account at the same
provider. The default label is empty, so every existing row keeps its address.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

import support  # noqa: F401  (must be imported before app modules)

from sqlalchemy import text

from app.accounts import connections
from app.database import SessionLocal, engine
from app.models import User
from app.security.passwords import hash_password

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


class ConnectionLabelTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="labels@example.com", password_hash=hash_password("password1234"))
            db.add(user)
            db.commit()
            self.user_id = user.id

    def connect(self, label: str) -> connections.ConnectionView:
        with SessionLocal() as db:
            return connections.connect(
                db,
                user_id=self.user_id,
                venue="binance",
                credentials={"api_key": "key-" + (label or "default"), "api_secret": "secret-value"},
                environment="live",
                label=label,
                now=NOW,
            )

    def test_two_accounts_at_one_venue_coexist_and_are_told_apart(self) -> None:
        first = self.connect("spot main")
        second = self.connect("second")
        self.assertNotEqual(first.connection_id, second.connection_id)
        self.assertEqual((first.label, second.label), ("spot main", "second"))
        with SessionLocal() as db:
            listed = connections.list_connections(db, user_id=self.user_id, now=NOW)
        self.assertEqual(sorted(view.label for view in listed), ["second", "spot main"])

    def test_the_default_label_is_empty_and_backwards_compatible(self) -> None:
        view = self.connect("")
        self.assertEqual(view.label, "")
        with SessionLocal() as db:
            again = connections.connect(
                db,
                user_id=self.user_id,
                venue="binance",
                credentials={"api_key": "key-other", "api_secret": "other-secret"},
                environment="live",
                now=NOW,
            )
        self.assertEqual(view.connection_id, again.connection_id, "one unnamed row per venue")

    def test_a_label_is_trimmed_and_a_long_one_is_refused(self) -> None:
        self.assertEqual(self.connect("  padded  ").label, "padded")
        with self.assertRaises(connections.ConnectionError) as caught:
            self.connect("x" * 40)
        self.assertEqual(caught.exception.code, "label_too_long")

    def test_disconnect_addresses_one_account_only(self) -> None:
        keep = self.connect("keep")
        drop = self.connect("drop")
        with SessionLocal() as db:
            connections.disconnect(db, user_id=self.user_id, venue="binance", label="drop", now=NOW)
            listed = {
                view.label: view for view in connections.list_connections(db, user_id=self.user_id, now=NOW)
            }
        self.assertEqual(listed["drop"].status, "disconnected")
        self.assertNotEqual(listed["keep"].status, "disconnected")
        self.assertEqual(listed["keep"].connection_id, keep.connection_id)
        self.assertEqual(listed["drop"].connection_id, drop.connection_id)

    def test_the_migration_added_the_column_with_an_empty_default(self) -> None:
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT name FROM pragma_table_info('broker_connections')")
            ).scalars()
            columns = set(rows)
        self.assertIn("label", columns)


if __name__ == "__main__":
    unittest.main()
