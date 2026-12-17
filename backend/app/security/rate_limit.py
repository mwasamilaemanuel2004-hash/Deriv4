"""In-process request rate limiting.

nginx already limits ``/api/auth/*`` at the edge. This limiter is the
application-level defence that also works when the API is reached directly and
keeps a single deployment honest about its limits. It is per-process, so a
multi-replica deployment should also enforce limits at the proxy or gateway.
"""

import time
from threading import Lock

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

AUTH_PATHS = {"/api/auth/login", "/api/auth/register", "/api/auth/mfa/challenge"}
EXEMPT_PATHS = {"/api/healthz"}


class FixedWindowLimiter:
    def __init__(self, window_seconds: int = 60, max_tracked_keys: int = 10_000) -> None:
        self.window_seconds = window_seconds
        self.max_tracked_keys = max_tracked_keys
        self._hits: dict[tuple[str, str], tuple[int, int]] = {}
        self._lock = Lock()

    def check(self, bucket: str, identity: str, limit: int) -> tuple[bool, int]:
        """Return ``(allowed, retry_after_seconds)``."""

        now = time.monotonic()
        window_id = int(now // self.window_seconds)
        key = (bucket, identity)
        with self._lock:
            if len(self._hits) > self.max_tracked_keys:
                self._hits = {
                    stored_key: value for stored_key, value in self._hits.items() if value[0] == window_id
                }
            window, count = self._hits.get(key, (window_id, 0))
            if window != window_id:
                window, count = window_id, 0
            count += 1
            self._hits[key] = (window, count)
        if count > limit:
            return False, int(self.window_seconds - (now % self.window_seconds)) + 1
        return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: object,
        *,
        auth_limit: int,
        default_limit: int,
        limiter: FixedWindowLimiter | None = None,
    ) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.auth_limit = auth_limit
        self.default_limit = default_limit
        self.limiter = limiter or FixedWindowLimiter()

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path in EXEMPT_PATHS or not path.startswith("/api/"):
            return await call_next(request)

        bucket, limit = ("auth", self.auth_limit) if path in AUTH_PATHS else ("api", self.default_limit)
        identity = request.client.host if request.client else "unknown"
        allowed, retry_after = self.limiter.check(bucket, identity, limit)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Try again shortly."},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)
