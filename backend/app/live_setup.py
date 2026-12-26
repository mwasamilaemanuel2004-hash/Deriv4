"""Live-trading readiness: what still stands between the desk and a real-money order.

The agent gates decide per trade. This module answers the earlier question — is the deployment and the
user's own configuration set up well enough for live execution to be possible at all? It never places
anything and never loosens a gate; it only reports what an operator would otherwise discover by reading
five files.
"""

from dataclasses import dataclass
from decimal import Decimal

from app.config import settings
from app.store import store

PASS = "pass"
WARN = "warn"
BLOCK = "block"


@dataclass(frozen=True)
class Check:
    id: str
    label: str
    status: str
    detail: str


@dataclass(frozen=True)
class Readiness:
    ready: bool
    checks: list[Check]


def activation_checks(
    *,
    account_type: str | None,
    live_execution_enabled: bool,
    daily_profit_target: Decimal | None,
    daily_loss_limit: Decimal | None,
    stored_ticks: int,
    stored_symbols: int,
) -> list[Check]:
    checks: list[Check] = []

    if account_type is None:
        checks.append(
            Check("account", "Live account connected", BLOCK, "Connect a Deriv account and activate it.")
        )
    elif account_type != "live":
        checks.append(
            Check(
                "account",
                "Live account connected",
                BLOCK,
                "The active account is a demo account. Add a live Deriv token to trade real funds.",
            )
        )
    else:
        checks.append(
            Check("account", "Live account connected", PASS, "The active account is a live Deriv account.")
        )

    checks.append(
        Check(
            "live_toggle",
            "Live execution enabled for this user",
            PASS if live_execution_enabled else BLOCK,
            "Live agent execution is enabled; every cycle still needs explicit confirmation."
            if live_execution_enabled
            else "Turn on live execution in agent settings. It stays opt-in per user and can be switched off.",
        )
    )

    goals = daily_profit_target is not None and daily_loss_limit is not None
    checks.append(
        Check(
            "goals",
            "Daily target and loss stop configured",
            PASS if goals else BLOCK,
            f"Target {daily_profit_target}, loss stop {daily_loss_limit}."
            if goals
            else "Both a daily profit target and a daily loss limit are required before live execution.",
        )
    )

    if stored_ticks == 0:
        checks.append(
            Check(
                "history",
                "Tick history for the quant gate",
                WARN,
                "No ticks stored yet. Run a scan first; the quant gate needs 100 ticks before any entry.",
            )
        )
    elif stored_ticks < 100:
        checks.append(
            Check(
                "history",
                "Tick history for the quant gate",
                WARN,
                f"{stored_ticks} ticks stored across {stored_symbols} symbols; the quant gate needs 100.",
            )
        )
    else:
        checks.append(
            Check(
                "history",
                "Tick history for the quant gate",
                PASS,
                f"{stored_ticks} ticks stored across {stored_symbols} symbols.",
            )
        )

    return checks


def environment_checks() -> list[Check]:
    checks: list[Check] = []

    checks.append(
        Check(
            "halt",
            "Operator kill switch released",
            BLOCK if settings.execution_halted else PASS,
            "EXECUTION_HALT is set: every order returns 503." if settings.execution_halted
            else "EXECUTION_HALT is not set, so orders may proceed.",
        )
    )

    checks.append(
        Check(
            "tls",
            "Secure cookies (HTTPS deployment)",
            PASS if settings.cookie_secure else WARN,
            "Session cookies are marked Secure; serve the app over HTTPS."
            if settings.cookie_secure
            else "COOKIE_SECURE is false. Set it to true once Deriv4 is served over HTTPS.",
        )
    )

    checks.append(
        Check(
            "store",
            "Shared state store",
            PASS if store.backend == "redis" else WARN,
            f"Rate limits and market cache run on {store.backend}; Redis keeps several API workers consistent."
            if store.backend != "redis"
            else "Rate limits, market cache and the breaker are shared through Redis.",
        )
    )

    checks.append(
        Check(
            "caps",
            "Stake and order caps",
            PASS
            if settings.max_trade_stake >= settings.min_trade_stake and settings.max_orders_per_hour > 0
            else BLOCK,
            f"Stake {settings.min_trade_stake}-{settings.max_trade_stake}, "
            f"{settings.max_orders_per_hour} orders per hour, crypto minimum "
            f"{settings.min_crypto_trade_stake}.",
        )
    )

    checks.append(
        Check(
            "deriv_app",
            "Deriv application id",
            PASS if settings.deriv_app_id else BLOCK,
            f"Talking to Deriv as app id {settings.deriv_app_id}. Create the API token with this app id.",
        )
    )

    checks.append(
        Check(
            "encryption",
            "Deriv tokens encrypted at rest",
            PASS if settings.token_encryption_key else BLOCK,
            "TOKEN_ENCRYPTION_KEY is loaded; back it up, losing it orphans every stored token.",
        )
    )

    return checks


def build_readiness(
    *,
    account_type: str | None,
    live_execution_enabled: bool,
    daily_profit_target: Decimal | None,
    daily_loss_limit: Decimal | None,
    stored_ticks: int,
    stored_symbols: int,
) -> Readiness:
    checks = environment_checks() + activation_checks(
        account_type=account_type,
        live_execution_enabled=live_execution_enabled,
        daily_profit_target=daily_profit_target,
        daily_loss_limit=daily_loss_limit,
        stored_ticks=stored_ticks,
        stored_symbols=stored_symbols,
    )
    return Readiness(ready=not any(check.status == BLOCK for check in checks), checks=checks)
