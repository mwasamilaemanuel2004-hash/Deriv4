# Universal stock tracking: 33 exchanges, zero invented prices

Implemented in `app/stocks/` with API under `/api/stocks`, ledger tables in migration `0023`.

## What works now

| Capability | State | Evidence |
|---|---|---|
| 33-exchange registry with region, currency, indices, capability | IMPLEMENTED | `app/stocks/exchanges.py` |
| Tracking-only guard: no order can be routed to a non-executable market | IMPLEMENTED + TESTED | `assert_executable`, `test_execution_on_a_tracking_only_exchange_is_refused` |
| Manual holdings entry (any exchange, any currency) | IMPLEMENTED + TESTED | `POST /api/stocks/holdings` |
| CSV import, atomic, line-numbered errors | IMPLEMENTED + TESTED | `POST /api/stocks/holdings/import` |
| Buys, partial sales, splits, rights, dividends, fees, taxes | IMPLEMENTED + TESTED | `app/stocks/holdings.py` |
| FIFO cost basis, realized and unrealized P&L | IMPLEMENTED + TESTED | `LedgerTests` |
| Dated FX conversion with inverse fallback, stale-rate refusal | IMPLEMENTED + TESTED | `FxTable` |
| Portfolio valuation per holding with allocation % | IMPLEMENTED + TESTED | `Portfolio.valuation` |
| Live / delayed / stale / unavailable price labelling | IMPLEMENTED + TESTED | `Quote.status`, `ValuationTests` |
| Data-source registry with licence, delay, failover, attempts | IMPLEMENTED + TESTED | `app/stocks/sources.py` |
| Persistence across restart | IMPLEMENTED + TESTED | `test_holdings_survive_a_new_client` |
| Per-user isolation, RBAC on write | IMPLEMENTED + TESTED | `StocksApiTests` |

## What is declared but not connected

| Item | Status | Blocker |
|---|---|---|
| Licensed market data for DSE, LSE, NSE, TSE etc. | DATA_REQUIRED | no licensed feed provisioned; `dse_official` is `license_required` |
| Automatic corporate-action ingestion | NOT_IMPLEMENTED | needs a licensed actions feed |
| News and sentiment for holdings | NOT_IMPLEMENTED | needs a news provider key |
| Stocks page in the web app | NOT_IMPLEMENTED | backend contract only |
| Android PWA and Windows desktop builds | NOT_IMPLEMENTED | not built or tested here |

## Honest reading

Every exchange is `TRACKING_ONLY` because no execution route is active for any of them, and the
code refuses execution rather than pretending. A price is never invented: with no provisioned
feed the valuation reports `unavailable` and `data_status: partial`, and a rate older than 48
hours raises instead of extrapolating.
