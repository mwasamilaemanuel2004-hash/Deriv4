"""The skills this repository implements, and the evidence that backs each one.

A skill appears here only if a module exists and at least one test exercises it.
The registry is not a wish list: the absent capabilities are declared with the
state that says so (``UNAVAILABLE`` for the LLM router, ``DATA_REQUIRED`` for a
live options chain), because an omission would read as "nobody thought of it".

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
            "Promoted from UNAVAILABLE to PARTIAL because the code path now exists and is "
            "verified end to end; the deployment still has nothing to route to."
        ),
    ),
)


def skill(skill_id: str) -> Skill | None:
    for entry in SKILLS:
        if entry.skill_id == skill_id:
            return entry
    return None
