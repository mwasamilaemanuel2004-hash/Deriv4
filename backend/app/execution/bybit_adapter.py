"""The first real venue adapter: Bybit v5, demo or live, behind the one gateway.

It implements exactly the two calls the gateway makes — ``submit`` and ``get_order`` — by delegating
to ``app.bybit``, so signing, endpoint selection and response validation live in one place. The
adapter's only real job is translating a venue error into an honest submission state, because that
is what decides whether the gateway may ever look at the order again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app import bybit
from app.venue_http import SubmissionState, VenueHttpError


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine from sync code, including when a loop is already running in this thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class BybitAdapter:
    """Bybit spot orders for one environment. Never mixes demo and live."""

    name = "bybit"

    def __init__(self, mode: str = "demo") -> None:
        if mode not in {"demo", "live"}:
            raise ValueError(f"mode must be demo or live, not {mode!r}")
        self.mode = mode

    def submit(self, order: dict[str, Any]) -> dict[str, Any]:
        try:
            return _run(
                bybit.place_order(
                    symbol=str(order["symbol"]),
                    side=str(order["side"]),
                    quantity=str(order["quantity"]),
                    mode=self.mode,
                    order_link_id=str(order.get("client_order_id") or "") or None,
                )
            )
        except bybit.BybitTransportError as exc:
            raise VenueHttpError(str(exc), submission_state=exc.submission_state) from exc
        except bybit.BybitError as exc:
            raise VenueHttpError(str(exc), submission_state=_state_for(exc)) from exc

    def get_order(self, client_order_id: str) -> dict[str, Any] | None:
        try:
            return _run(bybit.order_by_link_id(client_order_id, mode=self.mode))
        except bybit.BybitTransportError as exc:
            # "Could not ask" is not "not there": the gateway must stay uncertain, not conclude.
            raise VenueHttpError(str(exc), submission_state=exc.submission_state) from exc
        except bybit.BybitError as exc:
            raise VenueHttpError(str(exc), submission_state=SubmissionState.SUBMISSION_UNKNOWN) from exc


def _state_for(error: bybit.BybitError) -> SubmissionState:
    """A rejection means the venue answered and refused; missing keys mean nothing was sent."""
    if "Set BYBIT" in str(error):
        return SubmissionState.NOT_SENT
    if isinstance(error, bybit.BybitResponseError):
        # The venue answered, but we cannot say the order was not created.
        return SubmissionState.SUBMISSION_UNKNOWN
    return SubmissionState.REJECTED


__all__ = ["BybitAdapter"]
