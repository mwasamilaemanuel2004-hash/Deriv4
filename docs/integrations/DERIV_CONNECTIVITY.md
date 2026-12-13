# Deriv connectivity: recorded state and evidence

Status: **DISCONNECTED** (provider-side failure, verified 2026-12-13).
Live market data from Deriv is **not** available in this deployment. No tick,
candle or contract data has been collected, and `market_behaviour_profiles` is
empty because nothing was ever observed.

## What was measured

The probe is a real, unauthenticated WebSocket request for `active_symbols`,
made through the platform's own adapter (`app/integrations/deriv_adapter.py`),
not through a separate diagnostic script.

| Endpoint | Result | Latency |
| --- | --- | --- |
| `wss://ws.derivws.com/websockets/v3?app_id=1089` | HTTP **520** from the Cloudflare edge, `cf-ray a698865acf2ef846-ORD` | 5142 ms |
| `wss://ws.binaryws.com/websockets/v3?app_id=1089` | HTTP **520** from the Cloudflare edge, `cf-ray a698863adbc2891a-CMH` | 5164 ms |

Both hosts are behind the same edge and answer the same way, which rules out a
single stale hostname. TCP and TLS complete; the WebSocket upgrade is what fails.

## What this means

- It is **not** a network problem in this environment: DNS resolved, the TCP
  connection opened, and TLS completed against both hosts.
- It is **not** an app id problem: `app_id=1089` is the public demo id, and the
  handshake is rejected before any application-level authentication happens.
- It is **not** a credential problem: the probe sends no token.
- It is a **provider or edge failure**. A Cloudflare 520 is "origin returned an
  unknown or empty reply", which only the provider can fix.

The error text the platform now stores says exactly this:

```
Deriv rejected the WebSocket handshake with HTTP 520 (cloudflare cf-ray ...).
The TCP and TLS layers succeeded, so this is a provider or edge failure, not a
network or app id problem.
```

Before this change the message was `Could not connect to Deriv. Check network
access and the app ID.`, which pointed operators at two things that were both
working.

## What the platform does about it

1. `data.backfill` for the `deriv` division attempts the real request. On
   failure it records the provider error verbatim in `system_health_snapshots`
   (`component = integration:deriv`), opens one **critical** incident
   (`provider:deriv:unreachable`) and marks the research task `blocked`. The run
   itself is `skipped`; nothing is fabricated.
2. `ResearchDirector` reads that record. While the provider is recorded as
   disconnected it stops proposing one backfill per symbol and proposes a single
   `provider.connectivity` task instead, whose job kind is `ops.provider_check`.
   Five identical failing backfills per cycle would be noise, not research.
3. `ops.provider_check` runs the same real probe. On success it records
   `connected`, resolves the incident and re-arms data collection. On failure it
   records the newest error and leaves the incident open.
4. `POST /api/system/integrations/deriv/probe` writes through the same module, so
   an operator's manual probe gates the queue exactly like an automated check.

## How to tell that Deriv has recovered

```
curl -X POST https://<host>/api/system/integrations/deriv/probe \
  -H "Authorization: Bearer <system.operate token>"
```

`state` must be `connected`, `last_error` must be `null`, and
`GET /api/intelligence/summary` must show `data_integrity.providers[0].state ==
"connected"`. Only then should a backfill be requested again. A `200` response
with `state: "disconnected"` is the probe working correctly, not a failure of
the probe.

## What is verified and what is not

- Verified: the handshake fails with a provider 520 from two hosts, repeatedly.
- Verified: the platform records that failure, opens one incident and stops
  queueing redundant backfills.
- Not verified: whether Deriv's WebSocket API accepts authenticated requests from
  this deployment. That cannot be tested until the public handshake succeeds.
- Not available: tick history, proposals, contract execution, settlement
  reconciliation for the `deriv` division in this environment. The adapter code
  for those paths is `IMPLEMENTED` and unit-tested against its own contract, but
  it is **UNVERIFIED against the live provider** while connectivity is down.

## Change log

- `app/deriv.py`: handshake failures now name the HTTP status and the Cloudflare
  ray id; connection failures name the endpoint and exception type.
- `app/integrations/connectivity.py`: single record of provider state, with
  incident open/resolve helpers.
- `app/intelligence/director.py`: connectivity gate before backfills.
- `app/workers/handlers.py`: `data.backfill` records the failure;
  `ops.provider_check` verifies and recovers.
- `app/api/system.py`: the probe endpoint writes through the same module.
