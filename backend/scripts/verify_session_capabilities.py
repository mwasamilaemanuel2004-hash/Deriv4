"""Verify every capability added in this work, end to end, in one run.

Not a substitute for the test suite: a fast contract check that the modules import, the
registry agrees they exist, and one real decision path through each of them still works.

Run: PYTHONPATH=. ../.venv/bin/python scripts/verify_session_capabilities.py
"""

from __future__ import annotations

import importlib
import os
import sys
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/deriv4-verify.db")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("JWT_SECRET", "verify-secret-" + "x" * 40)
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "0" * 64)
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")

BACKEND = Path(__file__).resolve().parents[1]

MODULES = (
    "app.quant.regimes_hmm",
    "app.quant.montecarlo",
    "app.quant.overfitting",
    "app.quant.evt",
    "app.marketdata.contracts",
    "app.marketdata.validate",
    "app.marketdata.pipeline",
    "app.marketdata.store",
    "app.research.hypotheses",
    "app.execution.native_kernel",
    "app.capital.classes",
    "app.capital.eligibility",
    "app.capital.dynamic_risk",
    "app.execution.authorization",
    "app.reliability.losses",
    "app.reliability.discipline",
)

CAPABILITIES = (
    "statistics.regime_hmm",
    "execution.native_kernel",
    "capital.classification",
    "capital.micro_eligibility",
    "capital.dynamic_risk",
    "execution.authorization_gate",
    "reliability.loss_diagnosis",
    "reliability.instruction_discipline",
)

MODULES = MODULES + (
    "app.reliability.watchdog",
    "app.reliability.governance_ops",
    "app.reliability.readiness",
    "app.marketdata.streams.base",
    "app.marketdata.streams.providers",
    "app.marketdata.streams.pipeline",
)
CAPABILITIES = CAPABILITIES + (
    "reliability.component_watchdog",
    "reliability.connector_readiness",
    "reliability.safe_response",
    "marketdata.stream_contract",
    "marketdata.live_stream_verification",
)

MODULES = MODULES + (
    "app.stocks.exchanges",
    "app.stocks.holdings",
    "app.stocks.sources",
    "app.commands.registry",
    "app.environment.probe",
)
CAPABILITIES = CAPABILITIES + ("stocks.exchange_registry", "stocks.holdings_ledger", "stocks.data_sources")

CAPABILITIES = CAPABILITIES + ("commands.registry", "commands.environment_inventory")

MODULES = MODULES + (
    "app.knowledge.embeddings",
    "app.knowledge.rag",
    "app.knowledge.router",
    "app.quant.arbitrage",
)
CAPABILITIES = CAPABILITIES + (
    "knowledge.rag_local",
    "knowledge.embeddings_hashing",
    "knowledge.llm_router",
    "quant.arbitrage_net_edge",
)

MODULES = MODULES + ("app.venue_http", "app.bybit", "app.mt5_bridge")
CAPABILITIES = CAPABILITIES + (
    "execution.venue_http_submission_states",
    "integrations.bybit_client",
    "integrations.mt5_bridge",
)

MODULES = MODULES + ("app.instruments.currency",)
CAPABILITIES = CAPABILITIES + ("instruments.audit_currency",)

MODULES = MODULES + ("app.execution.live_gateway",)
CAPABILITIES = CAPABILITIES + ("execution.live_gateway",)

MODULES = MODULES + ("app.accounts.scopes",)
CAPABILITIES = CAPABILITIES + ("accounts.permission_scopes",)

MODULES = MODULES + ("app.accounts.environments",)
CAPABILITIES = CAPABILITIES + ("accounts.environments",)

MODULES = MODULES + ("app.execution.bybit_adapter",)
CAPABILITIES = CAPABILITIES + ("integrations.bybit_demo_adapter",)

MODULES = MODULES + ("app.binance", "app.execution.binance_adapter")
CAPABILITIES = CAPABILITIES + ("integrations.binance_adapter",)

failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"{'PASS' if condition else 'FAIL'}  {label}{'' if condition else '  ' + detail}")
    if not condition:
        failures.append(label)


def main() -> int:
    for name in MODULES:
        try:
            importlib.import_module(name)
            check(f"import {name}", True)
        except Exception as error:  # noqa: BLE001 - the point is to report anything
            check(f"import {name}", False, repr(error))

    from app.quant.registry import CAPABILITIES as registry

    by_key = {capability.key: capability for capability in registry}
    for key in CAPABILITIES:
        entry = by_key.get(key)
        exists = entry is not None and (BACKEND / entry.evidence).exists()
        check(f"registry {key} with its test file", exists)

    from app.capital.classes import classify
    from app.capital.dynamic_risk import MarketCondition, budget_for
    from app.capital.eligibility import Proposal as P
    from app.capital.eligibility import Verdict, assess
    from app.execution.authorization import AuthorizationRequest, AuthorizerConfig, OrderAuthorizer
    from app.execution.micro import MicroRules
    from app.execution.native_kernel import Level, kernel_state, walk_book
    from app.reliability.discipline import Instruction, ProposedAction
    from app.reliability.discipline import Level as ILevel
    from app.reliability.discipline import check as check_action
    from app.reliability.losses import FailureKind, LossEvidence, diagnose

    rules = MicroRules(
        venue="deriv",
        symbol="R_100",
        min_notional=Decimal("1"),
        min_quantity=Decimal("1"),
        quantity_step=Decimal("1"),
        fee_bps=Decimal("5"),
        spread_bps=Decimal("2"),
        slippage_bps=Decimal("1"),
        source="verify",
    )
    reference = walk_book([Level(1000, 10), Level(1001, 10)], 15)
    check(
        "kernel walks the book",
        (reference.filled, reference.notional) == (15, 10 * 1000 + 5 * 1001),
        str(reference),
    )
    print(f"      kernel backend: {kernel_state()['backend']}")

    position = classify(Decimal("1000"))
    check("classify 1000 as class D", position.band.letter.value == "class_d")
    budget = budget_for(position, MarketCondition(Decimal("0.3"), Decimal("0.5"), Decimal("0"), 0))
    check("dynamic risk halves on a hostile regime", budget.multiplier == Decimal("0.5"))
    decision = assess(
        P(
            equity=Decimal("1000"),
            price=Decimal("100"),
            stop_pct=Decimal("0.01"),
            expected_edge_bps=Decimal("60"),
            rules=rules,
        ),
        risk_budget_override=budget.effective,
    )
    check(
        "eligibility says TRADE at the reduced budget",
        decision.verdict is Verdict.TRADE,
        decision.verdict.value,
    )
    weak = assess(
        P(
            equity=Decimal("1000"),
            price=Decimal("100"),
            stop_pct=Decimal("0.01"),
            expected_edge_bps=Decimal("20"),
            rules=rules,
        ),
        risk_budget_override=budget.effective,
    )
    check(
        "eligibility says WAIT when the edge does not clear costs",
        weak.verdict is Verdict.WAIT,
        weak.verdict.value,
    )

    authorizer = OrderAuthorizer(
        AuthorizerConfig(
            rules=rules,
            expected_edge_bps=Decimal("60"),
            tick_price=Decimal("0.01"),
            tick_size_ticks=10,
            max_notional_ticks=100_000_000_000,
            reference_price_ticks=10_000,
            collar_bps=50,
        )
    )
    clean = authorizer.authorize(
        AuthorizationRequest(
            equity=Decimal("1000"),
            price=Decimal("100"),
            price_ticks=10_000,
            stop_pct=Decimal("0.01"),
            condition=MarketCondition(Decimal("1"), Decimal("0.5"), Decimal("0"), 0),
        )
    )
    check("authoriser allows a clean order", clean.allowed, str(clean.codes))

    normal = diagnose(LossEvidence(Decimal("1"), Decimal("2"), Decimal("1"), Decimal("1"), 1))
    check("a normal loss is not a failure", normal.kind is FailureKind.NORMAL_EXPECTED_LOSS)
    stale = diagnose(LossEvidence(Decimal("1"), Decimal("2"), Decimal("1"), Decimal("1"), 600))
    check("stale data blocks entries", stale.kind is FailureKind.DATA_FAILURE)

    instructions = (
        Instruction(ILevel.SECURITY_AND_LEGAL, "no live", "owner", "1"),
        Instruction(ILevel.OWNER_POLICY, "risk capped", "owner", "1"),
    )
    refusal = check_action(
        ProposedAction(kind="raise_risk", requested_by=ILevel.STRATEGY_CONFIGURATION), instructions
    )
    check("a lower level cannot raise risk", not refusal.allowed)

    from app.reliability.watchdog import Component, ComponentReport, Notifier, evaluate

    quiet = evaluate(
        __import__("datetime").datetime(2026, 12, 24, 12, 0, tzinfo=__import__("datetime").UTC),
        (
            ComponentReport(
                component=Component.AGENTS,
                last_seen=__import__("datetime").datetime(
                    2026, 12, 24, 11, 0, tzinfo=__import__("datetime").UTC
                ),
                heartbeat_seconds=60,
            ),
        ),
    )
    check("a silent agent produces a finding", len(quiet) == 1)
    message = Notifier().notify(
        quiet[0], __import__("datetime").datetime(2026, 12, 24, 12, 0, tzinfo=__import__("datetime").UTC)
    )
    check(
        "the finding carries a six-question message",
        message is not None and "WHAT HAPPENED" in str(message["body"]),
    )

    from app.reliability.readiness import REFUSED_ACTIONS, ConnectorChecks, ConnectorStatus, plan_response

    checks = ConnectorChecks(dns=True, api_available=True, authenticated=True)
    check(
        "authentication alone is not trade ready",
        checks.status(trading_enabled=True) is ConnectorStatus.READ_ONLY,
    )
    plan = plan_response(diagnosis_kind="execution_failure", execution_state_uncertain=True)
    check(
        "an uncertain fill is reconciled first and never retried",
        plan.reconcile_before_new_order and not ({a.value for a in plan.actions} & REFUSED_ACTIONS),
    )

    from app.reliability.governance_ops import AgentScorecard, Lesson, LessonCategory

    busy = AgentScorecard("a", 100, 10, 100, 100, 100, 100, 5, 0, 5, 5)
    check("activity alone does not earn ACTIVE", busy.verdict() == "DISABLE")
    check(
        "a single loss cannot be approved for retraining",
        not Lesson("i", LessonCategory.DATA, "x", "t", "d", 1).retraining_allowed,
    )

    print()
    print(f"modules: {len(MODULES)}, capabilities: {len(CAPABILITIES)}, failures: {len(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
