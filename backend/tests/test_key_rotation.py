"""7.12 key rotation: re-encrypt every stored secret, refuse to write anything if one row is unreadable."""

import uuid

import pytest
from cryptography.fernet import Fernet, InvalidToken

from app.config import settings
from app.database import SessionLocal
from app.key_rotation import build_plan, rotate
from app.models import TradingAccount, User, VenueConnection
from tests.fake_venue import OKX_KEY, OKX_PASSPHRASE, OKX_SECRET
from tests.test_api import register


def okx_creds() -> dict:
    return {
        "okx_demo_api_key": OKX_KEY,
        "okx_demo_api_secret": OKX_SECRET,
        "okx_demo_passphrase": OKX_PASSPHRASE,
    }


def seed_rows(client) -> tuple[int, int]:
    """One connection (real ciphertext from the API) and one trading account (token ciphertext)."""
    account = register(client)
    created = client.post(
        "/api/connections",
        headers=account["headers"],
        json={
            "provider_id": "okx",
            "account_name": f"okx-{uuid.uuid4().hex[:6]}",
            "environment": "demo",
            "permission_mode": "READ_ONLY",
            "credentials": okx_creds(),
        },
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["id"]

    with SessionLocal() as db:
        user = db.query(User).filter(User.email == account["email"]).one()
        from app.security import encrypt_token

        row = TradingAccount(
            user_id=user.id,
            account_type="demo",
            login_id=f"CR{uuid.uuid4().hex[:8]}",
            currency="USD",
            encrypted_token=encrypt_token("deriv-token-value"),
        )
        db.add(row)
        db.commit()
        return connection_id, row.id


def test_dry_run_reports_the_work_and_writes_nothing(client):
    connection_id, account_id = seed_rows(client)
    old_key = settings.token_encryption_key
    new_key = Fernet.generate_key().decode()

    with SessionLocal() as db:
        before = db.get(VenueConnection, connection_id).encrypted_credentials
        summary = rotate(db, old_key, new_key, apply=False)
        after = db.get(VenueConnection, connection_id).encrypted_credentials

    assert summary["planned"] >= 2, "both ciphertext columns must be in the plan"
    assert summary["applied"] is False
    assert summary["unreadable"] == []
    assert after == before


def test_apply_re_encrypts_every_row_under_the_new_key(client):
    connection_id, account_id = seed_rows(client)
    old_key = settings.token_encryption_key
    new_key = Fernet.generate_key().decode()

    with SessionLocal() as db:
        plaintext_before = Fernet(old_key.encode()).decrypt(
            db.get(VenueConnection, connection_id).encrypted_credentials.encode()
        )
        token_before = Fernet(old_key.encode()).decrypt(
            db.get(TradingAccount, account_id).encrypted_token.encode()
        )
        summary = rotate(db, old_key, new_key, apply=True)

    assert summary["applied"] is True
    with SessionLocal() as db:
        connection_blob = db.get(VenueConnection, connection_id).encrypted_credentials
        token_blob = db.get(TradingAccount, account_id).encrypted_token

    new = Fernet(new_key.encode())
    assert new.decrypt(connection_blob.encode()) == plaintext_before
    assert new.decrypt(token_blob.encode()) == token_before
    with pytest.raises(InvalidToken):
        Fernet(old_key.encode()).decrypt(connection_blob.encode())

    # The test database is shared by the whole session, so put it back under the original key.
    with SessionLocal() as db:
        assert rotate(db, new_key, old_key, apply=True)["applied"] is True


def test_a_wrong_old_key_writes_nothing(client):
    connection_id, _ = seed_rows(client)
    new_key = Fernet.generate_key().decode()

    with SessionLocal() as db:
        before = db.get(VenueConnection, connection_id).encrypted_credentials
        summary = rotate(db, Fernet.generate_key().decode(), new_key, apply=True)
        after = db.get(VenueConnection, connection_id).encrypted_credentials

    assert summary["applied"] is False
    assert summary["unreadable"], "a key that opens nothing must be reported, not guessed around"
    assert after == before


def test_a_half_rotated_database_finishes_instead_of_failing(client):
    connection_id, account_id = seed_rows(client)
    old_key = settings.token_encryption_key
    new_key = Fernet.generate_key().decode()

    # Simulate a run that committed one row and then died.
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        plaintext = Fernet(old_key.encode()).decrypt(row.encrypted_credentials.encode())
        row.encrypted_credentials = Fernet(new_key.encode()).encrypt(plaintext).decode()
        db.commit()

        plan = build_plan(db, old_key, new_key)
        assert ("venue_connections", connection_id) in plan.already_rotated
        assert ("venue_connections", connection_id) not in {(t, i) for t, i, _, _ in plan.rows}
        summary = rotate(db, old_key, new_key, apply=True)

    assert summary["applied"] is True
    assert summary["unreadable"] == []
    with SessionLocal() as db:
        token_blob = db.get(TradingAccount, account_id).encrypted_token
        assert Fernet(new_key.encode()).decrypt(token_blob.encode()) == b"deriv-token-value"
        assert rotate(db, new_key, old_key, apply=True)["applied"] is True


def test_the_same_key_twice_is_refused(client):
    old_key = settings.token_encryption_key
    with SessionLocal() as db:
        with pytest.raises(ValueError):
            rotate(db, old_key, old_key, apply=True)


def test_an_invalid_key_is_refused_before_touching_anything(client):
    old_key = settings.token_encryption_key
    with SessionLocal() as db:
        with pytest.raises(ValueError):
            rotate(db, old_key, "not-a-fernet-key", apply=True)
