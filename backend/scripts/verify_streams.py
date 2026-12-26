"""Read-only stream reachability check. It never opens a position and never claims a tick.

TCP reachability is not market data. A host that answers on 443 is reported as reachable and
still UNVERIFIED, because no message was parsed. That distinction is the whole point of the
script: it must be impossible to read a green line here and believe a feed is live.
"""

from __future__ import annotations

import json
import socket
import sys
from datetime import UTC, datetime
from pathlib import Path

ENDPOINTS = {
    "binance": ("stream.binance.com", 9443),
    "okx": ("ws.okx.com", 8443),
    "bybit": ("stream.bybit.com", 443),
    "coinbase": ("ws-feed.exchange.coinbase.com", 443),
    "deriv": ("ws.derivws.com", 443),
}
BLOCKED = {
    "mt5": "no public streaming API; needs a terminal and credentials",
    "oanda": "needs an account token",
    "fxcm": "needs FXCM credentials",
    "exness": "traded through MT5; same blocker",
    "ibkr": "needs TWS or IB Gateway",
    "dse": "licensed exchange data, no public stream",
}


def probe(host: str, port: int, timeout: float = 5.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "tcp reachable"
    except OSError as error:
        return False, type(error).__name__


LIVE = {
    "binance": ("wss://data-stream.binance.vision/ws", ("BTCUSDT",)),
    "okx": ("wss://ws.okx.com:8443/ws/v5/public", ("BTC-USDT", "ETH-USDT", "SOL-USDT")),
    "bybit": ("wss://stream.bybit.com/v5/public/spot", ("BTCUSDT", "ETHUSDT", "SOLUSDT")),
    "coinbase": ("wss://ws-feed.exchange.coinbase.com", ("BTC-USD", "ETH-USD", "SOL-USD")),
    "deriv": ("wss://ws.derivws.com/websockets/v3?app_id=1089", ("R_100",)),
}


def live_check(provider: str, timeout: float = 20.0) -> dict[str, object]:
    """Connect, subscribe, parse one real message, close. Read-only, no credentials, no orders."""
    import asyncio
    import json as _json

    import websockets

    from app.marketdata.streams.providers import adapter_for

    url, symbols = LIVE[provider]
    adapter = adapter_for(provider)

    async def run() -> dict[str, object]:
        async with websockets.connect(url, open_timeout=timeout) as socket:
            subscription = adapter.subscription(symbols)  # type: ignore[attr-defined]
            await socket.send(subscription if isinstance(subscription, str) else _json.dumps(subscription))
            for _ in range(40):
                raw = await asyncio.wait_for(socket.recv(), timeout=timeout)
                ticks = adapter.parse(raw)  # type: ignore[attr-defined]
                if ticks:
                    tick = ticks[0]
                    return {
                        "provider": provider,
                        "status": "verified",
                        "symbol": tick.symbol,
                        "price": str(tick.price),
                        "at": tick.at.isoformat(),
                    }
        return {"provider": provider, "status": "no_tick", "detail": "no trade in 40 messages"}

    try:
        return asyncio.run(run())
    except Exception as error:  # noqa: BLE001 - report, never pretend
        return {"provider": provider, "status": "failed", "detail": f"{type(error).__name__}: {error}"}


def main() -> int:
    rows: list[dict[str, object]] = []
    for provider, (host, port) in ENDPOINTS.items():
        ok, detail = probe(host, port)
        rows.append(
            {
                "provider": provider,
                "host": f"{host}:{port}",
                "tcp_reachable": ok,
                "detail": detail,
                "status": "unverified_no_tick" if ok else "disconnected",
                "note": "reachability is not data; no message was parsed",
            }
        )
    for provider, reason in BLOCKED.items():
        rows.append(
            {
                "provider": provider,
                "tcp_reachable": False,
                "detail": reason,
                "status": "unavailable",
                "note": "declared, not attempted",
            }
        )

    live_rows: list[dict[str, object]] = []
    if "--live" in sys.argv:
        for provider in LIVE:
            live_rows.append(live_check(provider))
        for row in live_rows:
            print(
                f"{row['provider']:<16} live {row['status']:<10} "
                f"{row.get('symbol', '')} {row.get('price', '')} {row.get('detail', '')}"
            )
    verified = sum(1 for row in live_rows if row.get("status") == "verified")
    report = {
        "checked_at": datetime.now(UTC).isoformat(),
        "rows": rows,
        "live": live_rows,
        "verified_streams": verified,
        "claim": "only a parsed live message counts as verified",
    }
    Path("/tmp/stream_report.json").write_text(json.dumps(report, indent=2))
    for row in rows:
        print(f"{row['provider']:<16} {row['status']:<20} {row['detail']}")
    print(f"\nverified streams: {report['verified_streams']}  ->  /tmp/stream_report.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
