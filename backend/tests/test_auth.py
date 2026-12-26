"""Auth: cookie sessions, CSRF double submit, refresh and revocation."""

import uuid

from app.config import settings
from app.security import CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE, SESSION_COOKIE, create_access_token


def _account(client):
    email = f"auth-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post("/api/auth/register", json={"email": email, "password": "Sup3rSecret!pass"})
    assert response.status_code == 201
    return email, response


def test_login_sets_httponly_cookies_and_cookie_auth_works(client):
    _, registered = _account(client)
    client.cookies.clear()

    login = client.post(
        "/api/auth/login",
        json={"email": registered.json()["user"]["email"], "password": "Sup3rSecret!pass"},
    )
    assert login.status_code == 200
    raw = login.headers.get_list("set-cookie")
    session_cookie = next(header for header in raw if header.startswith(SESSION_COOKIE))
    assert "HttpOnly" in session_cookie
    assert "SameSite=lax" in session_cookie
    assert any(header.startswith(REFRESH_COOKIE) for header in raw)
    assert any(header.startswith(CSRF_COOKIE) for header in raw)

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == registered.json()["user"]["email"]


def test_cookie_writes_need_the_csrf_header(client):
    _account(client)

    blocked = client.put("/api/agents/settings", json={"daily_profit_target": "10", "daily_loss_limit": "5"})
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "Missing or invalid CSRF token."

    wrong = client.put(
        "/api/agents/settings",
        json={"daily_profit_target": "10", "daily_loss_limit": "5"},
        headers={CSRF_HEADER: "not-the-cookie"},
    )
    assert wrong.status_code == 403

    csrf = client.cookies.get(CSRF_COOKIE)
    allowed = client.put(
        "/api/agents/settings",
        json={"daily_profit_target": "10", "daily_loss_limit": "5"},
        headers={CSRF_HEADER: csrf},
    )
    assert allowed.status_code == 200

    reads = client.get("/api/trades")
    assert reads.status_code == 200


def test_bearer_clients_skip_the_csrf_requirement(client):
    _, registered = _account(client)
    client.cookies.clear()

    headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    response = client.put(
        "/api/agents/settings",
        json={"daily_profit_target": "10", "daily_loss_limit": "5"},
        headers=headers,
    )
    assert response.status_code == 200


def test_refresh_issues_a_new_session_without_an_access_token(client):
    _, registered = _account(client)
    client.cookies.delete(SESSION_COOKIE)
    csrf = client.cookies.get(CSRF_COOKIE)

    refreshed = client.post("/api/auth/refresh", headers={CSRF_HEADER: csrf})
    assert refreshed.status_code == 200
    assert refreshed.json()["expires_in"] == settings.jwt_expire_minutes * 60
    assert client.get("/api/auth/me").status_code == 200


def test_refresh_rejects_an_access_token_in_the_refresh_slot(client):
    _, registered = _account(client)
    client.cookies.delete(SESSION_COOKIE)
    client.cookies.delete(REFRESH_COOKIE)
    csrf = client.cookies.get(CSRF_COOKIE)

    response = client.post(
        "/api/auth/refresh",
        json={"refresh_token": registered.json()["access_token"]},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 401


def test_logout_revokes_every_outstanding_token(client):
    _, registered = _account(client)
    token = registered.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/auth/me", headers=headers).status_code == 200

    csrf = client.cookies.get(CSRF_COOKIE)
    logout = client.post("/api/auth/logout", headers={CSRF_HEADER: csrf})
    assert logout.status_code == 204
    assert client.cookies.get(SESSION_COOKIE) in (None, "")

    revoked = client.get("/api/auth/me", headers=headers)
    assert revoked.status_code == 401
    assert "revoked" in revoked.json()["detail"].lower()

    again = client.post(
        "/api/auth/login",
        json={"email": registered.json()["user"]["email"], "password": "Sup3rSecret!pass"},
    )
    assert again.status_code == 200
    fresh = {"Authorization": f"Bearer {again.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200


def test_tokens_issued_before_a_revocation_bump_are_rejected(client):
    from app.database import SessionLocal
    from app.models import User

    email, _ = _account(client)
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one()
        stale = create_access_token(user.id, user.token_version)
        user.token_version += 1
        db.commit()

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {stale}"})
    assert response.status_code == 401
