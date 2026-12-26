# Connectivity evidence

Every row here was produced by running the code in this repository from this deployment.
Re-run with:

```bash
cd backend && PYTHONPATH=.:tests .venv/bin/python -c "
from app.integrations.venue_probe import probe_all, summary
import json; print(json.dumps([r.as_dict() for r in probe_all()], indent=1)); print(summary(probe_all()))"
```

## Public market data, measured 2026-12-22 15:2x UTC

| Venue | Status | HTTP | Last price (BTC) | Latency |
|---|---|---|---|---|
| mexc | `VERIFIED_PUBLIC` | 200 | 45,390.45 | 283 ms |
| okx | `VERIFIED_PUBLIC` | 200 | 45,387.80 | 201 ms |
| kraken | `VERIFIED_PUBLIC` | 200 | 45,331.00 | 72 ms |
| bitget | `VERIFIED_PUBLIC` | 200 | 45,386.24 | 284 ms |
| kucoin | `VERIFIED_PUBLIC` | 200 | 45,379.50 | 254 ms |
| gateio | `VERIFIED_PUBLIC` | 200 | 45,386.50 | 659 ms |
| coinbase | `VERIFIED_PUBLIC` | 200 | 45,337.48 | 85 ms |
| cryptocom | `VERIFIED_PUBLIC` | 200 | 45,385.00 | 225 ms |
| binance | `RESTRICTED` | 451 | — | 63 ms |
| bybit | `RESTRICTED` | 403 | — | 76 ms |
| deribit | `UNREACHABLE` | 0 | — | 25 ms |

**8 of 11 verified, median latency 254 ms.**

The three failures are provider-side, and each is reported with the provider's own words:

- **Binance, 451**: `Service unavailable from a restricted location according to ...`. This
  deployment's egress is in a location Binance excludes. It is not a code defect, and no
  retry will change it. A deployment in an eligible region would pass; the same probe
  would then print a price.
- **Bybit, 403**: the CloudFront distribution in front of `api.bybit.com` blocks this
  caller. Same conclusion: geographic, not technical.
- **Deribit, no answer**: DNS or TCP never completed from here.

`VERIFIED_PUBLIC` means exactly one thing: this deployment reached the venue's public
ticker and parsed a positive price out of it. It does **not** mean an account is
connected, and it does **not** mean trading is permitted.

## Deriv, measured the same day

| Probe | Answer |
|---|---|
| `GET api.derivws.com/health` | `{"status":"healthy","uptime_seconds":1685880,"version":"V20261203"}` |
| `GET api.derivws.com/trading/v1/options/accounts` | 401 `Missing authorization header` |
| `GET api.derivws.com/trading/v1/options/{instruments,markets,symbols,ticks,candles,quotes,contracts}` | 404 |
| `GET api.derivws.com/{openapi.json,docs,swagger.json,redoc}` | 404 |
| `wss://ws.derivws.com/websockets/v3?app_id=1089` | HTTP 530 |
| `wss://ws.derivws.com/websockets/v3?app_id=36300` | HTTP 530 |
| `wss://ws.binaryws.com/websockets/v3?app_id=1089` | HTTP 530 |
| `ws.deriv.com`, `ws.binary.com` | DNS does not resolve |

The REST service is healthy and demands authentication; the WebSocket edge answers a
Cloudflare 530 for every app id and every host that resolves. Market-data paths on the
REST host do not exist under the names tried, and the service publishes no OpenAPI
document at the usual locations, so the authenticated surface cannot be enumerated
without a token.

### What a live Deriv order needs, in order

1. **An account token** whose scope permits trading. `DERIV_API_TOKEN` is the variable the
   connection reads; it is not configured in this deployment.
2. **A WebSocket edge that answers.** Both hosts return 530 today. This is the provider's
   origin, not this deployment's network — the same hosts are used by every Deriv client.
3. **The four gate agreements** at submission time: `LIVE_TRADING_ENABLED`, an unexpired
   authorization, Risk Guardian approval of that intent, and a clear emergency stop.

The submission code is complete and tested (`app/integrations/deriv_execution.py`). Nothing
in it needs changing when the edge recovers.

## What is not claimed

- No account balance is shown for any venue. Balances require authenticated calls that
  have not been made.
- No venue is marked connected. A public ticker is not a connection.
- No order has been placed anywhere.
