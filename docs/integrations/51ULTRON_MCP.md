# 51Ultron MCP Integration

Endpoint: `https://automations.51ultron.com/mcp`
Module: `app/integrations/ultron.py`

## Current state

- Contract only. No connection is opened, no token is read, no job is scheduled.
- `health()` returns `UNAVAILABLE` when `ULTRON_ENABLED` is false (default) and
  `UNVERIFIED` when an operator has enabled it, because nothing has been probed
  or agreed with the remote service.
- `probe()` raises `ProbeNotSupported`. There is no safe read-only probe until
  the remote service publishes its contract.
- `GET /api/system/integrations` shows `job_execution: unavailable` and
  `probe_supported: false`.

## Why it is not connected

1. The remote MCP server's tool list, authentication scheme and rate limits are
   not documented in this repository.
2. Automations that act on a trading platform must not be enabled before there is
   an authenticated transport, an explicit job allow-list and an audit path.
3. A remote service must never receive broker tokens.

## Job contract

Allowed job kinds (`ALLOWED_JOB_KINDS`):

`system_health_check`, `data_quality_monitor`, `research_schedule`,
`backtest_schedule`, `model_monitor`, `failure_analysis`, `daily_report`,
`security_monitor`, `github_quality_check`, `recovery_supervision`.

A job request must carry:

| Field | Requirement |
| --- | --- |
| `kind` | One of the allow-listed values |
| `idempotency_key` | Unique per logical run; stored in `automation_jobs` |
| `requested_by` | User id or `system` |
| `parameters` | Schema-validated, no credentials |
| `dry_run` | Defaults to `true` |

A job result must record status, started/finished timestamps (UTC), summary,
and any artifacts by reference (never inline secrets).

## Permissions

- Enabling the integration requires operator action on the host
  (`ULTRON_ENABLED=true`, `ULTRON_TOKEN` set).
- No endpoint lets a user enable it at runtime.
- Jobs that could change trading state are not in the allow-list.
- Nothing in the allow-list can submit an order.

## Authentication and secret handling

- The token must be supplied as `ULTRON_TOKEN` in the environment, never in the
  database or the repository.
- The adapter does not log the token and does not place it in `AdapterHealth`.
- Transport must be TLS. Certificate validation must not be disabled.
- If mutual authentication is required, add it to the adapter, not to callers.

## Phase 2 enablement checklist

1. Obtain written documentation of the MCP tool list and auth scheme.
2. Add a read-only `probe()` and mark it `probe_supported=True` only when it is
   safe and unauthenticated or uses a dedicated read-only credential.
3. Persist jobs in `automation_jobs` with the idempotency key.
4. Add per-job audit events.
5. Add a circuit breaker and a per-job timeout.
6. Test with `dry_run=true` before enabling any write-capable job.
7. Keep `job_execution` at `UNAVAILABLE` until a job has actually run.
