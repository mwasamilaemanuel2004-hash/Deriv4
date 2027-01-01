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
- Add skill configuration/disablement and execution history only when backed by real handlers and persistence.
- Verify Mother Brain trace and Hard Risk veto remain unchanged through any future skill delegation.

**Acceptance:** domain catalogue and UI are implemented; executable non-trading skills are not. Stage 10 remains PARTIAL.
