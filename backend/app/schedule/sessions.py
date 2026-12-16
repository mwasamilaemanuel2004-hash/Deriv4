"""Venue openness, delegated to the session windows.

Kept as a thin function so the shutdown plan does not import the capital
package's data structures directly and the two cannot drift.
"""

from __future__ import annotations

from datetime import datetime

from app.capital import sessions
from app.enums import MarketDivision


def market_is_open(division: MarketDivision, now: datetime) -> bool:
    market = next((item for item in sessions.MARKETS if item.division is division), None)
    if market is None:
        return False
    state = sessions.state_for(market, now)
    return state is not sessions.SessionState.CLOSED
