"""Circuit breaker for Deriv upstream reads.

When Deriv throttles or drops us, every retry makes the situation worse: requests pile up, each waits
for the timeout, and clients see a wall of 502s. After a failure the breaker stays open for a short
cooldown and answers 503 with a Retry-After header, so the API fails fast and Deriv gets breathing room.
State lives in `app.store`, so workers share one breaker when Redis is configured.
"""

import time
from dataclasses import dataclass

from fastapi import HTTPException, status

from app.store import store


@dataclass
class CircuitBreaker:
    name: str
    cooldown_seconds: float = 15.0
    failure_threshold: int = 3

    async def is_open(self) -> bool:
        _, open_until = await store.breaker_state(self.name)
        return time.time() < open_until

    async def check(self) -> None:
        _, open_until = await store.breaker_state(self.name)
        if time.time() >= open_until:
            return
        retry_in = max(1, int(open_until - time.time()) + 1)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"{self.name} is cooling down after upstream failures. "
                f"Retry in about {retry_in} seconds."
            ),
            headers={"Retry-After": str(retry_in)},
        )

    async def record_failure(self) -> None:
        await store.breaker_failure(self.name, self.cooldown_seconds, self.failure_threshold)

    async def record_success(self) -> None:
        await store.breaker_success(self.name)

    def reset(self) -> None:
        store.reset()


markets_breaker = CircuitBreaker(name="Deriv market data")
