# MWASA MT5 terminal bridge

This is the Windows-side connector for MetaTrader 5. It is separate from the API service because the official
`MetaTrader5` Python package controls a running MT5 desktop terminal and is not a portable Linux API client.

## Requirements

- A Windows host with the broker's MetaTrader 5 terminal installed and able to sign in.
- The broker's exact MT5 server name, numeric account login and trading password.
- Python with the official `MetaTrader5` package installed.
- A unique bridge HMAC secret shared with the MWASA API deployment.
- Separate demo and live bridge URLs in the API configuration.

MT4 is not supported by this bridge.

## Start on the Windows terminal host

PowerShell:

```powershell
py -m pip install MetaTrader5
$env:BRIDGE_SECRET = "<generate-a-long-random-secret>"
$env:BRIDGE_PORT = "8787"
$env:MT5_TERMINAL_PATH = "C:\Program Files\Your Broker MT5\terminal64.exe"
py bridge.py
```

Do not put broker login/password/server in environment variables. The API sends the selected account's encrypted
credentials to this bridge in each signed request. The bridge verifies the HMAC before it touches the terminal,
re-authenticates to that exact login and server, checks the resulting account identity, and serializes terminal
access so two users cannot race one shared terminal session.

## API configuration

Set the same HMAC secret in `MT5_BRIDGE_SECRET` and configure independent endpoints:

- `MT5_DEMO_BRIDGE_URL` — demo terminal bridge.
- `MT5_LIVE_BRIDGE_URL` — live terminal bridge.

Remote bridge URLs must use HTTPS. HMAC authenticates the request; it does not encrypt broker credentials. Keep the
bridge on loopback/private networking or put it behind a TLS VPN/reverse proxy. Never expose the raw bridge port to
the public internet.

## Implemented bridge operations

- Account identity, balance, equity, margin and free margin.
- Symbol quote and contract size.
- Symbol catalogue with volume constraints and contract metadata.
- Open positions and pending orders.
- Market order endpoint with broker volume min/max/step validation.

The MWASA connection service currently uses the bridge for account verification and reports the returned account
state. The execution gateway does **not** yet claim verified MT5 order submission, order modification/cancellation,
fill capture or reconciliation. Those capabilities remain disabled until their complete lifecycle is integrated and
tested against a broker demo account. A working bridge endpoint alone is not live-trading approval.
