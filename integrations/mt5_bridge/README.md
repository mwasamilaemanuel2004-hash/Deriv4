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
