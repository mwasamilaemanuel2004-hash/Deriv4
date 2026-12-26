"""Live Redis coverage for the shared store.

Skipped unless TEST_REDIS_URL points at a reachable server, so the default suite stays deterministic.
"""

import asyncio
import os

import pytest

URL = os.environ.get("TEST_REDIS_URL", "")


def _store():
    from app.store import RedisStore

    store = RedisStore(URL)
    store.client.ping()
    return store


@pytest.mark.skipif(not URL, reason="TEST_REDIS_URL is not set")
def test_redis_store_round_trips_against_a_real_server():
    store = _store()
    store.reset()

    async def scenario():
        await store.set("markets:probe", [{"symbol": "R_100"}], 30)
        cached = await store.get("markets:probe")
        first, _ = await store.hit("user:probe", 1, 60)
        second, reset_in = await store.hit("user:probe", 1, 60)
        failures, _ = await store.breaker_failure("probe", 10.0, 2)
        await store.breaker_success("probe")
        cleared = await store.breaker_state("probe")
        return cached, first, second, reset_in, failures, cleared

    try:
        cached, first, second, reset_in, failures, cleared = asyncio.run(scenario())
    finally:
        store.reset()

    assert cached == [{"symbol": "R_100"}]
    assert (first, second) == (True, False)
    assert reset_in >= 0
    assert failures == 1
    assert cleared == (0, 0.0)


@pytest.mark.skipif(not URL, reason="TEST_REDIS_URL is not set")
def test_two_store_instances_share_one_window_and_cache():
    first_store = _store()
    second_store = _store()
    first_store.reset()

    async def scenario():
        allowed = [await first_store.hit("user:shared", 2, 60) for _ in range(2)]
        allowed.append(await second_store.hit("user:shared", 2, 60))
        await first_store.set("shared:key", {"n": 1}, 30)
        return allowed, await second_store.get("shared:key")

    try:
        allowed, cached = asyncio.run(scenario())
    finally:
        first_store.reset()

    assert [entry[0] for entry in allowed] == [True, True, False]
    assert cached == {"n": 1}
