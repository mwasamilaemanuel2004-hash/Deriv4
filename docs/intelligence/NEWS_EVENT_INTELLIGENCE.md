# News and Event Intelligence

Status: **IMPLEMENTED, TESTED** for the engine and its persistence;
**UNAVAILABLE** for every source adapter. No component in this document fetches
data.

## Why it exists

Prices react to events. A platform that cannot describe an event cannot explain
its own risk: it will either ignore a central-bank decision or invent a reason
for a move. This engine turns a supplied item into a structured, auditable
record — category, affected markets, materiality, scenarios — and gives Mother
Brain one narrow permission: hold a decision, or lower its confidence.

It cannot approve a trade, enlarge a position, or override the Risk Guardian.

## Pipeline

```
COLLECT → NORMALIZE → DEDUPLICATE → VERIFY SOURCE → CLASSIFY
        → EXTRACT ENTITIES → AFFECTED MARKETS → MATERIALITY
        → IMPACT SCENARIOS → MONITOR → (hold | dampen | nothing)
```

`COLLECT` is the adapter's job. Today the only producers are
`POST /api/news/events` (operator or service, persisted) and
`POST /api/news/analyze` (pure, stateless).

## Contracts

| Type | Values |
| --- | --- |
| `EventCategory` | 19 categories: monetary policy, inflation, employment, growth, earnings, M&A, corporate actions, regulation, geopolitics, conflict/sanctions, trade restriction, supply disruption, energy inventory, exchange outage, cyber incident, token unlock, protocol upgrade, liquidation event, other |
| `SourceTier` | official, primary news, secondary, social, unverified |
| `ConfirmationStatus` | rumour, reported, confirmed, official, retracted |
| `Direction` | bullish, bearish, neutral, uncertain |
| `SourceState` | connected, credentials missing, unavailable |

`EventRecord` carries: identity (`event_id`, `fingerprint`), provenance
(`source`, `tier`, `url`, `published_at`, `retrieved_at`), interpretation
(`category`, `entities`, `symbols`, `divisions`, `tags`), weight
(`materiality`, `surprise`), hypotheses (`scenarios`), and honesty notes
(`notes`, `duplicate_of`, `correction_of`).

## Classification

`app/news/classify.py` matches phrases at **word boundaries** against an ordered
rule list; the first matching category wins and the matched phrases are recorded
in `tags`. Word boundaries matter: without them `war` matched inside `award` and
every local news story became a geopolitical event.

Division mapping uses two sources: vocabulary in the text (`oil`, `bitcoin`,
`nasdaq`, …) and, when the text is silent, the category's default reach. An
unmatched item is `other` with no divisions — never a guess.

## Materiality and surprise

```
materiality = category_weight × tier_weight × confirmation_weight
              × 1.15 if both released and expected values are numeric
```

| Confirmation | Weight |
| --- | --- |
| official | 1.0 |
| confirmed | 0.9 |
| reported | 0.6 |
| rumour | 0.3 |
| retracted | 0.0 |

`surprise` is `(actual − consensus) / |consensus|`, and it is `None` unless both
values parse as numbers. A verbal surprise is not converted into a number.

## Scenarios

Every event produces at least two scenarios plus a "no reaction" case. The
primary direction comes from the category's prior (risk-on categories lean
bullish first, risk-off bearish first, everything else `uncertain`), and the
secondary scenario is always the opposite path. Confidence is a function of
materiality and surprise, capped at 0.85. A retracted story produces a single
`neutral` scenario with high confidence: the reaction is unwinding.

## Dedupe

```
fingerprint = sha256(category | normalised headline | event day | sorted symbols)
```

The event day is `event_at` when known, otherwise `published_at`. Syndicated
copies collapse to one `event_id`. A later copy with **equal or higher**
materiality replaces the stored record (a confirmed story upgrades a rumour),
keeping the same identity so reviews and future alerts do not duplicate.

## Monitor windows

| Window | Meaning |
| --- | --- |
| −24 h … +3 h around the event | The event is *active*: it can dampen |
| −30 min … +15 min | The event is *in its release window*: it can hold |
| No timestamp | The event can dampen but never hold |

`hold` is a conservative pause. It is deliberately narrow: holding for hours
after a release would freeze the platform for the rest of the session.

## Mother Brain contract

`BrainContext.news: NewsAssessment | None`.

| Field | Effect |
| --- | --- |
| `hold=True` | Decision becomes `WAIT`; the reason names the event and its materiality |
| `dampener ∈ (0, 1]` | Strategy confidence × `(1 − dampener)` before the strategy gate |
| `events` | Recorded on the stage detail for the audit trail |

Order of evaluation: `DATA → INTELLIGENCE → NEWS → STRATEGY → RESEARCH →
HARD_RISK → EXECUTION`. The research boost is applied *after* dampening, so
validated research cannot outvote a live event. `PipelineStage.NEWS` is recorded
on every decision that reaches it, including when it changes nothing.

## Persistence

`market_events` (migration `0011`) stores what the pipeline concluded:

| Column group | Columns |
| --- | --- |
| Identity | `event_id` (unique), `fingerprint` |
| Provenance | `source`, `tier`, `confirmation`, `url`, `published_at`, `event_at`, `retrieved_at` |
| Interpretation | `category`, `entities`, `symbols`, `divisions`, `tags`, `notes`, `scenarios` |
| Weight | `materiality`, `surprise` |
| Lineage | `duplicate_of`, `correction_of`, `created_at`, `updated_at` |

Rules enforced by `app/news/store.py` and its tests:

* `record_event` is the only writer. A duplicate keeps its `event_id` and is
  replaced only by an interpretation of equal or higher materiality, so a
  weaker copy of a confirmed story cannot downgrade it.
* `recent` uses the monitor's precedence — event time, then publication, then
  retrieval — so the read and the rule cannot disagree.
* `purge_before` deletes by retrieval time with a 90-day default
  (`retention_cutoff`), which is what "we kept it this long" means.
* Scenarios round-trip as JSON: direction, divisions, confidence, horizon,
  rationale.

Retention is a function, not a scheduled job. A worker that calls
`purge_before` runs daily as the `news.retention` job, and material events are
delivered by the `alerts.sweep` job (MW-047, closed — see `docs/operations/ALERTS.md`;
retention
scheduling is tracked there as well).

## API

| Route | Permission | Notes |
| --- | --- | --- |
| `GET /api/news/sources` | `system.read` | Real availability; `connected` is 0 |
| `GET /api/news/categories` | `system.read` | Categories and default divisions |
| `POST /api/news/analyze` | `system.read` | Pure; uses a throwaway pipeline |
| `POST /api/news/events` | `system.operate` | Records into the live monitor |
| `GET /api/news/events` | `system.read` | Stored events, newest first |
| `GET /api/news/assessment?division=forex` | `system.read` | Assessment computed from stored events |

## Invariants (enforced by tests)

1. A news assessment can never increase confidence or size.
2. A `hold` always produces `WAIT`, never `TRADE`.
3. An unmatched headline is `other`, with low materiality and an explicit note.
4. A retracted story never influences a decision.
5. An undated story can never hold.
6. A source is `connected` only when an adapter is authenticated.
7. Analysis is deterministic: the same item produces the same `event_id`,
   category, materiality and scenarios.

## Tests

| File | Count | Covers |
| --- | --- | --- |
| `backend/tests/test_news_intelligence.py` | 30 | Classification, materiality, surprise, scenarios, dedupe, windows, retraction, conflicts, source honesty, Mother Brain integration |
| `backend/tests/test_news_store.py` | 7 | Round-trip, duplicate upgrade, weaker copy refused, ordering, monitor reach, assessment from rows, retention |
| `backend/tests/test_api_news.py` | 11 | Authentication, honest sources, deterministic analysis, `other`, operator-only ingest, persistence and dedupe, stored-event assessment, division validation, OpenAPI |
| `backend/tests/test_migrations.py` | +1 | `0011` up/down reversibility |

## Open work

* Authenticated adapters (MW-046).
* Alert delivery and scheduled retention for material events (MW-047) — done:
  `alerts.sweep` and `news.retention`, see `docs/operations/ALERTS.md`.
* Learned classification behind the same contract (debt 50).
