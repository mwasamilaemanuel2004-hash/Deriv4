"""Rate limiting for the API.

Counters live in `app.store`, so with `REDIS_URL` set every worker shares one window; without it the
in-process store applies per worker (fine for a single container, documented in AGENTS.md).
"""

import jwt
from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.security import SESSION_COOKIE
from app.store import store

EXEMPT_PATHS = {"/api/healthz"}
WINDOW_SECONDS = 60.0


def client_key(request: Request, authorization: str | None = None) -> str:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1]
    elif request.cookies.get(SESSION_COOKIE):
        token = request.cookies[SESSION_COOKIE]
    if token:
        try:
            payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
            return f"user:{payload['sub']}"
        except (jwt.InvalidTokenError, KeyError):
            pass
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        limit = settings.rate_limit_per_minute
        if limit <= 0 or request.url.path in EXEMPT_PATHS or request.method == "OPTIONS":
            return await call_next(request)

        key = client_key(request, request.headers.get("authorization"))
        allowed, reset_in = await store.hit(key, limit, WINDOW_SECONDS)
        if not allowed:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Too many requests. Slow down and retry shortly."},
                headers={"Retry-After": str(int(reset_in) + 1)},
            )
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        return response
