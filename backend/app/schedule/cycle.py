"""Where the week is: trading, shutdown, rest, restart.

The phase is derived from the clock and the policy every time it is asked for.
Nothing is cached, so a clock correction cannot leave the system believing it
is in a phase it is not.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from app.schedule.policy import WeeklyPolicy


class Phase(StrEnum):
    TRADING = "trading"
    #: The shutdown moment has passed and the plan has not been completed.
    SHUTDOWN = "shutdown"
    REST = "rest"
    RESTART = "restart"


@dataclass(frozen=True)
class CyclePosition:
    phase: Phase
    local_time: str
    next_phase: Phase
    next_transition: str
    seconds_until_transition: int
    policy_version: int


def _local(now: datetime, policy: WeeklyPolicy) -> datetime:
    zone = ZoneInfo(policy.timezone)
    return now.astimezone(zone) if now.tzinfo else now.replace(tzinfo=zone)


def _moment(day: datetime, clock: time) -> datetime:
    return day.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)


def _week_anchor(day: datetime, weekday: int) -> datetime:
    """The date of ``weekday`` in the week that starts on the policy's Monday."""

    monday = day - timedelta(days=day.weekday())
    return monday + timedelta(days=weekday)


def phase_at(now: datetime, policy: WeeklyPolicy) -> CyclePosition:
    local = _local(now, policy)
    shutdown = _moment(_week_anchor(local, policy.shutdown_weekday), policy.shutdown_time)
    restart = _moment(_week_anchor(local, policy.restart_weekday), policy.restart_time)
    if restart < shutdown:  # a restart that lands before the shutdown belongs to next week
        restart = _moment(
            _week_anchor(local + timedelta(days=7), policy.restart_weekday), policy.restart_time
        )

    if local < shutdown:
        phase, next_phase, target = Phase.TRADING, Phase.SHUTDOWN, shutdown
    elif local < restart:
        phase, next_phase, target = Phase.REST, Phase.RESTART, restart
    else:
        following = _moment(
            _week_anchor(local + timedelta(days=7), policy.shutdown_weekday), policy.shutdown_time
        )
        phase, next_phase, target = Phase.TRADING, Phase.SHUTDOWN, following

    return CyclePosition(
        phase=phase,
        local_time=local.isoformat(),
        next_phase=next_phase,
        next_transition=target.isoformat(),
        seconds_until_transition=int((target - local).total_seconds()),
        policy_version=policy.version,
    )


def is_short_term_entry_allowed(now: datetime, policy: WeeklyPolicy) -> bool:
    """New short-term entries are refused from the shutdown until the restart."""

    return phase_at(now, policy).phase is Phase.TRADING
