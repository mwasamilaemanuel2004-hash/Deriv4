"""BT's backend surface: status, and a brief on candles the caller actually has.

There is no "live BT feed" here and the status endpoint says so. The brief endpoint
analyses the candles it is given, stamps them with the provider and retrieval time the
caller supplies, and refuses when that provenance is stale, missing or synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.intelligence.bt import engine
from app.intelligence.bt.contracts import BTRefusal
from app.models import User
from app.research.series import Candle, CandleSeries, SeriesError
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/bt", tags=["bt"])

Reader = Annotated[User, Depends(require_permission("intelligence.read"))]


class CandleIn(BaseModel):
    start: float
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(default=0.0, ge=0)


class BriefIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=48)
    division: str = Field(default="deriv", max_length=16)
    timeframe: str = Field(pattern="^(1m|3m|5m|15m|30m|1h|4h|1d)$")
    interval_seconds: float = Field(gt=0)
    provider: str = Field(min_length=1, max_length=32)
    retrieved_at: datetime
    candles: list[CandleIn] = Field(min_length=1, max_length=5000)


@router.get("/status")
def bt_status(user: Reader) -> dict[str, object]:
    """What BT can do today, stated without embellishment."""
    return {
        "specialist": "BT",
        "engine": "app/intelligence/bt",
        "state": "TESTED",
        "live_feed": False,
        "note": (
            "BT analyses candles the caller supplies, with the provenance the caller "
            "supplies. No market feed is wired into BT yet, so no brief is produced "
            "without an explicit series and retrieval time."
        ),
        "policy": engine.policy(),
        "inputs": {
            "required": ["symbol", "timeframe", "interval_seconds", "provider", "retrieved_at", "candles"],
            "not_supplied_today": ["order book", "funding", "open interest", "news"],
        },
    }


@router.post("/brief")
def bt_brief(user: Reader, body: BriefIn) -> dict[str, object]:
    """Produce a brief, or refuse with a machine-readable reason."""
    try:
        series = CandleSeries(
            symbol=body.symbol,
            division=body.division,
            source=body.provider,
            timeframe=body.timeframe,
            interval_seconds=body.interval_seconds,
            candles=tuple(
                Candle(
                    start=candle.start,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                )
                for candle in body.candles
            ),
        )
    except SeriesError as exc:
        raise HTTPException(status_code=422, detail={"code": "series_invalid", "reason": str(exc)}) from exc

    retrieved = body.retrieved_at
    if retrieved.tzinfo is None:
        retrieved = retrieved.replace(tzinfo=UTC)
    snapshot = engine.Snapshot(series=series, retrieved_at=retrieved, provider=body.provider)
    try:
        report = engine.brief(snapshot)
    except BTRefusal as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code.value, "reason": exc.reason}) from exc
    return report.as_dict()
