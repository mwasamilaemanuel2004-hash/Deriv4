import unittest

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import inspect, text

from app.database import Base, SessionLocal, engine
from app.migrations import run_migrations
from app.models import BrokerConnection, ConnectionHealth, LiveActivation, TradingAccount, User
from app.security import hash_password

PLATFORM_TABLES = {
    "roles",
    "permissions",
    "role_permissions",
    "user_roles",
    "api_keys",
    "mfa_credentials",
    "audit_events",
    "automation_jobs",
    "system_health_snapshots",
    "broker_connections",
    "instruments",
    "market_data_cursors",
    "market_behaviour_profiles",
    "pattern_records",
    "strategy_definitions",
    "strategy_versions",
    "bots",
    "signals",
    "orders",
    "executions",
    "positions",
    "portfolio_snapshots",
    "risk_assessments",
    "backtest_records",
    "model_versions",
}

QUANTUM_TABLES = {
    "quantum_experiments",
    "quantum_runs",
    "research_hypotheses",
    "quantum_benchmarks",
    "pattern_discoveries",
}

LEGACY_TABLES = {"users", "trading_accounts", "trades", "agent_runs", "agent_settings"}

SUPER_AGENT_TABLES = {"super_agent_entitlements", "super_agent_objectives"}
EVENT_TABLES = {"market_events", "alert_deliveries"}
MFA_TABLES = {"mfa_recovery_codes"}
AGENT_RUNTIME_TABLES = {"agent_task_runs"}


class MigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_migrations_create_the_model_schema(self) -> None:
        migrated = support.database_tables() - {"alembic_version"}
        declared = set(Base.metadata.tables)

        self.assertEqual(migrated, declared)
        self.assertTrue(PLATFORM_TABLES.issubset(migrated))
        self.assertTrue(QUANTUM_TABLES.issubset(migrated))
        self.assertTrue(LEGACY_TABLES.issubset(migrated))

    def test_migrated_columns_match_models(self) -> None:
        with engine.connect() as connection:
            inspector = inspect(connection)
            for table_name, table in Base.metadata.tables.items():
                migrated_columns = {column["name"] for column in inspector.get_columns(table_name)}
                declared_columns = {column.name for column in table.columns}
                self.assertEqual(migrated_columns, declared_columns, f"column drift in {table_name}")

    def test_agent_task_runs_have_a_durable_parent_correlation_index(self) -> None:
        with engine.connect() as connection:
            inspector = inspect(connection)
            columns = {column["name"] for column in inspector.get_columns("agent_task_runs")}
            self.assertIn("correlation_id", columns)
            indexes = {
                item["name"]: tuple(item["column_names"])
                for item in inspector.get_indexes("agent_task_runs")
            }
            self.assertEqual(
                indexes["ix_agent_task_runs_correlation_started"],
                ("correlation_id", "started_at"),
            )

    def test_live_state_tables_are_scoped_to_a_broker_connection(self) -> None:
        with engine.connect() as connection:
            inspector = inspect(connection)
            for table_name, constraint_name in (
                ("connection_health", "uq_connection_health_connection"),
                ("live_activations", "uq_live_activation_connection"),
            ):
                columns = {column["name"] for column in inspector.get_columns(table_name)}
                self.assertIn("connection_id", columns)
                unique_constraints = {
                    item["name"]: tuple(item["column_names"])
                    for item in inspector.get_unique_constraints(table_name)
                }
                self.assertEqual(
                    unique_constraints[constraint_name],
                    ("user_id", "venue", "environment", "connection_id"),
                )

    def test_connection_scope_migration_disables_ambiguous_legacy_live_state(self) -> None:
        support.alembic("downgrade", "0030")
        with SessionLocal() as db:
            user = User(email="connection-migration@example.com", password_hash=hash_password("password1234"))
            db.add(user)
            db.flush()
            db.add_all(
                [
                    BrokerConnection(
                        user_id=user.id,
                        provider="binance",
                        environment="live",
                        label="primary",
                        status="connected",
                        encrypted_credentials="encrypted-fixture",
                    ),
                    BrokerConnection(
                        user_id=user.id,
                        provider="binance",
                        environment="live",
                        label="secondary",
                        status="connected",
                        encrypted_credentials="encrypted-fixture",
                    ),
                ]
            )
            db.flush()
            db.execute(
                text(
                    "INSERT INTO connection_health "
                    "(user_id, venue, environment, status, failure_reason) "
                    "VALUES (:user_id, 'binance', 'live', 'CONNECTED', '')"
                ),
                {"user_id": user.id},
            )
            db.execute(
                text(
                    "INSERT INTO live_activations "
                    "(user_id, venue, environment, active, note) "
                    "VALUES (:user_id, 'binance', 'live', 1, 'legacy active')"
                ),
                {"user_id": user.id},
            )
            db.commit()
            user_id = user.id

        support.alembic("upgrade", "head")
        with SessionLocal() as db:
            health = db.query(ConnectionHealth).filter_by(user_id=user_id, venue="binance").one()
            activation = db.query(LiveActivation).filter_by(user_id=user_id, venue="binance").one()
            self.assertIsNone(health.connection_id)
            self.assertEqual(health.status, "UNKNOWN")
            self.assertIsNone(activation.connection_id)
            self.assertFalse(activation.active)
            self.assertIn("ambiguous", activation.note)

    def test_trading_accounts_are_scoped_to_connections_without_guessing_legacy_links(self) -> None:
        support.alembic("downgrade", "0031")
        with SessionLocal() as db:
            user = User(email="trading-account-scope@example.com", password_hash=hash_password("password1234"))
            db.add(user)
            db.flush()
            first = BrokerConnection(
                user_id=user.id,
                provider="binance",
                environment="live",
                label="first",
                status="connected",
                encrypted_credentials="encrypted-one",
            )
            second = BrokerConnection(
                user_id=user.id,
                provider="binance",
                environment="live",
                label="second",
                status="connected",
                encrypted_credentials="encrypted-two",
            )
            db.add_all([first, second])
            db.flush()
            user_id, first_id, second_id = user.id, first.id, second.id
            db.execute(
                text(
                    "INSERT INTO trading_accounts "
                    "(user_id, account_type, login_id, currency, encrypted_token) "
                    "VALUES (:user_id, 'LIVE', 'legacy-account', 'USD', '')"
                ),
                {"user_id": user_id},
            )
            db.commit()

        support.alembic("upgrade", "head")
        with SessionLocal() as db:
            legacy = db.query(TradingAccount).filter_by(user_id=user_id, connection_id=None).one()
            self.assertEqual(legacy.login_id, "legacy-account")
            db.add_all(
                [
                    TradingAccount(
                        user_id=user_id,
                        connection_id=first_id,
                        account_type="LIVE",
                        login_id="binance:first",
                        currency="USDT",
                        encrypted_token="",
                    ),
                    TradingAccount(
                        user_id=user_id,
                        connection_id=second_id,
                        account_type="LIVE",
                        login_id="binance:second",
                        currency="USDT",
                        encrypted_token="",
                    ),
                ]
            )
            db.commit()
            accounts = db.query(TradingAccount).filter_by(user_id=user_id).all()
            self.assertEqual(len(accounts), 3)
            self.assertEqual({row.connection_id for row in accounts if row.connection_id is not None}, {first_id, second_id})

    def test_head_revision_is_recorded(self) -> None:
        with engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()

        self.assertEqual(revision, support.head_revision())

    def test_operational_tables_exist(self) -> None:
        migrated = support.database_tables()
        for table in (
            {
                "research_tasks",
                "strategy_evaluations",
                "strategy_champions",
                "drift_observations",
                "incidents",
                "execution_authorizations",
                "execution_mode_events",
                "system_flags",
            }
            | SUPER_AGENT_TABLES
            | EVENT_TABLES
            | MFA_TABLES
            | AGENT_RUNTIME_TABLES
        ):
            self.assertIn(table, migrated)

    def test_mfa_verification_state_is_reversible(self) -> None:
        support.alembic("downgrade", "0015")
        self.assertNotIn("mfa_recovery_codes", support.database_tables())
        columns = {column["name"] for column in inspect(engine).get_columns("mfa_credentials")}
        self.assertNotIn("last_used_step", columns)

        support.alembic("upgrade", "head")
        self.assertIn("mfa_recovery_codes", support.database_tables())
        columns = {column["name"] for column in inspect(engine).get_columns("mfa_credentials")}
        self.assertIn("last_used_step", columns)
        self.assertIn("locked_until", columns)

    def test_agent_task_runs_are_reversible(self) -> None:
        support.alembic("downgrade", "0016")
        self.assertNotIn("agent_task_runs", support.database_tables())

        support.alembic("upgrade", "head")
        self.assertIn("agent_task_runs", support.database_tables())

    def test_step_up_timestamp_is_reversible(self) -> None:
        columns = {column["name"] for column in inspect(engine).get_columns("mfa_credentials")}
        self.assertIn("last_verified_at", columns)

        support.alembic("downgrade", "0017")
        columns = {column["name"] for column in inspect(engine).get_columns("mfa_credentials")}
        self.assertNotIn("last_verified_at", columns)
        self.assertIn("last_used_step", columns)

        support.alembic("upgrade", "head")
        columns = {column["name"] for column in inspect(engine).get_columns("mfa_credentials")}
        self.assertIn("last_verified_at", columns)

    def test_market_events_are_reversible(self) -> None:
        support.alembic("downgrade", "0010")
        self.assertNotIn("market_events", support.database_tables())

        support.alembic("upgrade", "head")
        self.assertIn("market_events", support.database_tables())

    def test_alert_deliveries_are_reversible(self) -> None:
        support.alembic("downgrade", "0011")
        self.assertNotIn("alert_deliveries", support.database_tables())

        support.alembic("upgrade", "head")
        self.assertIn("alert_deliveries", support.database_tables())

    def test_champion_history_is_reversible(self) -> None:
        support.alembic("downgrade", "0006")
        tables = support.database_tables()
        self.assertNotIn("strategy_champion_events", tables)
        self.assertIn("strategy_champions", tables)
        support.alembic("upgrade", "head")
        self.assertIn("strategy_champion_events", support.database_tables())

    def test_operational_downgrade_is_reversible(self) -> None:
        support.alembic("downgrade", "0005")
        tables = support.database_tables()
        self.assertNotIn("research_tasks", tables)
        self.assertNotIn("incidents", tables)
        with engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("automation_jobs")}
        self.assertNotIn("priority", columns)
        support.alembic("upgrade", "head")
        with engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("automation_jobs")}
        self.assertIn("priority", columns)

    def test_execution_gateway_migration_is_reversible(self) -> None:
        support.alembic("downgrade", "0007")
        tables = support.database_tables()
        self.assertNotIn("order_events", tables)
        self.assertNotIn("execution_reconciliations", tables)
        with engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("orders")}
        self.assertNotIn("state", columns)
        support.alembic("upgrade", "head")
        with engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("orders")}
        self.assertIn("state", columns)
        self.assertIn("order_events", support.database_tables())

    def test_super_agent_migration_is_reversible(self) -> None:
        support.alembic("downgrade", "0009")
        tables = support.database_tables()
        self.assertNotIn("super_agent_entitlements", tables)
        self.assertNotIn("super_agent_objectives", tables)
        support.alembic("upgrade", "head")
        self.assertTrue(SUPER_AGENT_TABLES.issubset(support.database_tables()))

    def test_downgrade_removes_only_platform_tables(self) -> None:
        support.alembic("downgrade", "0001")
        tables_after_downgrade = support.database_tables()

        self.assertTrue(LEGACY_TABLES.issubset(tables_after_downgrade))
        self.assertFalse(PLATFORM_TABLES & tables_after_downgrade)
        self.assertFalse(QUANTUM_TABLES & tables_after_downgrade)

        support.alembic("upgrade", "head")
        self.assertTrue(PLATFORM_TABLES.issubset(support.database_tables()))
        self.assertTrue(QUANTUM_TABLES.issubset(support.database_tables()))

    def test_research_indexes_exist_and_downgrade_cleanly(self) -> None:
        expected = {
            "backtest_records": {
                "ix_backtest_records_symbol_status",
                "ix_backtest_records_status_finished",
            },
            "automation_jobs": {
                "ix_automation_jobs_kind_status",
                "ix_automation_jobs_next_run",
            },
        }
        with engine.connect() as connection:
            inspector = inspect(connection)
            for table, names in expected.items():
                found = {index["name"] for index in inspector.get_indexes(table)}
                self.assertTrue(names.issubset(found), f"missing indexes on {table}: {names - found}")

        support.alembic("downgrade", "0003")
        with engine.connect() as connection:
            inspector = inspect(connection)
            for table, names in expected.items():
                found = {index["name"] for index in inspector.get_indexes(table)}
                self.assertFalse(names & found, f"indexes survived downgrade on {table}")

        support.alembic("upgrade", "head")
        with engine.connect() as connection:
            inspector = inspect(connection)
            for table, names in expected.items():
                found = {index["name"] for index in inspector.get_indexes(table)}
                self.assertTrue(names.issubset(found))

    def test_legacy_database_is_adopted_without_data_loss(self) -> None:
        support.legacy_database()
        with SessionLocal() as db:
            db.add(User(email="legacy@example.com", password_hash=hash_password("password1234")))
            db.commit()

        report = run_migrations()

        self.assertTrue(report["adopted_existing_schema"])
        self.assertTrue(PLATFORM_TABLES.issubset(support.database_tables()))
        with SessionLocal() as db:
            self.assertIsNotNone(db.query(User).filter(User.email == "legacy@example.com").first())


if __name__ == "__main__":
    unittest.main()
