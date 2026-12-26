"""Backtesting and strategy validation department.

This package is a layer over the existing engine in ``app.research``. It does not
run trades: it decides what the evidence in a ``ProofReport`` is worth, names the
weaknesses that evidence exposes, and keeps the gate a strategy must pass before
anyone may propose it for demo or live use.

The four ideas worth knowing:

- ``gates`` — a strategy's status is a rung on a ladder, and each rung needs its
  own evidence. Passing in-sample never advances out-of-sample.
- ``multiple_testing`` — a search that tries N variants and reports the best one
  is biased upward by construction. Deflated Sharpe and PBO quantify that bias.
- ``weaknesses`` — every finding names the measurement that produced it.
- ``coverage`` — a market without decision-grade data is ``DATA_REQUIRED``, never
  "tested".
"""
