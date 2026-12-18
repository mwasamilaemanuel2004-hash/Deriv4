# Numerical validation (Phase 4B)

Every model in `app/quant` is validated one of three ways, and the test file says
which:

1. **Closed-form reference** — a published value or an exact identity (Black-Scholes
   textbook prices, put-call parity, inverse-volatility risk parity).
2. **Convergence** — two independent numerical methods must approach the same
   closed form as their grids refine (binomial tree and Crank-Nicolson PDE against
   Black-Scholes).
3. **Parameter recovery** — a model is fitted to a series simulated with known
   parameters, and the fit must recover them (GARCH, HMM).

Nothing here is validated on live market data, because no market data is
available (blocker B1). That distinction is the point of this file: the
mathematics is verified, the market application is not.

## Reference values used

The standard case `S = K = 100`, `r = 5%`, `sigma = 20%`, `T = 1 year`, used in
`tests/test_quant_stochastic.py`:

| Quantity | Computed | Reference |
| --- | --- | --- |
| Call price | 10.450575 | 10.4506 |
| Put price | 5.573518 | 5.5735 |
| Delta (call) | 0.636831 | 0.6368 |
| Gamma | 0.018762 | 0.018762 |
| Vega | 37.524 | 37.524 |
| Theta (call) | -6.414 | -6.414 |
| Rho (call) | 53.2325 | 53.2325 |
| Put-call parity, `C - P` | 4.877058 | `100 - 100 e^{-0.05}` = 4.877058 |

The normal CDF uses the Abramowitz-Stegun 7.1.26 approximation, accurate to about
1e-7. Tests that need machine precision therefore assert to `1e-6` or looser, not
to `1e-10`; the forward-strike delta test documents this explicitly.

## Method-by-method evidence

| Method | Test | Evidence |
| --- | --- | --- |
| Binomial tree (CRR) | `NumericalConvergenceTests` | 50 steps and 2000 steps both approach 10.4506; the finer grid is closer and within 0.02. |
| Crank-Nicolson PDE | `NumericalConvergenceTests` | 40x40 and 400x400 grids; the finer grid is closer and within 0.02. A put case matches to 0.02. |
| Monte Carlo | `NumericalConvergenceTests` | 40 000 antithetic paths at seed 17: the Black-Scholes price lies inside the reported 95% interval. |
| Implied volatility | `ImpliedVolatilityTests` | Round trip through Black-Scholes recovers 8%, 20% and 65% to 1e-6; a put case at 35% also round-trips. |
| GBM | `ProcessTests` | Terminal mean matches `S e^{mu T}` within 1%; log-return standard deviation matches `sigma sqrt(T)` within 0.01. |
| Ornstein-Uhlenbeck | `ProcessTests` | Exact transition law; simulated stationary standard deviation matches `sigma / sqrt(2 theta)` within 5%. |
| Jump diffusion | `ProcessTests` | Log-return standard deviation exceeds pure diffusion with the same volatility and seed. |
| GARCH(1,1) | `GarchTests` | On a simulated series with `omega = 7.94e-5`, `alpha = 0.08`, `beta = 0.90`: fitted persistence 0.9796 (true 0.98), unconditional volatility 0.939 against a true 0.99 (5% error). |
| EWMA | `EstimatorTests` | `decay = 0` returns the last squared return exactly; a volatility burst raises the estimate more than fivefold. |
| Historical / realised volatility | `EstimatorTests` | Historical matches `numpy.std(ddof=1) * sqrt(252)` exactly; realised is within 15% of it. |
| Kalman local level | `KalmanTests` | Tracks a constant with noise to 0.1; separates a 10-to-20 step change; process variance exceeds observation variance at a step. |
| Gaussian HMM | `HiddenMarkovTests` | Two simulated regimes recovered with > 75% state accuracy; means separated by > 0.03; variance ratio > 5; transition rows sum to 1. |
| Min variance | `AllocationTests` | Matches the analytic two-asset solution `(s2^2 - cov)/(s1^2 + s2^2 - 2cov)` to 1e-6. |
| Risk parity | `AllocationTests` | Inverse-volatility weights `2/3, 1/3` for uncorrelated 10%/20% assets; risk contributions equal to 1e-6. |
| Max Sharpe | `AllocationTests` | Beats equal weights on the same inputs; weights remain long-only and sum to one. |
| Efficient frontier | `AllocationTests` | Starts at the min-variance volatility and rises with return. |
| VaR / CVaR | `RiskMetricTests` | Historical VaR is the interpolated tail quantile (7.75% on the ten-point fixture); CVaR >= VaR on 5000 draws; parametric VaR matches the 1.6449 normal quantile. |
| Max drawdown | `RiskMetricTests` | 50% on a 100 -> 120 -> 60 curve; zero on a monotone curve. |
| Kelly | `KellyTests` | `p=0.55, b=1` gives 0.10; negative edge floors at zero; the cap is enforced. |
| Option payoffs | `StrategyAnalysisTests` | Iron condor max profit 4.00 and max loss -6.00 with breakevens at 86 and 114; straddle breakevens at 89 and 111. |
| Greeks aggregation | `GreeksAggregationTests` | A straddle is delta-neutral only at the forward strike, `K = S e^{(r + sigma^2/2)T}`; short legs flip every Greek sign. |
| Microstructure metrics | `tests/test_quant_microstructure.py` | VWAP, anchored VWAP, volume profile totals, microprice direction, imbalance bounds and participation capping on synthetic fixtures. |

## What is deliberately not validated

- **Any claim about a real market.** No instrument in this deployment has produced
  a tick since the provider began returning HTTP 520. Fitting a GARCH model to
  Deriv candles has not happened, so no volatility forecast here has been scored
  against realised data.
- **Footprint, order flow, option flow, dark pool.** These need trade-level
  aggressor data, option chains or a lawful dark-pool source. The functions are
  tested on fixtures and the registry reports them as `data_required` or
  `unavailable`.
- **Heston, GJR-GARCH, EGARCH, Black-Litterman, American exercise, copulas.**
  Not implemented. No placeholder is marked as done.
- **Market making, volatility selling and quantum research.** These stay in
  research: the arithmetic is verified, the trading claim is not made.

## Reproducing

```bash
cd backend
PYTHONPATH=tests ../.venv/bin/python -m pytest tests/test_quant_indicators.py \
  tests/test_quant_volatility.py tests/test_quant_stochastic.py \
  tests/test_quant_options.py tests/test_quant_portfolio.py \
  tests/test_quant_regimes.py tests/test_quant_microstructure.py \
  tests/test_quant_registry.py tests/test_api_quant.py -q
```

Recorded result at `HEAD` of `phase4b-quant-research`: **138 passed, 57 subtests passed**
(see `docs/testing/TEST_STRATEGY.md` for the full-suite figure).
