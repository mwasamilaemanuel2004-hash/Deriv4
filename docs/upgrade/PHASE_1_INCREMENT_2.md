# Increment 2 — Quote Integrity and Event Intelligence

Two capabilities that were named in the gap register and did not exist in code:
quote timestamp integrity on the execution path (MW-012) and a news/event
intelligence engine (MW-013). The secret-scan gate (MW-005) is closed at the same
time because the missing piece was a CI job, not a library.

Nothing in this increment can increase a position size, raise a strategy's
confidence, or enable live trading.

## MW-012 — Quote timestamp integrity

### The problem

`evidence.collect` judged a quote with three states (`fresh`, `stale`,
`undated`) and a single number: the age. That missed five ways a price can fail
to be evidence:

| Failure | Why the old check missed it |
| --- | --- |
| Timestamp for another instrument | Only the age was examined |
| Price from a feed other than the one being traded | The source was never compared |
| Replayed or reordered provider tick | Nothing remembered the previous tick |
| Provider clock far ahead of arrival | The stamp was trusted as-is |
| Delayed feed (consolidated tape) | A recent stamp on a delayed feed looked fresh |

### The implementation

`backend/app/markets/quotes.py` is a pure module with no database or FastAPI
dependency, so the gateway, the validation suite and future feed adapters share
one definition of freshness.

`QuoteStamp` carries the symbol, the source, the provider time, the arrival
time, an optional provider sequence number, and `provenance`
(`provider` / `client` / `unknown`). `assess()` returns a `QuoteStatus` and the
list of issues that produced it:

| Status | Raised when |
| --- | --- |
| `fresh` | Inside the 60 s window, dated, and from the expected source |
| `stale` | Older than 60 s, or a feed the provider itself flags as delayed |
| `undated` | No timestamp at all |
| `future_dated` | More than 5 s ahead of our clock |
| `out_of_order` | Fresh by age, but the ledger saw the provider stream go backwards |
| `source_mismatch` | Stamp source differs from the venue being traded |
| `instrument_mismatch` | Stamp symbol differs from the order symbol |
| `untrusted_clock` | Provider stamp is more than 30 s ahead of the arrival time |

`QuoteLedger` keeps the last `(provider_time, sequence)` per
`(symbol, source)` in a bounded, lock-protected dictionary. It reports
`provider_time_regressed` and `provider_sequence_regressed`. It is deliberately
in-memory: it protects a running process from a replayed tick; durable tick
history remains debt item 20.

`assess()` also records softer issues without failing the quote:
`naive_timestamp` (compatible with callers that pass naive UTC, but a naive
stamp is not provenance) and `client_timestamp` (a caller-supplied stamp is
recorded as `client` and, in strict modes, is not evidence).

### Where it is enforced

| Layer | Behaviour |
| --- | --- |
| `OrderIntent` | New optional `quote_source`, `quote_sequence`, `quote_provenance` |
| `ExecutionGateway.submit` | Observes the stamp in its `QuoteLedger`, passes ordering issues into the evidence gate |
| `evidence.collect` | Returns the assessment status, age, source, provenance and issues |
| `Order.evidence` (JSON) | Every order records `quote.status`, `quote.source`, `quote.provenance`, `quote.issues` |
| `POST /api/execution/orders` | Accepts the three fields; `quote_provenance` is constrained to the known values |
| Strict modes (sandbox, live) | Any non-`fresh` status makes `data_fresh` false and the Risk Guardian vetoes |
| Paper | Records the status and issues; does not block |

`Order.evidence` is an existing JSON column, so no migration was needed and
orders written by earlier releases remain readable.

### Tests

`backend/tests/test_quote_integrity.py` — 26 tests:

* all eight statuses, plus the inclusive 60 s boundary and 2 s negative jitter;
* naive timestamps are used but flagged;
* ledger regression on time, on sequence, on a repeated sequence, across two
  symbols, and its bounded size;
* evidence: strict refuses undated and out-of-order quotes; paper records
  without blocking; the evidence dictionary names source, provenance and issues;
* gateway: a reordered tick is recorded as `out_of_order` on the order, and a
  client-supplied stamp is recorded as `client` with a `client_timestamp` issue.

## MW-013 — News and event intelligence

### Scope

A deterministic engine that turns a supplied item into a structured event. It
does not fetch anything: adapters own transport, and no adapter is authenticated
in this deployment, which the API states rather than hides.

```
COLLECT → NORMALIZE → DEDUPLICATE → VERIFY SOURCE → CLASSIFY → EXTRACT ENTITIES
        → AFFECTED MARKETS → MATERIALITY → IMPACT SCENARIOS → MONITOR
```

| Module | Responsibility |
| --- | --- |
| `app/news/contracts.py` | `RawItem`, `EventRecord`, `EventCategory` (19), `SourceTier` (5), `ConfirmationStatus` (5), `Direction`, fingerprinting |
| `app/news/classify.py` | Word-boundary phrase rules → category, affected divisions, entities |
| `app/news/impact.py` | Materiality (0…1), numeric surprise, two or three scenarios |
| `app/news/sources.py` | Authorized source registry with honest `SourceState` |
| `app/news/pipeline.py` | Ingest, dedupe, monitor, `NewsAssessment` |

### Rules that keep it honest

* **No single direction.** Every event produces at least two scenarios
  (bullish/bearish or uncertain/neutral) plus a "no reaction" case.
* **No invented numbers.** `surprise` is `None` unless both released and
  expected values parse as numbers.
* **No guessing.** An unmatched headline is `other`, materiality is capped low,
  and the record carries the note "No category matched".
* **Word boundaries.** `war` no longer matches inside `award`; `fed` no longer
  matches inside `federal` twice.
* **Dedupe collapses syndication.** The fingerprint is category + normalised
  headline + event day + symbols; the later, better-confirmed copy replaces the
  rumour but keeps the same `event_id`.
* **Undated stories cannot hold.** They can only dampen.

### Mother Brain integration

`BrainContext.news` is a `NewsAssessment`. A new `PipelineStage.NEWS` sits
between intelligence and strategy:

| Assessment | Effect |
| --- | --- |
| `hold=True` (material event inside −30 min / +15 min) | Decision becomes `WAIT`; the reason names the event |
| `dampener > 0` | Strategy confidence is multiplied by `1 − dampener` before the strategy gate |
| `dampener = 0`, no events | Nothing changes |

The dampener can only subtract. The research boost is applied *after*
dampening, so validated research cannot outvote a live event, and the Risk
Guardian still runs afterwards with an unchanged veto.

### API

| Route | Permission | Behaviour |
| --- | --- | --- |
| `GET /api/news/sources` | `system.read` | Registry + summary; `connected` is 0 today |
| `GET /api/news/categories` | `system.read` | Categories with their default divisions |
| `POST /api/news/analyze` | `system.read` | Pure analysis of one item; deterministic |
| `POST /api/news/events` | `system.operate` | Records an event in the monitor, collapsing duplicates |
| `GET /api/news/events` | `system.read` | Recent events |
| `GET /api/news/assessment?division=…` | `system.read` | What Mother Brain would be told now |

`/api/news/analyze` is a read: it uses a throwaway pipeline and never touches the
live monitor.

### Tests

`backend/tests/test_news_intelligence.py` — 30 tests (classification, materiality,
surprise, scenarios, dedupe, monitor windows, retraction, conflicts, source
honesty, Mother Brain hold/dampen/no-increase).

`backend/tests/test_api_news.py` — 9 tests (authentication on every route, honest
source states, deterministic analysis, `other` handling, operator-only ingest,
division validation, OpenAPI exposure).

## MW-005 — Secret scanning gate

A `secrets` job now runs `gitleaks/gitleaks-action@v2` on a full-history
checkout, so a credential committed and later removed is still found. The
default rule set is kept; `.gitleaks.toml` only allowlists test fixtures, docs
and `.env.example`, and the placeholder patterns `not-a-real-token` and long
runs of `x`.

## What this increment does not do

* No news adapter fetches anything. `/api/news/sources` reports
  `credentials_missing` or `unavailable` for every source.
* Events are not persisted. The monitor is in-process; persistence (table,
  retention, alerting) is the next increment and is recorded in the gap register.
* No frontend surface yet. The API is the contract; the terminal workspace comes
  with the rest of Phase 2.
