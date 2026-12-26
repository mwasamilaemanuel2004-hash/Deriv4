"""Platform selection: which venue, which account, which instrument, what evidence.

Three facts are kept apart on purpose, because conflating them is how a platform
comes to look connected when it is not:

* **Reachability** — the integration registry's probe of a provider.
* **Specification** — the contract terms of an instrument (contract size, tick
  size, leverage, fees). These come from an authorized account or not at all.
* **Eligibility** — whether an agent or a bot may act on that instrument, which
  needs a validated dataset and a recorded evaluation.

The vocabulary is the one in :mod:`app.capabilities.contracts`; this package adds
no fourth status enum.
"""
