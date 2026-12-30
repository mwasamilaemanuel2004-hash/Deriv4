# Master integration evidence

Everything here was executed in this sandbox on 2026-12-29. Nothing is quoted from a report.

## Test runs

| Line | Branch | Head | Command | Result |
| --- | --- | --- | --- | --- |
| A (Phase 7/8) | `phase-8-trading-intelligence` | `6d9a59e` | `backend/.venv/bin/python -m pytest -q tests` | **229 passed, 2 skipped** |
| B (Phase 4) | `phase4-pr11-integration` | `616efe1` | clean venv (`requirements-dev.txt`) + `pytest -q tests` | **2682 passed, 5 skipped**, 10m27s |

Line B was checked out into an isolated worktree (`/tmp/p4`), never merged, and run with a fresh virtual
environment built only from its own `requirements-dev.txt`.

First attempt on Line B produced `80 failed, 2602 passed`. The cause was my own environment, not the code: the
`TOKEN_ENCRYPTION_KEY` I passed was not a valid Fernet key, so every test touching `app/security/crypto.py` failed
with `Fernet key must be 32 url-safe base64-encoded bytes`. Regenerated correctly, the suite is green. This is
recorded because a wrong number in an evidence file is worse than no number.

## Structural evidence

| Claim | Evidence |
| --- | --- |
| The lines share no history | `git merge-base main <branch>` returns empty for all 15 other branches |
| Phase 8 does not contain Phase 4 | `phase4-pr11-integration`: 301 `backend/app/*.py`, 147 test files. `phase-8-trading-intelligence`: 43 and 24 |
| Provider catalogue exists only on Line A | `backend/app/providers.py` absent from every `phase3`/`phase4*` branch |
| Connections/credentials exist only on Line A | `backend/app/connections.py` absent from every `phase3`/`phase4*` branch |
| Execution gateway module exists only on Line B | `backend/app/execution/gateway.py` present on `phase4-master-reconciliation` and `phase4-pr11-integration`, absent everywhere else |
| Alembic exists only on Line B | `backend/alembic.ini`, `backend/migrations/` absent from `main`, `phase-7`, `phase-8` |
| RAG exists on neither line | no `app/rag*` on any branch |
| LLM router exists only on Line B | `backend/app/llm_router.py` / `app/llm/` on `phase4-master-reconciliation` and `phase4-pr11-integration` |

## The execution-gateway gap, quoted

`origin/phase4-master-reconciliation:backend/app/execution/factory.py`, verbatim:

```python
"""Execution gateway factory.

One gateway per process, holding one simulator. A real venue adapter would be
registered here after its capability claims have been verified; until then the
list contains only the simulator, so no request can reach a broker.
"""
...
@lru_cache(maxsize=1)
def get_gateway() -> ExecutionGateway:
    return ExecutionGateway(adapters=(default_simulated_venue(),))
```

So the directive's observation is correct for Line B: the factory registers the simulator and nothing else. The
module's own docstring says so, which means it is a deliberate placeholder, not a bug.

On Line A the opposite is true in a different way: there is no gateway object at all. Orders go from
`app/main.py` through the signed adapters in `app/venues.py` (`binance_spot`, `bybit`, `okx`, `kraken`, `oanda`,
`mt5_bridge`, `deriv`). Adapters exist and are exercised against fake venues, but there is no single component that
enumerates what it can reach.

Neither line has what the directive asks for: one gateway that owns the adapter list and can prove, at runtime,
which venues are reachable. Building it is a real change to the authoritative execution path and needs approval.

## What I did not do

| Item | Status | Reason |
| --- | --- | --- |
| Merge the two lines | NOT_IMPLEMENTED | Unrelated histories; choosing a base is an owner decision (see migration plan) |
| Port Phase 4 modules into this branch | NOT_IMPLEMENTED | Would duplicate the gateway/catalogue before the base is chosen |
| Run Line B's suite inside Line A's venv | NOT_REPEATED | Different dependency sets; isolated venv is the honest comparison |
| Verify any provider sandbox | DATA_REQUIRED | No credentials |
| Frontend build on Line B | NOT_RUN | Not needed to answer the base-selection question |
