# Deriv: two transports, measured

Status: **implemented and tested**, with the connectivity stated exactly as measured on
2026-12-21. Nothing here is a claim that an order can be placed today.

## What answered, from this deployment

| Transport | Endpoint | Answer | Meaning |
|---|---|---|---|
| WebSocket v3 | `wss://ws.derivws.com/websockets/v3?app_id=1089` | **HTTP 530** (Cloudflare, cf-ray `a6d958abf8c9eaf3-ORD`) | Cloudflare reports an origin error: the TCP and TLS layers succeed and the provider's origin did not answer. Not a network failure on our side. |
| WebSocket v3 | `wss://ws.binaryws.com/websockets/v3?app_id=1089` | **HTTP 530** | Same edge error. |
| REST v1 | `GET https://api.derivws.com/trading/v1/options/accounts` | **HTTP 401** `Missing authorization header` | The endpoint **exists** and wants a token. |

The 401 is the useful result: it proves the REST surface is live even while the
WebSocket edge is failing. `app/integrations/deriv_rest.py` classifies each answer and
never turns a 401 into a connection:

| Status | State reported |
|---|---|
| 401 / 403 | `CONFIGURATION_REQUIRED` — the endpoint exists, no token configured |
| 200 | `CONNECTED_READ_ONLY` |
| 429 | `RESTRICTED` |
| 5xx (including 530) | `UNAVAILABLE` |
| no answer | `DISCONNECTED` |

## Request payloads are checked against Deriv's own schemas

The seven schemas Deriv served are stored in
`backend/tests/fixtures/deriv_schemas/`, and
`backend/tests/test_deriv_schemas.py` validates every payload the code can build
against them:

- `ticks_history_request.schema.json` — used for ticks **and** for candles. The
  `granularity` enum is enforced in `app/deriv_requests.py` before a socket is opened,
  because Deriv answers a generic `InputValidationFailed` for anything else and the
  caller cannot tell a wrong interval from a wrong symbol.
- `ws_public_request.schema.json`, `ws_real_request.schema.json` — the WebSocket
  upgrade contracts. `ws_real` requires a one-time password from
  `POST /trading/v1/options/accounts/{accountId}/otp`, which is the real-money gate.
- `partners_analytics_overview_*`, `payment_agent_client_settings_update_request`,
  `auto_list_strategies_request` — partner, payment-agent and strategy-automation
  contracts. Stored and parse-checked; no client is written for them because none of
  those permissions is held here.

The tests also prove the schemas **reject** what they should: a symbol with a hyphen
fails `^\w{2,30}$`, `end: "tomorrow"` fails its pattern, and an unknown field fails
`additionalProperties: false`. A conformance test that only ever passes proves nothing.

## Paths probed and not found

Recorded in `MISSING_PATHS` so nobody re-invents them as if they were documented:

`/trading/v1/accounts` 404 · `/trading/v1/options/contracts` 404 ·
`/trading/v1/strategies` 404 · `/partners/v1/analytics/overview` 404 ·
`/payments/v1/agents/settings` 404 · `/openapi.json` 404

## Candles, for chart reading

`DerivConnection.candles(symbol, granularity, count)` requests `style: candles` and
returns a `CandleSeries`, so Deriv bars go through the same validation as every other
source. Deriv returns `[epoch, open, high, low, close]` with **no volume**; volume is
recorded as `0.0` and the chart reader reports every volume metric as `None` rather than
inventing a number.

## What live trading needs, exactly

The gate already exists and is four independent checks (`app/execution/modes.py`):
`LIVE_TRADING_ENABLED`, an unexpired authorization for the scope, the Risk Guardian's
approval of that specific intent, and no emergency stop.

What is missing is upstream of the gate:

1. a Deriv account token and app id whose scope permits trading;
2. a WebSocket edge that answers (530 today) **or** a verified REST order path;
3. a documented order endpoint. The account and OTP endpoints are referenced by
   Deriv's schemas; no order endpoint has been verified, and `order_path()` returns
   `implemented: False` rather than guessing a path that would fail at the provider.

Until all three hold, the honest state is `CONFIGURATION_REQUIRED`, and the system keeps
saying so.
