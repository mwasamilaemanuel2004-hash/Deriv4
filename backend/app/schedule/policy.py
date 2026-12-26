"""The weekly trading policy.

One place holds the schedule: when trading stops for the weekend, when it
resumes, and how positions are classified. Times are wall-clock in the policy
timezone (Africa/Dar_es_Salaam by default), because the operator's Friday 18:00
is a wall-clock fact, not a UTC offset.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from enum import StrEnum

#: Friday
FRIDAY = 4
#: Saturday
SATURDAY = 5


class Horizon(StrEnum):
    """How a position is classified by policy, never by its age."""

    SHORT_TERM = "short_term"
    LONG_TERM = "long_term"
    #: Default. An unclassified position is never closed automatically.
    UNCLASSIFIED = "unclassified"


@dataclass(frozen=True)
class WeeklyPolicy:
    timezone: str = "Africa/Dar_es_Salaam"
    shutdown_weekday: int = FRIDAY
    shutdown_time: time = time(18, 0)
    restart_weekday: int = SATURDAY
    restart_time: time = time(18, 0)
    close_short_term: bool = True
    preserve_long_term: bool = True
    version: int = 1
    notes: str = (
        "Short-term positions are closed at the weekly shutdown when the venue is open and "
        "the execution gate permits it. Long-term positions are preserved and reported. "
        "Unclassified positions are never closed automatically."
    )

    def as_dict(self) -> dict[str, object]:
        return {
            "timezone": self.timezone,
            "shutdown": f"{self.shutdown_weekday_name} {self.shutdown_time.strftime('%H:%M')}",
            "restart": f"{self.restart_weekday_name} {self.restart_time.strftime('%H:%M')}",
            "close_short_term": self.close_short_term,
            "preserve_long_term": self.preserve_long_term,
            "version": self.version,
            "notes": self.notes,
        }

    @property
    def shutdown_weekday_name(self) -> str:
        return ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[
            self.shutdown_weekday
        ]

    @property
    def restart_weekday_name(self) -> str:
        return ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[
            self.restart_weekday
        ]


DEFAULT_POLICY = WeeklyPolicy()
