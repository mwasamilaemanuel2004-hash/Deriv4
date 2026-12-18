# OKX funding history — source review

**Status: `LEGAL_REVIEW_REQUIRED`. The source is not registered and nothing has been ingested.**

Retrieved 2026-12-18. This document records what could be established from primary
sources and what could not. It is not a legal opinion and does not grant permission
to use the data.

## What is established

| Fact | Evidence |
|---|---|
| OKX documents a public funding-history endpoint | `GET /api/v5/public/funding-rate-history` in `https://www.okx.com/docs-v5/en/` |
| Parameters are `instId` (required), `before`, `after`, `limit` (max 400) | same page |
| It returns `fundingRate` (predicted) and `realizedRate` (actual) per `fundingTime`, in ms epoch | same page |
| History depth is limited: "This endpoint can return data up to three months" | same page |
| Rate limit is 10 requests per 2 seconds, per IP + instrument | same page |
| It applies to `SWAP` and X-Perps `FUTURES` only | same page |
| Settlement frequency is normally 8 hours but may be raised to 6 hours for volatile instruments | same page |
| The endpoint answered a read request on 2026-12-18 | one `limit=3` request for `BTC-USDT-SWAP` returned 3 rows, 8 h apart, `code: 0` |
| There is no separate API-terms page at `/help/api-terms` | HTTP 404 on 2026-12-18 |

## What is not established

1. **Which entity's terms apply.** `https://www.okx.com/help/terms-of-service`
   redirects to a locale-specific page (`/en-us/...` from this environment), and the
   en-gb page displays "Looks like you're in the United States. Switch to the United
   States site." Different OKX entities publish different terms. Which one governs a
   user in Tanzania is not something this repository can determine.
2. **Whether the terms permit storing and re-using historical funding data** for
   research, for a deployed decision system, or for redistribution in stored reports.
   The clauses that would answer this are in the account and API agreements, and the
   page served to this environment is a marketing shell around them; the operative
   text was not retrievable in a form this review can quote with confidence.
3. **Whether OKX sells the same data as a licensed product** with different terms.
   The public site advertises a separate "Historical market data" offering, which
   suggests the answer may differ from the public endpoint's.

A publicly reachable endpoint is not a licence. Accessibility answers "can this
machine reach it", not "may this data be used".

## What this means for the code

- **No adapter is implemented.** `app/research/funding.py` defines the contract a
  retrieved series must satisfy — provenance, settlement currency, deduplication,
  coverage — and nothing that fetches.
- **No observations are stored.** The only funding series in the repository are
  synthetic fixtures in `tests/test_research_backtest.py`, labelled as such in their
  `source_ref` and `notes`.
- **No perpetual result is validated on real carry.** `research.observed_funding`
  is registered as `data_required`, not `implemented`.
- The constant-rate model from Addendum 13 remains the only funding that has ever
  been charged, and every report says so.

## What would unblock it

1. A named legal reviewer decides, in writing, that a named OKX entity's terms permit
   this use for this deployment, or a licensed data source is obtained.
2. That decision is recorded here with the entity, the clause, the date and the scope
   of permitted use.
3. Only then: an adapter, a stored dataset version under `datasets`, and a real
   observed-funding backtest.

## Constraints the adapter must respect when it is written

These come from the documentation above and are not negotiable:

- **Three-month depth.** Any backtest window longer than roughly 90 days cannot be
  fully covered by this endpoint alone. Coverage must be reported as
  `FUNDING_DATA_INCOMPLETE` over longer windows, not silently filled.
- **Variable interval.** 8 hours is a default, not a schedule. Events must be taken at
  their own `fundingTime`, and the interval used for gap detection must be derived
  from the data, not assumed.
- **Predicted versus realized.** `fundingRate` is a prediction; `realizedRate` is what
  was charged. A backtest must charge the realized rate and say so.
- **Rate limit.** 10 requests per 2 seconds per IP and instrument.
- **Pagination by `before`.** Each page must be de-duplicated against the previous
  one and the walk must stop on an empty page, not on a page smaller than `limit`.

## Provenance fields the series already carries

`app/research/funding.py` requires each observation to name its provider, instrument,
settlement currency, retrieval time, source reference and dataset version, and the
series computes a content hash over instrument, settlement time, rate and currency
only — so re-retrieving identical rates yields the same hash while a corrected rate
changes it.
