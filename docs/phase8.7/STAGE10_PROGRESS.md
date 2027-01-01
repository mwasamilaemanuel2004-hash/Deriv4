# Stage 10 — Buddy multi-domain skills

**State:** `PLANNED / PARTIAL`  
**Inspection date:** 2027-01-01

## Existing substrate inspected

- One capability catalogue in `app/super_agent/catalog.py`, with implementation states and import probes.
- One deterministic request router in `app/super_agent/buddy.py`.
- Existing entitlements, objectives, planning, bot supervision and approval boundaries.
- Existing Super Agent UI in `frontend/src/SuperAgentPanel.tsx`.
- The catalogue and router are trading-intelligence focused. No separate domain skill registry exists.

## Implemented in this increment

- Extended the existing Buddy route with an explicit domain field.
- Added deterministic domain classification for trading, research, coding, documents, automation, education, e-commerce, media, gaming and betting.
- Added an explicit `skill_status` field. Non-trading domains currently return `not_implemented` with a limitation explaining that no domain action is executed.
- Added regression tests for domain classification and for the fact that domain routing does not grant financial permissions.

## Remaining work

- Extend the existing catalogue with typed skill records, lifecycle, module probes, dependencies, data boundaries and permissions; do not add another registry.
- Add a fault-isolation wrapper around existing delegation patterns and prove a failed skill cannot affect Mother Brain or other skills.
- Implement domain skills in separate increments with fake-provider contracts and explicit user approval for purchases/publishing or other consequential actions.
- Betting remains BLOCKED pending jurisdiction/legal requirements and a separate bankroll/data boundary. Random games must not be presented as predictable.
- Add Buddy Skills UI with installed/available/disabled/unavailable states, permissions, configuration, activity and error history.
- Add end-to-end and Mother Brain/Hard Risk regression tests.

**Acceptance:** domain recognition is IMPLEMENTED and regression tests are ADDED, but tests have not been executed on this head. No non-trading skill is claimed implemented or active.
