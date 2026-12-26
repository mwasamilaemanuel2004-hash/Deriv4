"""Session cookies and CSRF protection for browser clients.

The access token lives in an httpOnly cookie so a script injection cannot read it. Cookies are sent
automatically on cross-site form posts, so every state-changing request that authenticates by cookie
must also echo the CSRF cookie in `X-CSRF-Token` (double submit). Bearer clients are exempt: a browser
attacker cannot set that header cross-origin.
"""

import hmac
import secrets

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.security import CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE, SESSION_COOKIE

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_EXEMPT = {"/api/auth/login", "/api/auth/register"}
REFRESH_PATH = "/api/auth/refresh"


def issue_session_cookies(response, access_token: str, refresh_token: str) -> str:
    csrf = secrets.token_urlsafe(32)
    secure = settings.cookie_secure
    response.set_cookie(
        SESSION_COOKIE,
        access_token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.jwt_refresh_days * 86400,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/api/auth",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=settings.jwt_refresh_days * 86400,
        samesite="lax",
        path="/",
        secure=settings.cookie_secure,
    )
    return csrf


def clear_session_cookies(response) -> None:
    for name, path in (
        (SESSION_COOKIE, "/"),
        (REFRESH_COOKIE, "/api/auth"),
        (CSRF_COOKIE, "/"),
    ):
        response.delete_cookie(name, path=path)


def csrf_token_matches(request: Request) -> bool:
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header:
        return False
    return hmac.compare_digest(cookie, header)


class CsrfMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cookies_present = SESSION_COOKIE in request.cookies
        bearer = request.headers.get("authorization", "").lower().startswith("bearer ")
        path = request.url.path
        # A refresh from a cookie-driven browser must echo the CSRF token; a CLI that sends the
        # refresh token in the body has no cookies, and cannot be forged by a third-party page.
        csrf_required = cookies_present or (path == REFRESH_PATH and CSRF_COOKIE in request.cookies)
        needs_csrf = (
            request.method in UNSAFE_METHODS
            and path.startswith("/api/")
            and path not in CSRF_EXEMPT
            and csrf_required
            and not bearer
        )
        if needs_csrf and not csrf_token_matches(request):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Missing or invalid CSRF token."},
            )
        return await call_next(request)
