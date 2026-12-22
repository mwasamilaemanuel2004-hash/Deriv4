"""A generalist layer that composes the capabilities this repository actually has.

The question behind this module is the one the AGI discussion keeps asking: can one
system take a goal, decide what it needs, use several tools, and report an honest answer?
The answer here is narrower and more useful than a claim of general intelligence.

What this does:

* takes an objective in plain language,
* classifies it into an intent,
* resolves that intent into a plan over registered capabilities,
* runs only the read-only capabilities that are declared ``TESTED`` or better,
* returns the findings, and names every step it could not take and why.

What this does not do, and says so in every report:

* it has no world model and does not learn from its own outputs;
* it cannot act: no capability here places an order, changes a mode or writes a strategy;
* it does not invent a finding when a source is missing — the step comes back
  ``unavailable`` with the reason.

``agi_claim`` is always ``False``. That is not modesty, it is accuracy: a router over
tested functions is a composed capability, and calling it general intelligence would be
the same category of error as calling a stored API key a connected exchange.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy.orm import Session

from app.accounts import connections
from app.capabilities.contracts import OperationalState
from app.capabilities.registry import SKILLS, skill
from app.data.sources import Usage, usable_sources
from app.enums import MarketDivision
from app.execution.micro import MICRO_REFERENCE_RULES
from app.integrations.public_market import venue_matrix
from app.markets.connectors import default_connector_registry
from app.markets.rng import deriv_synthetic_policy
from app.research.claims import COMMON_CLAIMS, ClaimState

AGI_CLAIM = False

TOKEN = re.compile(r"[a-z0-9']+")

SCOPE = (
    "A deterministic planner over the capabilities declared in the registry. It composes "
    "read-only evidence, refuses anything that can act, and reports a missing source as "
    "unavailable instead of guessing. It has no world model and does not learn from its "
    "own output, so it is not an artificial general intelligence."
)

#: Capabilities this layer is allowed to run. It is an allowlist, not a prefix rule: a
#: skill whose name happens to start with ``execution.`` is not automatically safe, and
#: one that does not is not automatically dangerous. Everything absent is refused.
READ_ONLY_CAPABILITIES = frozenset(
    {
        "execution.connection_vault",
        "execution.connector_coverage",
        "execution.micro_feasibility",
        "market.edge_evidence",
        "market.chart_reading",
        "market.venue_matrix",
        "research.evidence_surface",
        "risk.temperament",
    }
)

#: Platform facts that are read straight from code, with no registry entry.
PLATFORM_CAPABILITIES = frozenset({"platform.capability_inventory"})

READABLE_STATES = frozenset(
    {
        OperationalState.TESTED,
        OperationalState.VALIDATING,
        OperationalState.VERIFIED,
        OperationalState.ACTIVE,
    }
)


class Intent(StrEnum):
    CAPITAL = "capital"
    CONNECTIVITY = "connectivity"
    EDGE = "edge"
    EVIDENCE = "evidence"
    INVENTORY = "inventory"
    RISK = "risk"
    CHART = "chart"
    OVERVIEW = "overview"
    UNKNOWN = "unknown"


KEYWORDS: dict[Intent, tuple[str, ...]] = {
    Intent.CAPITAL: ("money", "capital", "balance", "fund", "hela", "pesa", "account value"),
    Intent.CONNECTIVITY: ("connect", "exchange", "broker", "venue", "api", "market data"),
    Intent.EDGE: ("edge", "predict", "random", "synthetic", "profitable", "beat"),
    Intent.EVIDENCE: (
        "backtest",
        "real data",
        "dataset",
        "validate",
        "taught",
        "proof",
        "evidence",
        "ushahidi",
        "majaribio",
    ),
    Intent.INVENTORY: ("capabilit", "skill", "what can", "uwao", "features"),
    Intent.RISK: ("risk", "drawdown", "exposure", "hatari"),
    Intent.CHART: (
        "chart",
        "pattern",
        "environment",
        "regime",
        "trend",
        "range",
        "breakout",
        "mazingira",
        "chati",
    ),
}

INTENT_STEPS: dict[Intent, tuple[str, ...]] = {
    Intent.CAPITAL: ("execution.connection_vault",),
    Intent.CONNECTIVITY: (
        "market.venue_probe",
        "market.venue_matrix",
        "execution.connector_coverage",
        "execution.connection_vault",
    ),
    Intent.EDGE: (
        "market.edge_evidence",
        "execution.connector_coverage",
        "execution.micro_feasibility",
    ),
    Intent.EVIDENCE: ("research.evidence_surface", "market.edge_evidence"),
    Intent.INVENTORY: ("platform.capability_inventory",),
    Intent.RISK: ("risk.temperament", "execution.connection_vault"),
    Intent.CHART: ("market.chart_reading",),
    Intent.OVERVIEW: (
        "platform.capability_inventory",
        "execution.connection_vault",
        "execution.connector_coverage",
        "market.venue_matrix",
        "execution.micro_feasibility",
        "market.edge_evidence",
        "research.evidence_surface",
        "risk.temperament",
    ),
    Intent.UNKNOWN: (),
}


@dataclass(frozen=True)
class Step:
    capability_id: str
    title: str
    read_only: bool
    available: bool
    reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "capability_id": self.capability_id,
            "title": self.title,
            "read_only": self.read_only,
            "available": self.available,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Finding:
    capability_id: str
    status: str  # ok | empty | unavailable | refused
    detail: dict[str, object] = field(default_factory=dict)
    note: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "capability_id": self.capability_id,
            "status": self.status,
            "detail": self.detail,
            "note": self.note,
        }


@dataclass(frozen=True)
class GeneralistReport:
    objective: str
    intent: Intent
    steps: tuple[Step, ...]
    findings: tuple[Finding, ...]
    agi_claim: bool = AGI_CLAIM
    scope: str = SCOPE
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def answered(self) -> tuple[Finding, ...]:
        return tuple(finding for finding in self.findings if finding.status == "ok")

    @property
    def unanswered(self) -> tuple[Finding, ...]:
        return tuple(finding for finding in self.findings if finding.status != "ok")

    def as_dict(self) -> dict[str, object]:
        return {
            "objective": self.objective,
            "intent": self.intent.value,
            "agi_claim": self.agi_claim,
            "scope": self.scope,
            "generated_at": self.generated_at.isoformat(),
            "steps": [step.as_dict() for step in self.steps],
            "findings": [finding.as_dict() for finding in self.findings],
            "answered": len(self.answered),
            "unanswered": len(self.unanswered),
        }


#: Capabilities this module knows how to execute. A step that is not here is planned but
#: reported unavailable, which keeps the plan honest about what is wired.
EXECUTORS = (
    "execution.connection_vault",
    "execution.connector_coverage",
    "execution.micro_feasibility",
    "market.edge_evidence",
    "market.venue_matrix",
    "research.evidence_surface",
    "risk.temperament",
    "platform.capability_inventory",
)


#: Ties go to the earlier intent. "How much money do I have at my exchanges?" mentions
#: both money and an exchange; the question is about money, so capital wins the tie.
INTENT_PRIORITY: tuple[Intent, ...] = (
    Intent.CAPITAL,
    Intent.RISK,
    Intent.EVIDENCE,
    Intent.EDGE,
    Intent.CHART,
    Intent.CONNECTIVITY,
    Intent.INVENTORY,
)


def _mentions(text: str, keyword: str) -> bool:
    """Whole-word matching, with a plural or inflection tolerated.

    Substring matching is not good enough here: "capital" contains "api", so a question
    about money would route to connectivity. Tokens are compared, not characters.
    """
    if " " in keyword:
        return keyword in text
    for token in TOKEN.findall(text):
        if token == keyword:
            return True
        if len(keyword) >= 4 and token.startswith(keyword):
            return True
    return False


def classify(objective: str) -> Intent:
    text = objective.lower()
    if not text.strip():
        return Intent.UNKNOWN
    best: Intent | None = None
    best_score = 0
    for intent in INTENT_PRIORITY:
        score = sum(1 for word in KEYWORDS[intent] if _mentions(text, word))
        if score > best_score:
            best, best_score = intent, score
    return best or Intent.OVERVIEW


def resolve(capability_id: str) -> Step:
    """Turn one capability id into a step, or into a refusal with a reason."""
    if capability_id in PLATFORM_CAPABILITIES:
        return Step(
            capability_id=capability_id,
            title="The capability registry, counted by declared state",
            read_only=True,
            available=True,
        )
    entry = skill(capability_id)
    if entry is None:
        return Step(
            capability_id=capability_id,
            title=capability_id,
            read_only=False,
            available=False,
            reason="not declared in the capability registry",
        )
    if capability_id not in READ_ONLY_CAPABILITIES:
        return Step(
            capability_id=capability_id,
            title=entry.purpose,
            read_only=False,
            available=False,
            reason="not on the read-only allowlist, so this layer will not run it",
        )
    if entry.declared_state not in READABLE_STATES:
        return Step(
            capability_id=capability_id,
            title=entry.purpose,
            read_only=True,
            available=False,
            reason=f"declared state is {entry.declared_state}",
        )
    if capability_id not in EXECUTORS:
        return Step(
            capability_id=capability_id,
            title=entry.purpose,
            read_only=True,
            available=False,
            reason="declared and tested, but this layer has no executor for it yet",
        )
    return Step(capability_id=capability_id, title=entry.purpose, read_only=True, available=True)


def plan(objective: str) -> tuple[Step, ...]:
    return tuple(resolve(capability_id) for capability_id in INTENT_STEPS[classify(objective)])


def _vault(session: Session, user_id: int, now: datetime) -> Finding:
    views = connections.list_connections(session, user_id=user_id, now=now)
    report = connections.funded_capital(session, user_id=user_id, now=now)
    detail: dict[str, object] = {
        "funded_capital": report.as_dict(),
        "connections": [
            {
                "venue": view.venue,
                "environment": view.environment,
                "status": view.status,
                "verified": view.verified,
            }
            for view in views
        ],
    }
    if not views:
        return Finding(
            capability_id="execution.connection_vault",
            status="empty",
            detail=detail,
            note="This user has not connected a venue yet, so there is no capital to report.",
        )
    if report.verified_connections == 0:
        return Finding(
            capability_id="execution.connection_vault",
            status="empty",
            detail=detail,
            note=(
                "A venue is stored but none is verified, and an unverified connection is "
                "not evidence of money."
            ),
        )
    return Finding(capability_id="execution.connection_vault", status="ok", detail=detail)


def _connector_coverage() -> Finding:
    registry = default_connector_registry()
    detail: dict[str, object] = {
        "coverages": [coverage.as_dict() for coverage in registry.coverages()],
        "live_ready_divisions": [division.value for division in registry.live_ready_divisions()],
        "single_points_of_failure": [
            coverage.division.value for coverage in registry.single_points_of_failure()
        ],
    }
    if not detail["live_ready_divisions"]:
        return Finding(
            capability_id="execution.connector_coverage",
            status="ok",
            detail=detail,
            note=(
                "No division has two independent venues with verified order submission, so "
                "no division is live-ready. That is the current fact, not an outage."
            ),
        )
    return Finding(capability_id="execution.connector_coverage", status="ok", detail=detail)


def _edge_evidence() -> Finding:
    policy = deriv_synthetic_policy()
    return Finding(
        capability_id="market.edge_evidence",
        status="ok",
        detail=policy.as_dict(),
        note="A policy statement backed by the statistical tests, not a forecast.",
    )


def _inventory() -> Finding:
    counts: dict[str, int] = {}
    for entry in SKILLS:
        counts[entry.declared_state.value] = counts.get(entry.declared_state.value, 0) + 1
    detail = {
        "skills": len(SKILLS),
        "by_state": dict(sorted(counts.items())),
        "tested_or_better": [entry.skill_id for entry in SKILLS if entry.declared_state in READABLE_STATES],
    }
    return Finding(capability_id="platform.capability_inventory", status="ok", detail=detail)


def _evidence_surface() -> Finding:
    """What can be measured, on what data, under which licence — and what has not been run.

    This is deliberately a map rather than a result. A study needs minutes and a licensed
    file, so claiming a number here would mean inventing one. The finding names the
    research-grade sources per division and the taught rules that are waiting for a
    verdict, and says that no study result is being claimed.
    """
    divisions = [division.value for division in MarketDivision]
    usable = {
        division: [
            {
                "source_id": entry.id,
                "provider": entry.provider,
                "licence": entry.licence,
                "timeframes": list(entry.timeframes),
                "instruments": entry.instruments,
            }
            for entry in usable_sources(MarketDivision(division), Usage.RESEARCH)
        ]
        for division in divisions
    }
    claims = [
        {
            "claim_id": entry.claim_id,
            "name": entry.name,
            "taught_by": entry.taught_by,
            "state": ClaimState.UNVALIDATED.value,
        }
        for entry in COMMON_CLAIMS
    ]
    detail: dict[str, object] = {
        "research_sources_by_division": usable,
        "divisions_with_a_licensed_source": [division for division, entries in usable.items() if entries],
        "taught_claims_awaiting_a_verdict": claims,
        "study_results_claimed": 0,
    }
    if not detail["divisions_with_a_licensed_source"]:
        return Finding(
            capability_id="research.evidence_surface",
            status="empty",
            detail=detail,
            note="No division has a licensed research source, so nothing can be measured yet.",
        )
    return Finding(
        capability_id="research.evidence_surface",
        status="ok",
        detail=detail,
        note=(
            "This is a map of what can be measured, not a measurement. A study is run "
            "offline against a licensed file (app/research/study.py) and its numbers are "
            "reported with the file's hash and licence; no result is claimed here."
        ),
    )


def _chart_reading() -> Finding:
    """What the chart reader measures, and the environment table it classifies into.

    The reader needs a candle series, and a generalist run has no symbol, so this
    reports the contract and the playbook rather than inventing a chart. A caller with
    bars passes them to ``read_chart``; nothing here guesses what a market is doing.
    """
    from app.markets.chart_reading import MIN_READ_BARS, PLAYBOOK

    detail: dict[str, object] = {
        "minimum_bars": MIN_READ_BARS,
        "metrics": [
            "efficiency_ratio",
            "r_squared",
            "slope_per_bar_atr",
            "atr_pct",
            "volatility_percentile",
            "range_expansion",
            "structure",
            "body_ratio",
            "upper_wick_share",
            "lower_wick_share",
            "momentum_decay",
            "support",
            "resistance",
        ],
        "environments": {
            name: {
                "suits": list(entry["suits"]),  # type: ignore[call-overload]
                "avoids": list(entry["avoids"]),  # type: ignore[call-overload]
                "invalidation": entry["invalidation"],
            }
            for name, entry in PLAYBOOK.items()
        },
        "computed": "deterministic, from OHLC prices; no model call produces a metric",
    }
    return Finding(
        capability_id="market.chart_reading",
        status="ok",
        detail=detail,
        note=(
            "This lists what the reader measures and what each environment means for "
            "strategy selection. It does not report the environment of any market, because "
            "no series was supplied to this run."
        ),
    )


def _venue_intervals(matrix: list[dict[str, object]]) -> set[object]:
    intervals: set[object] = set()
    for row in matrix:
        values = row.get("intervals")
        if isinstance(values, list):
            intervals.update(values)
    return intervals


def _venue_matrix() -> Finding:
    """How many venues can be read, which ones cannot, and what none of them can do."""
    matrix = venue_matrix()
    reachable = [row for row in matrix if row["reachable"]]
    blocked = [
        {"venue": row["venue"], "status": row["blocked_status"], "notes": row["notes"]}
        for row in matrix
        if not row["reachable"]
    ]
    detail: dict[str, object] = {
        "venues": len(matrix),
        "reachable": len(reachable),
        "blocked": blocked,
        "reachable_venues": [row["venue"] for row in reachable],
        "intervals": sorted({str(interval) for interval in _venue_intervals(matrix)}),
        "order_paths": 0,
        "why_no_order_paths": (
            "every registered venue adapter is public market data only: no credential is "
            "held, no account is linked, and order submission is UNAVAILABLE on each"
        ),
    }
    if not reachable:
        return Finding(
            capability_id="market.venue_matrix",
            status="empty",
            detail=detail,
            note="No venue answered from this deployment.",
        )
    return Finding(
        capability_id="market.venue_matrix",
        status="ok",
        detail=detail,
        note=(
            "Reading a price is not permission to send an order. The venue count measures "
            "redundancy of data, and the order-path count is zero until a venue confirms "
            "submission."
        ),
    )


def _micro_feasibility() -> Finding:
    """The venue floor, expressed as capital — the arithmetic that answers "$1 to $1000"."""
    rows = []
    for rules in MICRO_REFERENCE_RULES:
        rows.append(
            {
                "venue": rules.venue,
                "symbol": rules.symbol,
                "min_notional": str(rules.min_notional),
                "min_quantity": str(rules.min_quantity),
                "quantity_step": str(rules.quantity_step),
                "round_trip_cost_bps": str(rules.round_trip_cost_bps),
                "breakeven_move_pct": str(rules.round_trip_cost_bps / 100),
                "source": rules.source,
            }
        )
    detail: dict[str, object] = {
        "rule_sets": rows,
        "how_to_size": (
            "app.execution.micro.capital_required(rules, price) gives the smallest capital "
            "that clears the floor with costs included; plan_micro_trade sizes the largest "
            "order a given capital can send and says why when it cannot."
        ),
        "price_required": True,
        "prices_used": 0,
    }
    return Finding(
        capability_id="execution.micro_feasibility",
        status="ok",
        detail=detail,
        note=(
            "These are venue floors and cost models, not a forecast. Turning a quantity "
            "floor into a capital requirement needs a price, and this layer does not "
            "invent one: run the calculation with a price you obtained from a venue."
        ),
    )


def _risk_posture() -> Finding:
    return Finding(
        capability_id="risk.temperament",
        status="empty",
        detail={},
        note=(
            "No per-user risk record is supplied to this layer yet, so no posture is "
            "reported. An empty answer is better than a calm one that was not measured."
        ),
    )


def execute(
    objective: str,
    *,
    session: Session,
    user_id: int,
    now: datetime | None = None,
) -> GeneralistReport:
    """Plan for the objective and run every step that is available and read-only."""
    moment = now or datetime.now(UTC)
    steps = plan(objective)
    findings: list[Finding] = []
    for step in steps:
        if not step.read_only:
            findings.append(
                Finding(
                    capability_id=step.capability_id,
                    status="refused",
                    note=step.reason or "this layer does not act",
                )
            )
            continue
        if not step.available:
            findings.append(
                Finding(
                    capability_id=step.capability_id,
                    status="unavailable",
                    note=step.reason or "not available",
                )
            )
            continue
        if step.capability_id == "execution.connection_vault":
            findings.append(_vault(session, user_id, moment))
        elif step.capability_id == "execution.connector_coverage":
            findings.append(_connector_coverage())
        elif step.capability_id == "market.edge_evidence":
            findings.append(_edge_evidence())
        elif step.capability_id == "market.chart_reading":
            findings.append(_chart_reading())
        elif step.capability_id == "market.venue_matrix":
            findings.append(_venue_matrix())
        elif step.capability_id == "execution.micro_feasibility":
            findings.append(_micro_feasibility())
        elif step.capability_id == "research.evidence_surface":
            findings.append(_evidence_surface())
        elif step.capability_id == "platform.capability_inventory":
            findings.append(_inventory())
        elif step.capability_id == "risk.temperament":
            findings.append(_risk_posture())
        else:  # pragma: no cover - plan() and EXECUTORS are kept in step
            findings.append(
                Finding(
                    capability_id=step.capability_id,
                    status="unavailable",
                    note="no executor is registered",
                )
            )
    return GeneralistReport(
        objective=objective,
        intent=classify(objective),
        steps=steps,
        findings=tuple(findings),
        generated_at=moment,
    )
