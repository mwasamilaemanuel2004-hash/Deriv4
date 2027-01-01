"""System, architecture and intelligence endpoints.

Every response distinguishes what is implemented from what is merely declared.
Nothing in this router submits an order.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.enums import (
    CapabilityState,
    DecisionCommand,
    MarketDivision,
    PipelineStage,
    ResearchEvidenceStatus,
    RiskScope,
    RiskVerdict,
)
from app.execution.contracts import ExecutionCapability
from app.execution.factory import get_gateway
from app.integrations import connectivity
from app.integrations.contracts import ProbeNotSupported
from app.integrations.provider_facts import PROVIDER_FACTS
from app.integrations.provider_facts import summary as provider_fact_summary
from app.integrations.registry import integration_registry
from app.llm import config as llm_config
from app.llm.router import LlmRouter
from app.markets.contracts import DataQuality, MarketIntelligence, StrategyIntent
from app.markets.readiness import readiness_summary
from app.markets.registry import division_registry
from app.news import store as news_store
from app.news.pipeline import assess_records
from app.migrations import current_revision
from app.models import (
    AuditEvent,
    AutomationJob,
    RiskAssessment,
    User,
)
from app.observability.latency import RECORDER
from app.orchestration.mother_brain import (
    BrainContext,
    ExecutionPolicy,
    MotherBrain,
    ResearchEvidence,
)
from app.orchestration.risk_guardian import RiskContext
from app.quantum.providers import QuantumProviderState, quantum_registry
from app.security.audit import record_audit
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/system", tags=["system"])

SystemReader = Annotated[User, Depends(require_permission("system.read"))]
SystemOperator = Annotated[User, Depends(require_permission("system.operate"))]
AuditReader = Annotated[User, Depends(require_permission("audit.read"))]
DbSession = Annotated[Session, Depends(get_db)]

mother_brain = MotherBrain()


class ComponentHealth(BaseModel):
    name: str
    status: Literal["ok", "degraded", "down", "unavailable", "stale", "unknown"]
    detail: str = ""
    #: A required component that has never run degrades overall health; an
    #: optional one (a provider without an adapter) does not.
    required: bool = True


class HealthOut(BaseModel):
    status: Literal["ok", "degraded", "down"]
    version: str
    phase: str
    environment: str
    schema_revision: str | None
    checked_at: datetime
    components: list[ComponentHealth]
    execution: dict[str, object]


class IntegrationOut(BaseModel):
    provider: str
    display_name: str
    kind: str
    divisions: list[str]
    docs_url: str
    credential_requirements: list[str]
    capabilities: dict[str, str]
    probe_supported: bool
    reachable: bool | None = None
    notes: str


class IntegrationHealthOut(BaseModel):
    provider: str
    state: str
    authenticated: bool | None
    permissions: list[str]
    data_freshness_seconds: float | None
    last_error: str | None
    rate_limit: str | None
    retry_policy: str
    checked_at: datetime
    detail: dict[str, object]


class DivisionOut(BaseModel):
    division: str
    title: str
    scope: str
    state: str
    providers: list[str]
    registered: bool
    execution_available: bool
    notes: str


class ArchitectureOut(BaseModel):
    phase: str
    pipeline: list[str]
    decision_commands: list[str]
    risk_scopes: list[str]
    risk_verdicts: list[str]
    divisions: list[DivisionOut]
    execution_policy: dict[str, object]
    limitations: list[str]


class DataInputs(BaseModel):
    usable: bool = False
    reason: str = ""
    freshness_seconds: float | None = None


class IntelligenceInputs(BaseModel):
    regime: str = "unknown"
    confidence: Decimal = Field(default=Decimal("0"), ge=0, le=1)


class StrategyInputs(BaseModel):
    key: str = "unspecified"
    direction: Literal["long", "short", "none"] = "none"
    size: Decimal = Field(default=Decimal("0"), ge=0)
    confidence: Decimal = Field(default=Decimal("0"), ge=0, le=1)


class RiskInputs(BaseModel):
    equity: Decimal = Field(gt=0)
    proposed_size: Decimal = Field(default=Decimal("0"), ge=0)
    daily_pnl: Decimal = Decimal("0")
    drawdown_pct: Decimal = Field(default=Decimal("0"), ge=0)
    gross_exposure: Decimal = Field(default=Decimal("0"), ge=0)
    correlated_exposure: Decimal = Field(default=Decimal("0"), ge=0)
    consecutive_losses: int = Field(default=0, ge=0)
    open_positions: int = Field(default=0, ge=0)
    market_open: bool = True
    kill_switch: bool = False
    bot_paused: bool = False
    strategy_approved: bool = True


class PolicyInputs(BaseModel):
    environment: Literal["demo", "live"] = "demo"
    daily_loss_limit: Decimal | None = Field(default=None, gt=0)
    max_drawdown_pct: Decimal | None = Field(default=Decimal("10"), gt=0)
    max_exposure_pct: Decimal | None = Field(default=Decimal("20"), gt=0)
    max_position_size_pct: Decimal | None = Field(default=Decimal("5"), gt=0)
    max_correlated_exposure_pct: Decimal | None = Field(default=Decimal("30"), gt=0)
    max_consecutive_losses: int | None = Field(default=5, ge=1)


class ResearchInputs(BaseModel):
    """Optional research evidence. Only validated evidence may move a decision."""

    source: str = Field(default="research", max_length=64)
    status: Literal["validated", "experimental"] = "experimental"
    agrees_with_intent: bool = True
    confidence: Decimal = Field(default=Decimal("0"), ge=0, le=1)
    detail: str = Field(default="", max_length=512)


class EvaluationRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Za-z0-9_]{2,48}$")
    division: MarketDivision = MarketDivision.DERIV
    data: DataInputs = DataInputs()
    intelligence: IntelligenceInputs = IntelligenceInputs()
    strategy: StrategyInputs = StrategyInputs()
    risk: RiskInputs
    policy: PolicyInputs = PolicyInputs()
    operator_command: DecisionCommand | None = None
    research: ResearchInputs | None = None


class EvaluationOut(BaseModel):
    correlation_id: str
    symbol: str
    division: str
    command: str
    reason: str
    execution_permitted: bool
    approved_size: str
    risk_verdict: str
    stages: list[dict[str, object]]
    breaches: list[dict[str, object]]
    advisory_only: bool = True
    context_source: str = "caller_supplied_advisory"
    risk_authority: str = "mother_brain_process_singleton"


class AuditEventOut(BaseModel):
    id: int
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    ip_address: str | None
    detail: dict[str, object]
    created_at: datetime


def _db_check(db: Session) -> ComponentHealth:
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - only reachable on a broken database
        return ComponentHealth(name="database", status="down", detail=type(exc).__name__)
    return ComponentHealth(name="database", status="ok", detail="Database connection is responsive.")


def _research_check(db: Session) -> ComponentHealth:
    """Report the lab scheduler's real state; never a green placeholder."""
    row = db.scalar(
        select(AutomationJob)
        .where(AutomationJob.kind == "research.lab")
        .order_by(AutomationJob.last_run_at.desc().nulls_last())
        .limit(1)
    )
    if row is None or row.last_run_at is None:
        return ComponentHealth(
            name="research:scheduler",
            status="unknown",
            detail="No lab cycle has run yet. Labs are declared but unscheduled.",
        )
    last_run = row.last_run_at
    if last_run.tzinfo is None:
        last_run = last_run.replace(tzinfo=UTC)
    age_minutes = (datetime.now(UTC) - last_run).total_seconds() / 60.0
    raw_cadence = (row.payload or {}).get("cadence_minutes", 60)
    cadence = raw_cadence if isinstance(raw_cadence, int) and raw_cadence > 0 else 60
    outcome = (row.payload or {}).get("last_outcome")
    status_value = outcome.get("status") if isinstance(outcome, dict) else None
    if status_value == "failed":
        return ComponentHealth(
            name="research:scheduler",
            status="degraded",
            detail=f"The last lab cycle ({row.name}) failed.",
        )
    if status_value == "skipped_no_data":
        return ComponentHealth(
            name="research:scheduler",
            status="stale",
            detail=f"The last lab cycle ({row.name}) was skipped: no market data.",
        )
    if age_minutes > cadence * 2:
        return ComponentHealth(
            name="research:scheduler",
            status="stale",
            detail=f"The last lab cycle ({row.name}) ran {age_minutes:.0f} minutes ago.",
        )
    return ComponentHealth(
        name="research:scheduler",
        status="ok",
        detail=f"The last lab cycle ({row.name}) completed {age_minutes:.0f} minutes ago.",
    )


def _integration_checks() -> list[ComponentHealth]:
    checks: list[ComponentHealth] = []
    for provider in integration_registry.providers():
        adapter = integration_registry.get(provider)
        if adapter is None:  # pragma: no cover - defensive
            continue
        descriptor = adapter.descriptor()
        implemented = sorted(
            name for name, state in descriptor.capabilities.items() if state is CapabilityState.IMPLEMENTED
        )
        if descriptor.reachable is False:
            # Evidence says this provider refuses this deployment. An adapter that
            # exists but cannot be reached is not a working integration.
            checks.append(
                ComponentHealth(
                    name=f"integration:{provider}",
                    status="unavailable",
                    detail=descriptor.notes or "Provider is not reachable from this deployment.",
                    required=False,
                )
            )
        elif implemented:
            # "ok" here means the adapter exists and is callable; it is not a claim
            # that the provider is reachable. Only a probe can say that.
            checks.append(
                ComponentHealth(
                    name=f"integration:{provider}",
                    status="ok",
                    detail=(
                        f"{descriptor.display_name} adapter implemented ({', '.join(implemented)}). "
                        "Probe to verify live connectivity."
                    ),
                )
            )
        else:
            # A provider without an adapter is unavailable by design; it is not an
            # impairment of a working component, so it must not degrade overall health.
            checks.append(
                ComponentHealth(
                    name=f"integration:{provider}",
                    status="unavailable",
                    detail=descriptor.notes or "Adapter declared but not implemented.",
                    required=False,
                )
            )
    return checks


def _overall(components: list[ComponentHealth]) -> Literal["ok", "degraded", "down"]:
    if any(component.status == "down" for component in components):
        return "down"
    if any(component.status in {"degraded", "stale"} for component in components):
        return "degraded"
    # A required component that has never run is not evidence of health.
    if any(component.required and component.status == "unknown" for component in components):
        return "degraded"
    return "ok"


def execution_policy_snapshot() -> dict[str, object]:
    """Computed from the objects that route orders, never hardcoded here."""
    from app.execution.factory import describe_gateway

    gateway = describe_gateway()
    return {
        "live_trading_enabled": bool(settings.live_trading_enabled),
        "live_activation_required": bool(gateway["activation_required"]),
        "mother_brain_live_routing": bool(settings.mother_brain_live_routing),
        "demo_agent_execution": "available when enabled per user",
        "max_trade_stake": str(settings.max_trade_stake),
        "min_trade_stake": str(settings.min_trade_stake),
        "min_crypto_trade_stake": str(settings.min_crypto_trade_stake),
        "mother_brain_routes_orders": bool(gateway["mother_brain_routes_orders"]),
        "order_gateway": str(gateway["mode"]),
        "registered_gateways": list(gateway["providers"]),
        "live_gateways": list(gateway["live_providers"]),
        "gateway_capabilities": gateway["capabilities"],
        "order_gateway_note": (
            "Orders travel evidence -> Hard Risk -> routing -> sizing -> mode gate -> builder -> venue adapter. "
            "Sizing uses the risk-approved notional and, when the venue declares a contract specification, the stop "
            "distance. The simulator is always registered, so paper mode needs no network. A live venue is registered "
            "only when this deployment sets LIVE_TRADING_ENABLED and becomes routable only after it declares verified "
            "order submission with evidence. Every live order also needs a current per-account activation."
        ),
        "note": (
            "Live orders require LIVE_TRADING_ENABLED, a registered venue that has demonstrated order submission, an "
            "unexpired authorization, a Risk Guardian approval, a healthy authenticated connection and an explicit "
            "per-account activation. Until all of those hold the gateway refuses and reports which gate failed. "
            "Mother Brain decisions remain advisory unless the operator enables live routing."
        ),
    }


@router.get("/health", response_model=HealthOut)
def system_health(db: DbSession) -> HealthOut:
    components = [_db_check(db), _research_check(db), *_integration_checks()]
    return HealthOut(
        status=_overall(components),
        version="0.2.0",
        phase="phase-4-quantitative-trading",
        environment=settings.environment,
        schema_revision=current_revision(),
        checked_at=datetime.now(UTC),
        components=components,
        execution=execution_policy_snapshot(),
    )


@router.get("/divisions")
def divisions(_: SystemReader, db: DbSession) -> dict[str, object]:
    """Per-division readiness, combining adapter and stored-data evidence."""

    return readiness_summary(db)


@router.get("/architecture", response_model=ArchitectureOut)
def architecture(_: SystemReader) -> ArchitectureOut:
    return ArchitectureOut(
        phase="phase-4-quantitative-trading",
        pipeline=[stage.value for stage in PipelineStage],
        decision_commands=[command.value for command in DecisionCommand],
        risk_scopes=[scope.value for scope in RiskScope],
        risk_verdicts=[verdict.value for verdict in RiskVerdict],
        divisions=[DivisionOut.model_validate(report) for report in division_registry.spec_reports()],
        execution_policy=execution_policy_snapshot(),
        limitations=_architecture_limitations(),
    )


def _architecture_limitations() -> list[str]:
    """Facts about what this deployment cannot do, derived from the registries.

    Hand-written limitation lists rot: the previous one still claimed only Deriv
    had an adapter after the crypto adapter and the order gateway landed. Every
    sentence here is produced from the object that would have to change.
    """

    specs = division_registry.spec_reports()
    with_data = sorted(str(spec["division"]) for spec in specs if spec["registered"])
    with_execution = sorted(str(spec["division"]) for spec in specs if spec["execution_available"])
    without_adapter = sorted(str(spec["division"]) for spec in specs if not spec["registered"])

    adapters = get_gateway().router.adapters
    venues = sorted(adapter.provider for adapter in adapters)
    real_submission = sorted(
        {
            adapter.provider
            for adapter in adapters
            if {
                ExecutionCapability.VERIFIED_ORDER_SUBMISSION,
                ExecutionCapability.VERIFIED_SANDBOX_SUBMISSION,
            }
            & {claim.capability for claim in adapter.capabilities()}
        }
    )

    limitations = [
        f"Market data adapters are registered for: {', '.join(with_data) or 'none'}.",
        f"Execution adapters are registered for: {', '.join(with_execution) or 'none'}.",
        f"Divisions without a data adapter: {', '.join(without_adapter) or 'none'}.",
        f"Registered venues: {', '.join(venues) or 'none'}.",
        "Mother Brain decisions are advisory and are not routed to any broker.",
        "Scheduled work runs only in the worker process; queued jobs do not run without it.",
    ]
    if real_submission:
        limitations.insert(
            4,
            f"Venues claiming verified submission: {', '.join(real_submission)}.",
        )
    else:
        limitations.insert(
            4,
            "No registered venue claims verified order or sandbox submission; "
            "every order stays inside the simulator.",
        )

    hardware = [
        provider
        for provider in quantum_registry.hardware()
        if provider.health().state is QuantumProviderState.CONNECTED
    ]
    if not hardware:
        limitations.append(
            "No quantum hardware provider is connected; results come from simulators or "
            "quantum-inspired classical methods only."
        )
    return limitations


@router.get("/llm")
def llm_status(_: SystemReader) -> dict[str, object]:
    """What the LLM router can actually do, which is not what it is configured to do.

    Read-only and secret-free: the snapshot reports whether a credential is set, never
    its value, and reports a provider as available only if a request to it succeeded.
    With no ``LLM_PROVIDERS`` in the environment every provider is ``unconfigured``,
    and the endpoint says so instead of showing an empty but healthy dashboard.
    """

    configured = llm_config.providers_from_env()
    if not configured:
        return {
            "configured": False,
            "providers": [],
            "ledger": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
            "available_models": [],
            "note": (
                "No provider is configured, so no model can be routed to. Availability is "
                "established by a successful request, never by a key being present."
            ),
        }
    return {"configured": True, **LlmRouter(configured).snapshot()}


@router.get("/integrations", response_model=list[IntegrationOut])
def list_integrations(_: SystemReader) -> list[IntegrationOut]:
    return [IntegrationOut.model_validate(descriptor) for descriptor in integration_registry.describe()]


class InstrumentFactOut(BaseModel):
    symbol: str
    status: str
    tick_size: str | None
    min_quantity: str | None
    quantity_step: str | None
    contract_multiplier: str | None
    source_url: str
    checked_at: str
    note: str


class FeeFactOut(BaseModel):
    instrument_class: str
    status: str
    maker: str | None
    taker: str | None
    fixed: str | None
    fixed_unit: str
    source_url: str
    checked_at: str
    note: str


class ProviderFactsOut(BaseModel):
    provider: str
    display_name: str
    division: str
    access_status: str
    access_note: str
    instruments: list[InstrumentFactOut]
    fees: list[FeeFactOut]
    limitations: list[str]


class ProviderFactsEnvelope(BaseModel):
    summary: dict[str, object]
    providers: list[ProviderFactsOut]


@router.get("/provider-facts", response_model=ProviderFactsEnvelope)
def provider_facts(_: SystemReader) -> ProviderFactsEnvelope:
    """Published contract specifications and fees, each with its source.

    Read-only. A provider with no verified fact carries no instrument or fee entry,
    so an empty list means "not verified", never "unavailable".
    """

    def decimals(value: object) -> str | None:
        return None if value is None else str(value)

    providers = [
        ProviderFactsOut(
            provider=entry.provider,
            display_name=entry.display_name,
            division=entry.division.value,
            access_status=entry.access_status.value,
            access_note=entry.access_note,
            instruments=[
                InstrumentFactOut(
                    symbol=spec.symbol,
                    status=spec.status.value,
                    tick_size=decimals(spec.tick_size),
                    min_quantity=decimals(spec.min_quantity),
                    quantity_step=decimals(spec.quantity_step),
                    contract_multiplier=decimals(spec.contract_multiplier),
                    source_url=spec.source.url,
                    checked_at=spec.source.checked_at.isoformat(),
                    note=spec.note,
                )
                for spec in entry.instruments
            ],
            fees=[
                FeeFactOut(
                    instrument_class=fee.instrument_class,
                    status=fee.status.value,
                    maker=decimals(fee.maker),
                    taker=decimals(fee.taker),
                    fixed=decimals(fee.fixed),
                    fixed_unit=fee.fixed_unit,
                    source_url=fee.source.url,
                    checked_at=fee.source.checked_at.isoformat(),
                    note=fee.note,
                )
                for fee in entry.fees
            ],
            limitations=list(entry.limitations),
        )
        for entry in PROVIDER_FACTS
    ]
    return ProviderFactsEnvelope(summary=provider_fact_summary(), providers=providers)


@router.post("/integrations/{provider}/probe", response_model=IntegrationHealthOut)
async def probe_integration(
    provider: str,
    request: Request,
    user: SystemOperator,
    db: DbSession,
) -> IntegrationHealthOut:
    try:
        health = await integration_registry.probe(provider)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown integration: {provider}") from exc
    except ProbeNotSupported as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # One id ties the response, the recorded snapshot, the incident and the audit
    # row together, so a stored result can be traced back to the request.
    correlation_id = uuid4().hex
    evidence: dict[str, object] = {
        "checked_at": health.checked_at.isoformat(),
        "source": "system.probe",
        "correlation_id": correlation_id,
        "endpoint": health.detail.get("endpoint"),
        "latency_ms": health.detail.get("latency_ms"),
        "probe_version": health.detail.get("probe_version"),
        "authenticated": health.authenticated,
        "permissions": list(health.permissions),
        "actor": user.email,
    }
    # A manual probe feeds the same record the worker reads, so an operator's
    # probe pauses backfills exactly like an automated check would.
    connectivity.record(
        db,
        provider,
        health.state.value,
        error=health.last_error,
        detail=evidence,
    )
    if connectivity.is_blocked(health.state.value):
        connectivity.open_unreachable_incident(
            db,
            provider,
            health.last_error or f"probe reported {health.state.value}",
            source="system.probe",
        )
    record_audit(
        action="system.integration.probe",
        actor_user_id=user.id,
        resource_type="integration",
        resource_id=provider,
        outcome="success" if health.state.value == "connected" else "failure",
        request=request,
        detail={
            "state": health.state.value,
            "retry_allowed": not connectivity.is_blocked(health.state.value),
            "correlation_id": correlation_id,
        },
    )
    return IntegrationHealthOut(
        provider=health.provider,
        state=health.state.value,
        authenticated=health.authenticated,
        permissions=list(health.permissions),
        data_freshness_seconds=health.data_freshness_seconds,
        last_error=health.last_error,
        rate_limit=health.rate_limit,
        retry_policy=health.retry_policy,
        checked_at=health.checked_at,
        detail={**health.detail, "correlation_id": correlation_id},
    )


@router.post("/mother-brain/evaluate", response_model=EvaluationOut)
def evaluate(
    body: EvaluationRequest,
    request: Request,
    user: Annotated[User, Depends(require_permission("trade.read"))],
    db: DbSession,
) -> EvaluationOut:
    """Read-only Mother Brain evaluation. It cannot place an order."""

    correlation_id = uuid4().hex
    now = datetime.now(UTC)
    news = assess_records(
        news_store.recent(db, now=now),
        divisions=(body.division.value,),
        now=now,
        symbols=(body.symbol,),
    )
    # One process-wide Mother Brain and Risk Guardian. Request policy fields are
    # retained for schema compatibility but never instantiate or weaken authority.
    brain = mother_brain
    context = BrainContext(
        symbol=body.symbol,
        division=body.division,
        data=DataQuality(
            state=CapabilityState.VERIFIED if body.data.usable else CapabilityState.UNAVAILABLE,
            usable=body.data.usable,
            reason=body.data.reason or ("Data is usable." if body.data.usable else "Data is not usable."),
            freshness_seconds=body.data.freshness_seconds,
        ),
        intelligence=MarketIntelligence(
            symbol=body.symbol,
            division=body.division,
            regime=body.intelligence.regime,
            confidence=body.intelligence.confidence,
        ),
        intent=StrategyIntent(
            strategy_key=body.strategy.key,
            division=body.division,
            symbol=body.symbol,
            direction=body.strategy.direction,
            size=body.strategy.size,
            rationale="Submitted for evaluation.",
            confidence=body.strategy.confidence,
        ),
        risk=RiskContext(
            equity=body.risk.equity,
            proposed_size=body.risk.proposed_size,
            daily_pnl=body.risk.daily_pnl,
            drawdown_pct=body.risk.drawdown_pct,
            gross_exposure=body.risk.gross_exposure,
            correlated_exposure=body.risk.correlated_exposure,
            consecutive_losses=body.risk.consecutive_losses,
            open_positions=body.risk.open_positions,
            market_open=body.risk.market_open,
            kill_switch=body.risk.kill_switch,
            bot_paused=body.risk.bot_paused,
            strategy_approved=body.risk.strategy_approved,
        ),
        policy=ExecutionPolicy(
            # No gateway exists in Phase 1, so nothing can be routed even when every
            # gate passes. The decision still shows what the policy would allow.
            gateway_enabled=False,
            live_allowed=settings.live_trading_enabled,
            environment=body.policy.environment,
            demo_allowed=True,
        ),
        operator_command=body.operator_command,
        news=news,
        research=(
            ResearchEvidence(
                source=body.research.source,
                status=ResearchEvidenceStatus(body.research.status),
                agrees_with_intent=body.research.agrees_with_intent,
                confidence=body.research.confidence,
                detail=body.research.detail,
            )
            if body.research is not None
            else None
        ),
    )
    decision = brain.decide(context)

    db.add(
        RiskAssessment(
            subject_type="symbol",
            subject_id=body.symbol,
            scope=RiskScope.TRADE.value,
            verdict=decision.risk.verdict.value,
            score=None,
            breaches=[
                {"code": breach.code, "scope": breach.scope.value, "message": breach.message}
                for breach in decision.risk.breaches
            ],
            inputs={
                "division": body.division.value,
                "command": decision.command.value,
                "proposed_size": str(body.risk.proposed_size),
                "environment": body.policy.environment,
                "correlation_id": correlation_id,
            },
        )
    )
    db.commit()
    record_audit(
        action="system.mother_brain.evaluate",
        actor_user_id=user.id,
        resource_type="symbol",
        resource_id=body.symbol,
        request=request,
        detail={
            "command": decision.command.value,
            "verdict": decision.risk.verdict.value,
            "context_source": "caller_supplied_advisory",
            "risk_authority": "mother_brain_process_singleton",
            "advisory_only": True,
            "correlation_id": correlation_id,
        },
    )

    payload = decision.as_dict()
    return EvaluationOut(
        correlation_id=correlation_id,
        symbol=body.symbol,
        division=body.division.value,
        command=str(payload["command"]),
        reason=str(payload["reason"]),
        execution_permitted=bool(payload["execution_permitted"]),
        approved_size=str(payload["approved_size"]),
        risk_verdict=str(payload["risk_verdict"]),
        stages=cast(list[dict[str, object]], payload["stages"]),
        breaches=cast(list[dict[str, object]], payload["breaches"]),
    )


@router.get("/mother-brain/traces/{correlation_id}")
def mother_brain_trace(
    correlation_id: str,
    user: Annotated[User, Depends(require_permission("trade.read"))],
    db: DbSession,
) -> dict[str, object]:
    """Return a user's own durable Mother Brain evaluation audit record."""
    if len(correlation_id) != 32 or any(
        character not in "0123456789abcdef" for character in correlation_id.lower()
    ):
        raise HTTPException(status_code=422, detail="invalid correlation ID")
    candidates = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.actor_user_id == user.id,
            AuditEvent.action == "system.mother_brain.evaluate",
        )
        .order_by(AuditEvent.id.desc())
        .limit(200)
    )
    event = next(
        (
            item for item in candidates
            if item.detail.get("correlation_id") == correlation_id.lower()
        ),
        None,
    )
    if event is None:
        raise HTTPException(status_code=404, detail="trace not found")
    return {
        "correlation_id": correlation_id.lower(),
        "actor_user_id": user.id,
        "symbol": event.resource_id,
        "outcome": event.outcome,
        "decision": event.detail,
        "created_at": event.created_at.isoformat(),
    }


@router.get("/audit-events", response_model=list[AuditEventOut])
def list_audit_events(
    user: AuditReader,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditEventOut]:
    events = db.scalars(
        select(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(limit)
    )
    return [
        AuditEventOut(
            id=event.id,
            action=event.action,
            resource_type=event.resource_type,
            resource_id=event.resource_id,
            outcome=event.outcome,
            ip_address=event.ip_address,
            detail=event.detail,
            created_at=event.created_at,
        )
        for event in events
    ]


@router.get("/latency")
def get_latency(user: Annotated[User, Depends(require_permission("system.read"))]) -> dict[str, object]:
    """Measured latency for this process. Empty stages are unmeasured, not fast."""

    return RECORDER.snapshot()
