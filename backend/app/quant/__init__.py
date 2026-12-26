"""Quantitative research library.

Pure numerical functions over arrays the caller supplies. Nothing here fetches
data, and nothing here decides to trade: a model produces numbers with its
parameters, its sample size and its diagnostics attached, and the caller decides
whether the inputs were good enough to trust them.

Modules:

- ``indicators``: moving averages, crossovers, ATR.
- ``volatility``: historical, realised, EWMA and GARCH(1,1) forecasts.
- ``stochastic``: GBM, Ornstein-Uhlenbeck, jump diffusion, Black-Scholes,
  binomial trees, finite-difference PDE, Monte Carlo, implied volatility.
- ``options``: payoff and strategy analytics, max pain, put/call ratio.
- ``portfolio``: VaR, CVaR, drawdown, Kelly, min-variance, max-Sharpe,
  risk parity, efficient frontier.
- ``regimes``: Kalman local level, Gaussian hidden Markov regime detection.
- ``microstructure``: spread, depth imbalance, VWAP, volume profile, order flow,
  illiquidity, slippage and cost models.
- ``registry``: what is implemented, what needs data, what does not exist.
"""
