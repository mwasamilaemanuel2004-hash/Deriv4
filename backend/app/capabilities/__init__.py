"""Capability activation: what a component may use, for which market, and why.

The directive repeats one rule: a capability is not ACTIVE because its code,
configuration, schema or documentation exists. This package is where that rule is
enforced rather than asserted.

* :mod:`app.capabilities.contracts` — the fourteen operational states, the scopes
  an activation can grant, and the skill contract.
* :mod:`app.capabilities.registry` — the skills this repository implements, each
  naming the module and the test that back it.
* :mod:`app.capabilities.activation` — the gate: which state a skill reaches from
  the evidence it has, and who may move it to ACTIVE for a given market.
"""
