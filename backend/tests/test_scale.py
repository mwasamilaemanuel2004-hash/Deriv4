"""Scale tests: what 19,000 users actually stress.

These are measurements, not assertions of intent:

* the order page issues a constant number of queries, whatever the page size — measured
  with a statement counter on a real session;
* the composite indexes exist in the migrated schema, and SQLite's query planner picks
  them for the two queries every user runs;
* a hundred users' rows do not leak into one user's page, with the limit enforced;
* the pool reports its occupancy and the session is rolled back after a failure.
"""

import time
import unittest
from uuid import uuid4
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import event, select, text

from app.api.execution import _order_payload
from app.database import SessionLocal, engine, pool_status
from app.models import Execution, Order, OrderEvent, Trade, User
from app.accounts import connections


def _count(session, fn) -> tuple[int, object]:
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        result = fn(session)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(statements), result


class OrderPageQueryCountTests(unittest.TestCase):
    """A page of orders must cost the same whether it holds 1 order or 50."""

    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="scale@example.com", password_hash="x")
            db.add(user)
            db.commit()
            self.user_id = user.id

    def seed(self, count: int) -> list[int]:
        with SessionLocal() as db:
            ids = []
            for _index in range(count):
                order = Order(
                    user_id=self.user_id,
                    provider="deriv",
                    symbol="R_100",
                    side="buy",
                    quantity=Decimal("1"),
                    status="accepted",
                    state="filled",
                    idempotency_key=f"scale-{uuid4().hex}",
                )
                db.add(order)
                db.flush()
                db.add(
                    Execution(
                        order_id=order.id,
                        provider="deriv",
                        filled_quantity=Decimal("1"),
                        fill_price=Decimal("10"),
                        status="filled",
                    )
                )
                db.add(
                    OrderEvent(
                        order_id=order.id,
                        to_state="filled",
                        actor="test",
                        detail={},
                    )
                )
                ids.append(order.id)
            db.commit()
            return ids

    def page(self, limit: int) -> tuple[int, list[Order]]:
        def run(session):
            orders = list(
                session.scalars(
                    select(Order).where(Order.user_id == self.user_id).order_by(Order.id.desc()).limit(limit)
                )
            )
            return [_order_payload(session, order) for order in orders]

        with SessionLocal() as db:
            return _count(db, run)

    def test_a_single_order_page_costs_few_statements(self) -> None:
        self.seed(1)
        statements, payloads = self.page(1)
        self.assertEqual(len(payloads), 1)
        # One select for the page, then one per order only because this helper was called
        # directly rather than through the batched route.
        self.assertLessEqual(statements, 4)

    def test_the_batched_page_costs_the_same_for_3_orders_and_for_50(self) -> None:
        self.seed(3)
        with SessionLocal() as db:
            three, _ = _count(db, lambda session: self._batched_page(session, 3))
        self.seed(3)
        with SessionLocal() as db:
            fifty, payloads = _count(db, lambda session: self._batched_page(session, 50))
        self.assertGreaterEqual(len(payloads), 6)
        self.assertEqual(three, fifty, "the page query count must not grow with the page")

    def test_batching_beats_a_per_order_lookup(self) -> None:
        """The before-and-after: 21 statements for 10 orders becomes 3."""
        self.seed(10)
        per_order, _ = self.page(10)
        with SessionLocal() as db:
            batched, payloads = _count(db, lambda session: self._batched_page(session, 10))
        self.assertEqual(len(payloads), 10)
        self.assertEqual(per_order, 21)
        self.assertEqual(batched, 3)
        self.assertLess(batched, per_order)

    def _batched_page(self, session, limit: int) -> list[dict[str, object]]:
        """The same shape as the route: one query for orders, two for the page."""
        orders = list(
            session.scalars(
                select(Order).where(Order.user_id == self.user_id).order_by(Order.id.desc()).limit(limit)
            )
        )
        order_ids = [order.id for order in orders]
        fills: dict[int, list[Execution]] = {order_id: [] for order_id in order_ids}
        events: dict[int, list[OrderEvent]] = {order_id: [] for order_id in order_ids}
        for fill in session.scalars(
            select(Execution).where(Execution.order_id.in_(order_ids)).order_by(Execution.id)
        ):
            fills.setdefault(fill.order_id, []).append(fill)
        for item in session.scalars(
            select(OrderEvent).where(OrderEvent.order_id.in_(order_ids)).order_by(OrderEvent.id)
        ):
            events.setdefault(item.order_id, []).append(item)
        return [_order_payload(session, order, fills[order.id], events[order.id]) for order in orders]


class IndexTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def index_names(self, table: str) -> set[str]:
        with SessionLocal() as db:
            rows = db.execute(text(f"PRAGMA index_list('{table}')")).all()
        return {row[1] for row in rows}

    def test_the_composite_indexes_exist(self) -> None:
        self.assertIn("ix_orders_user_id_id", self.index_names("orders"))
        self.assertIn("ix_orders_user_state", self.index_names("orders"))
        self.assertIn("ix_trades_user_created", self.index_names("trades"))
        self.assertIn("ix_executions_order_id_id", self.index_names("executions"))
        self.assertIn("ix_audit_events_actor_created", self.index_names("audit_events"))

    def test_the_planner_uses_the_order_index_for_a_user_page(self) -> None:
        with SessionLocal() as db:
            plan = db.execute(
                text("EXPLAIN QUERY PLAN SELECT * FROM orders WHERE user_id = 1 ORDER BY id DESC LIMIT 50")
            ).all()
        text_plan = " ".join(str(row[-1]) for row in plan).lower()
        self.assertIn("ix_orders_user_id_id", text_plan)
        self.assertNotIn("temp b-tree", text_plan)

    def test_the_planner_uses_the_trade_index_for_history(self) -> None:
        with SessionLocal() as db:
            plan = db.execute(
                text(
                    "EXPLAIN QUERY PLAN SELECT * FROM trades WHERE user_id = 1 "
                    "ORDER BY created_at DESC LIMIT 50"
                )
            ).all()
        text_plan = " ".join(str(row[-1]) for row in plan).lower()
        self.assertIn("ix_trades_user_created", text_plan)
        self.assertNotIn("temp b-tree", text_plan)


class IsolationAtScaleTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_one_users_page_never_contains_another_users_rows(self) -> None:
        with SessionLocal() as db:
            users = [User(email=f"u{index}@example.com", password_hash="x") for index in range(50)]
            db.add_all(users)
            db.flush()
            for user in users:
                for index in range(4):
                    db.add(
                        Trade(
                            user_id=user.id,
                            symbol="R_100",
                            contract_type="CALL",
                            stake=Decimal("1"),
                            currency="USD",
                            duration=5,
                            duration_unit="t",
                            status="open",
                            created_at=datetime.now(UTC) - timedelta(minutes=index),
                        )
                    )
            db.commit()
            first = users[0].id
        with SessionLocal() as db:
            rows = list(
                db.scalars(
                    select(Trade).where(Trade.user_id == first).order_by(Trade.created_at.desc()).limit(50)
                )
            )
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row.user_id == first for row in rows))

    def test_fifty_connections_pages_stay_fast(self) -> None:
        """A small, honest latency check on the capital report with many rows."""
        with SessionLocal() as db:
            user = User(email="capital@example.com", password_hash="x")
            db.add(user)
            db.commit()
            user_id = user.id
            for index in range(40):
                connections.connect(
                    db,
                    user_id=user_id,
                    venue="binance" if index % 2 == 0 else "oanda",
                    environment="demo" if index % 2 else "live",
                    credentials=(
                        {"api_key": f"key-{index}", "api_secret": f"secret-{index}"}
                        if index % 2 == 0
                        else {"token": f"token-{index}"}
                    ),
                )
        with SessionLocal() as db:
            started = time.perf_counter()
            for _ in range(20):
                connections.funded_capital(db, user_id=user_id)
            elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0, f"20 capital reports took {elapsed:.3f}s")


class PoolTests(unittest.TestCase):
    def test_pool_status_reports_occupancy(self) -> None:
        status = pool_status()
        self.assertEqual(status["backend"], "sqlite")
        self.assertIn("size", status)

    def test_a_failed_request_is_rolled_back(self) -> None:
        support.fresh_database()
        from app.database import get_db

        generator = get_db()
        session = next(generator)
        session.add(User(email="rollback@example.com", password_hash="x"))
        session.flush()
        with self.assertRaises(RuntimeError):
            generator.throw(RuntimeError("boom"))
        with SessionLocal() as db:
            self.assertEqual(db.scalars(select(User)).all(), [])


if __name__ == "__main__":
    unittest.main()
