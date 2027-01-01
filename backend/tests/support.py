"""Test environment bootstrap.

Import this module before any ``app.*`` import in a test module. It sets the
environment variables that ``app.config.Settings`` requires and exposes helpers
for creating an isolated database.
"""

import atexit
import os
import subprocess
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]

TEST_DB_PATH = Path(f"/tmp/deriv4-test-{os.getpid()}.db")

os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH}"
os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)
os.environ["AUDIT_LOG_ENABLED"] = "true"
os.environ["LIVE_TRADING_ENABLED"] = "false"
os.environ["RATE_LIMIT_AUTH_PER_MINUTE"] = "1000"
os.environ["RATE_LIMIT_DEFAULT_PER_MINUTE"] = "10000"
if not os.environ.get("TOKEN_ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

from app.config import settings  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.security import ensure_default_roles  # noqa: E402


atexit.register(engine.dispose)


def _remove_database_file() -> None:
    engine.dispose()
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the real Alembic CLI against the test database."""

    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_ROOT,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{TEST_DB_PATH}"},
        capture_output=True,
        text=True,
        check=True,
    )


def head_revision() -> str:
    """The migration revision Alembic considers the head."""

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config(str(BACKEND_ROOT / "alembic.ini"))).get_current_head()
    assert head is not None
    return head


def fresh_database() -> None:
    """Recreate the database from migrations and seed the built-in roles."""

    settings.__dict__["live_trading_enabled"] = False
    _remove_database_file()
    run_migrations()
    with SessionLocal() as db:
        ensure_default_roles(db)


def legacy_database() -> None:
    """Create only the pre-Phase-1 schema, without an alembic version row."""

    from sqlalchemy import text

    _remove_database_file()
    alembic("upgrade", "0001")
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))


def database_tables() -> set[str]:
    from sqlalchemy import inspect

    with engine.connect() as connection:
        return set(inspect(connection).get_table_names())
