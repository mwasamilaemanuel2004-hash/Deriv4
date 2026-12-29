# MT5 bridge

MetaTrader 5 has no HTTP API: order routing needs a running terminal. This bridge is the smallest thing that
turns that terminal into the three signed endpoints Deriv4 expects, so the API container never has to speak
MT5.

| Endpoint | Body | Answer |
| --- | --- | --- |
| `POST /quote` | `{"symbol": "EURUSD"}` | `bid`, `ask`, `contract_size`, `digits` |
| `POST /account` | `{}` | `login`, `server`, `balance`, `equity`, `currency` |
| `POST /order` | `{"symbol","side","volume"}` | `ticket`, `price`, `volume` |

Every request must carry `X-Bridge-Signature: HMAC-SHA256(secret, raw_body)` where the secret is
`MT5_BRIDGE_SECRET`.

## Run it

On the Windows machine with the terminal installed and the account logged in once:

```bat
pip install -r requirements.txt
set BRIDGE_SECRET=<same value as MT5_BRIDGE_SECRET>
set MT5_LOGIN=12345678
set MT5_PASSWORD=<password>
set MT5_SERVER=Exness-Demo
set MT5_TERMINAL_PATH=C:\Program Files\MetaTrader 5\terminal64.exe
python bridge.py
```

Then point Deriv4 at it:

```
MT5_DEMO_BRIDGE_URL=http://<windows-host>:8787     # demo terminal
MT5_LIVE_BRIDGE_URL=http://<windows-host>:8788     # live terminal, run a second instance
MT5_BRIDGE_SECRET=<same secret>
VENUE_LIVE_ENABLED=...,mt5_exness                  # only when you mean it
```

Run one bridge per terminal (one demo, one live) on different ports. Reach the bridge over a private
network or an SSH tunnel — never expose it to the internet.

## Safety

- The bridge only accepts signed bodies and refuses anything else.
- `magic: 4404` marks every order Deriv4 sends, so the audit trail in MT5 matches `order_audit`.
- Deriv4 still applies the kill switch, stake caps and hourly cap before a request ever reaches the bridge.

## Endpoints

All are POST, all require `X-Bridge-Signature = HMAC-SHA256(secret, raw body)`.

| Action | Body | Answer |
| --- | --- | --- |
| `/health` | `{}` | `connected`, `trade_allowed`, login, server, balance, equity, free margin |
| `/account` | `{}` | login, server, balance, equity, currency |
| `/quote` | `{"symbol": "EURUSD"}` | bid, ask, contract size, digits |
| `/positions` | `{}` | open positions with ticket, volume, prices, profit |
| `/history` | `{"days": 7}` | closed deals with ticket, order, position id, profit, commission |
| `/order` | `{"symbol", "side", "volume"}` | ticket, price, volume, or the retcode that refused it |

`/health` is the only honest heartbeat: it reports `connected: false` when the terminal is not attached,
so a reachable bridge never reads as a working terminal.

## What this bridge does not cover

| Terminal | Status | What it needs |
| --- | --- | --- |
| MT5 | IMPLEMENTED (reference) | A Windows host with the terminal installed and `MetaTrader5` installed. Not verified from CI: no terminal exists in the build environment. |
| MT4 | NOT_IMPLEMENTED | MT4 has no Python package equivalent to `MetaTrader5`; it needs a separate MQL4 expert advisor or the official MT4 Web API under a broker agreement. The MT5 package must not be assumed to serve MT4. |
| cTrader | NOT_IMPLEMENTED | Official Open API: OAuth 2.0 plus protobuf over TLS/gRPC. Requires an application registered with cTrader. |
| FIX | NOT_IMPLEMENTED | Needs a FIX engine and a session agreement with the broker; there is no public endpoint to test against. |
| TradingView | NOT_IMPLEMENTED | Alerts are webhooks, not an execution API; a webhook receiver would be a new inbound surface with its own signing scheme. |
