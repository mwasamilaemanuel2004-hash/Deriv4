"""Test bootstrap: environment variables and a session-wide fake Deriv server.

The fake server is started before the app package is imported so that
`DERIV_WS_URL` points at it for every test.
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cryptography.fernet import Fernet  # noqa: E402
from fake_deriv import FakeDerivServer  # noqa: E402

_SERVER = FakeDerivServer()
DERIV_WS_URL = _SERVER.start()

_TMP_DB = Path(tempfile.mkdtemp(prefix="deriv4-tests-")) / "deriv4.db"

os.environ.update(
    {
        "DATABASE_URL": f"sqlite+pysqlite:///{_TMP_DB}?check_same_thread=false",
        "JWT_SECRET": "test-jwt-secret-value-that-is-long-enough-0123456789",
        "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "DERIV_APP_ID": "1089",
        "DERIV_WS_URL": DERIV_WS_URL,
        "DERIV_REQUEST_TIMEOUT": "5",
        "MIN_TRADE_STAKE": "0.35",
        "MIN_CRYPTO_TRADE_STAKE": "5",
        "MAX_TRADE_STAKE": "100",
        "MARKETS_CACHE_SECONDS": "0",
    }
)


@pytest.fixture()
def venue_settings():
    """Mutate settings for one test and restore every field afterwards."""
    from app.config import settings

    saved = settings.model_copy(deep=True)
    yield settings
    for field, value in saved.model_dump().items():
        setattr(settings, field, value)


def pytest_sessionfinish(session: object, exitstatus: object) -> None:
    _SERVER.stop()
    _TMP_DB.unlink(missing_ok=True)


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def account(client):
    import uuid

    email = f"agent-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "Sup3rSecret!pass"},
    )
    assert response.status_code == 201
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    return {"email": email, "headers": headers}


@pytest.fixture(autouse=True)
def reset_shared_state(client):
    from app.store import store

    store.reset()
    client.cookies.clear()
    yield
    store.reset()
    client.cookies.clear()
