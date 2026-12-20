"""Provider-agnostic language model access.

The capability registry declared ``llm.routing`` as ``UNAVAILABLE`` with no module
behind it. This package is that module: a provider registry, a router that picks a
model from what a task needs, real request verification, fallback, and accounting.

Three rules it enforces:

1. A key in the environment is not availability. A provider is ``AVAILABLE`` only
   after a request to it has actually succeeded, and it goes back to
   ``UNVERIFIED`` when that evidence is stale.
2. A model is never used for arithmetic that must be exact. The router routes
   reasoning; deterministic code computes prices, sizes and risk.
3. An API key never appears in a repr, a log line or an audit record.
"""
