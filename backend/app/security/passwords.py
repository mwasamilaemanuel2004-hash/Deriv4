"""Password hashing helpers.

Argon2id (via pwdlib) is the current default. The hash format is stored in the
database, so a future algorithm change can be rolled out without a schema
migration.
"""

from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError

password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return password_hash.verify(password, hashed)
    except (PwdlibError, ValueError, TypeError):
        return False
