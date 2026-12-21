"""Database engine and session.

The pool is sized for a multi-worker deployment, not for a single test process. Three
settings matter when the user count grows:

* ``pool_size`` + ``max_overflow`` bound how many connections one worker may hold. The
  product of that and the worker count must stay under the database's
  ``max_connections``; the defaults (10 + 20) leave room for a handful of workers.
* ``pool_recycle`` retires a connection before the database, a pooler or a load balancer
  closes it, which is the usual source of "server closed the connection unexpectedly".
* ``statement_timeout`` turns a runaway query into an error instead of a stuck request
  holding a pooled connection. It is set per connection, on Postgres only.

A session is always closed, and a failed request is rolled back before the connection
goes back to the pool, so one error cannot leave an open transaction behind.
"""

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def _engine_options() -> dict[str, object]:
    options: dict[str, object] = {
        "pool_pre_ping": True,
        "pool_recycle": settings.db_pool_recycle_seconds,
        "future": True,
    }
    if settings.database_url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
        return options
    options["pool_size"] = settings.db_pool_size
    options["max_overflow"] = settings.db_max_overflow
    options["pool_timeout"] = settings.db_pool_timeout_seconds
    # LIFO keeps the hot connections hot and lets idle ones expire.
    options["pool_use_lifo"] = True
    options["connect_args"] = {
        "connect_timeout": settings.db_connect_timeout_seconds,
        "application_name": settings.db_application_name,
        "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
    }
    return options


engine = create_engine(settings.database_url, **_engine_options())
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_connection: object, _record: object) -> None:
    """WAL lets readers continue while a writer commits; busy_timeout avoids instant locks."""
    if settings.database_url.startswith("sqlite"):
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def pool_status() -> dict[str, object]:
    """Pool occupancy, for the health endpoint. Never raises."""
    pool = engine.pool
    status: dict[str, object] = {"backend": engine.dialect.name}
    for name in ("size", "checkedin", "checkedout", "overflow"):
        getter = getattr(pool, name, None)
        if callable(getter):
            try:
                status[name] = getter()
            except Exception:  # noqa: BLE001 - a stat is not worth a failed health check
                status[name] = None
    return status


def database_reachable() -> bool:
    """One cheap round trip. Used by the health check; a failure is reported, not raised."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False
