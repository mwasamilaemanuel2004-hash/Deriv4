"""Rotate `TOKEN_ENCRYPTION_KEY` without losing a stored secret.

Two columns hold ciphertext: `venue_connections.encrypted_credentials` and
`trading_accounts.encrypted_token`. Rotating the key means re-encrypting both, in one transaction, after
proving every row can be read with the old key. If any row cannot be decrypted, nothing is written — a
rotation that silently skipped rows would leave secrets that no later process can open.

This is deliberately a CLI, not an HTTP route: the old and new keys must never travel over the API.

    DERIV4_KEY_OLD=... DERIV4_KEY_NEW=... python -m app.key_rotation            # dry run
    DERIV4_KEY_OLD=... DERIV4_KEY_NEW=... python -m app.key_rotation --apply    # commit

Then set `TOKEN_ENCRYPTION_KEY` to the new key and restart. Until the restart the running process still
decrypts with the old key, so run this during a quiet window.
"""

import argparse
import os
import sys
from dataclasses import dataclass, field

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import TradingAccount, VenueConnection


@dataclass
class RotationPlan:
    rows: list[tuple[str, int, str, str]] = field(default_factory=list)  # table, id, column, new ciphertext
    already_rotated: list[tuple[str, int]] = field(default_factory=list)
    unreadable: list[tuple[str, int, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.rows) + len(self.already_rotated)


def _fernet(key: str, label: str) -> Fernet:
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} is not a valid Fernet key.") from exc


def build_plan(db: Session, old_key: str, new_key: str) -> RotationPlan:
    """Decide what would change, and refuse to guess about anything unreadable."""
    if old_key == new_key:
        raise ValueError("The old and new keys are identical; nothing to rotate.")
    old = _fernet(old_key, "DERIV4_KEY_OLD")
    new = _fernet(new_key, "DERIV4_KEY_NEW")
    plan = RotationPlan()

    targets: list[tuple[str, object, int, str]] = []
    for connection in db.scalars(select(VenueConnection)):
        if connection.encrypted_credentials:
            targets.append(("venue_connections", connection, connection.id, "encrypted_credentials"))
    for account in db.scalars(select(TradingAccount)):
        if account.encrypted_token:
            targets.append(("trading_accounts", account, account.id, "encrypted_token"))

    for table, row, row_id, column in targets:
        ciphertext = getattr(row, column)
        try:
            plaintext = old.decrypt(ciphertext.encode())
        except InvalidToken:
            try:
                new.decrypt(ciphertext.encode())
            except InvalidToken:
                plan.unreadable.append((table, row_id, "neither key opens this row"))
                continue
            # A previous run committed this row before stopping; re-encrypting it again is unnecessary.
            plan.already_rotated.append((table, row_id))
            continue
        plan.rows.append((table, row_id, column, new.encrypt(plaintext).decode()))

    return plan


def rotate(db: Session, old_key: str, new_key: str, *, apply: bool = False) -> dict:
    plan = build_plan(db, old_key, new_key)
    summary = {
        "planned": len(plan.rows),
        "already_rotated": len(plan.already_rotated),
        "unreadable": [{"table": t, "id": i, "reason": r} for t, i, r in plan.unreadable],
        "applied": False,
        "total_rows": plan.total,
    }
    if plan.unreadable:
        db.rollback()
        return summary
    if not apply:
        db.rollback()
        return summary

    by_table = {"venue_connections": VenueConnection, "trading_accounts": TradingAccount}
    for table, row_id, column, ciphertext in plan.rows:
        row = db.get(by_table[table], row_id)
        if row is None:  # deleted between planning and writing
            continue
        setattr(row, column, ciphertext)
    db.commit()
    summary["applied"] = True
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Re-encrypt stored secrets under a new key.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="commit the rotation; without it the run only reports what would change",
    )
    args = parser.parse_args(argv)

    old_key = os.environ.get("DERIV4_KEY_OLD", "").strip()
    new_key = os.environ.get("DERIV4_KEY_NEW", "").strip()
    if not old_key or not new_key:
        print("Set DERIV4_KEY_OLD and DERIV4_KEY_NEW.", file=sys.stderr)
        return 2

    with SessionLocal() as db:
        try:
            summary = rotate(db, old_key, new_key, apply=args.apply)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    print(
        f"rows to rotate: {summary['planned']}, already rotated: {summary['already_rotated']}, "
        f"unreadable: {len(summary['unreadable'])}"
    )
    for item in summary["unreadable"]:
        print(f"  {item['table']}#{item['id']}: {item['reason']}", file=sys.stderr)
    if summary["unreadable"]:
        print("Nothing was written. Fix or remove the unreadable rows, then run again.", file=sys.stderr)
        return 1
    if args.apply:
        print("Committed. Set TOKEN_ENCRYPTION_KEY to the new key and restart the API.")
    else:
        print("Dry run: nothing written. Re-run with --apply to commit.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
