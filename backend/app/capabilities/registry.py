"""The skills this repository implements, and the evidence that backs each one.

A skill appears here only if a module exists and at least one test exercises it.
The registry is not a wish list: the absent capabilities are declared with the
state that says so (``TESTED`` for the LLM router, which works but has no provider
configured here; ``DATA_REQUIRED`` for a live options chain), because an omission
would read as "nobody thought of it".

Market compatibility is per skill. Universal mathematics — indicators, Greeks —
is compatible with every division. A skill that needs market data is compatible
with the divisions it was written for, and activation still requires that
division to hold a decision-grade source, which is checked at approval time.
"""

from __future__ import annotations

from app.capabilities.contracts import OperationalState, Skill
from app.enums import MarketDivision

ALL_MARKETS = frozenset(MarketDivision)

SKILLS: tuple[Skill, ...] = (
    Skill(
        skill_id="market.behaviour_profile",
        version="1.0",
        purpose="Describe an instrument's behaviour: regime, volatility, autocorrelation, motifs and sessions.",
        owner_team="trading.intelligence",
        module="app/markets/behaviour.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_market_behaviour.py",),
        required_data="a price series with a timeframe",
        input_contract="a symbol, a division and a series of bars",
        output_contract="a behaviour profile with the evidence behind each field",
        permissions=("research.read",),
        limitations=(
            "The profile describes the past window it was given; it does not forecast.",
            "Motifs are counted, not interpreted: no institutional intent is claimed.",
        ),
        notes="Read-only analysis; it cannot propose or size an order.",
    ),
    Skill(
        skill_id="quant.indicators",
        version="1.0",
        purpose="Deterministic technical indicators over a price series.",
        owner_team="research.quant",
        module="app/quant/indicators.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_quant_indicators.py",),
        required_data="a price series",
        input_contract="bars and indicator parameters",
        output_contract="indicator series aligned to the input index",
        permissions=("research.read",),
        limitations=("Warm-up periods are explicit; a value before warm-up is not produced.",),
    ),
    Skill(
        skill_id="quant.volatility",
        version="1.0",
        purpose="Realised and model volatility, with the estimator named.",
        owner_team="research.quant",
        module="app/quant/volatility.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_quant_volatility.py",),
        required_data="a price series",
        input_contract="returns and an annualisation factor",
        output_contract="volatility estimates with the estimator and sample size",
        permissions=("research.read",),
        limitations=("Annualisation is an assumption carried on the result, not a fact.",),
    ),
    Skill(
        skill_id="quant.regimes",
        version="1.0",
        purpose="Classify the market regime a window was in, using only data inside the window.",
        owner_team="research.quant",
        module="app/quant/regimes.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_quant_regimes.py",),
        required_data="a price series",
        input_contract="a window of bars",
        output_contract="a regime label with the statistics that produced it",
        permissions=("research.read",),
        limitations=("The label is descriptive: it is not a prediction and is not back-tested as one.",),
    ),
    Skill(
        skill_id="options.greeks",
        version="1.0",
        purpose="Price and Greek mathematics for European options, and strategy payoffs.",
        owner_team="research.quant",
        module="app/quant/options.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_quant_options.py",),
        required_data="strike, expiry, rate and volatility supplied by the caller",
        input_contract="contract terms and a volatility assumption",
        output_contract="theoretical price, Greeks and payoff curve",
        permissions=("research.read",),
        limitations=(
            "The Greeks are calculated from an assumption the caller supplies; they are not "
            "provider-supplied values and not a market quote.",
            "European exercise, continuous dividend yield, no early exercise.",
        ),
        notes="Research and simulation only; it cannot be activated for execution.",
    ),
    Skill(
        skill_id="options.live_chain",
        version="0.1",
        purpose="Live options chain: strikes, implied volatility, open interest and flow.",
        owner_team="research.quant",
        module="",
        declared_state=OperationalState.DATA_REQUIRED,
        markets=frozenset({MarketDivision.INDICES, MarketDivision.STOCKS}),
        tests=(),
        required_data="a licensed options chain with implied volatility and open interest",
        requires_decision_data=True,
        limitations=(
            "No verified provider is configured, so no chain, IV, open interest or dealer "
            "positioning is available. Nothing is estimated in its place.",
        ),
        notes="Declared so the absence is visible; it cannot be approved while DATA_REQUIRED.",
    ),
    Skill(
        skill_id="risk.guardian_veto",
        version="1.0",
        purpose="Independent veto over any intent that breaches a hard risk limit.",
        owner_team="risk.guardian",
        module="app/orchestration/risk_guardian.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_risk_guardian.py",),
        required_data="an account context and the intent's terms",
        input_contract="a strategy intent and the account context",
        output_contract="APPROVED, REJECTED, BLOCK or EMERGENCY_STOP with a reason",
        permissions=("governance.read",),
        limitations=(
            "Limits are process defaults; there is no per-account override table.",
            "It vetoes; it never sizes or routes.",
        ),
        notes="No orchestrator, agent or model may bypass this check.",
    ),
    Skill(
        skill_id="risk.position_sizing",
        version="1.0",
        purpose="Turn an approved risk budget into a stake that respects the instrument's constraints.",
        owner_team="bot.operations",
        module="app/execution/sizing.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_position_sizing.py", "tests/test_execution_sizing_evidence.py"),
        required_data="instrument constraints and the approved risk amount",
        input_contract="an approved intent, an equity and instrument rules",
        output_contract="a stake, or a refusal with the constraint that failed",
        permissions=("trade.read",),
        limitations=(
            "Minimum stake and step constraints can make a small budget unsizable, which is a refusal rather than a rounding-up.",
        ),
        notes="Sizing is deterministic; no model participates.",
    ),
    Skill(
        skill_id="data.quality_validation",
        version="1.0",
        purpose="Refuse a dataset that does not pass its market's quality checks.",
        owner_team="data.intelligence",
        module="app/data/datasets.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_data_sources.py",),
        required_data="an ingested dataset version",
        input_contract="a payload with its source and licence",
        output_contract="a quality report and an eligibility verdict",
        permissions=("research.read",),
        limitations=(
            "A dataset that passes quality is eligible for backtesting; it is not proof of tradable liquidity.",
        ),
    ),
    Skill(
        skill_id="backtesting.acceptance_ladder",
        version="1.0",
        purpose="Decide which rung of the acceptance ladder a stored backtest reaches.",
        owner_team="backtesting.department",
        module="app/backtesting/gates.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_backtesting_department.py",),
        required_data="a stored backtest record",
        input_contract="a record with its metrics and evidence",
        output_contract="a rung, the evidence for it, and execution_permitted=false",
        permissions=("research.read",),
        limitations=("A passed ladder is evidence, not permission: no result authorizes a live trade.",),
        notes="Read-only; the ladder never executes.",
    ),
    Skill(
        skill_id="backtesting.benchmark",
        version="1.0",
        purpose="Compare a strategy's equity curve with buy-and-hold over the same bars and costs.",
        owner_team="backtesting.department",
        module="app/backtesting/benchmark.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_backtesting_evidence.py",),
        required_data="the same series and cost model the strategy was tested on",
        input_contract="a series, a cost model and the strategy result",
        output_contract="buy-and-hold return, the strategy return and a verdict",
        permissions=("research.read",),
        limitations=(
            "One reference only: no index, dividends or funding is modelled unless the series carries them.",
        ),
    ),
    Skill(
        skill_id="backtesting.demo_evidence",
        version="1.0",
        purpose="Match recorded demo fills into round trips and measure them instead of trusting typed numbers.",
        owner_team="backtesting.department",
        module="app/backtesting/demo.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_backtesting_evidence.py",),
        required_data="filled demo orders for the strategy",
        input_contract="fills with side, quantity, price and fee",
        output_contract="closed trades, realised P&L, open quantity and a status",
        permissions=("research.read",),
        limitations=("Unrealised P&L is reported as open quantity, never valued as if it were realised.",),
    ),
    Skill(
        skill_id="agent.policy_enforcement",
        version="1.0",
        purpose="Refuse a tool, dataset or proposal an agent's policy does not grant.",
        owner_team="agent.intelligence",
        module="app/orchestration/agent_policy.py",
        declared_state=OperationalState.VERIFIED,
        markets=ALL_MARKETS,
        tests=("tests/test_agent_policy.py",),
        required_data="an agent policy and a proposal",
        input_contract="an agent id, a tool and a proposal",
        output_contract="a verdict with a refusal code, and an audit row",
        permissions=("agents.read",),
        limitations=(
            "A policy grants tools; it cannot grant execution, and no policy sets a non-zero proposal notional.",
        ),
    ),
    Skill(
        skill_id="llm.routing",
        version="0.1",
        purpose="Route a task to a suitable language model with budgets, fallback and validation.",
        owner_team="agent.intelligence",
        module="app/llm/router.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_llm_router.py",),
        required_data="a configured provider and credentials",
        limitations=(
            "The router, the provider clients and the request path are implemented and tested "
            "against a real local HTTP server, but no provider is configured in this "
            "deployment, so every model reports unconfigured and no call can be made. "
            "Availability is only ever reported after a request succeeds; a key on its own "
            "is not availability. Reasoning is routed, arithmetic is not: exact prices, "
            "sizes and risk stay in deterministic code.",
        ),
        notes=(
            "Promoted from UNAVAILABLE to TESTED because the code path exists and is proven "
            "end to end; the deployment still has nothing to route to."
        ),
    ),
    Skill(
        skill_id="risk.temperament",
        version="1.0",
        purpose="Reduce size, and eventually refuse new entries, as losses accumulate.",
        owner_team="trading.risk",
        module="app/intelligence/temperament.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_temperament.py",),
        required_data="the recent record: drawdown, consecutive losses, daily P&L, win streak",
        input_contract="facts about what happened, never a forecast",
        output_contract="a caution level, a size multiplier in (0, 1] and any prohibitions",
        permissions=("risk.read",),
        limitations=(
            "It can only reduce exposure. A multiplier above 1 raises at construction, so no "
            "path through this module enlarges a position or overrules Hard Risk. Exits are "
            "never blocked: an agent must always be able to reduce risk. The win streak is "
            "supplied by the caller and is zero unless the risk context carries one.",
        ),
        notes=(
            "Called by the execution gateway when it sizes an order, so the restriction is "
            "applied rather than merely available. Emotion here is a brake, not a signal."
        ),
    ),
    Skill(
        skill_id="market.edge_evidence",
        version="1.0",
        purpose="Test whether a return series departs from a random walk before any edge is claimed.",
        owner_team="trading.research",
        module="app/markets/rng.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_market_rng.py",),
        required_data="a return series of at least 500 observations, optionally final digits",
        input_contract="returns, an alpha and a minimum sample size",
        output_contract="a verdict with the p-value of every test that produced it",
        permissions=("research.read",),
        limitations=(
            "Detecting a departure from a random walk is not a tradable edge: costs, capacity "
            "and out-of-sample confirmation are still required. On Deriv synthetics the "
            "verdict is expected to be no_edge_detected, because the series is generated.",
        ),
        notes=(
            "The detector is tested against series with an injected edge, so a "
            "no_edge_detected verdict means the tests looked and found nothing, not that the "
            "module always answers no."
        ),
    ),
    Skill(
        skill_id="research.evidence_surface",
        version="1.0",
        purpose=(
            "Run one study over licensed real bars: walk-forward skill verdicts, a "
            "chronological data-track fit, and a capital curve with its limits stated."
        ),
        owner_team="trading.research",
        module="app/research/study.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_study.py", "tests/test_archive.py", "tests/test_claims.py"),
        required_data=(
            "a registered archive file whose licence permits research use, or a live "
            "provider series with timestamps"
        ),
        input_contract=(
            "StudyRequest: source, symbol, division, timeframe, column map, strategies, "
            "costs, capital levels and an optional venue minimum"
        ),
        output_contract=(
            "StudyReport: file hash and licence, per-strategy proof status, data-track "
            "metrics with a log-loss margin, capital curve, and a failures list"
        ),
        permissions=("research.read",),
        limitations=(
            "The cost model is proportional, so the capital curve can only answer whether the "
            "smallest ticket clears a venue minimum. Market impact at large size is not "
            "modelled, because these bars carry no traded volume to size it. A study is an "
            "offline job: it takes minutes and is not exposed as a request handler.",
        ),
        notes=(
            "Taught claims enter through app/research/claims.py as UNVALIDATED and only a "
            "passing walk-forward verdict makes them activatable. A popular rule is not "
            "evidence; the study is what turns one into the other, or refuses to."
        ),
    ),
    Skill(
        skill_id="market.cross_venue_edge",
        version="1.0",
        purpose=(
            "Price a buy-on-one-venue, sell-on-another trade after the taker fees, the "
            "slippage, the exit cost and a safety buffer, and refuse when the result is not "
            "positive."
        ),
        owner_team="trading.markets",
        module="app/markets/arbitrage.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_arbitrage.py",),
        required_data="two venues quoting the same instrument, with fees and sizes",
        input_contract="VenueQuote per venue: bid, ask, fee_bps, bid/ask size, quoted_at",
        output_contract=(
            "one ArbOpportunity: gross bps, cost bps, net bps, size, notional, net profit, "
            "and a status that is viable or names the reason it is not"
        ),
        permissions=("market.read",),
        limitations=(
            "Costs are only subtracted if the caller passes them; the defaults are zero and "
            "the result shows what was subtracted. A quote older than 10 seconds or one with "
            "unknown depth is refused, because an edge that cannot be sized is not an edge. "
            "Nothing here places an order.",
        ),
    ),
    Skill(
        skill_id="market.venue_probe",
        version="1.0",
        purpose=(
            "Ask each venue's public ticker whether it answers from this deployment, and "
            "record the price, the latency and the time it answered."
        ),
        owner_team="trading.execution",
        module="app/integrations/venue_probe.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_venue_probe.py",),
        required_data="outbound HTTPS to the venues' public hosts",
        input_contract="a reference symbol",
        output_contract=(
            "one ProbeResult per venue: status, HTTP status, last price, latency, checked_at "
            "and the provider's own message when it refuses"
        ),
        permissions=("market.read",),
        limitations=(
            "VERIFIED_PUBLIC means this deployment reached the venue's public ticker. It is "
            "not an account connection and not a trading permission. A blocked venue is "
            "reported as RESTRICTED with the provider's message, never as connected.",
        ),
    ),
    Skill(
        skill_id="market.timeframe_confluence",
        version="1.0",
        purpose=(
            "Compare the same chart at several scales and report whether the timeframes "
            "agree, instead of reading one scale and calling it the environment."
        ),
        owner_team="trading.market-data",
        module="app/markets/confluence.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_confluence.py",),
        required_data="a CandleSeries long enough for the coarsest factor",
        input_contract="a CandleSeries and resample factors",
        output_contract=(
            "Confluence: verdict (aligned_up, aligned_down, mixed, insufficient), strength, "
            "per-timeframe reads, and the factors that were skipped for lack of bars"
        ),
        permissions=("market.read",),
        limitations=(
            "A factor that cannot be read is listed as skipped rather than dropped, so two "
            "timeframes are never presented as three. Resampling aggregates the bars it has; "
            "it does not invent a higher timeframe from a different feed.",
        ),
    ),
    Skill(
        skill_id="market.deriv_contracts",
        version="1.0",
        purpose=(
            "Measure Deriv digit and rise/fall probabilities on real ticks and compare them "
            "with the break-even a live payout implies."
        ),
        owner_team="trading.market-data",
        module="app/markets/deriv_contracts.py",
        declared_state=OperationalState.TESTED,
        markets=frozenset({MarketDivision.DERIV}),
        tests=("tests/test_deriv_contracts.py",),
        required_data="a tick sample and the instrument's quote precision; a live quote for EV",
        input_contract="ticks, decimals, contract kind, barrier or digit, payout and stake",
        output_contract=(
            "per-contract measured and uniform probability, break-even, expected value, edge, "
            "and a status of favourable, unfavourable, quote_required or insufficient_sample"
        ),
        permissions=("market.read",),
        limitations=(
            "A payout is only knowable from a live quote, so without one the verdict is "
            "quote_required. Fewer than 30 observations is insufficient_sample. A digit bias "
            "is reported only when it survives the ten-way Bonferroni threshold.",
        ),
        notes="It evaluates a contract; it never submits one.",
    ),
    Skill(
        skill_id="market.chart_reading",
        version="1.0",
        purpose=(
            "Read a chart from OHLC bars: measure the environment with thirteen metrics, name "
            "the environment they agree on, and map it to the strategy families that suit it."
        ),
        owner_team="trading.market-data",
        module="app/markets/chart_reading.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_chart_reading.py",),
        required_data="at least 40 OHLC bars; volume is optional and never invented",
        input_contract="a CandleSeries",
        output_contract=(
            "ChartRead: environment, confidence, the metrics, the evidence that agrees, the "
            "evidence that conflicts, the families it suits and avoids, and the invalidation "
            "condition"
        ),
        permissions=("market.read",),
        limitations=(
            "Deterministic metrics only: no model produces a number, and no label is emitted "
            "without the measurements behind it. When the metrics disagree the answer is "
            "'indeterminate', not a forced label. It reads one timeframe at a time and does "
            "not place, size or approve a trade.",
        ),
        notes=(
            "Extends MBPI: the profile describes an instrument over its history from closes, "
            "this describes the current window from full OHLC, and the two are cross-checked."
        ),
    ),
    Skill(
        skill_id="market.venue_matrix",
        version="1.0",
        purpose=(
            "Read public candles from every registered exchange through one validated parser, "
            "and report which venues answered and which are blocked."
        ),
        owner_team="trading.market-data",
        module="app/integrations/public_market.py",
        declared_state=OperationalState.TESTED,
        markets=frozenset({MarketDivision.CRYPTO}),
        tests=("tests/test_public_market.py",),
        required_data=("no credential: public candle endpoints only, one request per venue per read"),
        input_contract="venue id, base and quote asset, interval, limit",
        output_contract=(
            "CandleSeries with validated candles, rejected rows and their reasons, plus "
            "per-venue FetchEvidence carrying status, latency and error class"
        ),
        permissions=("market.read",),
        limitations=(
            "Public data only. No venue here holds a credential, an account or an order path, "
            "so a working feed can never be read as a trading connection. Binance (451), "
            "Bybit (403) and LBank (kline 10003) are recorded as unreachable from this "
            "deployment rather than reported as connected.",
        ),
        notes=(
            "The row shape of each venue is data, not code: KuCoin returns close before high, "
            "Gate.io returns the open at index 5, Coinbase returns low before high and "
            "Poloniex puts the timestamp at index 9. Tests use rows captured from the venues "
            "themselves, so an upstream reordering fails a test instead of inverting prices."
        ),
    ),
    Skill(
        skill_id="execution.deriv_orders",
        version="1.0",
        purpose=(
            "Turn an approved Deriv intent into a proposal, read the quoted price, and buy "
            "that exact contract at that price."
        ),
        owner_team="trading.execution",
        module="app/integrations/deriv_execution.py",
        declared_state=OperationalState.TESTED,
        markets=frozenset({MarketDivision.DERIV}),
        tests=("tests/test_deriv_execution.py",),
        required_data="a live Deriv session, LIVE_TRADING_ENABLED, an authorization, Risk Guardian approval",
        input_contract="a DerivIntent and the Risk Guardian's approval of that intent",
        output_contract="a receipt with contract id, quoted buy price and payout, or a refusal with the failed checks",
        permissions=("execution.write",),
        limitations=(
            "It has no branch that skips the gate: without all four agreements the provider is "
            "never called, and the tests assert that no buy is sent. It buys at the quoted "
            "price, never at a price computed locally, and it does not reconcile settlement.",
        ),
        notes="Deriv's WebSocket edge answered HTTP 530 from this deployment on 2026-12-21, so live submission is blocked at the provider until that edge answers.",
    ),
    Skill(
        skill_id="execution.micro_feasibility",
        version="1.0",
        purpose=(
            "Answer what a small account can actually send: the venue floor in capital, the "
            "round-trip cost, and the move needed just to break even."
        ),
        owner_team="trading.execution",
        module="app/execution/micro.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_micro_capital.py",),
        required_data="a venue rule set (min notional, min quantity, step) and a price",
        input_contract="MicroRules plus capital and price",
        output_contract=(
            "MicroPlan: sized quantity or the reason it cannot be sent, capital required, "
            "round-trip cost in bps, breakeven move, and losses to halve with a stop"
        ),
        permissions=("execution.read",),
        limitations=(
            "Arithmetic only: no win rate, no projection and no rounding up to make an order "
            "fit. The reference rule sets are inputs with a stated source and must be re-read "
            "from the venue's exchange information before trading.",
        ),
        notes=(
            "This is the module that answers '$1 to $1000' honestly: below a 5 USDT minimum "
            "notional no signal can be sent at all, and the plan says so with the capital "
            "that would be required."
        ),
    ),
    Skill(
        skill_id="execution.connector_coverage",
        version="1.0",
        purpose="Report how many independent venues can actually submit an order per division.",
        owner_team="trading.execution",
        module="app/markets/connectors.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_market_connectors.py",),
        required_data="registered connectors with their demonstrated capabilities",
        input_contract="connector specs: venue, division, capabilities, state",
        output_contract="per-division coverage with a live_ready verdict and a reason",
        permissions=("system.read",),
        limitations=(
            "Live readiness requires two distinct venues holding verified order submission. "
            "Two connectors to one venue fail together and do not count. No division is "
            "live-ready in this repository, which is the correct report.",
        ),
        notes="A single-path division is reported as a single point of failure.",
    ),
    Skill(
        skill_id="platform.generalist_composition",
        version="1.0",
        purpose="Answer an objective by composing the read-only capabilities that exist, and name what it cannot answer.",
        owner_team="platform.intelligence",
        module="app/intelligence/generalist.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_generalist.py",),
        required_data="none of its own; each step reports its own missing source",
        input_contract="a plain-language objective",
        output_contract="the intent, the plan, per-step findings and the steps it refused or could not run",
        permissions=("intelligence.read",),
        limitations=(
            "Deterministic routing over a keyword set, not a language model.",
            "Read-only: every skill outside its allowlist is refused, and it never places "
            "an order or changes a mode.",
            "It does not learn from its own output. Every report states agi_claim=false.",
        ),
        notes=(
            "The AGI framing is answered in docs/architecture/GENERALIST_ORCHESTRATOR.md: "
            "the composition shape is implementable today, the claim is not."
        ),
    ),
    Skill(
        skill_id="execution.connection_vault",
        version="1.0",
        purpose="Let a user connect their own venue account and report the money that is really there.",
        owner_team="trading.execution",
        module="app/accounts/connections.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=(
            "tests/test_connections.py",
            "tests/test_api_connections.py",
            "tests/test_venue_clients.py",
        ),
        required_data="the user's own venue credentials",
        input_contract="venue, environment and the credential fields that venue declares",
        output_contract="a connection state, the venue's balances, and funded capital per asset",
        permissions=("account.read", "account.write"),
        limitations=(
            "It reads an account; it cannot place an order. Status is derived from a real "
            "authenticated call, so a stored key is never reported as connected. Balances "
            "are per asset and are never summed across currencies without a rate. "
            "Verification is only proven against the venues whose clients are implemented "
            "and tested here; the others are refused rather than guessed at.",
        ),
        notes=(
            "Binance, OKX, Bybit, Coinbase, OANDA, MEXC and Kraken signing is exercised "
            "against local HTTP servers that recompute the signature, so the tests prove "
            "the request shape rather than a call to our own function. Venues without an "
            "adapter (MT4, MT5, cTrader, Exness, Weltrade, IC Markets, Pepperstone) are "
            "listed with the method they need and a blocker, and cannot be connected."
        ),
    ),
    Skill(
        skill_id="research.hypothesis_gate",
        version="1.0",
        purpose="Register a falsifiable trading idea, then let the evidence decide what it is worth.",
        owner_team="trading.research",
        module="app/research/hypotheses.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_research_hypotheses.py",),
        required_data="out-of-sample, cost-inclusive results with a deflated Sharpe and PBO",
        input_contract="a hypothesis with prediction and falsification, then Evidence records",
        output_contract="a Decision: supported, rejected or inconclusive, with reasons",
        permissions=("research.read", "research.write"),
        limitations=(
            "The gate judges the evidence it is given; it does not run the experiment or "
            "compute the Sharpe, PBO or deflated figures. SUPPORTED permits an experiment in "
            "the strategy lab, not capital: promotion still needs the acceptance ladder and "
            "Hard Risk. A single dataset can never support a hypothesis, by rule.",
        ),
        notes=(
            "Pre-registration is enforced: the dataset hash, prediction and falsification "
            "condition exist before evidence can be recorded, so a hypothesis cannot be "
            "written to fit a result. A net Sharpe above the gross one is treated as a "
            "calculation error and rejected."
        ),
    ),
    Skill(
        skill_id="quant.research_models",
        version="1.0",
        purpose=(
            "Estimate regimes, dynamic relationships, tail risk and the odds a result is "
            "an artefact of search."
        ),
        owner_team="trading.quant",
        module="app/quant/regimes_hmm.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=(
            "tests/test_montecarlo_overfitting.py",
            "tests/test_regimes_kalman_evt.py",
        ),
        required_data="returns, spreads or loss series with stated provenance",
        input_contract="price, return or loss series long enough for the model in question",
        output_contract=(
            "state probabilities and transitions, filtered slope and intercept, VaR and "
            "expected shortfall, or deflated Sharpe and PBO - each with its caveat"
        ),
        permissions=("quant.read",),
        limitations=(
            "One family entry covering five modules, each with its own limits: HMM needs the "
            "state count from the caller and can land in a local optimum; Kalman takes its "
            "variances from the caller rather than estimating them; EVT extrapolates beyond "
            "the sample and refuses a shape at or above 1; PBO and the deflated Sharpe "
            "correct selection bias and nothing else. Every module refuses samples too short "
            "to support its answer. None of them decides that a strategy is profitable.",
        ),
        notes=(
            "Recovery tests, not smoke tests: a two-regime series must yield the right "
            "volatility order, a known hedge ratio must be recovered, a GPD sample must "
            "return its shape, and two independent random walks must not look cointegrated. "
            "The modules live in app/quant/{montecarlo,overfitting,regimes_hmm,kalman,evt}.py."
        ),
    ),
    Skill(
        skill_id="quant.execution_costs",
        version="1.0",
        purpose=("Price a trade's fees, half-spread and market impact before anything is judged profitable."),
        owner_team="trading.quant",
        module="app/quant/costs.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_costs.py",),
        required_data="venue fee schedule, quoted spread, participation estimate",
        input_contract="notional, fee schedule, slippage model, liquidity, participation",
        output_contract="fee, slippage, total and bps per side, plus a ledger summary",
        permissions=("quant.read",),
        limitations=(
            "Every input is an estimate with error, and the model reports costs rather than "
            "a profitability claim. There is no default fee schedule: a caller without one "
            "gets an error instead of an optimistic zero. Impact follows a square-root law "
            "whose coefficient must be estimated on the instrument; the model is not "
            "validated against realised fills because no venue here returns them yet.",
        ),
        notes=(
            "Maker orders are charged only the fixed component, because they cross no "
            "spread. Break-even is reported in bps so a strategy's edge can be compared "
            "with its cost directly."
        ),
    ),
    Skill(
        skill_id="quant.cointegration",
        version="1.0",
        purpose=("Ask whether two price series are actually tethered before a spread is traded."),
        owner_team="trading.quant",
        module="app/quant/cointegration.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_cointegration.py",),
        required_data="two positive price series of at least 60 observations",
        input_contract="y and x price levels, optional max lag and significance level",
        output_contract=(
            "hedge ratio, intercept, ADF statistic with lags, critical values, half-life and a verdict"
        ),
        permissions=("quant.read",),
        limitations=(
            "Engle-Granger only; Johansen is not implemented. Critical values are "
            "large-sample approximations for one regressor with a constant, so small "
            "samples need the MacKinnon response surface. A structural break can fake "
            "cointegration and this test will not see it. Samples under 60 observations and "
            "constant regressors are refused rather than tested.",
        ),
        notes=(
            "The tests pin the two outcomes that matter: a simulated pair with a known ratio "
            "is recovered, and two independent random walks are rejected. A spread whose "
            "half-life exceeds half the sample is flagged rather than traded."
        ),
    ),
    Skill(
        skill_id="bt.chart_brief",
        version="1.0",
        purpose=(
            "Answer a question about the market with numbers the reader can check, or refuse and say why."
        ),
        owner_team="trading.intelligence",
        module="app/intelligence/bt/engine.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_bt_engine.py", "tests/test_api_bt.py"),
        required_data="an OHLC series with a named provider, a retrieval time and at least 40 bars",
        input_contract="a candle snapshot: symbol, timeframe, provider, retrieved_at, candles",
        output_contract=(
            "a report where every finding carries its evidence, its confidence and what "
            "would invalidate it; or a refusal code"
        ),
        permissions=("intelligence.read",),
        limitations=(
            "BT has no market feed of its own yet. Every brief is built from candles the "
            "caller supplies and stamped with the retrieval time the caller supplies, so "
            "the brief is only as honest as that input. Stale-for-timeframe data, data "
            "claiming to be from the future, unnamed and synthetic sources, and short "
            "series are refused rather than analysed. Nothing here forecasts, ranks "
            "instruments or places orders. Order book, funding, open interest and news "
            "are not inputs, and the report says so in its limitations every time.",
        ),
        notes=(
            "Built on app.markets.chart_reading and app.markets.behaviour, so BT and the "
            "quant layers measure the same market the same way. Confidence never exceeds "
            "the underlying chart read; conflicts lower it and are listed rather than "
            "averaged."
        ),
    ),
    Skill(
        skill_id="governance.delegated_autonomy",
        version="1.0",
        purpose=(
            "Let a user hand an agent a bounded, expiring grant to act on their behalf "
            "without handing it the risk gate."
        ),
        owner_team="trading.governance",
        module="app/orchestration/delegation.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_delegation.py", "tests/test_api_delegation.py"),
        required_data="the user's explicit grant: agent, profile, scope, cap and expiry",
        input_contract="a grant plus one request (agent, operation, venue, market, notional)",
        output_contract="an allow or a named refusal, and what still has to happen",
        permissions=("governance.read",),
        limitations=(
            "It decides what an agent may propose. Every result carries "
            "risk_gate_required=True and execution_permitted=False, so no grant reaches "
            "execution. Withdrawal and fund transfer are not in the grantable set: a "
            "delegation naming either cannot be constructed. A grant waives a human "
            "approval only when the profile is temporary and elevated, the waiver is "
            "explicit, the notional is capped and the grant expires. Grants are evaluated "
            "in memory; storing them and auditing each decision is not built yet.",
        ),
        notes=(
            "The refusals are the tested behaviour: wrong agent, wrong venue, wrong "
            "market, above the cap, expired, revoked, and a research profile asking to "
            "trade. The API previews a grant without writing it."
        ),
    ),
    Skill(
        skill_id="integrations.connector_reliability",
        version="1.0",
        purpose=(
            "Retry what is worth retrying, stop calling a host that keeps failing, and "
            "measure the latency that actually happens."
        ),
        owner_team="trading.platform",
        module="app/integrations/reliability.py",
        declared_state=OperationalState.TESTED,
        markets=ALL_MARKETS,
        tests=("tests/test_reliability.py", "tests/test_connections.py"),
        required_data="none; it wraps calls that already exist",
        input_contract="a callable, a retry policy, an optional breaker and latency recorder",
        output_contract="the value, the number of tries, and a p50/p95/p99 sample",
        permissions=("platform.read",),
        limitations=(
            "Only transport faults are retried. A rejected key, a 4xx answer or a malformed "
            "body is not retried, because asking again spends the venue's rate limit "
            "without changing the answer. The breaker is per host and lives in the process; "
            "a restart forgets it. Percentiles are nearest-rank over a bounded ring, so "
            "they describe recent calls rather than all time.",
        ),
        notes=(
            "Wired into the venue transport in app/accounts/venues.py, where it retries "
            "once and opens a breaker after five consecutive transport failures."
        ),
    ),
)


def skill(skill_id: str) -> Skill | None:
    for entry in SKILLS:
        if entry.skill_id == skill_id:
            return entry
    return None
