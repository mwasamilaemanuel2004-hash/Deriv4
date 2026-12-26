"""Serialises order placement per user.

Risk gates read exposure and then place an order, so two concurrent cycles could both pass the
caps. Two layers guard that window:

* an in-process asyncio lock per user, which covers a single worker exactly;
* a Postgres session advisory lock, which covers several workers because it lives in the database.

The database session behind this app is synchronous, so the advisory statements run in a worker
thread. Blocking the event loop while a request on the same loop holds the lock would deadlock.
SQLite (tests, single-user local runs) has no advisory locks, so only the asyncio layer applies.
"""

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy import text

from app.database import engine

_process_locks: dict[int, asyncio.Lock] = {}
_MAX_TRACKED_USERS = 2000


def _process_lock(user_id: int) -> asyncio.Lock:
    lock = _process_locks.get(user_id)
    if lock is None:
        if len(_process_locks) >= _MAX_TRACKED_USERS:
            for stale_id in [key for key, value in _process_locks.items() if not value.locked()]:
                _process_locks.pop(stale_id, None)
        lock = asyncio.Lock()
        _process_locks[user_id] = lock
    return lock


def _advisory_key(user_id: int) -> int:
    # Namespaced so it cannot collide with advisory locks used elsewhere in the same database.
    return 700_000 + user_id


@asynccontextmanager
async def user_execution_lock(user_id: int) -> AsyncIterator[None]:
    async with _process_lock(user_id):
        if engine.dialect.name != "postgresql":
            yield
            return

        key = _advisory_key(user_id)
        connection = engine.connect()
        try:
            await asyncio.to_thread(
                connection.execute, text("SELECT pg_advisory_lock(:key)"), {"key": key}
            )
            try:
                yield
            finally:
                await asyncio.to_thread(
                    connection.execute, text("SELECT pg_advisory_unlock(:key)"), {"key": key}
                )
                await asyncio.to_thread(connection.commit)
        finally:
            connection.close()
