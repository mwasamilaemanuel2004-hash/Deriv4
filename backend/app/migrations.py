"""Schema migration runner.

Production and development both use Alembic. A database created by an earlier
release (``Base.metadata.create_all``) has the baseline tables but no
``alembic_version`` row; it is adopted by stamping revision ``0001`` before
upgrading, so existing records are preserved.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.database import engine

BACKEND_ROOT = Path(__file__).resolve().parents[1]
BASELINE_REVISION = "0001"


def alembic_config() -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    return config


def run_migrations() -> dict[str, object]:
    """Bring the database to ``head``. Returns a report for health checks."""

    config = alembic_config()
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
    adopted = "alembic_version" not in tables and "users" in tables
    if adopted:
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")

    with engine.connect() as connection:
        tables_after = set(inspect(connection).get_table_names())
    return {
        "adopted_existing_schema": adopted,
        "tables": len(tables_after),
    }


def current_revision() -> str | None:
    from sqlalchemy import text

    with engine.connect() as connection:
        if "alembic_version" not in set(inspect(connection).get_table_names()):
            return None
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
