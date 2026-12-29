"""OANDA v20 client for both environments.

Practice and live are the same API on two different hosts with two different tokens, so every call takes
an explicit mode and reads the matching credentials.
"""

import asyncio
from decimal import Decimal

from app.config import settings
from app.creds import Creds
from app.venue_http import VenueHttpError, request_json


class OandaError(RuntimeError):
    pass


def _base(mode: str) -> str:
    url = settings.oanda_demo_url if mode == "demo" else settings.oanda_live_url
    return url.rstrip("/")


def _creds(mode: str, creds: Creds | None = None) -> tuple[str, str]:
    if creds is not None:
        if mode == "demo":
            return creds.get("oanda_account_id"), creds.get("oanda_api_token")
        return creds.get("oanda_live_account_id"), creds.get("oanda_live_api_token")
    if mode == "demo":
        return settings.oanda_account_id, settings.oanda_api_token
    return settings.oanda_live_account_id, settings.oanda_live_api_token


def _auth(mode: str, creds: Creds | None = None) -> dict[str, str]:
    account_id, token = _creds(mode, creds)
    if not token or not account_id:
        names = (
            "OANDA_ACCOUNT_ID/OANDA_API_TOKEN"
            if mode == "demo"
            else "OANDA_LIVE_ACCOUNT_ID/OANDA_LIVE_API_TOKEN"
        )
        raise OandaError(f"Set {names} for OANDA {mode} first.")
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _call(
    mode: str,
    method: str,
    path: str,
    payload: dict | None = None,
    creds: Creds | None = None,
) -> dict:
    account_id, _ = _creds(mode, creds)
    return request_json(
        method,
        f"{_base(mode)}{path.format(account=account_id)}",
        headers=_auth(mode, creds),
        payload=payload,
    )


async def account_summary(mode: str = "demo", creds: Creds | None = None) -> dict:
    payload = await asyncio.to_thread(_call, mode, "GET", "/v3/accounts/{account}/summary", None, creds)
    account = payload.get("account", {})
    return {
        "venue": "oanda",
        "mode": mode,
        "host": _base(mode),
        "account_id": account.get("id"),
        "currency": account.get("currency"),
        "balance": account.get("balance"),
        "nav": account.get("NAV"),
        "unrealized_pl": account.get("unrealizedPL"),
        "open_trade_count": account.get("openTradeCount"),
    }


async def pricing(instrument: str, mode: str = "demo", creds: Creds | None = None) -> dict:
    payload = await asyncio.to_thread(
        _call, mode, "GET", f"/v3/accounts/{{account}}/pricing?instruments={instrument}", None, creds
    )
    prices = payload.get("prices") or []
    if not prices:
        raise OandaError(f"OANDA returned no price for {instrument}.")
    price = prices[0]
    bids, asks = price.get("bids") or [], price.get("asks") or []
    return {
        "instrument": price.get("instrument", instrument),
        "bid": bids[0]["price"] if bids else None,
        "ask": asks[0]["price"] if asks else None,
        "closeout_bid": price.get("closeoutBid"),
        "closeout_ask": price.get("closeoutAsk"),
        "time": price.get("time"),
    }


async def notional(
    instrument: str, units: int, mode: str = "demo", creds: Creds | None = None
) -> Decimal:
    """Absolute position value in the account currency, using the mid price."""
    quote = await pricing(instrument, mode, creds)
    prices = [Decimal(quote["bid"]), Decimal(quote["ask"])] if quote["bid"] and quote["ask"] else []
    if not prices:
        raise OandaError(f"No usable price for {instrument}.")
    mid = sum(prices) / Decimal(2)
    return (abs(Decimal(units)) * mid).quantize(Decimal("0.01"))


async def place_market_order(
    instrument: str, units: int, mode: str = "demo", creds: Creds | None = None
) -> dict:
    """units > 0 is long, units < 0 is short; OANDA takes the sign as the direction."""
    if units == 0:
        raise OandaError("units must be a non-zero integer (positive long, negative short).")
    payload = await asyncio.to_thread(
        _call,
        mode,
        "POST",
        "/v3/accounts/{account}/orders",
        {
            "order": {
                "type": "MARKET",
                "instrument": instrument,
                "units": str(units),
                "timeInForce": "FOK",
                "positionFill": "DEFAULT",
            }
        },
        creds,
    )
    fill = payload.get("orderFillTransaction") or {}
    return {
        "venue": "oanda",
        "mode": mode,
        "instrument": instrument,
        "units": units,
        "order_id": fill.get("id"),
        "trade_opened": (fill.get("tradeOpened") or {}).get("tradeID"),
        "price": fill.get("price"),
        "reason": (payload.get("orderRejectTransaction") or {}).get("rejectReason"),
    }


async def open_trades(mode: str = "demo", creds: Creds | None = None) -> list[dict]:
    payload = await asyncio.to_thread(_call, mode, "GET", "/v3/accounts/{account}/openTrades", None, creds)
    return [
        {
            "trade_id": trade.get("id"),
            "instrument": trade.get("instrument"),
            "units": trade.get("currentUnits"),
            "price": trade.get("price"),
            "unrealized_pl": trade.get("unrealizedPL"),
        }
        for trade in payload.get("trades", [])
    ]


__all__ = [
    "OandaError",
    "VenueHttpError",
    "account_summary",
    "notional",
    "open_trades",
    "place_market_order",
    "pricing",
]
