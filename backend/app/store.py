"""Shared state for rate limiting, market caching and circuit breakers.

Per-process copies of these counters are a correctness gap: with several API workers the effective
rate limit multiplies, each worker keeps its own market list, and a breaker only protects the worker
that saw the failure. When `REDIS_URL` is set the state lives in Redis so workers agree; otherwise an
in-process store keeps tests and single-worker runs working.
"""

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import settings


@dataclass
class MemoryStore:
    windows: dict[str, tuple[int, float]] = field(default_factory=dict)
    values: dict[str, tuple[Any, float]] = field(default_factory=dict)
    breakers: dict[str, tuple[int, float]] = field(default_factory=dict)

    backend = "memory"

    async def hit(self, key: str, limit: int, window_seconds: float) -> tuple[bool, float]:
        now = time.time()
        count, expires_at = self.windows.get(key, (0, now + window_seconds))
        if now >= expires_at:
            count, expires_at = 0, now + window_seconds
        count += 1
        self.windows[key] = (count, expires_at)
        return count <= limit, max(expires_at - now, 0.0)

    async def get(self, key: str) -> Any | None:
        entry = self.values.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if time.time() >= expires_at:
            self.values.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        self.values[key] = (value, time.time() + ttl_seconds)

    async def breaker_state(self, name: str) -> tuple[int, float]:
        return self.breakers.get(name, (0, 0.0))

    async def breaker_failure(
        self, name: str, cooldown_seconds: float, failure_threshold: int
    ) -> tuple[int, float]:
        failures, _ = await self.breaker_state(name)
        failures += 1
        cooldown = cooldown_seconds * (3 if failures >= failure_threshold else 1)
        open_until = time.time() + cooldown
        self.breakers[name] = (failures, open_until)
        return failures, open_until

    async def breaker_success(self, name: str) -> None:
        self.breakers.pop(name, None)

    def reset(self) -> None:
        self.windows.clear()
        self.values.clear()
        self.breakers.clear()


class RedisStore:
    """Same contract as MemoryStore, backed by Redis so every worker shares one truth."""

    backend = "redis"

    def __init__(self, url: str) -> None:
        from redis import Redis

        self.client = Redis.from_url(url, decode_responses=True)

    async def hit(self, key: str, limit: int, window_seconds: float) -> tuple[bool, float]:
        window = max(1, int(window_seconds))
        bucket = int(time.time() // window)
        redis_key = f"rl:{key}:{bucket}"

        def run() -> int:
            pipeline = self.client.pipeline()
            pipeline.incr(redis_key)
            pipeline.expire(redis_key, window + 1)
            return int(pipeline.execute()[0])

        count = await asyncio.to_thread(run)
        return count <= limit, window - (time.time() % window)

    async def get(self, key: str) -> Any | None:
        raw = await asyncio.to_thread(self.client.get, f"cache:{key}")
        return json.loads(raw) if raw else None

    async def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        await asyncio.to_thread(
            self.client.set, f"cache:{key}", json.dumps(value), int(max(ttl_seconds, 1))
        )

    async def breaker_state(self, name: str) -> tuple[int, float]:
        raw = await asyncio.to_thread(self.client.hgetall, f"breaker:{name}")
        if not raw:
            return 0, 0.0
        return int(raw.get("failures", 0)), float(raw.get("open_until", 0.0))

    async def breaker_failure(
        self, name: str, cooldown_seconds: float, failure_threshold: int
    ) -> tuple[int, float]:
        key = f"breaker:{name}"

        def run() -> tuple[int, float]:
            failures = int(self.client.hincrby(key, "failures", 1))
            cooldown = cooldown_seconds * (3 if failures >= failure_threshold else 1)
            open_until = time.time() + cooldown
            self.client.hset(key, "open_until", open_until)
            self.client.expire(key, int(cooldown) + 1)
            return failures, open_until

        return await asyncio.to_thread(run)

    async def breaker_success(self, name: str) -> None:
        await asyncio.to_thread(self.client.delete, f"breaker:{name}")

    def reset(self) -> None:
        for pattern in ("rl:*", "cache:*", "breaker:*"):
            for key in self.client.scan_iter(match=pattern, count=500):
                self.client.delete(key)


def build_store() -> MemoryStore | RedisStore:
    if settings.redis_url:
        try:
            return RedisStore(settings.redis_url)
        except ImportError:
            pass
    return MemoryStore()


store: MemoryStore | RedisStore = build_store()
