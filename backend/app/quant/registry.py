"""Capability registry: what exists, what needs data, what does not exist.

The registry is the answer to "is this implemented?" that cannot be given by a
dashboard label or a class name. An entry is ``implemented`` only when the code
exists and a test asserts its behaviour; ``data_required`` means the maths is
available but this deployment holds no lawful input for it; ``research_only``
means the mathematics is real and the trading claim is not.

Every entry names the module and the test that back it. If either disappears,
the entry is wrong.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict


class Status(StrEnum):
    IMPLEMENTED = "implemented"
    PARTIAL = "partial"
    DATA_REQUIRED = "data_required"
    RESEARCH_ONLY = "research_only"
    NOT_IMPLEMENTED = "not_implemented"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Capability:
    key: str
    group: str
    title: str
    status: Status
    implementation: str
    evidence: str
    data_requirement: str = "none"
    notes: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "key": self.key,
            "group": self.group,
            "title": self.title,
            "status": self.status.value,
            "implementation": self.implementation,
            "evidence": self.evidence,
            "data_requirement": self.data_requirement,
            "notes": self.notes,
        }


_NONE = "none"
_OHLCV = "OHLCV bars"
_TRADES = "trade-level prints with aggressor side"
_BOOK = "level-2 book snapshots"
_OPTIONS = "option chain with strikes, expiries and quotes"
_FACTORS = "historical factor returns and universe membership"
_MACRO = "macroeconomic releases and revisions"
_DARK = "lawful dark-pool or off-book transaction data"

CAPABILITIES: tuple[Capability, ...] = (
    # Trading and market structure
    Capability(
        "indicators.moving_averages",
        "trading",
        "SMA, EMA, WMA, HMA and VWMA",
        Status.IMPLEMENTED,
        "app.quant.indicators",
        "tests/test_quant_indicators.py",
        _OHLCV,
        "Warm-up bars are NaN-padded, so alignment cannot hide look-ahead.",
    ),
    Capability(
        "indicators.adaptive_averages",
        "trading",
        "DEMA, TEMA and KAMA adaptive moving averages",
        Status.IMPLEMENTED,
        "app.quant.indicators",
        "tests/test_quant_indicators.py",
        _OHLCV,
        "Reduced-lag averages and Kaufman's efficiency-ratio average. Warm-up is "
        "NaN-padded like every other indicator.",
    ),
    Capability(
        "indicators.oscillators",
        "trading",
        "RSI, Stochastic oscillator and MACD",
        Status.IMPLEMENTED,
        "app.quant.indicators",
        "tests/test_quant_indicators.py",
        _OHLCV,
        "Wilder smoothing for RSI and the directional averages. A zero-range "
        "stochastic window yields NaN rather than an invented 50.",
    ),
    Capability(
        "indicators.trend_system",
        "trading",
        "ADX with +DI/-DI, Aroon, Ichimoku and Donchian channels",
        Status.IMPLEMENTED,
        "app.quant.indicators",
        "tests/test_quant_indicators.py",
        _OHLCV,
        "Ichimoku spans are displaced forward so they cannot leak the future, and "
        "the lagging span is deliberately not returned.",
    ),
    Capability(
        "indicators.volatility_bands",
        "trading",
        "Bollinger bands and Keltner channels",
        Status.IMPLEMENTED,
        "app.quant.indicators",
        "tests/test_quant_indicators.py",
        _OHLCV,
        "Bollinger uses the population deviation; %B is NaN when the band has no "
        "width instead of dividing by zero.",
    ),
    Capability(
        "indicators.volume_flow",
        "trading",
        "VWAP, anchored VWAP and on-balance volume",
        Status.IMPLEMENTED,
        "app.quant.indicators",
        "tests/test_quant_indicators.py",
        _OHLCV,
        "Anchored VWAP restarts at a caller-supplied bar; zero volume yields NaN, not zero.",
    ),
    Capability(
        "strategy.dynamic_ma_crossover",
        "trading",
        "Dynamic moving average crossover",
        Status.PARTIAL,
        "app.research.strategies (trend family) + app.quant.indicators + app.research.sweep",
        "tests/test_research_sweep.py",
        _OHLCV,
        "Crossover is computed for any SMA pair and the fast/slow grid is searched "
        "with walk-forward evaluation and multiple-testing caveats "
        "(app.research.sweep). MA-type variation in the signal and regime "
        "conditioning are not implemented.",
    ),
    Capability(
        "strategy.momentum",
        "trading",
        "Momentum trading",
        Status.IMPLEMENTED,
        "app.research.strategies: momentum family",
        "tests/test_research_backtest.py",
        _OHLCV,
    ),
    Capability(
        "strategy.trend_following",
        "trading",
        "Trend following",
        Status.IMPLEMENTED,
        "app.research.strategies: trend family",
        "tests/test_research_backtest.py",
        _OHLCV,
    ),
    Capability(
        "strategy.mean_reversion",
        "trading",
        "Mean reversion",
        Status.IMPLEMENTED,
        "app.research.strategies: mean_reversion family",
        "tests/test_research_backtest.py",
        _OHLCV,
    ),
    Capability(
        "strategy.breakout_retest",
        "trading",
        "Breakout and breakout-retest",
        Status.PARTIAL,
        "app.research.strategies: breakout family",
        "tests/test_research_backtest.py",
        _OHLCV,
        "Channel breakout is implemented; the retest confirmation is not.",
    ),
    Capability(
        "strategy.market_making",
        "trading",
        "Market making",
        Status.RESEARCH_ONLY,
        "app.quant.microstructure (spread, imbalance, microprice)",
        "tests/test_quant_microstructure.py",
        _BOOK,
        "Quoting logic needs a book feed and an execution path. Neither exists, "
        "and market making is a high-risk activity that stays in research.",
    ),
    Capability(
        "strategy.pairs_spread",
        "trading",
        "Pairs and spread trading",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OHLCV,
        "Cointegration and spread construction are not implemented.",
    ),
    Capability(
        "strategy.carry",
        "trading",
        "Carry trading",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        "funding rates and swap/interest data",
        "Carry needs funding or swap data per venue and instrument.",
    ),
    Capability(
        "microstructure.spread_depth",
        "trading",
        "Bid/ask spread, depth imbalance and microprice",
        Status.IMPLEMENTED,
        "app.quant.microstructure",
        "tests/test_quant_microstructure.py",
        _BOOK,
        "Computation verified on synthetic books; no real book feed exists yet.",
    ),
    Capability(
        "microstructure.footprint",
        "trading",
        "Footprint, bid/ask volume delta and order flow",
        Status.DATA_REQUIRED,
        "app.quant.microstructure: order_flow_imbalance",
        "tests/test_quant_microstructure.py",
        _TRADES,
        "Aggressor imbalance is computed when the caller supplies signed volume. "
        "Deriv's tick feed does not carry an aggressor side.",
    ),
    Capability(
        "microstructure.volume_profile",
        "trading",
        "VWAP, anchored VWAP, volume profile and point of control",
        Status.IMPLEMENTED,
        "app.quant.microstructure",
        "tests/test_quant_microstructure.py",
        _OHLCV,
    ),
    Capability(
        "microstructure.impact_slippage",
        "trading",
        "Market impact, slippage and execution cost",
        Status.RESEARCH_ONLY,
        "app.quant.microstructure: slippage_bps, execution_cost_bps",
        "tests/test_quant_microstructure.py",
        "real fills to calibrate",
        "The square-root impact model is an assumption until calibrated on fills.",
    ),
    Capability(
        "microstructure.dark_pool",
        "trading",
        "Dark pool transaction analysis",
        Status.UNAVAILABLE,
        "none",
        "none",
        _DARK,
        "No lawful, accessible dark-pool source is configured.",
    ),
    Capability(
        "microstructure.liquidity_sweeps",
        "trading",
        "Liquidity detection and sweeps",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _BOOK,
    ),
    Capability(
        "options.flow_implied_correlation",
        "trading",
        "Option flow and implied correlation index",
        Status.DATA_REQUIRED,
        "none",
        "none",
        _OPTIONS,
        "Needs index and single-name option chains with open interest.",
    ),
    Capability(
        "volatility.vix_seasonality",
        "trading",
        "VIX level and seasonality",
        Status.DATA_REQUIRED,
        "none",
        "none",
        "VIX history",
        "No volatility index history is held; Deriv indices have no VIX.",
    ),
    # Volatility
    Capability(
        "volatility.historical_realized",
        "volatility",
        "Historical and realised volatility",
        Status.IMPLEMENTED,
        "app.quant.volatility",
        "tests/test_quant_volatility.py",
        _OHLCV,
    ),
    Capability(
        "volatility.ewma",
        "volatility",
        "EWMA volatility",
        Status.IMPLEMENTED,
        "app.quant.volatility: ewma_volatility",
        "tests/test_quant_volatility.py",
        _OHLCV,
    ),
    Capability(
        "volatility.garch11",
        "volatility",
        "GARCH(1,1) with forecast and confidence interval",
        Status.IMPLEMENTED,
        "app.quant.volatility: garch11_fit",
        "tests/test_quant_volatility.py",
        _OHLCV,
        "Recovers known parameters on simulated series; compared against EWMA.",
    ),
    Capability(
        "volatility.gjr_egarch",
        "volatility",
        "GJR-GARCH and EGARCH (leverage asymmetry)",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OHLCV,
    ),
    Capability(
        "volatility.heston",
        "volatility",
        "Heston stochastic volatility and calibration",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OPTIONS,
        "Calibration requires an option surface; none is available.",
    ),
    Capability(
        "volatility.surface",
        "volatility",
        "Volatility surface, smile, skew and term structure",
        Status.DATA_REQUIRED,
        "app.quant.stochastic: implied_volatility",
        "tests/test_quant_stochastic.py",
        _OPTIONS,
        "Single-option implied volatility works; a surface needs a chain.",
    ),
    # Mathematics
    Capability(
        "math.gbm",
        "mathematics",
        "Geometric Brownian Motion",
        Status.IMPLEMENTED,
        "app.quant.stochastic: gbm_paths",
        "tests/test_quant_stochastic.py",
        _NONE,
    ),
    Capability(
        "math.ornstein_uhlenbeck",
        "mathematics",
        "Ornstein-Uhlenbeck mean reversion",
        Status.IMPLEMENTED,
        "app.quant.stochastic: ou_paths",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Exact transition law, not an Euler approximation.",
    ),
    Capability(
        "math.jump_diffusion",
        "mathematics",
        "Poisson jumps and jump diffusion",
        Status.IMPLEMENTED,
        "app.quant.stochastic: jump_diffusion_paths",
        "tests/test_quant_stochastic.py",
        _NONE,
    ),
    Capability(
        "math.black_scholes",
        "mathematics",
        "Black-Scholes-Merton price and Greeks",
        Status.IMPLEMENTED,
        "app.quant.stochastic: black_scholes",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Checked against published values for the standard 100/100/5%/20%/1y case.",
    ),
    Capability(
        "math.binomial_tree",
        "mathematics",
        "Binomial option pricing tree",
        Status.IMPLEMENTED,
        "app.quant.stochastic: binomial_price",
        "tests/test_quant_stochastic.py",
        _NONE,
    ),
    Capability(
        "math.finite_difference",
        "mathematics",
        "Finite-difference PDE pricing",
        Status.IMPLEMENTED,
        "app.quant.stochastic: pde_price",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Crank-Nicolson; convergence to Black-Scholes is asserted.",
    ),
    Capability(
        "math.monte_carlo",
        "mathematics",
        "Monte Carlo simulation and pricing",
        Status.IMPLEMENTED,
        "app.quant.stochastic: monte_carlo_european",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Antithetic variates; price asserted against Black-Scholes within its interval.",
    ),
    Capability(
        "math.kalman",
        "mathematics",
        "Kalman filter state estimation",
        Status.IMPLEMENTED,
        "app.quant.regimes: kalman_local_level",
        "tests/test_quant_regimes.py",
        _NONE,
    ),
    Capability(
        "math.hidden_markov",
        "mathematics",
        "Hidden Markov regime detection",
        Status.IMPLEMENTED,
        "app.quant.regimes: gaussian_hmm_fit",
        "tests/test_quant_regimes.py",
        _NONE,
        "Recovers two simulated regimes; a label is a summary, not a forecast.",
    ),
    Capability(
        "math.copulas",
        "mathematics",
        "Copulas and multivariate dependence",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _NONE,
    ),
    Capability(
        "math.stochastic_calculus",
        "mathematics",
        "Ito calculus and SDE solution methods",
        Status.RESEARCH_ONLY,
        "app.quant.stochastic",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Discretisations are implemented and tested; there is no symbolic Ito layer.",
    ),
    # Options
    Capability(
        "options.greeks",
        "options",
        "Delta, gamma, theta, vega, rho and higher-order Greeks",
        Status.IMPLEMENTED,
        "app.quant.stochastic: black_scholes",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Vanna, volga and charm are included and sign-checked.",
    ),
    Capability(
        "options.payoff_analysis",
        "options",
        "Payoff diagrams, max loss, breakevens",
        Status.IMPLEMENTED,
        "app.quant.options",
        "tests/test_quant_options.py",
        _NONE,
        "Unbounded profit and loss are reported, not clipped to the grid.",
    ),
    Capability(
        "options.strategies",
        "options",
        "Straddles, strangles, spreads and iron condors",
        Status.PARTIAL,
        "app.quant.options: straddle, strangle, iron_condor",
        "tests/test_quant_options.py",
        _OPTIONS,
        "Construction and payoff analytics exist; live chain pricing and margin requirements do not.",
    ),
    Capability(
        "options.max_pain_put_call",
        "options",
        "Max pain and put/call ratio",
        Status.IMPLEMENTED,
        "app.quant.options: max_pain, put_call_ratio",
        "tests/test_quant_options.py",
        _OPTIONS,
        "Computed from open interest the caller supplies.",
    ),
    Capability(
        "options.american_exercise",
        "options",
        "American options and early exercise",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OPTIONS,
        "The binomial tree prices European payoffs only.",
    ),
    # Portfolio and risk
    Capability(
        "portfolio.var_cvar",
        "portfolio",
        "VaR, CVaR and expected shortfall",
        Status.IMPLEMENTED,
        "app.quant.portfolio",
        "tests/test_quant_portfolio.py",
        "return series",
    ),
    Capability(
        "portfolio.drawdown_ruin",
        "portfolio",
        "Maximum drawdown and risk of ruin",
        Status.IMPLEMENTED,
        "app.quant.portfolio: max_drawdown; app.research.metrics: risk_of_ruin",
        "tests/test_quant_portfolio.py",
        "equity curve",
    ),
    Capability(
        "portfolio.kelly",
        "portfolio",
        "Kelly sizing with conservative constraints",
        Status.IMPLEMENTED,
        "app.quant.portfolio: kelly_fraction",
        "tests/test_quant_portfolio.py",
        _NONE,
        "Capped and floored at zero by default.",
    ),
    Capability(
        "portfolio.efficient_frontier",
        "portfolio",
        "Efficient frontier and mean-variance optimisation",
        Status.IMPLEMENTED,
        "app.quant.portfolio: efficient_frontier, min_variance_weights",
        "tests/test_quant_portfolio.py",
        "expected returns and covariance",
    ),
    Capability(
        "portfolio.max_sharpe_risk_parity",
        "portfolio",
        "Maximum Sharpe and risk parity portfolios",
        Status.IMPLEMENTED,
        "app.quant.portfolio: max_sharpe_weights, risk_parity_weights",
        "tests/test_quant_portfolio.py",
        "expected returns and covariance",
    ),
    Capability(
        "portfolio.black_litterman",
        "portfolio",
        "Black-Litterman model",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        "market caps and views",
    ),
    Capability(
        "portfolio.factor_models",
        "portfolio",
        "Carhart four-factor and Fama-French factors",
        Status.DATA_REQUIRED,
        "none",
        "none",
        _FACTORS,
        "Factor regressions need a factor history and a survivorship-free universe.",
    ),
    Capability(
        "portfolio.monte_carlo",
        "portfolio",
        "Monte Carlo portfolio simulation and stress testing",
        Status.PARTIAL,
        "app.research.backtest: _monte_carlo; app.quant.stochastic",
        "tests/test_research_backtest.py",
        "a validated strategy and its trade history",
        "Trade-order shuffling exists in the backtester; portfolio-level path simulation is not wired to it.",
    ),
    # Machine learning
    Capability(
        "ml.classical",
        "machine_learning",
        "KNN, SVM (RBF), random forest, gradient boosting and regression",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OHLCV,
        "No classical ML library is a dependency, and adding one is a separate "
        "decision with its own maintenance and validation cost.",
    ),
    Capability(
        "ml.clustering",
        "machine_learning",
        "K-means, hierarchical clustering, PCA and regime clustering",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OHLCV,
    ),
    Capability(
        "ml.sequence_models",
        "machine_learning",
        "LSTM, GRU and transformer forecasting",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _OHLCV,
    ),
    Capability(
        "ml.quantum_kernels",
        "machine_learning",
        "Variational quantum classifier and quantum kernel methods",
        Status.IMPLEMENTED,
        "app.quantum.qml",
        "tests/test_quantum_qml.py",
        _NONE,
        "Trained on the statevector simulator; no hardware backend is verified.",
    ),
    Capability(
        "ml.model_registry",
        "machine_learning",
        "Model registry, versioning and champion-challenger",
        Status.PARTIAL,
        "app.intelligence.champion; app.models.StrategyChampionEvent",
        "tests/test_intelligence.py",
        "a validated evaluation to promote",
        "Champion selection for strategies exists; model artefacts themselves are not versioned.",
    ),
    # Quantum
    Capability(
        "quantum.qaoa_qubo",
        "quantum",
        "QAOA, QUBO and Ising formulation",
        Status.IMPLEMENTED,
        "app.quantum.optimization",
        "tests/test_quantum_optimization.py",
        _NONE,
        "Benchmarked against exhaustive search on small instances.",
    ),
    Capability(
        "quantum.monte_carlo",
        "quantum",
        "Quantum and quantum-inspired Monte Carlo",
        Status.PARTIAL,
        "app.quantum.optimization: simulated_annealing_minimise",
        "tests/test_quantum_optimization.py",
        _NONE,
        "Classical annealing is the baseline; amplitude estimation is not implemented.",
    ),
    Capability(
        "quantum.schrodinger_research",
        "quantum",
        "Schroedinger-equation price-dynamics research",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _NONE,
        "This is a research direction, not a validated price model, and is not claimed.",
    ),
    # Macro and actuarial
    Capability(
        "macro.indicators",
        "macro",
        "Macroeconomic indicators, rates and the economic calendar",
        Status.UNAVAILABLE,
        "none",
        "none",
        _MACRO,
        "No macro data provider is configured; nothing is fabricated in its place.",
    ),
    Capability(
        "macro.cross_asset",
        "macro",
        "Cross-asset correlation and risk-on/risk-off",
        Status.DATA_REQUIRED,
        "app.quant.portfolio: portfolio_volatility",
        "tests/test_quant_portfolio.py",
        "synchronised multi-asset history",
        "Correlation maths exists; one division has data and it is disconnected.",
    ),
    Capability(
        "actuarial.life_mortality",
        "macro",
        "Actuarial present value and mortality models",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        "mortality tables and discount curves",
        "Belongs to financial research, not to trading signals.",
    ),
    # Education
    Capability(
        "education.knowledge_base",
        "education",
        "Trading knowledge base and professional trading plans",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _NONE,
        "Requires authored content and a review process; not a code artefact.",
    ),
    # Execution and validation
    Capability(
        "research.parameter_sweep",
        "research",
        "Walk-forward parameter sweep over the moving-average crossover",
        Status.IMPLEMENTED,
        "app.research.sweep",
        "tests/test_research_sweep.py",
        _OHLCV,
        "Returns the whole distribution, the in-sample rank of the winner and the "
        "multiple-testing caveats. It never labels a candidate profitable.",
    ),
    Capability(
        "research.backtest_engine",
        "research",
        "Backtesting, walk-forward, Monte Carlo and sensitivity",
        Status.IMPLEMENTED,
        "app.research.backtest",
        "tests/test_research_backtest.py",
        _OHLCV,
        "Cost model and no-look-ahead positions are enforced in code.",
    ),
    Capability(
        "research.capability_evaluation",
        "research",
        "Score intelligence components against cases with known answers",
        Status.PARTIAL,
        "app.validation.capability",
        "tests/test_learning_and_capability.py",
        "a real dataset version",
        "The harness runs and is shown to fail a broken predictor, so it discriminates. "
        "Every score in this deployment is measured on synthetic ground truth and is "
        "reported as harness_only; none is verified on market data.",
    ),
    Capability(
        "research.model_lifecycle",
        "research",
        "Chronological splits, a deterministic trainer and gated model promotion",
        Status.PARTIAL,
        "app.learning.lifecycle",
        "tests/test_learning_and_capability.py",
        "an approved dataset to train on",
        "Splits refuse to leak, features are proven not to look ahead, training is "
        "reproducible, and promotion refuses to skip evaluation, self-review, the "
        "regression gate, approval or a rollback target. No model has been trained on "
        "market data and none is deployed.",
    ),
    Capability(
        "research.observed_funding",
        "research",
        "Observed per-settlement funding charged inside the backtest",
        Status.DATA_REQUIRED,
        "app.research.funding",
        "tests/test_research_backtest.py",
        "an approved provider funding history",
        "The data model, coverage states and cost integration are implemented and "
        "tested on synthetic series. No provider is registered: OKX terms are "
        "unreviewed, so no observed funding has been ingested and no perpetual "
        "result is validated on real carry.",
    ),
    Capability(
        "research.replay_validation",
        "research",
        "Replay validation on recorded data",
        Status.PARTIAL,
        "app.validation.replay",
        "tests/test_validation_center.py",
        "a recorded dataset version",
        "The engine runs; every data-dependent scenario is blocked while B1 is open.",
    ),
    Capability(
        "math.probability_statistics",
        "mathematics",
        "Probability and statistics toolkit",
        Status.PARTIAL,
        "app.quant.stochastic: normal_cdf, normal_pdf; app.quant.volatility",
        "tests/test_quant_stochastic.py",
        _NONE,
        "Distribution functions, quantiles and sample estimators exist and are "
        "tested; there is no hypothesis-testing or regression toolkit.",
    ),
    Capability(
        "options.vol_selling_hedging",
        "options",
        "Volatility selling and hedging",
        Status.PARTIAL,
        "app.quant.options; app.quant.stochastic: black_scholes",
        "tests/test_quant_options.py",
        _OPTIONS,
        "Short-vol structures are constructed and their Greeks aggregated; there "
        "is no delta-hedging simulation, margin model or assignment handling.",
    ),
    Capability(
        "portfolio.position_sizing",
        "portfolio",
        "Risk/reward and position sizing",
        Status.PARTIAL,
        "app.quant.portfolio: kelly_fraction; app.orchestration.risk_guardian",
        "tests/test_quant_portfolio.py",
        _NONE,
        "Kelly sizing and hard position caps exist separately; no single sizing "
        "service combines them with per-instrument volatility.",
    ),
    Capability(
        "education.trading_plan_rules",
        "education",
        "Entry, exit and confirmation rules",
        Status.PARTIAL,
        "app.research.strategies",
        "tests/test_research_backtest.py",
        _NONE,
        "Rules are executable and evaluated; plan prose, psychology and discipline content are not authored.",
    ),
    Capability(
        "education.journal",
        "education",
        "Trading journal",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _NONE,
    ),
    Capability(
        "research.paper_trading",
        "research",
        "Paper trading",
        Status.PARTIAL,
        "app.execution.modes",
        "tests/test_execution_modes.py",
        "a strategy and provider data",
        "Paper mode is an authorized simulation mode; there is no paper fill "
        "engine or reconciliation ledger.",
    ),
    Capability(
        "research.strategy_versioning",
        "research",
        "Strategy improvement and rollback",
        Status.PARTIAL,
        "app.intelligence.champion",
        "tests/test_intelligence.py",
        "a validated evaluation to promote",
        "Champion events record promotions; a full version history with rollback is not exposed.",
    ),
    Capability(
        "portfolio.growth_planning",
        "portfolio",
        "Capital growth and scalability planning",
        Status.NOT_IMPLEMENTED,
        "none",
        "none",
        _NONE,
    ),
    Capability(
        "execution.live_orders",
        "execution",
        "Live order submission",
        Status.PARTIAL,
        "app.execution.live_gateway",
        "tests/test_live_gateway.py",
        "a venue adapter, an API route, and owner approval to open the live gate",
        "The gateway exists and is tested (ownership, idempotency, hourly cap, submission states, "
        "reconciliation), but no adapter implements it, no route calls it, live_trading_enabled is "
        "false, and no order has ever been submitted. The earlier UNAVAILABLE row predated the "
        "gateway; PARTIAL is the accurate status now.",
    ),
    Capability(
        "costs.transaction_model",
        "research",
        "Fees, half-spread and square-root market impact",
        Status.IMPLEMENTED,
        "app.quant.costs",
        "tests/test_costs.py",
        "venue fee schedule, quoted spread and a participation estimate",
        "There is no default fee schedule: a caller without one gets an error, not a zero. "
        "A maker order crosses no spread and is charged only the fixed component. Impact "
        "uses a square-root law whose coefficient must be estimated on the instrument.",
    ),
    Capability(
        "statistics.cointegration",
        "research",
        "Engle-Granger cointegration with ADF, hedge ratio and half-life",
        Status.IMPLEMENTED,
        "app.quant.cointegration",
        "tests/test_cointegration.py",
        "two positive price series of at least 60 observations",
        "Critical values are large-sample Engle-Granger approximations for one regressor "
        "with a constant; small samples need the MacKinnon response surface. Short samples "
        "and constant regressors are refused rather than tested. Johansen is not built.",
    ),
    Capability(
        "statistics.monte_carlo",
        "research",
        "Block-bootstrap Monte Carlo with drawdown, terminal and ruin distributions",
        Status.IMPLEMENTED,
        "app.quant.montecarlo",
        "tests/test_montecarlo_overfitting.py",
        "a return series of at least 30 observations",
        "Resampling is blocked, not i.i.d., because i.i.d. shuffling erases the clustering "
        "that produces drawdowns. Geometric paths are offered beside the bootstrap so the "
        "assumption is explicit and its mean is checkable.",
    ),
    Capability(
        "statistics.deflated_sharpe",
        "research",
        "Probabilistic and deflated Sharpe ratio, expected maximum and PBO",
        Status.IMPLEMENTED,
        "app.quant.overfitting",
        "tests/test_montecarlo_overfitting.py",
        "a return series, plus the number of trials for deflation; a matrix for PBO",
        "These correct selection bias under multiple testing and nothing else. A high "
        "deflated Sharpe is not evidence that the strategy will work; a low one is evidence "
        "that the search produced the result.",
    ),
    Capability(
        "statistics.regime_hmm",
        "research",
        "Gaussian hidden Markov regimes with transition matrix and filtered probabilities",
        Status.IMPLEMENTED,
        "app.quant.regimes_hmm",
        "tests/test_regimes_kalman_evt.py",
        "univariate or multivariate series, at least 100 observations",
        "The state count is chosen by the caller and EM finds a local optimum, so seeds can "
        "disagree. State labels follow the fit, not economics; the means must be inspected "
        "before a label is attached.",
    ),
    Capability(
        "statistics.kalman_filter",
        "research",
        "Kalman-filtered dynamic intercept and slope",
        Status.IMPLEMENTED,
        "app.quant.kalman",
        "tests/test_regimes_kalman_evt.py",
        "y and x series of at least 60 observations",
        "Process and observation variances are caller-supplied rather than estimated, "
        "because estimating them hides assumptions. It estimates a relationship; whether it "
        "is stable or tradable is a separate question answered by the cointegration test.",
    ),
    Capability(
        "risk.tail_evt",
        "research",
        "Generalised Pareto tail with VaR and expected shortfall",
        Status.IMPLEMENTED,
        "app.quant.evt",
        "tests/test_regimes_kalman_evt.py",
        "a loss series of at least 100 observations with at least 20 exceedances",
        "The estimate extrapolates beyond the sample, so a wrong threshold or a "
        "non-stationary tail makes it wrong without warning. A shape estimate at or above 1 "
        "is refused because the tail mean would not exist.",
    ),
    Capability(
        "data.bar_contracts",
        "data",
        "Point-in-time OHLCV and trade contracts with mandatory provenance",
        Status.IMPLEMENTED,
        "app.marketdata.contracts",
        "tests/test_marketdata_contracts.py",
        _OHLCV,
        "A bar cannot be built without a named provider, a UTC close time aligned to its "
        "timeframe, and OHLC that is internally possible. Fixtures are marked and excluded "
        "from strategy evaluation.",
    ),
    Capability(
        "data.bar_validation",
        "data",
        "Gap, duplicate, ordering, range, volume and partial-dataset validation",
        Status.IMPLEMENTED,
        "app.marketdata.validate",
        "tests/test_marketdata_contracts.py",
        _OHLCV,
        "Findings are issues with codes; nothing is filled or corrected. Volume is flagged "
        "with a robust z-score, or by a 10x-median rule when the robust scale is degenerate.",
    ),
    Capability(
        "data.bar_store",
        "data",
        "Idempotent SQLite bar store with coverage and gap queries",
        Status.IMPLEMENTED,
        "app.marketdata.store",
        "tests/test_marketdata_pipeline.py",
        _OHLCV,
        "Research-scale store, one process per file. Measured ~98k bars/s ingest and ~107k "
        "bars/s query for 120k rows. Postgres migration is documented, not built.",
    ),
    Capability(
        "data.feed_health",
        "data",
        "Feed state machine with measured latency and staleness",
        Status.IMPLEMENTED,
        "app.marketdata.feed",
        "tests/test_marketdata_pipeline.py",
        "a live bar stream",
        "A feed is never CONNECTED before its first message, becomes STALE after two "
        "timeframes of silence, and reports p50/p95 latency measured from bar close to "
        "receipt. No streaming adapter is wired yet.",
    ),
    Capability(
        "data.provider_matrix",
        "data",
        "Per-venue capability matrix with evidence and blocked states",
        Status.IMPLEMENTED,
        "app.marketdata.providers",
        "tests/test_marketdata_pipeline.py",
        "none",
        "Only Deriv is VERIFIED from this host. Binance and Bybit are BLOCKED with the "
        "status code as evidence. coverage_gaps() names the fields no verified provider "
        "supplies: order book, trades, funding, open interest.",
    ),
    Capability(
        "research.hypothesis_gate",
        "research",
        "Pre-registered hypotheses with an evidence gate that can refuse",
        Status.IMPLEMENTED,
        "app.research.hypotheses",
        "tests/test_research_hypotheses.py",
        "out-of-sample, cost-inclusive, deflated evidence from at least two datasets",
        "A hypothesis must be registered with a prediction, a falsification condition and "
        "the dataset hash before evidence is recorded. One dataset can never support it; a "
        "negative net edge, PBO above 0.5 or an undeflated result is REJECTED. SUPPORTED "
        "permits an experiment in the strategy lab, not capital.",
    ),
    Capability(
        "execution.native_kernel",
        "execution",
        "C++ book-walk and pre-trade kernel with a Python reference and parity tests",
        Status.IMPLEMENTED,
        "app.execution.native_kernel",
        "tests/test_execution_native_kernel.py",
        "a sorted book, or packed int64 arrays",
        "Pure functions: no socket, no clock, no order state, so it cannot send. Integer "
        "tick prices, refusals as a bitmask, and parity proven against the Python reference "
        "on 200 random books. Measured 48x faster on the zero-copy batch path (73 ns/book) "
        "and slower on one-call-per-book (0.3x), which is why the batch API exists. Not yet "
        "wired into the gateway (EXE-02).",
    ),
    Capability(
        "capital.classification",
        "capital",
        "Nine non-overlapping capital classes with risk, concurrency and edge thresholds",
        Status.IMPLEMENTED,
        "app.capital.classes",
        "tests/test_capital_intelligence.py",
        "an equity figure in Decimal",
        "Replaces four overlapping legacy bands in which 10, 50 and 100 each matched two "
        "bands. Risk per trade never exceeds 1% and is 0.5% in Class A, so a larger account "
        "buys diversification rather than more risk. Every named boundary is tested, and a "
        "sweep asserts no amount matches two classes.",
    ),
    Capability(
        "capital.micro_eligibility",
        "capital",
        "TRADE / WAIT / NOT_FEASIBLE / BLOCKED with reasons for one proposed trade",
        Status.IMPLEMENTED,
        "app.capital.eligibility",
        "tests/test_capital_intelligence.py",
        "equity, price, stop, expected edge, venue rules",
        "Composes the venue floor with the class risk budget and a cost multiple. Sized by "
        "the smaller of the risk budget and what capital can pay for. A TRADE verdict is a "
        "permission to ask Hard Risk, not an order; Mother Brain does not consult it yet.",
    ),
    Capability(
        "capital.dynamic_risk",
        "capital",
        "Risk budget scaled by regime, volatility, drawdown and data age, floored at 0.25x",
        Status.IMPLEMENTED,
        "app.capital.dynamic_risk",
        "tests/test_execution_authorization.py",
        "a capital position and a validated MarketCondition",
        "Adjusts during good and bad conditions, but only downward from the class base: the "
        "multiplier moves between 0.25x and 1.0x and a stale feed halts instead of shrinking. "
        "Raising risk above the base is a Hard Risk limit change, not a market condition.",
    ),
    Capability(
        "execution.authorization_gate",
        "execution",
        "Eligibility, dynamic risk and the kernel screen before any order row exists",
        Status.IMPLEMENTED,
        "app.execution.authorization",
        "tests/test_execution_authorization.py",
        "an OrderIntent plus a RiskContext, or an explicit request",
        "Wired into ExecutionGateway as an optional authorizer: a refusal raises "
        "authorization_denied before the order is written, and a test proves the venue "
        "receives nothing and the ledger stays empty. Hard Risk still runs afterwards.",
    ),
    Capability(
        "reliability.loss_diagnosis",
        "reliability",
        "Classify a closed trade: normal loss, regime mismatch, degradation, execution, "
        "data, reasoning, risk breach, infrastructure, or undetermined",
        Status.IMPLEMENTED,
        "app.reliability.losses",
        "tests/test_reliability_losses.py",
        "a LossEvidence record with validated ranges",
        "Fixed precedence; UNDETERMINED carries zero confidence rather than a plausible "
        "cause. The response allowlist can never include raising risk, leverage or frequency, "
        "and a sweep asserts the forbidden set is never chosen.",
    ),
    Capability(
        "reliability.instruction_discipline",
        "reliability",
        "Seven-level instruction hierarchy where a lower level cannot widen a restriction",
        Status.IMPLEMENTED,
        "app.reliability.discipline",
        "tests/test_reliability_losses.py",
        "an instruction set including the security and legal rule",
        "raise_risk, enable_live_trading and override_kill_switch are owner-only at any "
        "level. Refusals report every violated condition and explain why, and an empty or "
        "unsecured instruction set is a configuration error, not a pass.",
    ),
    Capability(
        "reliability.component_watchdog",
        "reliability",
        "Silence, missed tasks, stale data, errors, latency, resources and drift become findings",
        Status.IMPLEMENTED,
        "app.reliability.watchdog",
        "tests/test_reliability_extended.py",
        "component reports with timezone-aware timestamps",
        "Fifteen monitored components and twelve failure codes. Every finding carries observed "
        "and expected behaviour, and notifications answer six questions with dedupe, grouping "
        "and escalation; a repeat is stronger evidence, not a new alert.",
    ),
    Capability(
        "reliability.connector_readiness",
        "reliability",
        "Fifteen independent connector checks; authentication is not trading readiness",
        Status.IMPLEMENTED,
        "app.reliability.readiness",
        "tests/test_reliability_extended.py",
        "a ConnectorChecks record from read-only or demo verification",
        "TRADE_READY requires all fifteen checks plus an explicit deployment decision; auth "
        "alone is READ_ONLY, no network is DISCONNECTED, and a degraded connector never "
        "reports ready. No live order is sent to verify a connector.",
    ),
    Capability(
        "reliability.safe_response",
        "reliability",
        "Automatic responses are downward only, and uncertain fills are reconciled first",
        Status.IMPLEMENTED,
        "app.reliability.readiness",
        "tests/test_reliability_extended.py",
        "a diagnosis kind and the actions the deployment actually offers",
        "REFUSED_ACTIONS (increase risk, leverage, retry_order, enable live, override kill "
        "switch) can never appear in a plan. execute() raises rather than silently skipping a "
        "needed action, so a partial recovery is never reported as success.",
    ),
    Capability(
        "marketdata.stream_contract",
        "marketdata",
        "Five venue adapters, a supervisor with honest status and a quality-checked pipeline",
        Status.IMPLEMENTED,
        "app.marketdata.streams.base",
        "tests/test_marketdata_streams.py",
        "a transport and a symbol list",
        "Status is observed, never configured: DISCONNECTED before open, DEGRADED after a bad "
        "message, UNAVAILABLE when retries are spent. Six providers without a public stream are "
        "declared UNAVAILABLE with their blocker instead of being omitted.",
    ),
    Capability(
        "marketdata.live_stream_verification",
        "marketdata",
        "Read-only live verification that parses a real message before claiming a feed",
        Status.IMPLEMENTED,
        "app.marketdata.streams.providers",
        "tests/test_marketdata_streams.py",
        "network access to the venue from the deployment host",
        "2026-12-24: OKX, Bybit and Coinbase verified live; Binance returned HTTP 451 and Deriv "
        "HTTP 530 from this host, so both remain unverified here and are not reported as "
        "connected. TCP reachability alone is never counted as verification.",
    ),
    Capability(
        "stocks.exchange_registry",
        "stocks",
        "Thirty-three global exchanges with per-market capability and a tracking-only guard",
        Status.IMPLEMENTED,
        "app.stocks.exchanges",
        "tests/test_stocks.py",
        "nothing; the registry is declarative",
        "Every exchange is TRACKING_ONLY because no execution route is active, and "
        "assert_executable refuses an order rather than warning. A declared route is not an "
        "active route, and a test asserts zero executable exchanges.",
    ),
    Capability(
        "stocks.holdings_ledger",
        "stocks",
        "Holdings as dated transactions with FIFO cost basis and labelled prices",
        Status.IMPLEMENTED,
        "app.stocks.holdings",
        "tests/test_stocks.py",
        "transactions, quotes and dated FX rates",
        "Buys, partial sales, splits, rights, dividends, fees and taxes produce reproducible "
        "shares and P&L. Prices are live, delayed, stale or unavailable, never assumed; a stale "
        "FX rate raises instead of being extrapolated.",
    ),
    Capability(
        "stocks.data_sources",
        "stocks",
        "Source registry with licence, delay, failover and named failures",
        Status.IMPLEMENTED,
        "app.stocks.sources",
        "tests/test_stocks.py",
        "a provisioned feed per source key",
        "No source is marked available until a feed exists; fetch() fails over only to usable "
        "sources and otherwise raises DataUnavailable naming every source and its status.",
    ),
    Capability(
        "commands.registry",
        "platform",
        "Allowlisted command registry with per-command permission and honest refusals",
        Status.IMPLEMENTED,
        "app.commands.registry",
        "tests/test_commands.py",
        "none",
        "Read-only commands assemble data from the live registries. State-changing commands "
        "(restart, shutdown, deploy, kill-switch, order-submit) are declared disabled with the "
        "reason and refuse, because a handler that cannot act must not report success.",
    ),
    Capability(
        "commands.environment_inventory",
        "platform",
        "Host inventory produced by executing each tool, not by trusting a config file",
        Status.IMPLEMENTED,
        "app.environment.probe",
        "scripts/environment_inventory.py",
        "none",
        "A tool is present only when it ran and printed a version. The report names absent "
        "tools, which is what turns MT5, IBKR, Android and container work into explicit "
        "external dependencies instead of silent gaps.",
    ),
    Capability(
        "knowledge.rag_local",
        "knowledge",
        "Extractive retrieval with citations, freshness and a refusal threshold",
        Status.IMPLEMENTED,
        "app.knowledge.rag",
        "tests/test_knowledge_arbitrage.py",
        "ingested documents with source metadata",
        "Chunking, hybrid vector/keyword ranking and citation tracking run locally with no API "
        "key. An answer is a ranked passage list, never generated text, and a query below the "
        "score threshold returns insufficient_evidence instead of a paragraph.",
    ),
    Capability(
        "knowledge.embeddings_hashing",
        "knowledge",
        "Deterministic local embedding, executed and reproducible",
        Status.IMPLEMENTED,
        "app.knowledge.embeddings",
        "tests/test_knowledge_arbitrage.py",
        "none",
        "A hashing term-frequency vector (hashing-tf-256) with sublinear scaling and L2 "
        "normalisation. It is deliberately not called semantic: it ranks shared vocabulary, "
        "and the name says so wherever it is used.",
    ),
    Capability(
        "knowledge.llm_router",
        "knowledge",
        "Capability-based routing that admits when no model is configured",
        Status.IMPLEMENTED,
        "app.knowledge.router",
        "tests/test_knowledge_arbitrage.py",
        "a configured provider credential for any model to be selectable",
        "Selection orders by declared capability, context and cost, skips degraded models, and "
        "raises NoModelAvailable listing every model with its reason. Execution is injected, so "
        "the module never claims a provider responded.",
    ),
    Capability(
        "quant.arbitrage_net_edge",
        "quant",
        "Net-edge arbitrage with fees, slippage, depth, staleness and lot constraints",
        Status.IMPLEMENTED,
        "app.quant.arbitrage",
        "tests/test_knowledge_arbitrage.py",
        "live bid/ask books from at least two venues for real evaluation",
        "A spread is only executable after both legs' fees, slippage against visible depth, "
        "transfer and funding costs. Stale quotes, thin depth, lot mismatch and crossed books "
        "are rejected. Fills are simulated and labelled paper; no order is submitted.",
    ),
    Capability(
        "execution.venue_http_submission_states",
        "execution",
        "Submission states instead of blind retries: an order POST is never sent twice",
        Status.PARTIAL,
        "app.venue_http",
        "tests/test_pr11_integrations.py",
        "wiring into the execution gateway before any live route uses it",
        "A transport failure on a non-idempotent request is SUBMISSION_UNKNOWN and is not retried; "
        "only GET/HEAD/OPTIONS or an explicitly idempotent call may repeat. Ported from PR #11, "
        "which retried a timed-out order POST. Tested here; the gateway still needs to consume "
        "these states before this is ACTIVE.",
    ),
    Capability(
        "integrations.bybit_client",
        "integrations",
        "Bybit v5 client with validated responses, cursor pagination and client order ids",
        Status.PARTIAL,
        "app.bybit",
        "tests/test_pr11_integrations.py",
        "BYBIT_API_KEY/BYBIT_API_SECRET or the demo pair, plus wiring into the execution gateway",
        "retCode is checked on every response including the public clock read; a null result or a "
        "missing list is an error, not an empty account; open orders follow the cursor, stop on a "
        "repeated cursor and report complete=False rather than pretending a partial list is whole. "
        "orderLinkId is sent so an uncertain submission can be reconciled.",
    ),
    Capability(
        "integrations.mt5_bridge",
        "integrations",
        "MT5 bridge client and reference bridge with Decimal money and a non-crashing HMAC check",
        Status.PARTIAL,
        "app.mt5_bridge, integrations/mt5_bridge/bridge.py",
        "tests/test_pr11_integrations.py",
        "a Windows host running the MT5 terminal and the bridge, plus MT5_BRIDGE_SECRET",
        "Volume crosses the wire as a decimal string, never a float; NaN and infinities are "
        "rejected before any request is built. The bridge compares the signature as bytes, so a "
        "non-ASCII header is a 401 rather than a TypeError, and nothing dispatches before it "
        "passes. Tested with a live HTTP server; no real terminal is available here.",
    ),
    Capability(
        "instruments.audit_currency",
        "execution",
        "Quote currency resolved from metadata; unknown stays unknown instead of defaulting to USD",
        Status.IMPLEMENTED,
        "app.instruments.currency",
        "tests/test_audit_currency.py",
        "instrument catalogue for symbols whose quote is not inferable from a known suffix",
        "An explicit catalogue entry wins; otherwise the longest known quote asset suffix "
        "(USDT, USDC, JPY, TZS, XAU, ...). Indices and equities return None with a reason, so an "
        "audit record can say currency unavailable rather than invent USD. Wiring it into the "
        "order route waits on ADR-0001.",
    ),
    Capability(
        "execution.live_gateway",
        "execution",
        "One live execution path: ownership, live gate, idempotency, atomic hourly cap, states, reconcile",
        Status.PARTIAL,
        "app.execution.live_gateway",
        "tests/test_live_gateway.py",
        "real demo credentials and egress; the Bybit demo adapter exists but has never spoken to the venue",
        "submit() enforces account ownership (TradingAccount.user_id, default deny), refuses live "
        "mode while live_trading_enabled is false, replays an idempotency key instead of resubmitting, "
        "reserves the hourly slot through a unique (user, hour, slot) constraint so two workers cannot "
        "take the last slot, commits the order as SUBMITTING before calling the venue, and records "
        "SUBMISSION_UNKNOWN as reconciliation_required instead of a rejection. reconcile() asks the "
        "venue and never resubmits. 19 tests including a two-session and an eight-thread contention "
        "test. No real connector is wired yet and no order has been sent.",
    ),
    Capability(
        "accounts.permission_scopes",
        "integrations",
        "Scope-by-scope permissions and connection methods derived from the one venue catalogue",
        Status.IMPLEMENTED,
        "app.accounts.scopes",
        "tests/test_connection_scopes.py",
        "connector adapters that can actually exercise each scope",
        "Read, trading and funding scopes are separate: TRADE never grants WITHDRAW, and no "
        "provider claims a funding scope because no funding adapter exists. Connection methods are "
        "derived too — an unimplemented provider offers MANUAL import only, a terminal is never "
        "reached as an API. 11 tests, most of them iterating the real 17-row catalogue rather than "
        "fixtures.",
    ),
    Capability(
        "accounts.environments",
        "integrations",
        "Demo and live separated by credential, endpoint and an owner-controlled activation ladder",
        Status.IMPLEMENTED,
        "app.accounts.environments",
        "tests/test_environments.py",
        "a live credential and egress to a live endpoint before any state above LIVE_READY is real",
        "resolve_credentials refuses a demo key on a production host, a live key on a demo host, "
        "one endpoint shared by both, and identical keys. activation_state reports how far a live "
        "account has climbed and cannot skip a rung; only the owner gate turns LIVE_READY into "
        "LIVE_ENABLED, and may_submit refuses live orders in every earlier state. 20 tests. No live "
        "credential exists here, so no account is past LIVE_DISABLED.",
    ),
    Capability(
        "integrations.bybit_demo_adapter",
        "integrations",
        "Bybit v5 order adapter behind the gateway: submit, lookup, honest submission states",
        Status.IMPLEMENTED,
        "app.execution.bybit_adapter",
        "tests/test_bybit_adapter.py",
        "BYBIT_DEMO_API_KEY/SECRET and egress to api-demo.bybit.com for any real verification",
        "Implements the gateway's two calls by delegating to app.bybit, so signing, endpoint choice "
        "and response validation stay in one place. A venue retCode is a rejection; a timeout after "
        "sending is SUBMISSION_UNKNOWN; a missing key is NOT_SENT and never reaches the network; a "
        "failed lookup raises instead of reporting the order absent. 13 tests, including the full "
        "gateway path from submit to reconciled fill against a fake venue. Never called a real "
        "endpoint, so the honest status is TESTED, not DEMO_VERIFIED.",
    ),
    Capability(
        "integrations.binance_adapter",
        "integrations",
        "Binance Spot adapter (testnet/live): signing, submission, lookup, honest failure states",
        Status.IMPLEMENTED,
        "app.execution.binance_adapter",
        "tests/test_binance_adapter.py",
        "BINANCE_TESTNET_API_KEY/SECRET and egress to testnet.binance.vision for any real check",
        "Signed query requests per environment with separate hosts and keys. A 4xx carrying a "
        "Binance error code is a rejection; a 5xx or transport failure is an unknown submission; "
        "missing keys never reach the network. Lookup needs the symbol, so the adapter records the "
        "symbol it submitted and raises rather than reporting 'absent' when it does not know it. "
        "10 fake-server tests. Never called a real endpoint: TESTED, not DEMO_VERIFIED.",
    ),
)


def as_dicts() -> list[dict[str, str]]:
    return [capability.as_dict() for capability in CAPABILITIES]


def by_key(key: str) -> Capability:
    for capability in CAPABILITIES:
        if capability.key == key:
            return capability
    raise KeyError(f"unknown capability: {key}")


class RegistrySummary(TypedDict):
    total: int
    by_status: dict[str, int]
    by_group: dict[str, int]


def summary() -> RegistrySummary:
    counts: dict[str, int] = {status.value: 0 for status in Status}
    groups: dict[str, int] = {}
    for capability in CAPABILITIES:
        counts[capability.status.value] += 1
        groups[capability.group] = groups.get(capability.group, 0) + 1
    return {"total": len(CAPABILITIES), "by_status": counts, "by_group": groups}
