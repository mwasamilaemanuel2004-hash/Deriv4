# Deriv connectivity: recorded state and evidence

Status: **DISCONNECTED** (provider-side failure, verified 2026-12-13 and
re-verified 2026-12-15).
Live market data from Deriv is **not** available in this deployment. No tick,
candle or contract data has been collected, and `market_behaviour_profiles` is
empty because nothing was ever observed.

## What was measured

The probe is a real, unauthenticated WebSocket request for `active_symbols`,
made through the platform's own adapter (`app/integrations/deriv_adapter.py`),
not through a separate diagnostic script.

### Re-verification 2026-12-15

One controlled probe, through the same adapter, with the transport layers
measured underneath it. Reproduce with:

```bash
cd backend
PYTHONPATH=. ../.venv/bin/python scripts/deriv_probe_evidence.py \
  --also wss://ws.binaryws.com/websockets/v3
```

| Field | Value |
| --- | --- |
| generated_at | `2026-12-15T10:02:47Z` |
| probe.checked_at | `2026-12-15T10:02:12.212729Z` |
| state | `disconnected` |
| provider error | `Deriv rejected the WebSocket handshake with HTTP 520 (cloudflare cf-ray a6a49c82d9baf155-ORD)` |
| latency | 5167.75 ms |
| DNS | ok, 4.53 ms → `104.18.12.218`, `104.18.13.218` |
| TCP | ok, 13.12 ms → `104.18.13.218:443` |
| TLS | ok, 38 ms, TLSv1.3 `TLS_AES_256_GCM_SHA384`, `CN=derivws.com`, issuer Google Trust Services `WE1`, valid to 2027-02-10 |
| raw HTTP/1.1 upgrade | **no response within 15 s** on both hosts |
| legacy host `ws.binaryws.com` | same: DNS/TCP/TLS ok, no HTTP response, probe error 520 |
| verdict | provider edge returned 520: the origin behind the edge is failing |

The raw upgrade timing out rather than answering is the client-side shape of a
520: the edge accepts the connection and the origin never replies, so the edge
eventually gives up and reports an unknown/empty origin response. Nothing changed
between 2026-12-13 and 2026-12-15 except the ray id, which is what a persistent
origin failure looks like.

### Recorded probe (the authoritative evidence)

Run through `POST /api/system/integrations/deriv/probe` against a migrated
database, 2026-12-13T23:18:38Z:

| Field | Value |
| --- | --- |
| provider | `deriv` |
| state | `disconnected` |
| endpoint | `wss://ws.derivws.com/websockets/v3` |
| checked_at | `2026-12-13T23:18:38.160443Z` |
| latency | 5135.55 ms |
| probe_version | `probe.v1` |
| authenticated | `false` (the probe sends no token) |
| correlation_id | `9f9c20fb87564371a1f8702da6c4ca34` |
| provider error | `Deriv rejected the WebSocket handshake with HTTP 520 (cloudflare cf-ray a698b068fce2d825-ORD). The TCP and TLS layers succeeded, so this is a provider or edge failure, not a network or app id problem.` |

One probe produced exactly one `system_health_snapshots` row, one critical
incident `provider:deriv:unreachable` (status `open`) and one audit event
`system.integration.probe` with `outcome: failure` — all carrying the same
correlation id.

### Layer-by-layer classification

| Layer | Measurement | Verdict |
| --- | --- | --- |
| DNS | `ws.derivws.com` → 104.18.13.218 / 104.18.12.218; `ws.binaryws.com` → 172.67.186.60 / 104.21.80.153 | resolves normally |
| TCP + TLS | `openssl s_client`: TLSv1.3, `TLS_AES_256_GCM_SHA384`, cert `CN=derivws.com` issued by Google Trust Services, verify code 0 | handshake completes |
| HTTP | every path on the WebSocket hosts, including `/`, returns **520** with `server: cloudflare`, `error code: 520` | origin failure behind the edge |
| Other Deriv hosts | `https://deriv.com/` → 200, `https://api.deriv.com/` → 301 | the company's other edge-fronted properties are healthy |

Repeat runs, same conclusion:

| Endpoint | Result | Latency |
| --- | --- | --- |
| `wss://ws.derivws.com/websockets/v3?app_id=1089` | HTTP **520**, `cf-ray a698b068fce2d825-ORD` | 5136 ms |
| `wss://ws.binaryws.com/websockets/v3?app_id=1089` | HTTP **520**, `cf-ray a698b13c98dafced-ORD` | 5145 ms |
| `https://ws.derivws.com/` (plain GET, no upgrade) | HTTP **520** | 5.1 s |

A plain `GET` failing the same way matters: the request never reaches a
WebSocket or application handler, so nothing in our client, handshake or app id
can be the cause. Both hostnames are behind the same edge and answer
identically, which rules out a single stale hostname.

## What this means

- It is **not** a network problem in this environment: DNS resolved, the TCP
  connection opened, and TLS completed against both hosts.
- It is **not** an app id problem: `app_id=1089` is the public demo id, and the
  handshake is rejected before any application-level authentication happens.
- It is **not** a credential problem: the probe sends no token.
- It is a **provider or edge failure**. A Cloudflare 520 is "origin returned an
  unknown or empty reply" — the edge is healthy, the origin behind it is not.
  Only Deriv can fix that. `docs/architecture/BLOCKER_REGISTER.md` B1 tracks it.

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

- `scripts/deriv_probe_evidence.py`: one controlled probe per run, recorded as
  JSON (`/tmp/deriv-evidence.json` by default). It runs the platform probe and
  then measures DNS, TCP, TLS and a raw HTTP/1.1 upgrade on each endpoint given,
  and names the layer that failed. It changes no provider state and writes
  nothing to the database; `--require-connected` makes it exit 2 when the
  provider is down.
- `app/deriv.py`: handshake failures now name the HTTP status and the Cloudflare
  ray id; connection failures name the endpoint and exception type.
- `app/integrations/connectivity.py`: single record of provider state, with
  incident open/resolve helpers.
- `app/intelligence/director.py`: connectivity gate before backfills.
- `app/workers/handlers.py`: `data.backfill` records the failure;
  `ops.provider_check` verifies and recovers.
- `app/api/system.py`: the probe endpoint writes through the same module and
  records a `correlation_id`, the endpoint, the latency and the probe version
  with every result.
- `app/integrations/contracts.py`: `PROBE_CONTRACT_VERSION` (`probe.v1`) is
  stored with each probe so a stored result can be read against the contract
  that produced it.
