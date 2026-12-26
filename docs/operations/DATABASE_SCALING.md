# Database scaling: what breaks at 19,000 users, and what was changed

The question is not "does it work with one user". It is "does the thousandth request of
the day cost the same as the first". Three things decide that: the connection pool, the
indexes behind the per-user queries, and whether a page costs a constant number of
statements.

## What was wrong

| Problem | Effect at scale |
|---|---|
| `pool_recycle` unset | A connection closed by the database or a pooler is handed out again; the request fails with "server closed the connection unexpectedly". |
| No statement timeout | One runaway query holds a pooled connection until the client gives up, and the pool drains for everyone. |
| No pool timeout | A request waits forever for a connection instead of failing fast. |
| No `pool_use_lifo` | Idle connections stay open while hot ones churn. |
| Single-column `user_id` indexes | The filter is answered by the index, then the sort happens in memory. |
| `_order_payload` per order | A 50-order page issued 101 statements instead of 3. |

## What changed

### The pool (`app/database.py`, `app/config.py`)

| Setting | Default | Why |
|---|---|---|
| `DB_POOL_SIZE` | 10 | Per worker. |
| `DB_MAX_OVERFLOW` | 20 | Burst headroom, then wait. |
| `DB_POOL_TIMEOUT_SECONDS` | 30 | Fail with an error instead of hanging. |
| `DB_POOL_RECYCLE_SECONDS` | 1800 | Retire a connection before something else closes it. |
| `DB_STATEMENT_TIMEOUT_MS` | 15000 | Postgres only, set per connection. |
| `DB_CONNECT_TIMEOUT_SECONDS` | 10 | Do not wait forever to open a connection. |
| `DB_APPLICATION_NAME` | `mwasa-ai` | Shows up in `pg_stat_activity`, so a slow query can be attributed. |

Sizing rule: `workers × (pool_size + max_overflow) ≤ max_connections − reserved`.
With the defaults, four workers need 120 connections; a Postgres default of 100 needs
`max_connections` raised or the pool reduced. That arithmetic is the whole point — pick
one number, not both.

### Indexes (migration `0021`)

| Index | Query it serves |
|---|---|
| `ix_orders_user_id_id` | the order page, `WHERE user_id = ? ORDER BY id DESC` |
| `ix_orders_user_state` | the filtered order page |
| `ix_trades_user_created` | trade history, `ORDER BY created_at DESC` |
| `ix_executions_order_id_id` | fills of one order, in fill order |
| `ix_audit_events_actor_created` | a user's own audit trail |

Each index is proven twice in `tests/test_scale.py`: it exists in the migrated schema, and
SQLite's `EXPLAIN QUERY PLAN` chooses it without a temporary B-tree.

### The order page

`list_orders` used to build each order payload with two queries of its own. It now fetches
the fills and events for the whole page in two queries.

Measured, not claimed (`test_batching_beats_a_per_order_lookup`):

| Page size | Before | After |
|---|---|---|
| 10 orders | 21 statements | 3 statements |
| 50 orders | 101 statements | 3 statements |

The count is constant because the page is fetched with `IN (...)`, which is what makes the
page size a latency question rather than a pool-exhaustion question.

### Session hygiene

`get_db` rolls back on an exception before closing. A failed request cannot leave an open
transaction holding a row lock, which is the second most common cause of a stalled pool
after a missing index.

### Observability

`GET /api/healthz/pool` reports the pool occupancy, kept off `/api/healthz` because that
response is a published contract:

```json
{"status": "ok", "pool": {"backend": "postgresql", "size": 10, "checkedin": 8, "checkedout": 2, "overflow": 0}}
```

`checkedout` near `size + max_overflow` is the signal that the pool is the bottleneck, not
the database.

## What is still not done

- **No read replica and no partitioning.** Both are worth doing, neither is justified
  before a measured read/write split and a table that is actually large. Guessing at a
  shard key is how a schema becomes unmaintainable.
- **No per-user rate limit on the API.** The pool protects the database from the app; it
  does not protect the app from one user. `RateLimitMiddleware` covers auth and a global
  default, not per-user quotas.
- **No load test against Postgres.** The measurements here are statement counts and a
  planner check on SQLite, which is what this environment can run. A `pgbench`-style run
  on the deployment target is the honest next step.
- **`audit_events` grows without bound.** Retention policy is a product decision, not an
  engineering one, so it is documented and not silently implemented.
