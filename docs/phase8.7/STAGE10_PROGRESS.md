# Stage 10 — Buddy multi-domain skills

**State:** `DOMAIN_CATALOGUE_API_UI_TESTED / TARGETED_CI_PASSED / PARTIAL`  
**Inspection date:** 2027-01-01

## Existing substrate retained

- One capability catalogue in `app/super_agent/catalog.py`.
- One deterministic Buddy router in `app/super_agent/buddy.py`.
- Existing entitlement, objective, audit, execution-gateway and Hard Risk boundaries.
- Existing Super Agent frontend panel.

## Implemented in this increment

- Extended the existing capability catalogue with typed, probe-backed domain skill specifications; no second skill registry or execution runtime was added.
- Added honest status/availability, route-enabled, permission and approval metadata for general, trading, research, coding, documents, automation, education, e-commerce, media, gaming and betting.
- Buddy derives its route skill status from the canonical catalogue. Existing non-trading domains remain non-executable unless a safe route is explicitly enabled and its probe succeeds.
- The existing Super Agent catalogue API now exposes domain skills, and the frontend panel displays implementation status, route availability, approval boundary and explanation.
- Added backend and frontend regression coverage for domain states and approval boundaries.

## Structured skill contract added

Every domain entry now carries a typed, versioned contract in the existing catalogue:

- identity and implementation: `domain`, `label`, `version`, `status`, live probe result and route state;
- execution boundary: `execution_mode`, `route_enabled`, approval requirement and policy;
- dependencies and interfaces: declared dependencies, input contract and output contract;
- governance: permission scopes, data scope, mandatory audit flag and fail-closed policy.

The API exposes the contract through the existing `GET /api/super-agent/catalog` endpoint and includes it in the Buddy route response. The existing Super Agent panel renders version/probe state, execution mode, dependencies, input/output contract, data scope, approval policy, audit and failure policy. No second registry, runtime, database table or financial permission was added.

Trading is explicitly `review_only`; its contract does not grant `trade.write` or `trade.live`. Research and automation remain partial substrate and are not route-enabled. E-commerce is approval-gated but not connected. Betting is blocked. Coding, documents, education, media and gaming are not connected.

## Domain boundaries

- Trading uses existing intelligence services only; order submission remains behind B4 and Hard Risk.
- Research and automation are marked partial substrate, not user-facing executable skills.
- E-commerce purchase/publishing actions require explicit approval when implemented.
- Betting remains not implemented and explicitly `blocked` pending jurisdiction/legal review and separate bankroll/data boundaries. Random games are not predictable.
- Natural-language media creation requests are now classified as the media domain, but remain non-executable until a provider and bounded action handler exist.
- Coding, documents, education, media and gaming remain not implemented until their isolated tools/providers and fault tests exist.

## Remaining acceptance gates

- Exact-head focused CI passed 4 Buddy domain routing/catalogue tests; frontend lint, build, typecheck and UI tests also passed.
- Implement each domain action in separate bounded increments with provider contracts, permission scopes, fault isolation and audit.
- Add owner-scoped skill configuration/disablement and execution history only when backed by real handlers and persistence.
- Verify Mother Brain trace and Hard Risk veto remain unchanged through any future skill delegation.

**Acceptance:** domain catalogue and UI are implemented; executable non-trading skills are not. Stage 10 remains PARTIAL.
