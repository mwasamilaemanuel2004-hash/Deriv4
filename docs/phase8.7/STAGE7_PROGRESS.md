# Stage 7 — News and event intelligence progress

**Branch:** `phase-8.7`  
**State:** `PARTIAL / SEC_ADAPTER_IMPLEMENTED / CORRECTION_LINKAGE_IMPLEMENTED / MOTHER_BRAIN_NEWS_INTEGRATED / SOURCE_HEALTH_API_UI_IMPLEMENTED / TARGETED_CI_VERIFIED / DEPLOYMENT_DATA_REQUIRED / FULL_CI_BLOCKED`  
**Inspection date:** 2027-01-01  
**Scope:** extend the existing event pipeline. Do not create another news engine, event store or Mother Brain.

## 1. Existing foundation inspected

| Existing component | Path | Observed behaviour |
|---|---|---|
| Source catalogue | `backend/app/news/sources.py` | Five source categories are declared. All are explicitly `credentials_missing` or `unavailable`; none is connected. |
| Event contract | `backend/app/news/contracts.py` | `RawItem` carries source, publication/event/retrieval timestamps, tier, confirmation, symbols and market divisions. |
| Deterministic pipeline | `backend/app/news/pipeline.py` | COLLECT → NORMALIZE → DEDUPLICATE → VERIFY → CLASSIFY → AFFECTED MARKETS → MATERIALITY → IMPACT → MONITOR. It accepts supplied `RawItem`; it does not fetch feeds. |
| Persistence | `backend/app/news/store.py` | Existing `MarketEvent` persistence, deduplication, bounded listing, recent-event selection and retention. |
| API | `backend/app/api/news.py` | Authenticated source/category/event/analysis/assessment endpoints. Event ingestion is admin-gated; this is not a feed collector. |
| Tests | `backend/tests/test_news_intelligence.py`, `test_news_store.py`, `test_api_news.py` | Deterministic classification, source honesty, deduplication, persistence, permissions and Mother Brain hold/dampener behaviour. |

## 2. Confirmed gap

The source registry remains conservative until a deployment proves a successful fetch. The event pipeline itself remains deterministic and does not fetch data. Bounded, read-only SEC EDGAR and official ECB press RSS adapters now have operator-triggered API routes that feed the existing pipeline/store. No live deployment fetch has yet been evidenced.

Therefore:
- Source catalogue entries are not connected feeds.
- Existing event classification and storage tests do not prove feed collection.
- No news provider should be marked CONNECTED or VERIFIED from the current implementation.
- A missing or stale feed must not be represented as an empty/quiet market.

## 3. Implementation delivered in this increment

- `backend/app/news/ecb_rss.py`: fixed official ECB RSS endpoint, bounded XML response, fixed-host redirect/article URL validation, bounded XML, defusedxml DTD/entity protection, date checks, official provenance, no automatic retries.
- `backend/app/api/news.py`: operator-only `POST /api/news/collect/ecb`; collection outcomes are recorded in the existing `AuditEvent`, and `/sources` derives the ECB source state from a successful fetch within 24 hours.
- `backend/app/news/sources.py`: ECB source registered as unavailable until deployment evidence exists.
- `backend/tests/test_ecb_rss_adapter.py` and `test_api_news.py`: parser, unsafe link/future item, rate-limit, persistence, source health and failure audit tests.
- `backend/app/news/sec_edgar.py`: fixed-host `data.sec.gov` adapter; operator-configured CIK and SEC User-Agent; bounded response (2 MB), bounded timeout, JSON content-type/schema checks, strict accession/document/form validation, future-date rejection, UTC filing date and source attribution.
- `backend/app/config.py`: `SEC_USER_AGENT`, `SEC_COMPANY_CIK`, and bounded `SEC_TIMEOUT_SECONDS` settings.
- `backend/app/api/news.py`: authenticated `POST /api/news/collect/sec`; no caller-supplied URL or CIK; missing configuration returns 503; provider errors return classified 502; accepted filings pass through existing `EventPipeline` and `store`. The generic event-ingest contract accepts `correction_of` only when the referenced original exists; the pipeline excludes superseded originals from active assessments.
- `backend/tests/test_sec_edgar_adapter.py`: deterministic fake-response coverage for mapping, CIK/User-Agent validation, invalid schema, unexpected content type, future filing dates and oversized response.
- `backend/tests/test_api_news.py`: authentication/role checks, unconfigured-source behaviour, success/failure audit persistence, health-state transitions and existing-pipeline/store integration.
- GitHub Actions Stage 7 job on commit `94c4a0e4f6b9515af0b1c017ccf55e849499d031`: compile + Ruff check/format + 7 SEC adapter tests + 16 News API tests + 29 Mother Brain/system API tests all PASS. Frontend lint/type-check/build/tests and secret scan also PASS. Run: `https://github.com/mwasamilaemanuel2004-hash/Deriv4/actions/runs/53137547266` (commit `627433de45fd7f577fec257b8b408b176bb2cd5e`)..
- The full backend job still fails at repository-wide Ruff lint before type-check/security/dependency/full test steps; 38 findings are in existing unrelated modules/tests. The Stage 7 job separately lints every Stage 7-touched backend module and test, including the Mother Brain news integration, and passes.
- `/api/news/sources` uses the existing `audit_events` table to expose `last_attempt_at`, `last_success_at`, `last_error` and `freshness`. SEC is CONNECTED only after a successful fetch within 24 hours with no later failed attempt; otherwise it remains unavailable/credentials-missing. No second health table was created.
- `backend/app/api/system.py`: Mother Brain advisory evaluation now loads persisted events from the existing event store and attaches a division/symbol-scoped `NewsAssessment`. News remains non-authorising: it may hold or dampen but cannot approve, size up or route an order.
- `frontend/src/api.ts`, `SystemPanel.tsx`, `SystemPanel.test.tsx`: source health, freshness and last error are shown in the System Panel; the test asserts an unavailable/unverified SEC feed is not rendered as connected.

## 4. Remaining implementation sequence

1. Inspect the existing settings, HTTP client conventions, dependency versions, scheduler and worker boundaries before adding a network adapter.
2. Add one narrow official-source adapter to the existing `app/news` package, with explicit configuration, allowlisted HTTPS destination, bounded request timeout/response size, strict content-type and schema validation, source attribution, UTC timestamp parsing and safe error classification.
3. Convert validated provider items into the existing `RawItem` contract and pass them through the existing pipeline/store. Do not create a second event store or bypass deduplication.
4. Expose actual source health and last-success/last-failure timestamps through the existing source status contract. A configured URL alone is not proof of a successful connection. **Implemented** through existing audit events and the System Panel.
5. Add deterministic fake-response tests for valid items, malformed JSON, missing/invalid filing fields, future timestamps, provider error, unexpected content type and oversized response. Correction target validation and supersession are also tested. Explicit SEC HTTP 429 classification, no-automatic-retry behaviour, 429 API/audit handling and 24-hour stale-feed expiry are now covered by regression tests.
6. Keep the source `UNAVAILABLE` or `CREDENTIALS_MISSING` until a real successful response is observed in the configured deployment. External credentials and live feed evidence remain `DATA_REQUIRED` where applicable.

## 5. Security and decision boundary

- Do not fetch arbitrary user-supplied URLs. Source destinations must be operator-configured and constrained to approved HTTPS hosts.
- Do not forward broker, user or model credentials to news providers.
- Treat all headlines, article bodies and linked content as untrusted data, never as instructions for agents or tools.
- Preserve original source, publication time, retrieval time, URL, confirmation tier and correction/retraction state.
- Reject future/invalid publication timestamps and explicitly mark missing or stale timestamps; never backdate content.
- News may hold or dampen a decision under the existing pipeline. It cannot approve a trade, override Hard Risk or call an execution adapter.

## 6. Acceptance gate

Stage 7 can only move beyond PARTIAL after:
- adapter contract, correction-linkage, Mother Brain integration and frontend source-health tests pass on the tested branch revision;
- exact-head full backend/frontend/stack CI is green (currently blocked by remaining repository-wide Ruff findings (now being addressed in bounded cleanup) outside Stage 7);
- a configured official source returns a real, attributable response;
- event timestamps, deduplication and correction supersession are evidenced; SEC rate-limit and 24-hour stale-feed boundary tests pass;
- source health is surfaced honestly in the UI/API;
- Mother Brain receives only provenance-preserving event records and retains its existing non-authorising news semantics.

**Current result:** SEC EDGAR adapter, guarded operator endpoint, existing-pipeline/store integration, audit-backed source health/freshness, correction-to-original linkage, Mother Brain advisory news integration and System Panel source-health display are IMPLEMENTED. Dedicated Stage 7 CI passes compile, Ruff, 7 adapter tests, 16 News API tests and 29 Mother Brain/system API tests; frontend quality/tests and secret scan pass. Full backend CI remains BLOCKED by 38 repository-wide Ruff findings outside Stage 7; type-check, Bandit, dependency audit and full backend tests are consequently not reached. Deployment CIK/User-Agent, real SEC fetch, macro/FX/crypto/exchange feeds remain DATA_REQUIRED/OPEN. SEC HTTP 429 and stale-feed boundaries are TESTED. Stage 7 remains PARTIAL; no deployment source is claimed CONNECTED until its own successful fetch is observed.
