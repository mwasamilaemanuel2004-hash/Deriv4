# Universal LLM Router

`app/llm/` is the one place a language model is called from. Every division routes
through it; no department gets its own client, its own retry policy or its own key.

## What it is not

The router does not compute anything that must be exact. Prices, position sizes,
Greeks, drawdown and risk limits stay in deterministic code. The router selects a
model to reason with, and the caller decides what to do with the text.

It also does not train, fine-tune or deploy a model. Supplying a prompt, context,
examples or memory is none of those things, and this package never claims otherwise.
Model lifecycle is `app/learning/lifecycle.py`.

## Availability is evidence

| State | Meaning |
|---|---|
| `unconfigured` | No credential. No request is ever attempted. |
| `unverified` | Configured, but no successful request has been observed, or the last success is older than the TTL (15 minutes). |
| `available` | A request to this provider succeeded within the TTL. |
| `degraded` | A transient failure after a success, still inside the TTL. |
| `unavailable` | The credential was rejected, or a non-transient failure occurred. |

A key in the environment produces `unverified`, never `available`. This is the point:
the dashboard can say "configured, not verified" instead of showing a green light for
a provider that has never answered.

`GET /api/system/llm` returns this snapshot, with credentials reported as `set` or
`null` and never as a value.

## Configuration

`LLM_PROVIDERS` is a JSON array. Each entry names the environment variable holding its
credential, so the configuration itself is safe to commit and to log.

```json
[
  {
    "provider_id": "openai",
    "kind": "openai_compatible",
    "base_url": "https://api.openai.com/v1",
    "api_key_env": "OPENAI_API_KEY",
    "timeout_seconds": 30,
    "max_retries": 2,
    "models": [
      {
        "model_id": "gpt-5",
        "roles": ["supreme_reasoning", "general", "coding", "research"],
        "context_window": 400000,
        "max_output_tokens": 16384,
        "input_cost_per_mtok": 1.25,
        "output_cost_per_mtok": 10.0,
        "latency": "standard"
      }
    ]
  },
  {
    "provider_id": "ollama",
    "kind": "openai_compatible",
    "base_url": "http://127.0.0.1:11434/v1",
    "requires_key": false,
    "models": [
      {
        "model_id": "llama3.1:70b",
        "roles": ["local_private", "general"],
        "context_window": 128000,
        "max_output_tokens": 8192,
        "input_cost_per_mtok": 0,
        "output_cost_per_mtok": 0,
        "latency": "slow"
      }
    ]
  }
]
```

Two request shapes are supported: `openai_compatible` (`POST {base_url}/chat/completions`,
`Authorization: Bearer`) and `anthropic_compatible` (`POST {base_url}/v1/messages`,
`x-api-key`). Any server that speaks either shape works, including a local one.

A `base_url` must be `http` or `https`. A `file://` URL is refused before a connection
is opened, because configuration is still input and a file URL would turn a model call
into a local file read.

Malformed configuration raises at startup rather than silently routing nowhere.

## Roles

`supreme_reasoning`, `general`, `coding`, `research`, `quantitative`, `trading`,
`vision`, `security`, `fast`, `local_private`, `critic`.

A model may hold several roles. A request names the role it needs, and every candidate
that does not hold it is rejected with that reason recorded.

## Selection

Candidates are filtered by role, privacy, structured-output support, context window,
output limit, budget and health. Survivors are ordered by estimated cost, then latency,
then model id — a deterministic order, so the same request on the same day makes the
same choice.

Every rejection is returned in `decision.rejected` as `(model_id, reason)`. "Why did it
use that model" has an answer that is not a guess.

A sensitive request is routed only to a model that declares `local_private`. If none
exists, the request is refused rather than sent to a remote provider.

## Execution

For each candidate in order: up to `max_retries + 1` attempts on transient faults
(timeout, connection error, 408/409/425/429, 5xx); no retry on a rejected credential;
fall back to the next candidate on permanent failure.

A rejected credential marks the provider `unavailable` for the life of the router, so a
misconfigured key fails once instead of on every request.

Structured output is validated: the response must parse as JSON and contain the keys
the caller asked for. A response that does not is rejected as `invalid_output` and the
router moves on. It is never parsed loosely and passed off as valid.

## Accounting

Usage comes from the provider's own `usage` block when present; otherwise it is
estimated from character count and flagged as an estimate in the code. Cost is
computed from the model's declared price. A failed call is not billed.

`router.ledger()` reports calls, tokens and spend. `router.snapshot()` reports
providers, health, the last 50 attempts and the available models.

## Tests

`tests/test_llm_router.py` runs against a real local HTTP server — a real socket
speaking both request shapes. Nothing is mocked, and no dependency outside
`requirements.txt` is used: the client is `http.client`, not a vendor SDK. It covers:

- a key alone is `unverified`, and no request is made when there is no key;
- a success makes the provider `available`; staleness returns it to `unverified`;
- a rejected credential is not retried, is `unavailable`, and never appears in output;
- transient faults retry within the bound, then fall back to the next provider;
- a permanent fault moves to the next candidate; all candidates failing returns a
  result, never an exception;
- sensitive requests never reach a non-local model, and are refused if there is none;
- a budget too small refuses before any request;
- structured output is validated, and invalid output is rejected;
- cost and tokens are recorded, and failures are not billed;
- the key is absent from `repr`, `as_dict` and the snapshot;
- a non-HTTP base URL is refused before any connection.

## Current state

The code is implemented and tested. This deployment has no `LLM_PROVIDERS`, so every
model is `unconfigured` and no call can be made. The capability registry records
`llm.routing` as `TESTED`, not `VERIFIED` or `ACTIVE`: nothing has answered here yet.
