# Capability registry (Phase 4B)

This file is generated from `app/quant/registry.py`. It is the only accepted answer to
"is this implemented?". An entry may be marked `implemented` only when the module and the
test named in the entry exist and the test asserts behaviour, not merely importability.

## How to read the statuses

| Status | Meaning |
| --- | --- |
| `implemented` | Code exists and a test checks its numbers or invariants. |
| `partial` | A working part exists; the named capability is not complete. |
| `data_required` | The mathematics exists, but this deployment holds no lawful input. |
| `research_only` | The model is real; the trading claim is explicitly not made. |
| `not_implemented` | No code. Not planned work that has been done. |
| `unavailable` | Blocked by an external source, credential or by design. |

## Summary

Total capabilities: **122**

| Status | Count |
| --- | --- |
| `implemented` | 74 |
| `partial` | 20 |
| `data_required` | 7 |
| `research_only` | 3 |
| `not_implemented` | 16 |
| `unavailable` | 2 |

| Group | Count |
| --- | --- |
| capital | 3 |
| data | 5 |
| education | 3 |
| execution | 6 |
| integrations | 6 |
| knowledge | 3 |
| machine_learning | 5 |
| macro | 3 |
| marketdata | 2 |
| mathematics | 12 |
| options | 6 |
| platform | 2 |
| portfolio | 10 |
| quant | 1 |
| quantum | 3 |
| reliability | 5 |
| research | 16 |
| stocks | 3 |
| trading | 22 |
| volatility | 6 |

## Checklist mapping (Phase 4B section 14)

The 34 checklist items, each mapped to the registry entries that decide its status.
A row is `partial` when its entries disagree; the weaker entry wins.

| Area | Checklist item | Status | Registry entries |
| --- | --- | --- | --- |
| Trading & market structure | Dynamic MA crossover | `partial` | `indicators.moving_averages, strategy.dynamic_ma_crossover` |
| Trading & market structure | Market making and momentum | `partial` | `strategy.market_making, strategy.momentum` |
| Trading & market structure | Breakout and retest | `partial` | `strategy.breakout_retest` |
| Trading & market structure | Liquidity and footprint | `data_required` | `microstructure.footprint, microstructure.liquidity_sweeps` |
| Trading & market structure | Order flow and option flow | `data_required` | `microstructure.footprint, options.flow_implied_correlation` |
| Trading & market structure | VWAP and volume profile | `implemented` | `microstructure.volume_profile` |
| Trading & market structure | Carry trading and dark pool research | `unavailable` | `strategy.carry, microstructure.dark_pool` |
| Quantitative mathematics | Probability and statistics | `partial` | `math.probability_statistics` |
| Quantitative mathematics | Stochastic multivariable calculus | `research_only` | `math.stochastic_calculus` |
| Quantitative mathematics | GBM, OU and Poisson jumps | `implemented` | `math.gbm, math.ornstein_uhlenbeck, math.jump_diffusion` |
| Quantitative mathematics | Black-Scholes and binomial trees | `implemented` | `math.black_scholes, math.binomial_tree` |
| Quantitative mathematics | Finite-difference PDE | `implemented` | `math.finite_difference` |
| Quantitative mathematics | Kalman filter and HMM | `implemented` | `math.kalman, math.hidden_markov` |
| Quantitative mathematics | GARCH(1,1), EWMA and Heston | `partial` | `volatility.garch11, volatility.ewma, volatility.heston` |
| Options & portfolio | European and American options | `partial` | `math.black_scholes, options.american_exercise` |
| Options & portfolio | Option chain and Greeks | `partial` | `options.greeks, volatility.surface` |
| Options & portfolio | Volatility selling and hedging | `partial` | `options.vol_selling_hedging` |
| Options & portfolio | Efficient frontier | `implemented` | `portfolio.efficient_frontier` |
| Options & portfolio | Black-Litterman | `not_implemented` | `portfolio.black_litterman` |
| Options & portfolio | Carhart four-factor | `data_required` | `portfolio.factor_models` |
| Options & portfolio | QAOA portfolio optimisation | `partial` | `quantum.qaoa_qubo` |
| Machine learning & quantum | KNN and SVM RBF | `not_implemented` | `ml.classical` |
| Machine learning & quantum | Neural networks | `not_implemented` | `ml.sequence_models` |
| Machine learning & quantum | XGBoost and ensemble models | `not_implemented` | `ml.classical` |
| Machine learning & quantum | Quantum Monte Carlo | `partial` | `quantum.monte_carlo` |
| Machine learning & quantum | Schroedinger price-dynamics research | `not_implemented` | `quantum.schrodinger_research` |
| Machine learning & quantum | QUBO and quantum-inspired optimisation | `implemented` | `quantum.qaoa_qubo` |
| Professional trading | Trading plan and psychology | `partial` | `education.trading_plan_rules, education.knowledge_base` |
| Professional trading | Entry, exit and confirmation rules | `partial` | `education.trading_plan_rules` |
| Professional trading | Risk/reward and position sizing | `partial` | `portfolio.position_sizing, portfolio.kelly` |
| Professional trading | Trading journal | `not_implemented` | `education.journal` |
| Professional trading | Backtesting and paper trading | `partial` | `research.backtest_engine, research.paper_trading` |
| Professional trading | Growth and scalability plan | `not_implemented` | `portfolio.growth_planning` |
| Professional trading | Strategy improvement and rollback | `partial` | `research.strategy_versioning` |

## Entries

### capital

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `capital.classification` | Nine non-overlapping capital classes with risk, concurrency and edge thresholds | `implemented` | `app.capital.classes` | `tests/test_capital_intelligence.py` | an equity figure in Decimal |
| `capital.micro_eligibility` | TRADE / WAIT / NOT_FEASIBLE / BLOCKED with reasons for one proposed trade | `implemented` | `app.capital.eligibility` | `tests/test_capital_intelligence.py` | equity, price, stop, expected edge, venue rules |
| `capital.dynamic_risk` | Risk budget scaled by regime, volatility, drawdown and data age, floored at 0.25x | `implemented` | `app.capital.dynamic_risk` | `tests/test_execution_authorization.py` | a capital position and a validated MarketCondition |

### data

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `data.bar_contracts` | Point-in-time OHLCV and trade contracts with mandatory provenance | `implemented` | `app.marketdata.contracts` | `tests/test_marketdata_contracts.py` | OHLCV bars |
| `data.bar_validation` | Gap, duplicate, ordering, range, volume and partial-dataset validation | `implemented` | `app.marketdata.validate` | `tests/test_marketdata_contracts.py` | OHLCV bars |
| `data.bar_store` | Idempotent SQLite bar store with coverage and gap queries | `implemented` | `app.marketdata.store` | `tests/test_marketdata_pipeline.py` | OHLCV bars |
| `data.feed_health` | Feed state machine with measured latency and staleness | `implemented` | `app.marketdata.feed` | `tests/test_marketdata_pipeline.py` | a live bar stream |
| `data.provider_matrix` | Per-venue capability matrix with evidence and blocked states | `implemented` | `app.marketdata.providers` | `tests/test_marketdata_pipeline.py` | none |

### education

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `education.knowledge_base` | Trading knowledge base and professional trading plans | `not_implemented` | `none` | `none` | none |
| `education.trading_plan_rules` | Entry, exit and confirmation rules | `partial` | `app.research.strategies` | `tests/test_research_backtest.py` | none |
| `education.journal` | Trading journal | `not_implemented` | `none` | `none` | none |

### execution

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `execution.live_orders` | Live order submission | `partial` | `app.execution.live_gateway` | `tests/test_live_gateway.py` | a venue adapter, an API route, and owner approval to open the live gate |
| `execution.native_kernel` | C++ book-walk and pre-trade kernel with a Python reference and parity tests | `implemented` | `app.execution.native_kernel` | `tests/test_execution_native_kernel.py` | a sorted book, or packed int64 arrays |
| `execution.authorization_gate` | Eligibility, dynamic risk and the kernel screen before any order row exists | `implemented` | `app.execution.authorization` | `tests/test_execution_authorization.py` | an OrderIntent plus a RiskContext, or an explicit request |
| `execution.venue_http_submission_states` | Submission states instead of blind retries: an order POST is never sent twice | `partial` | `app.venue_http` | `tests/test_pr11_integrations.py` | wiring into the execution gateway before any live route uses it |
| `instruments.audit_currency` | Quote currency resolved from metadata; unknown stays unknown instead of defaulting to USD | `implemented` | `app.instruments.currency` | `tests/test_audit_currency.py` | instrument catalogue for symbols whose quote is not inferable from a known suffix |
| `execution.live_gateway` | One live execution path: ownership, live gate, idempotency, atomic hourly cap, states, reconcile | `partial` | `app.execution.live_gateway` | `tests/test_live_gateway.py` | real demo credentials and egress; the Bybit demo adapter exists but has never spoken to the venue |

### integrations

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `integrations.bybit_client` | Bybit v5 client with validated responses, cursor pagination and client order ids | `partial` | `app.bybit` | `tests/test_pr11_integrations.py` | BYBIT_API_KEY/BYBIT_API_SECRET or the demo pair, plus wiring into the execution gateway |
| `integrations.mt5_bridge` | MT5 bridge client and reference bridge with Decimal money and a non-crashing HMAC check | `partial` | `app.mt5_bridge, integrations/mt5_bridge/bridge.py` | `tests/test_pr11_integrations.py` | a Windows host running the MT5 terminal and the bridge, plus MT5_BRIDGE_SECRET |
| `accounts.permission_scopes` | Scope-by-scope permissions and connection methods derived from the one venue catalogue | `implemented` | `app.accounts.scopes` | `tests/test_connection_scopes.py` | connector adapters that can actually exercise each scope |
| `accounts.environments` | Demo and live separated by credential, endpoint and an owner-controlled activation ladder | `implemented` | `app.accounts.environments` | `tests/test_environments.py` | a live credential and egress to a live endpoint before any state above LIVE_READY is real |
| `integrations.bybit_demo_adapter` | Bybit v5 order adapter behind the gateway: submit, lookup, honest submission states | `implemented` | `app.execution.bybit_adapter` | `tests/test_bybit_adapter.py` | BYBIT_DEMO_API_KEY/SECRET and egress to api-demo.bybit.com for any real verification |
| `integrations.binance_adapter` | Binance Spot adapter (testnet/live): signing, submission, lookup, honest failure states | `implemented` | `app.execution.binance_adapter` | `tests/test_binance_adapter.py` | BINANCE_TESTNET_API_KEY/SECRET and egress to testnet.binance.vision for any real check |

### knowledge

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `knowledge.rag_local` | Extractive retrieval with citations, freshness and a refusal threshold | `implemented` | `app.knowledge.rag` | `tests/test_knowledge_arbitrage.py` | ingested documents with source metadata |
| `knowledge.embeddings_hashing` | Deterministic local embedding, executed and reproducible | `implemented` | `app.knowledge.embeddings` | `tests/test_knowledge_arbitrage.py` | none |
| `knowledge.llm_router` | Capability-based routing that admits when no model is configured | `implemented` | `app.knowledge.router` | `tests/test_knowledge_arbitrage.py` | a configured provider credential for any model to be selectable |

### machine_learning

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `ml.classical` | KNN, SVM (RBF), random forest, gradient boosting and regression | `not_implemented` | `none` | `none` | OHLCV bars |
| `ml.clustering` | K-means, hierarchical clustering, PCA and regime clustering | `not_implemented` | `none` | `none` | OHLCV bars |
| `ml.sequence_models` | LSTM, GRU and transformer forecasting | `not_implemented` | `none` | `none` | OHLCV bars |
| `ml.quantum_kernels` | Variational quantum classifier and quantum kernel methods | `implemented` | `app.quantum.qml` | `tests/test_quantum_qml.py` | none |
| `ml.model_registry` | Model registry, versioning and champion-challenger | `partial` | `app.intelligence.champion; app.models.StrategyChampionEvent` | `tests/test_intelligence.py` | a validated evaluation to promote |

### macro

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `macro.indicators` | Macroeconomic indicators, rates and the economic calendar | `unavailable` | `none` | `none` | macroeconomic releases and revisions |
| `macro.cross_asset` | Cross-asset correlation and risk-on/risk-off | `data_required` | `app.quant.portfolio: portfolio_volatility` | `tests/test_quant_portfolio.py` | synchronised multi-asset history |
| `actuarial.life_mortality` | Actuarial present value and mortality models | `not_implemented` | `none` | `none` | mortality tables and discount curves |

### marketdata

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `marketdata.stream_contract` | Five venue adapters, a supervisor with honest status and a quality-checked pipeline | `implemented` | `app.marketdata.streams.base` | `tests/test_marketdata_streams.py` | a transport and a symbol list |
| `marketdata.live_stream_verification` | Read-only live verification that parses a real message before claiming a feed | `implemented` | `app.marketdata.streams.providers` | `tests/test_marketdata_streams.py` | network access to the venue from the deployment host |

### mathematics

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `math.gbm` | Geometric Brownian Motion | `implemented` | `app.quant.stochastic: gbm_paths` | `tests/test_quant_stochastic.py` | none |
| `math.ornstein_uhlenbeck` | Ornstein-Uhlenbeck mean reversion | `implemented` | `app.quant.stochastic: ou_paths` | `tests/test_quant_stochastic.py` | none |
| `math.jump_diffusion` | Poisson jumps and jump diffusion | `implemented` | `app.quant.stochastic: jump_diffusion_paths` | `tests/test_quant_stochastic.py` | none |
| `math.black_scholes` | Black-Scholes-Merton price and Greeks | `implemented` | `app.quant.stochastic: black_scholes` | `tests/test_quant_stochastic.py` | none |
| `math.binomial_tree` | Binomial option pricing tree | `implemented` | `app.quant.stochastic: binomial_price` | `tests/test_quant_stochastic.py` | none |
| `math.finite_difference` | Finite-difference PDE pricing | `implemented` | `app.quant.stochastic: pde_price` | `tests/test_quant_stochastic.py` | none |
| `math.monte_carlo` | Monte Carlo simulation and pricing | `implemented` | `app.quant.stochastic: monte_carlo_european` | `tests/test_quant_stochastic.py` | none |
| `math.kalman` | Kalman filter state estimation | `implemented` | `app.quant.regimes: kalman_local_level` | `tests/test_quant_regimes.py` | none |
| `math.hidden_markov` | Hidden Markov regime detection | `implemented` | `app.quant.regimes: gaussian_hmm_fit` | `tests/test_quant_regimes.py` | none |
| `math.copulas` | Copulas and multivariate dependence | `not_implemented` | `none` | `none` | none |
| `math.stochastic_calculus` | Ito calculus and SDE solution methods | `research_only` | `app.quant.stochastic` | `tests/test_quant_stochastic.py` | none |
| `math.probability_statistics` | Probability and statistics toolkit | `partial` | `app.quant.stochastic: normal_cdf, normal_pdf; app.quant.volatility` | `tests/test_quant_stochastic.py` | none |

### options

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `options.greeks` | Delta, gamma, theta, vega, rho and higher-order Greeks | `implemented` | `app.quant.stochastic: black_scholes` | `tests/test_quant_stochastic.py` | none |
| `options.payoff_analysis` | Payoff diagrams, max loss, breakevens | `implemented` | `app.quant.options` | `tests/test_quant_options.py` | none |
| `options.strategies` | Straddles, strangles, spreads and iron condors | `partial` | `app.quant.options: straddle, strangle, iron_condor` | `tests/test_quant_options.py` | option chain with strikes, expiries and quotes |
| `options.max_pain_put_call` | Max pain and put/call ratio | `implemented` | `app.quant.options: max_pain, put_call_ratio` | `tests/test_quant_options.py` | option chain with strikes, expiries and quotes |
| `options.american_exercise` | American options and early exercise | `not_implemented` | `none` | `none` | option chain with strikes, expiries and quotes |
| `options.vol_selling_hedging` | Volatility selling and hedging | `partial` | `app.quant.options; app.quant.stochastic: black_scholes` | `tests/test_quant_options.py` | option chain with strikes, expiries and quotes |

### platform

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `commands.registry` | Allowlisted command registry with per-command permission and honest refusals | `implemented` | `app.commands.registry` | `tests/test_commands.py` | none |
| `commands.environment_inventory` | Host inventory produced by executing each tool, not by trusting a config file | `implemented` | `app.environment.probe` | `scripts/environment_inventory.py` | none |

### portfolio

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `portfolio.var_cvar` | VaR, CVaR and expected shortfall | `implemented` | `app.quant.portfolio` | `tests/test_quant_portfolio.py` | return series |
| `portfolio.drawdown_ruin` | Maximum drawdown and risk of ruin | `implemented` | `app.quant.portfolio: max_drawdown; app.research.metrics: risk_of_ruin` | `tests/test_quant_portfolio.py` | equity curve |
| `portfolio.kelly` | Kelly sizing with conservative constraints | `implemented` | `app.quant.portfolio: kelly_fraction` | `tests/test_quant_portfolio.py` | none |
| `portfolio.efficient_frontier` | Efficient frontier and mean-variance optimisation | `implemented` | `app.quant.portfolio: efficient_frontier, min_variance_weights` | `tests/test_quant_portfolio.py` | expected returns and covariance |
| `portfolio.max_sharpe_risk_parity` | Maximum Sharpe and risk parity portfolios | `implemented` | `app.quant.portfolio: max_sharpe_weights, risk_parity_weights` | `tests/test_quant_portfolio.py` | expected returns and covariance |
| `portfolio.black_litterman` | Black-Litterman model | `not_implemented` | `none` | `none` | market caps and views |
| `portfolio.factor_models` | Carhart four-factor and Fama-French factors | `data_required` | `none` | `none` | historical factor returns and universe membership |
| `portfolio.monte_carlo` | Monte Carlo portfolio simulation and stress testing | `partial` | `app.research.backtest: _monte_carlo; app.quant.stochastic` | `tests/test_research_backtest.py` | a validated strategy and its trade history |
| `portfolio.position_sizing` | Risk/reward and position sizing | `partial` | `app.quant.portfolio: kelly_fraction; app.orchestration.risk_guardian` | `tests/test_quant_portfolio.py` | none |
| `portfolio.growth_planning` | Capital growth and scalability planning | `not_implemented` | `none` | `none` | none |

### quant

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `quant.arbitrage_net_edge` | Net-edge arbitrage with fees, slippage, depth, staleness and lot constraints | `implemented` | `app.quant.arbitrage` | `tests/test_knowledge_arbitrage.py` | live bid/ask books from at least two venues for real evaluation |

### quantum

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `quantum.qaoa_qubo` | QAOA, QUBO and Ising formulation | `implemented` | `app.quantum.optimization` | `tests/test_quantum_optimization.py` | none |
| `quantum.monte_carlo` | Quantum and quantum-inspired Monte Carlo | `partial` | `app.quantum.optimization: simulated_annealing_minimise` | `tests/test_quantum_optimization.py` | none |
| `quantum.schrodinger_research` | Schroedinger-equation price-dynamics research | `not_implemented` | `none` | `none` | none |

### reliability

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `reliability.loss_diagnosis` | Classify a closed trade: normal loss, regime mismatch, degradation, execution, data, reasoning, risk breach, infrastructure, or undetermined | `implemented` | `app.reliability.losses` | `tests/test_reliability_losses.py` | a LossEvidence record with validated ranges |
| `reliability.instruction_discipline` | Seven-level instruction hierarchy where a lower level cannot widen a restriction | `implemented` | `app.reliability.discipline` | `tests/test_reliability_losses.py` | an instruction set including the security and legal rule |
| `reliability.component_watchdog` | Silence, missed tasks, stale data, errors, latency, resources and drift become findings | `implemented` | `app.reliability.watchdog` | `tests/test_reliability_extended.py` | component reports with timezone-aware timestamps |
| `reliability.connector_readiness` | Fifteen independent connector checks; authentication is not trading readiness | `implemented` | `app.reliability.readiness` | `tests/test_reliability_extended.py` | a ConnectorChecks record from read-only or demo verification |
| `reliability.safe_response` | Automatic responses are downward only, and uncertain fills are reconciled first | `implemented` | `app.reliability.readiness` | `tests/test_reliability_extended.py` | a diagnosis kind and the actions the deployment actually offers |

### research

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `research.parameter_sweep` | Walk-forward parameter sweep over the moving-average crossover | `implemented` | `app.research.sweep` | `tests/test_research_sweep.py` | OHLCV bars |
| `research.backtest_engine` | Backtesting, walk-forward, Monte Carlo and sensitivity | `implemented` | `app.research.backtest` | `tests/test_research_backtest.py` | OHLCV bars |
| `research.capability_evaluation` | Score intelligence components against cases with known answers | `partial` | `app.validation.capability` | `tests/test_learning_and_capability.py` | a real dataset version |
| `research.model_lifecycle` | Chronological splits, a deterministic trainer and gated model promotion | `partial` | `app.learning.lifecycle` | `tests/test_learning_and_capability.py` | an approved dataset to train on |
| `research.observed_funding` | Observed per-settlement funding charged inside the backtest | `data_required` | `app.research.funding` | `tests/test_research_backtest.py` | an approved provider funding history |
| `research.replay_validation` | Replay validation on recorded data | `partial` | `app.validation.replay` | `tests/test_validation_center.py` | a recorded dataset version |
| `research.paper_trading` | Paper trading | `partial` | `app.execution.modes` | `tests/test_execution_modes.py` | a strategy and provider data |
| `research.strategy_versioning` | Strategy improvement and rollback | `partial` | `app.intelligence.champion` | `tests/test_intelligence.py` | a validated evaluation to promote |
| `costs.transaction_model` | Fees, half-spread and square-root market impact | `implemented` | `app.quant.costs` | `tests/test_costs.py` | venue fee schedule, quoted spread and a participation estimate |
| `statistics.cointegration` | Engle-Granger cointegration with ADF, hedge ratio and half-life | `implemented` | `app.quant.cointegration` | `tests/test_cointegration.py` | two positive price series of at least 60 observations |
| `statistics.monte_carlo` | Block-bootstrap Monte Carlo with drawdown, terminal and ruin distributions | `implemented` | `app.quant.montecarlo` | `tests/test_montecarlo_overfitting.py` | a return series of at least 30 observations |
| `statistics.deflated_sharpe` | Probabilistic and deflated Sharpe ratio, expected maximum and PBO | `implemented` | `app.quant.overfitting` | `tests/test_montecarlo_overfitting.py` | a return series, plus the number of trials for deflation; a matrix for PBO |
| `statistics.regime_hmm` | Gaussian hidden Markov regimes with transition matrix and filtered probabilities | `implemented` | `app.quant.regimes_hmm` | `tests/test_regimes_kalman_evt.py` | univariate or multivariate series, at least 100 observations |
| `statistics.kalman_filter` | Kalman-filtered dynamic intercept and slope | `implemented` | `app.quant.kalman` | `tests/test_regimes_kalman_evt.py` | y and x series of at least 60 observations |
| `risk.tail_evt` | Generalised Pareto tail with VaR and expected shortfall | `implemented` | `app.quant.evt` | `tests/test_regimes_kalman_evt.py` | a loss series of at least 100 observations with at least 20 exceedances |
| `research.hypothesis_gate` | Pre-registered hypotheses with an evidence gate that can refuse | `implemented` | `app.research.hypotheses` | `tests/test_research_hypotheses.py` | out-of-sample, cost-inclusive, deflated evidence from at least two datasets |

### stocks

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `stocks.exchange_registry` | Thirty-three global exchanges with per-market capability and a tracking-only guard | `implemented` | `app.stocks.exchanges` | `tests/test_stocks.py` | nothing; the registry is declarative |
| `stocks.holdings_ledger` | Holdings as dated transactions with FIFO cost basis and labelled prices | `implemented` | `app.stocks.holdings` | `tests/test_stocks.py` | transactions, quotes and dated FX rates |
| `stocks.data_sources` | Source registry with licence, delay, failover and named failures | `implemented` | `app.stocks.sources` | `tests/test_stocks.py` | a provisioned feed per source key |

### trading

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `indicators.moving_averages` | SMA, EMA, WMA, HMA and VWMA | `implemented` | `app.quant.indicators` | `tests/test_quant_indicators.py` | OHLCV bars |
| `indicators.adaptive_averages` | DEMA, TEMA and KAMA adaptive moving averages | `implemented` | `app.quant.indicators` | `tests/test_quant_indicators.py` | OHLCV bars |
| `indicators.oscillators` | RSI, Stochastic oscillator and MACD | `implemented` | `app.quant.indicators` | `tests/test_quant_indicators.py` | OHLCV bars |
| `indicators.trend_system` | ADX with +DI/-DI, Aroon, Ichimoku and Donchian channels | `implemented` | `app.quant.indicators` | `tests/test_quant_indicators.py` | OHLCV bars |
| `indicators.volatility_bands` | Bollinger bands and Keltner channels | `implemented` | `app.quant.indicators` | `tests/test_quant_indicators.py` | OHLCV bars |
| `indicators.volume_flow` | VWAP, anchored VWAP and on-balance volume | `implemented` | `app.quant.indicators` | `tests/test_quant_indicators.py` | OHLCV bars |
| `strategy.dynamic_ma_crossover` | Dynamic moving average crossover | `partial` | `app.research.strategies (trend family) + app.quant.indicators + app.research.sweep` | `tests/test_research_sweep.py` | OHLCV bars |
| `strategy.momentum` | Momentum trading | `implemented` | `app.research.strategies: momentum family` | `tests/test_research_backtest.py` | OHLCV bars |
| `strategy.trend_following` | Trend following | `implemented` | `app.research.strategies: trend family` | `tests/test_research_backtest.py` | OHLCV bars |
| `strategy.mean_reversion` | Mean reversion | `implemented` | `app.research.strategies: mean_reversion family` | `tests/test_research_backtest.py` | OHLCV bars |
| `strategy.breakout_retest` | Breakout and breakout-retest | `partial` | `app.research.strategies: breakout family` | `tests/test_research_backtest.py` | OHLCV bars |
| `strategy.market_making` | Market making | `research_only` | `app.quant.microstructure (spread, imbalance, microprice)` | `tests/test_quant_microstructure.py` | level-2 book snapshots |
| `strategy.pairs_spread` | Pairs and spread trading | `not_implemented` | `none` | `none` | OHLCV bars |
| `strategy.carry` | Carry trading | `not_implemented` | `none` | `none` | funding rates and swap/interest data |
| `microstructure.spread_depth` | Bid/ask spread, depth imbalance and microprice | `implemented` | `app.quant.microstructure` | `tests/test_quant_microstructure.py` | level-2 book snapshots |
| `microstructure.footprint` | Footprint, bid/ask volume delta and order flow | `data_required` | `app.quant.microstructure: order_flow_imbalance` | `tests/test_quant_microstructure.py` | trade-level prints with aggressor side |
| `microstructure.volume_profile` | VWAP, anchored VWAP, volume profile and point of control | `implemented` | `app.quant.microstructure` | `tests/test_quant_microstructure.py` | OHLCV bars |
| `microstructure.impact_slippage` | Market impact, slippage and execution cost | `research_only` | `app.quant.microstructure: slippage_bps, execution_cost_bps` | `tests/test_quant_microstructure.py` | real fills to calibrate |
| `microstructure.dark_pool` | Dark pool transaction analysis | `unavailable` | `none` | `none` | lawful dark-pool or off-book transaction data |
| `microstructure.liquidity_sweeps` | Liquidity detection and sweeps | `not_implemented` | `none` | `none` | level-2 book snapshots |
| `options.flow_implied_correlation` | Option flow and implied correlation index | `data_required` | `none` | `none` | option chain with strikes, expiries and quotes |
| `volatility.vix_seasonality` | VIX level and seasonality | `data_required` | `none` | `none` | VIX history |

### volatility

| Key | Capability | Status | Implementation | Evidence | Data requirement |
| --- | --- | --- | --- | --- | --- |
| `volatility.historical_realized` | Historical and realised volatility | `implemented` | `app.quant.volatility` | `tests/test_quant_volatility.py` | OHLCV bars |
| `volatility.ewma` | EWMA volatility | `implemented` | `app.quant.volatility: ewma_volatility` | `tests/test_quant_volatility.py` | OHLCV bars |
| `volatility.garch11` | GARCH(1,1) with forecast and confidence interval | `implemented` | `app.quant.volatility: garch11_fit` | `tests/test_quant_volatility.py` | OHLCV bars |
| `volatility.gjr_egarch` | GJR-GARCH and EGARCH (leverage asymmetry) | `not_implemented` | `none` | `none` | OHLCV bars |
| `volatility.heston` | Heston stochastic volatility and calibration | `not_implemented` | `none` | `none` | option chain with strikes, expiries and quotes |
| `volatility.surface` | Volatility surface, smile, skew and term structure | `data_required` | `app.quant.stochastic: implied_volatility` | `tests/test_quant_stochastic.py` | option chain with strikes, expiries and quotes |

## Notes worth reading before quoting a number

- Every model here is a function of data the caller passes in. None of them fetches a
  price, and none of them places an order.
- No capability in this registry has been applied to live Deriv data, because the
  provider has been returning HTTP 520 (blocker B1). The numerical evidence is
  reference values, closed-form cross-checks and simulated series, as recorded in
  `docs/quant/NUMERICAL_VALIDATION.md`.
- `execution.live_orders` is `unavailable` by design, not by omission.
