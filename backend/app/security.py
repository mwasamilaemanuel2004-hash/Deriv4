"""Authentication: access tokens, refresh tokens, cookie sessions and revocation.

The browser uses an httpOnly session cookie plus a CSRF double-submit token, so JavaScript never holds
a bearer token. API clients can keep sending `Authorization: Bearer <access_token>`, and both paths
honour `users.token_version`: bumping it (logout, password change) revokes every token already issued.
"""

from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User

password_hash = PasswordHash.recommended()
bearer_scheme = HTTPBearer(auto_error=False)

SESSION_COOKIE = "deriv4_session"
REFRESH_COOKIE = "deriv4_refresh"
CSRF_COOKIE = "deriv4_csrf"
CSRF_HEADER = "x-csrf-token"
ACCESS = "access"
REFRESH = "refresh"


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return password_hash.verify(password, hashed)


def _encode(user_id: int, token_version: int, token_type: str, lifetime: timedelta) -> str:
    expires = datetime.now(timezone.utc) + lifetime
    return jwt.encode(
        {"sub": str(user_id), "exp": expires, "typ": token_type, "ver": token_version},
        settings.jwt_secret,
        algorithm="HS256",
    )


def create_access_token(user_id: int, token_version: int = 0) -> str:
    return _encode(user_id, token_version, ACCESS, timedelta(minutes=settings.jwt_expire_minutes))


def create_refresh_token(user_id: int, token_version: int = 0) -> str:
    return _encode(user_id, token_version, REFRESH, timedelta(days=settings.jwt_refresh_days))


def decode_token(token: str, expected_type: str) -> dict:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    if payload.get("typ", ACCESS) != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def encrypt_token(token: str) -> str:
    return Fernet(settings.token_encryption_key.encode()).encrypt(token.encode()).decode()


def decrypt_token(token: str) -> str:
    try:
        return Fernet(settings.token_encryption_key.encode()).decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to decrypt the stored Deriv token; verify TOKEN_ENCRYPTION_KEY.",
        ) from exc


def _unauthorized(detail: str = "Invalid or expired authentication token.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def user_from_token(db: Session, token: str, expected_type: str = ACCESS) -> User:
    try:
        payload = decode_token(token, expected_type)
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise _unauthorized() from exc
    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized()
    if int(payload.get("ver", 0)) != int(user.token_version):
        raise _unauthorized("This session was revoked. Sign in again.")
    return user


def request_token(request: Request, credentials: HTTPAuthorizationCredentials | None) -> str | None:
    if credentials is not None:
        return credentials.credentials
    return request.cookies.get(SESSION_COOKIE)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    token = request_token(request, credentials)
    if token is None:
        raise _unauthorized()
    return user_from_token(db, token)
