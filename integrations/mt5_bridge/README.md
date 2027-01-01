# MWASA MT5 terminal bridge

This is the Windows-side connector for MetaTrader 5. It is separate from the API service because the official
`MetaTrader5` Python package controls a running MT5 desktop terminal and is not a portable Linux API client.

## Requirements

- A Windows host with the broker's MetaTrader 5 terminal installed and able to sign in.
- The broker's exact MT5 server name, numeric account login and trading password.
- Python 3.11 x64 with the official `MetaTrader5` package installed from this folder's `requirements.txt`.
- A unique bridge HMAC secret shared with the MWASA API deployment.
- Separate demo and live bridge URLs in the API configuration.

MT4 is not supported by this bridge.

## Start on the Windows terminal host

PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
$env:BRIDGE_SECRET = "<generate-a-long-random-secret>"
$env:BRIDGE_PORT = "8787"
$env:MT5_TERMINAL_PATH = "C:\Program Files\Your Broker MT5\terminal64.exe"
py bridge.py
```

Do not put broker login/password/server in environment variables. The API sends the selected account's encrypted
credentials to this bridge in each signed request. The bridge verifies an HMAC over the timestamp, one-time nonce and raw request body before it touches the terminal. It rejects stale requests and persists consumed nonces in a small SQLite database (`BRIDGE_NONCE_DB`, default `bridge_nonces.sqlite3`) so a service restart does not reopen the replay window.
It then re-authenticates to that exact login and server, checks the resulting account identity and serializes terminal
access so two users cannot race one shared terminal session.

## API configuration

Set the same HMAC secret in `MT5_BRIDGE_SECRET` and configure independent endpoints:

- `MT5_DEMO_BRIDGE_URL` — demo terminal bridge.
- `MT5_LIVE_BRIDGE_URL` — live terminal bridge.

Remote bridge URLs must use HTTPS. HMAC authenticates the request; it does not encrypt broker credentials. Keep the
bridge on loopback/private networking or put it behind a TLS VPN/reverse proxy. Never expose the raw bridge port to
the public internet.

The API and Windows host clocks must be synchronized (the bridge accepts a 60-second timestamp window). The bridge
service identity must have write access to the configured nonce SQLite file so replay protection survives restarts.
Requests larger than 1 MiB are rejected.

## Implemented bridge operations

- Account identity, balance, equity, margin and free margin.
- Symbol quote and contract size.
- Symbol catalogue with volume constraints and contract metadata.
- Open positions and pending orders.
- Market and pending-order endpoints with broker volume min/max/step validation and MT5 order_check preflight.
- Pending-order cancellation and exact-ticket position close.
- Historical order and deal retrieval for reconciliation evidence.
- Per-request login/server identity checks and strict demo-versus-live account-mode enforcement.
- Timestamped HMAC requests with durable single-use nonces, stale-request rejection and bounded body size.
- Stable client-order IDs mapped to deterministic MT5 magic/comment values so retries return the original ticket and conflicting reuse is refused.

The MWASA connection service uses the bridge for account verification and reports the returned account state. The
account-scoped `Mt5AccountAdapter` wires market/pending submission, order status, cancellation and deal/fill capture,
but its capability claims remain empty. Position close and SL/TP modification exist at adapter-helper/bridge level
and are not yet dedicated gateway operations. Live routing remains blocked until a dedicated Windows worker per
connection (or equivalent isolation), broker-demo lifecycle evidence and reconciliation are accepted. A working
bridge endpoint alone is not live-trading approval.
