# Stage 7 — News and event intelligence progress

**Branch:** `phase-8.7`  
**State:** `PARTIAL / SEC_ADAPTER_IMPLEMENTED / SOURCE_HEALTH_IMPLEMENTED / TARGETED_TESTS_VERIFIED / DEPLOYMENT_DATA_REQUIRED / FULL_CI_BLOCKED`  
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

The source registry remains descriptive until a deployment proves a successful fetch. The event pipeline itself remains deterministic and does not fetch data. A bounded, read-only SEC EDGAR adapter has now been added, with an operator-triggered API route that feeds the existing pipeline/store. No live deployment fetch has yet been evidenced.

Therefore:
- Source catalogue entries are not connected feeds.
- Existing event classification and storage tests do not prove feed collection.
- No news provider should be marked CONNECTED or VERIFIED from the current implementation.
- A missing or stale feed must not be represented as an empty/quiet market.

## 3. Implementation delivered in this increment

- `backend/app/news/sec_edgar.py`: fixed-host `data.sec.gov` adapter; operator-configured CIK and SEC User-Agent; bounded response (2 MB), bounded timeout, JSON content-type/schema checks, strict accession/document/form validation, future-date rejection, UTC filing date and source attribution.
- `backend/app/config.py`: `SEC_USER_AGENT`, `SEC_COMPANY_CIK`, and bounded `SEC_TIMEOUT_SECONDS` settings.
- `backend/app/api/news.py`: authenticated `POST /api/news/collect/sec`; no caller-supplied URL or CIK; missing configuration returns 503; provider errors return classified 502; accepted filings pass through existing `EventPipeline` and `store`.
- `backend/tests/test_sec_edgar_adapter.py`: deterministic fake-response coverage for mapping, CIK/User-Agent validation, invalid schema, unexpected content type, future filing dates and oversized response.
- `backend/tests/test_api_news.py`: authentication/role checks, unconfigured-source behaviour, success/failure audit persistence, health-state transitions and existing-pipeline/store integration.
- GitHub Actions Stage 7 job: compile + Ruff check/format + 7 SEC adapter tests + 15 News API tests all PASS on the tested source revision. The full backend job still fails at repository-wide Ruff lint before type-check/security/dependency/full test steps; the findings are in pre-existing unrelated modules/tests. Frontend lint/build/tests and secret scan pass on that run.
- `/api/news/sources` uses the existing `audit_events` table to expose `last_attempt_at`, `last_success_at`, `last_error` and `freshness`. SEC is CONNECTED only after a successful fetch within 24 hours with no later failed attempt; otherwise it remains unavailable/credentials-missing. No second health table was created.

## 4. Remaining implementation sequence

1. Inspect the existing settings, HTTP client conventions, dependency versions, scheduler and worker boundaries before adding a network adapter.
2. Add one narrow official-source adapter to the existing `app/news` package, with explicit configuration, allowlisted HTTPS destination, bounded request timeout/response size, strict content-type and schema validation, source attribution, UTC timestamp parsing and safe error classification.
3. Convert validated provider items into the existing `RawItem` contract and pass them through the existing pipeline/store. Do not create a second event store or bypass deduplication.
4. Expose actual source health and last-success/last-failure timestamps through the existing source status contract. A configured URL alone is not proof of a successful connection.
5. Add deterministic fake-response tests for valid items, malformed XML/JSON, missing timestamps, duplicate stories, provider timeout, rate limit, HTTP error, oversized response, invalid URL/SSRF attempts and stale-feed handling.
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
- adapter contract and security tests pass on the exact branch head;
- exact-head backend/frontend/stack CI is green;
- a configured official source returns a real, attributable response;
- event timestamps, deduplication, corrections and stale-feed behaviour are evidenced;
- source health is surfaced honestly in the UI/API;
- Mother Brain receives only provenance-preserving event records and retains its existing non-authorising news semantics.

**Current result:** SEC EDGAR adapter, guarded operator endpoint, existing-pipeline/store integration, audit-backed source health/freshness, and deterministic adapter/API tests are IMPLEMENTED. The dedicated Stage 7 CI job passes: compile, Ruff, 7 adapter tests and 15 API tests. Full backend CI remains BLOCKED by repository-wide Ruff debt outside these Stage 7 files; type-check, Bandit, dependency audit and full backend tests are consequently not reached in that job. Deployment CIK/User-Agent, real SEC fetch, correction-to-original linkage and broader macro/FX/crypto/exchange feed coverage remain DATA_REQUIRED/OPEN. Stage 7 remains PARTIAL; no deployment source is claimed CONNECTED until its own successful fetch is observed.
