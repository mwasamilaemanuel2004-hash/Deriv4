"""Binance spot adapter behind the one gateway. Same contract, same honesty about states."""

from __future__ import annotations

from typing import Any

from app import binance
from app.venue_http import SubmissionState, VenueHttpError


class BinanceAdapter:
    """Binance spot orders for one environment. Testnet and production never mix."""

    name = "binance"

    def __init__(self, mode: str = "demo") -> None:
        if mode not in {"demo", "live"}:
            raise ValueError(f"mode must be demo or live, not {mode!r}")
        self.mode = mode
        self._symbols: dict[str, str] = {}

    def submit(self, order: dict[str, Any]) -> dict[str, Any]:
        client_order_id = str(order.get("client_order_id") or "")
        try:
            placed = binance.place_order(
                symbol=str(order["symbol"]),
                side=str(order["side"]),
                quantity=str(order["quantity"]),
                mode=self.mode,
                client_order_id=client_order_id or None,
            )
            if client_order_id:
                self._symbols[client_order_id] = str(order["symbol"]).upper()
            return placed
        except binance.BinanceTransportError as exc:
            raise VenueHttpError(str(exc), submission_state=exc.submission_state) from exc
        except binance.BinanceError as exc:
            state = SubmissionState.NOT_SENT if "Set BINANCE" in str(exc) else SubmissionState.REJECTED
            raise VenueHttpError(str(exc), submission_state=state) from exc

    def get_order(self, client_order_id: str) -> dict[str, Any] | None:
        # Binance needs the symbol to look an order up; the gateway only has the id, so the
        # adapter remembers what it submitted. A restart loses the map, and the caller must
        # reconcile by symbol instead of concluding the order never existed.
        symbol = self._symbols.get(client_order_id)
        if symbol is None:
            raise VenueHttpError(
                f"symbol unknown for {client_order_id!r}; cannot ask Binance",
                submission_state=SubmissionState.SUBMISSION_UNKNOWN,
            )
        try:
            return binance.order_by_client_id(symbol, client_order_id, mode=self.mode)
        except binance.BinanceTransportError as exc:
            raise VenueHttpError(str(exc), submission_state=exc.submission_state) from exc
        except binance.BinanceError as exc:
            raise VenueHttpError(str(exc), submission_state=SubmissionState.SUBMISSION_UNKNOWN) from exc


__all__ = ["BinanceAdapter"]
