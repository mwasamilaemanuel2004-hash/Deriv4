# Stage 6 — RAG, LLM routing and market-first UI progress

**State:** `PARTIAL / UI TRACE VIEW IMPLEMENTED / CI_UNVERIFIED`

## Delivered in this increment

- The existing `frontend/src/api.ts` client now exposes a typed `getMotherBrainTrace(correlationId)` method for the owner-scoped read-only trace endpoint.
- The existing `SystemPanel` now accepts a 32-character correlation ID and renders the stored command, risk verdict, context source, authority and advisory-only flag.
- The panel validates the ID before making a request, shows provider/API errors instead of synthetic results, and retains the backend's explicit `caller_supplied_advisory` label.
- `SystemPanel.test.tsx` adds coverage for trace loading, displayed authority/provenance and malformed IDs.

## Evidence and limits

- Frontend changes are committed on `phase-8.7`; they are **not yet TESTED or VERIFIED on the current head** because the repository has no fresh exact-head Actions run available.
- This view does not imply that RAG is connected, that an LLM provider is configured, or that Mother Brain can route an order.
- RAG provenance/ACL, live model response health/failover and browser E2E remain open.

## Next gates

1. Exact-head frontend lint, typecheck, unit tests and production build.
2. RAG retrieval provenance, tenant ACL, prompt-injection and poisoned-document tests.
3. Model-provider timeout, rate-limit, malformed-response and failover tests.
4. End-to-end API/UI trace test against a real backend test environment.
