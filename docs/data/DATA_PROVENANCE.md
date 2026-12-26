# Data provenance

Every externally sourced measurement must answer three questions before any
module may use it: where did it come from, when was it true, and can it be
trusted. This document describes the contract, the policy, and — the important
part — which categories have a supplier today.

Code: `backend/app/provenance/` (`contracts`, `freshness`, `quality`,
`capabilities`, `readiness`, `store`), API `backend/app/api/provenance.py`,
table `data_observations` (migration `0014`).

## What already existed, and was reused

| Concern | Where it lives | Status |
| --- | --- | --- |
| Quote freshness and clock provenance | `app.markets.quotes` (`QuoteStamp`, `assess`, `QuoteLedger`) | reused unchanged |
| Price history and dataset versioning | `app.data.datasets` (`ingest`, `content_hash`, `validate_series`) | reused unchanged |
| Provider facts with sources and check dates | `app.integrations.provider_facts` | reused unchanged |
| Adapter registry | `app.integrations.registry` | reused, and read by the capability matrix |

The new package covers what those three do not: macro prints, options chains,
order-flow measurements, calendars, earnings and news.

## The contract — `Observation`

| Field | Meaning |
| --- | --- |
| `data_id` | unique id; a redelivery is a duplicate, not a new fact |
| `source_id`, `provider`, `source_type` | who said it |
| `instrument`, `market`, `data_category` | what it is about |
| `value`, `unit`, `currency` | the number and its dimensions; `value` may be `null` |
| `event_time`, `published_at`, `retrieved_at`, `provider_timestamp` | when it was true, when it was announced, when we fetched it, what the provider stamped |
| `freshness_status`, `quality_status`, `verification_status` | the three verdicts, stored with the row |
| `transformation_version`, `dataset_version` | how it was processed, which dataset it belongs to |
| `raw_reference`, `error_reason` | the payload pointer, and why it failed |
| `revision` | 1 for a first print, higher for a correction |

Two rules are enforced in the constructor, not by convention: an observation
without a source raises, and an observation without timestamps raises.

## Freshness policy

| Category | Limit | Why |
| --- | --- | --- |
| quote | 30 s | a tick older than half a minute is history |
| order book, trade prints | 5 s | microstructure decays faster than price |
| options chain, greeks | 5 min | quotes move, but a chain is not a tape |
| OHLCV, volatility, commodities | 1 h | bar and surface cadence |
| news | 6 h | a headline stays relevant for a session |
| economic calendar | 7 d | the schedule is published ahead |
| macro, central bank | 35 d | monthly release cadence |
| earnings | 120 d | quarterly cadence |
| session calendar | 30 d | windows change with DST, not daily |

`DELAYED` means inside the limit but older than 60 s; `STALE` means past it;
`UNDATED` means no usable timestamp or a future-dated one; `DISCONNECTED` means
the provider is not connected, so nothing it says is current.

## Quality rules — all refusals, no repairs

| Rule | Refuses when |
| --- | --- |
| `value_missing` | value is null — stored as null, marked `MISSING`, never coerced to zero |
| `event_time_in_the_future` | event time is ahead of now |
| `retrieved_before_event` | fetched before it happened |
| `unit_not_allowed:<unit>` | the unit is not in the category's allowed set |
| `currency_required` | an earnings figure without a currency |
| `price_not_positive` | a price of zero or below |
| `revision_without_a_reference` | a revision that points at nothing |
| `out_of_order` | older than the previous observation of the same series |
| `unexpected_price_jump` | more than 50% move against the previous observation |
| `stale` / `provider_disconnected` | freshness says so |

A flagged observation is **stored with its issues**. Hiding it would make the
failure invisible; correcting it would make the record false.

## Capability matrix — what can actually be sourced

| Category | State | Supplier |
| --- | --- | --- |
| quote | `active` | Deriv, Coinbase adapters |
| ohlcv | `active` | versioned datasets |
| news | `partial` | classification exists; no live wire configured |
| session_calendar | `partial` | derived windows; exchange holidays not modelled |
| macro, central_bank, economic_calendar | `data_required` | no feed configured |
| options_chain, options_greeks, volatility | `data_required` | no options venue |
| order_book, trade_prints | `data_required` | no depth or tape |
| earnings, commodities | `data_required` | no provider |

`active` requires an adapter in the registry. Adding a provider changes the
matrix without editing it by hand.

## Readiness — the refusal to invent

`GET /api/provenance/readiness` returns, for each research module, what is
missing:

* **macro** — needs actual, consensus and previous values plus a calendar with
  publication times; a surprise cannot be computed from one number.
* **options** — needs a chain (underlying, expiry, strike, bid, ask, IV); no
  price, greek or volatility number is produced without one, and no model output
  is presented as market data.
* **order_flow** — needs depth and prints with aggressor side. Volume delta,
  CVD, absorption and footprints are refused: candles cannot be disaggregated
  into order flow.

## Storage

`data_observations` (migration `0014`): `value` nullable, `data_id` unique,
indexes on provider, category, status and the `(provider, category, instrument,
event_time)` series. Duplicate delivery returns `duplicate: true` and writes
nothing.

## Status

| Item | Status |
| --- | --- |
| Contract, freshness policy, quality rules | IMPLEMENTED, TESTED |
| Capability matrix and readiness answers | IMPLEMENTED, TESTED |
| Storage and duplicate protection | IMPLEMENTED, TESTED |
| API (read + validated write) | IMPLEMENTED, TESTED |
| Macro / options / order-flow ingestion | **DATA_REQUIRED** — no provider |
| Revision chain reconstruction (v1 → v2 diff) | NOT IMPLEMENTED — revisions are recorded, not linked |
| Cross-worker aggregation of observation stats | NOT IMPLEMENTED |
