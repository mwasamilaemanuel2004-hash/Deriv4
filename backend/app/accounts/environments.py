"""Environment separation and the live activation ladder.

Two things this module refuses to let happen by accident: a demo key reaching a production endpoint
(or the reverse), and live trading becoming enabled without the owner's gate and without every
read check having passed first. It computes a state; it never flips the gate itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Environment(StrEnum):
    DEMO = "DEMO"
    LIVE = "LIVE"
    PAPER = "PAPER"
    SANDBOX = "SANDBOX"
    UNAVAILABLE = "UNAVAILABLE"


class LiveActivation(StrEnum):
    LIVE_DISABLED = "LIVE_DISABLED"
    LIVE_CONFIGURED = "LIVE_CONFIGURED"
    LIVE_AUTHENTICATED = "LIVE_AUTHENTICATED"
    LIVE_READ_VERIFIED = "LIVE_READ_VERIFIED"
    LIVE_READY = "LIVE_READY"
    LIVE_ENABLED = "LIVE_ENABLED"
    LIVE_DEGRADED = "LIVE_DEGRADED"
    LIVE_BLOCKED = "LIVE_BLOCKED"


#: The order a live account has to climb; a state cannot be skipped, only reported.
LADDER: tuple[LiveActivation, ...] = (
    LiveActivation.LIVE_DISABLED,
    LiveActivation.LIVE_CONFIGURED,
    LiveActivation.LIVE_AUTHENTICATED,
    LiveActivation.LIVE_READ_VERIFIED,
    LiveActivation.LIVE_READY,
)


class EnvironmentMismatch(RuntimeError):
    """A credential or endpoint was offered to the wrong environment."""


@dataclass(frozen=True)
class EnvCredentials:
    environment: Environment
    base_url: str
    api_key: str

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.base_url)


def looks_like_demo(base_url: str) -> bool:
    host = base_url.lower()
    return any(marker in host for marker in ("demo", "testnet", "sandbox", "paper", "simulated"))


def resolve_credentials(
    environment: Environment, *, demo_url: str, demo_key: str, live_url: str, live_key: str
) -> EnvCredentials:
    """Pick one environment's pair and refuse a pair that does not belong to it.

    A demo key on a production host, or a live key on a demo host, is a configuration error that
    must fail loudly: it can spend real money or silently test nothing.
    """
    if environment is Environment.UNAVAILABLE:
        raise EnvironmentMismatch("provider declares no usable environment")
    if environment in {Environment.DEMO, Environment.PAPER, Environment.SANDBOX}:
        if not demo_url:
            raise EnvironmentMismatch(f"{environment.value} endpoint is not configured")
        if demo_url.rstrip("/") == live_url.rstrip("/"):
            raise EnvironmentMismatch("demo and live share one endpoint")
        return EnvCredentials(environment, demo_url, demo_key)
    if not live_url:
        raise EnvironmentMismatch("LIVE endpoint is not configured")
    if looks_like_demo(live_url):
        raise EnvironmentMismatch("the live endpoint looks like a demo host")
    if demo_key and live_key and demo_key == live_key:
        raise EnvironmentMismatch("the live and demo keys are identical")
    return EnvCredentials(Environment.LIVE, live_url, live_key)


def activation_state(
    *,
    configured: bool,
    authenticated: bool,
    read_verified: bool,
    ready: bool,
    owner_enabled: bool,
    degraded: bool = False,
    blocked_reason: str = "",
) -> tuple[LiveActivation, str]:
    """Report how far a live account has actually climbed, never further.

    ``owner_enabled`` is the only input that can produce LIVE_ENABLED, and it cannot do so unless
    the technical ladder reached LIVE_READY first.
    """
    if blocked_reason:
        return LiveActivation.LIVE_BLOCKED, blocked_reason
    if not configured:
        return LiveActivation.LIVE_DISABLED, "no live credentials saved"
    if not authenticated:
        return LiveActivation.LIVE_CONFIGURED, "credentials saved, authentication not verified"
    if not read_verified:
        return LiveActivation.LIVE_AUTHENTICATED, "authenticated, account read not verified"
    if degraded:
        return LiveActivation.LIVE_DEGRADED, "a check regressed after verification"
    if not ready:
        return LiveActivation.LIVE_READ_VERIFIED, "reads verified, readiness checks outstanding"
    if not owner_enabled:
        return LiveActivation.LIVE_READY, "every technical check passed; owner gate is closed"
    return LiveActivation.LIVE_ENABLED, "owner gate open"


def may_submit(activation: LiveActivation, environment: Environment) -> bool:
    """Whether an order for this account may be attempted. Demo needs no owner gate; live does."""
    if environment is Environment.LIVE:
        return activation is LiveActivation.LIVE_ENABLED
    return environment in {Environment.DEMO, Environment.PAPER, Environment.SANDBOX}


__all__ = [
    "EnvCredentials",
    "Environment",
    "EnvironmentMismatch",
    "LADDER",
    "LiveActivation",
    "activation_state",
    "looks_like_demo",
    "may_submit",
    "resolve_credentials",
]
