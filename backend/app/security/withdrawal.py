"""The one absolute prohibition: no withdrawal, through any channel, ever.

Trading, reading balances and permitted deposits are separate capabilities. Moving money *out* is not a capability
this platform has, so there is nothing to grant, toggle or forget to revoke. The check is server-side and is meant to be
called at every boundary that could reach a provider: REST handlers, agent operations, MCP tool dispatch and the venue
client itself.
"""

from __future__ import annotations

from typing import NoReturn

#: The permission name exists only so an attempt can be refused by name instead of silently ignored.
WITHDRAWAL_PERMISSION = "account.withdraw"

#: Words that mean money is leaving an account the platform does not own.
_WITHDRAWAL_WORDS: tuple[str, ...] = (
    "withdraw",
    "payout",
    "cashout",
    "cash_out",
    "transfer_out",
    "send_funds",
    "send_money",
    "remit",
    "disburse",
    "settle_out",
)

#: Read-only or money-*in* operations that share vocabulary with the list above and must not be blocked.
_ALLOWED_WORDS: tuple[str, ...] = (
    "withdrawal_history",
    "withdrawal_address",
    "deposit",
    "funding_history",
    "read_balance",
)


class WithdrawalDenied(RuntimeError):
    """Raised on any attempt to move funds out of an account. The message names the operation, never a secret."""

    def __init__(self, subject: str) -> None:
        super().__init__(f"withdrawal is permanently denied on this platform: {subject}")
        self.subject = subject


def is_withdrawal(subject: str) -> bool:
    """True when a tool name, operation or endpoint path asks to move money out."""
    lowered = subject.lower()
    if any(word in lowered for word in _ALLOWED_WORDS):
        return False
    return any(word in lowered for word in _WITHDRAWAL_WORDS)


def deny(subject: str) -> NoReturn:
    raise WithdrawalDenied(subject)


def guard(subject: str) -> None:
    """Refuse a withdrawal-flavoured subject. Called at every boundary that could reach a provider."""
    if is_withdrawal(subject):
        deny(subject)


def guard_tool(name: str, description: str = "") -> None:
    """Guard MCP and agent tool dispatch: the name and its description both count."""
    guard(name)
    if description:
        guard(description)


def withdrawal_allowed() -> bool:
    """Always False. Kept so callers can assert the invariant instead of hardcoding a literal."""
    return False
