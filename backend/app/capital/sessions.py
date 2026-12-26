"""Trading session windows.

Each market has hours when its own participants are active and the spread is
usually tightest. The windows below are expressed in UTC and are a planning
aid, not a promise about liquidity: a broker's actual hours, holidays and
daylight-saving shifts still decide what is tradeable.

The East Africa Time window is what the operator sees; UTC is what the code
compares against.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, timezone
from enum import StrEnum

from app.enums import MarketDivision

EAT = timezone(timedelta(hours=3), name="EAT")


class SessionState(StrEnum):
    OPEN = "open"
    PREFERRED = "preferred"
    OFF_HOURS = "off_hours"
    CLOSED = "closed"
    ALWAYS_OPEN = "always_open"


@dataclass(frozen=True)
class SessionWindow:
    """One UTC window on one weekday set. ``end`` may wrap past midnight."""

    start: time
    end: time
    weekdays: frozenset[int]  # 0 = Monday


@dataclass(frozen=True)
class MarketSessions:
    division: MarketDivision
    label: str
    #: Hours the venue itself trades. Empty means round the clock.
    open_windows: tuple[SessionWindow, ...]
    #: Hours when the market's own participants are most active.
    preferred_windows: tuple[SessionWindow, ...]
    note: str


_MON_FRI = frozenset({0, 1, 2, 3, 4})
_EVERY_DAY = frozenset({0, 1, 2, 3, 4, 5, 6})

#: Windows are UTC. 15:00–19:00 UTC is 18:00–22:00 EAT (London/New York overlap).
MARKETS: tuple[MarketSessions, ...] = (
    MarketSessions(
        division=MarketDivision.FOREX,
        label="Forex majors",
        open_windows=(SessionWindow(time(21), time(21), _MON_FRI),),
        preferred_windows=(SessionWindow(time(7), time(16), _MON_FRI),),
        note=(
            "Round-the-clock from Sunday 21:00 UTC to Friday 21:00 UTC; the London/New York "
            "overlap (12:00–16:00 UTC) carries the deepest liquidity."
        ),
    ),
    MarketSessions(
        division=MarketDivision.METALS,
        label="Metals (gold, silver)",
        open_windows=(SessionWindow(time(23), time(22), _MON_FRI),),
        preferred_windows=(SessionWindow(time(12), time(17), _MON_FRI),),
        note="Tracks the dollar and New York hours; thin liquidity outside them widens the spread.",
    ),
    MarketSessions(
        division=MarketDivision.INDICES,
        label="Indices",
        open_windows=(SessionWindow(time(13, 30), time(20), _MON_FRI),),
        preferred_windows=(SessionWindow(time(13, 30), time(15, 30), _MON_FRI),),
        note="Cash-session hours; the first hour after the open is the most active and the most erratic.",
    ),
    MarketSessions(
        division=MarketDivision.STOCKS,
        label="US stocks",
        open_windows=(SessionWindow(time(14, 30), time(21), _MON_FRI),),
        preferred_windows=(SessionWindow(time(14, 30), time(16, 30), _MON_FRI),),
        note="Regular US session only; pre-market and after-hours spreads are not comparable.",
    ),
    MarketSessions(
        division=MarketDivision.CRYPTO,
        label="Crypto",
        open_windows=(),
        preferred_windows=(
            SessionWindow(time(12), time(16), _EVERY_DAY),
            SessionWindow(time(21), time(23), _EVERY_DAY),
        ),
        note="Always open. Volatility clusters around US hours; the weekend is not a quiet market.",
    ),
    MarketSessions(
        division=MarketDivision.COMMODITIES,
        label="Commodities (energy)",
        open_windows=(SessionWindow(time(13), time(19), _MON_FRI),),
        preferred_windows=(SessionWindow(time(13), time(17), _MON_FRI),),
        note="Follows the US session; inventory releases move it outside normal ranges.",
    ),
    MarketSessions(
        division=MarketDivision.DERIV,
        label="Deriv synthetics",
        open_windows=(),
        preferred_windows=(SessionWindow(time(7), time(16), _MON_FRI),),
        note=(
            "Synthetic indices run 24/7 and have no external session. The preferred window "
            "is a discipline rule for the operator, not a property of the instrument."
        ),
    ),
)


def _within(now: datetime, window: SessionWindow) -> bool:
    if now.weekday() not in window.weekdays:
        return False
    moment = now.timetz().replace(tzinfo=None)
    if window.start <= window.end:
        return window.start <= moment < window.end
    # Wraps midnight, e.g. 23:00 → 22:00 means "open except one hour".
    return moment >= window.start or moment < window.end


def state_for(market: MarketSessions, now: datetime) -> SessionState:
    if not market.open_windows:
        if any(_within(now, window) for window in market.preferred_windows):
            return SessionState.PREFERRED
        return SessionState.ALWAYS_OPEN
    if any(_within(now, window) for window in market.preferred_windows):
        return SessionState.PREFERRED
    if any(_within(now, window) for window in market.open_windows):
        return SessionState.OPEN
    return SessionState.CLOSED


def _local(window: SessionWindow) -> str:
    start = (datetime(2000, 1, 1, window.start.hour, window.start.minute) + timedelta(hours=3)).strftime(
        "%H:%M"
    )
    end = (datetime(2000, 1, 1, window.end.hour, window.end.minute) + timedelta(hours=3)).strftime("%H:%M")
    return f"{start}–{end} EAT"


def snapshot(now: datetime) -> list[dict[str, object]]:
    """Every market with its state at ``now`` and the window in EAT for display."""

    moment = now if now.tzinfo else now.replace(tzinfo=UTC)
    return [
        {
            "division": market.division.value,
            "label": market.label,
            "state": state_for(market, moment).value,
            "preferred_windows_utc": [
                f"{window.start.strftime('%H:%M')}–{window.end.strftime('%H:%M')}"
                for window in market.preferred_windows
            ],
            "preferred_windows_eat": [_local(window) for window in market.preferred_windows],
            "always_open": not market.open_windows,
            "note": market.note,
        }
        for market in MARKETS
    ]
