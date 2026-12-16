# Execution Quote Integrity

Status: **IMPLEMENTED, TESTED** for the gate; **PARTIAL** overall — no adapter
yet supplies a provider-stamped quote (MW-012).

## The question the gate answers

Before an order leaves the platform, one question must be answerable: *when was
this price true, and who says so?* A price without a trustworthy timestamp is
not evidence of the current market, and an order built on it is a guess with
extra steps.

## Where it runs

```
POST /api/execution/orders
   │  quote_at, quote_source, quote_sequence, quote_provenance
   ▼
ExecutionGateway.submit
   │  QuoteLedger.observe(stamp) → ordering issues
   ▼
evidence.collect → quotes.assess(...) → QuoteAssessment
   │
   ├── strict modes (sandbox, live): non-fresh ⇒ data_fresh=false ⇒ Risk Guardian veto
   └── paper: status and issues recorded, order not blocked
   ▼
Order.evidence (JSON): quote.status, age_seconds, source, provenance, issues, enforced
```

`Order.evidence` is an existing JSON column, so no migration was required and
orders written by earlier releases remain readable.

## Statuses

| Status | Raised when | Strict mode |
| --- | --- | --- |
| `fresh` | Dated, from the expected source, inside 60 s | allowed |
| `stale` | Older than 60 s, or a feed the provider flags as delayed | veto |
| `undated` | No timestamp | veto |
| `future_dated` | More than 5 s ahead of our clock | veto |
| `out_of_order` | Fresh by age, but the ledger saw the stream go backwards | veto |
| `source_mismatch` | Stamp source differs from the venue being traded | veto |
| `instrument_mismatch` | Stamp symbol differs from the order symbol | veto |
| `untrusted_clock` | Provider stamp is more than 30 s ahead of arrival | veto |

Softer issues are recorded without failing a quote:

| Issue | Meaning |
| --- | --- |
| `naive_timestamp` | No timezone; treated as UTC for compatibility, but not provenance |
| `client_timestamp` | Caller-supplied stamp (`provenance=client`) |
| `provider_time_regressed` | This stamp is older than the last one seen for the pair |
| `provider_sequence_regressed` | Sequence repeated or went backwards |
| `delayed_feed` | Provider declares the feed delayed |
| `older_than_max_age` | Age exceeded the window |
| `missing_timestamp` | No stamp at all |

## Ordering memory

`QuoteLedger` keeps `(provider_time, sequence)` per `(symbol, source)` in a
bounded, lock-protected dictionary (4096 entries by default, oldest evicted).
It is deliberately in-memory: it protects a running process from a replayed or
reordered tick. A durable, cross-worker version belongs with the tick store
(debt 47), not with a bigger dictionary.

## Provenance

`quote_provenance` is `provider` only when the venue itself stamped the price.
The API accepts `provider`, `client` or `unknown`; the default is `unknown`.
Because no adapter produces a stamp yet, a `provider` label is still an
assertion by the caller — recorded as given, never upgraded (debt 48).

## Thresholds

| Constant | Value | Rationale |
| --- | --- | --- |
| `MAX_QUOTE_AGE_SECONDS` | 60 | Longer than any intraday strategy's reaction time |
| `MAX_FUTURE_SKEW_SECONDS` | 5 | Absorbs clock jitter without accepting a fabricated stamp |
| `MAX_TRUSTED_CLOCK_OFFSET_SECONDS` | 30 | Beyond this the stamp describes arrival, not the price |

## Tests

`backend/tests/test_quote_integrity.py` (26 tests) covers every status, the
inclusive boundary, naive timestamps, ledger regressions (time, sequence,
repeat, cross-symbol, eviction), evidence behaviour in strict and paper modes,
and two gateway tests: a reordered tick recorded as `out_of_order`, and a
client stamp recorded as `client` with its issue.

## Open work

* A provider quote source that returns `(price, provider_time, received_at,
  sequence)` for Deriv ticks, Coinbase candles and Binance klines.
* Durable ordering state shared by workers (debt 47).
* Verification of a `provider` provenance claim (debt 48).
