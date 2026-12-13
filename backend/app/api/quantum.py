"""Quantum research endpoints.

Every response states where the numbers came from. A run records the provider,
the provider kind and whether hardware was involved, so a simulator result can
never be presented as a hardware result. Nothing in this router places an order
or touches the execution path.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import AuditOutcome
from app.models import (
    PatternDiscovery,
    QuantumBenchmark,
    QuantumExperiment,
    QuantumRun,
    ResearchHypothesis,
    User,
)
from app.quantum import optimization, patterns
from app.quantum.contracts import (
    BackendHealth,
    ExperimentKind,
    ExperimentSpec,
    HardwareStatus,
    QuantumError,
    QuantumProviderKind,
    QuantumProviderState,
    ResultStatus,
    SimulatorStatus,
)
from app.quantum.providers import QuantumProbeUnavailable, quantum_registry
from app.quantum.research import run_experiment, validate_experiment
from app.security.audit import record_audit
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/quantum", tags=["quantum"])

QuantumReader = Annotated[User, Depends(require_permission("quantum.read"))]
QuantumOperator = Annotated[User, Depends(require_permission("quantum.operate"))]
DbSession = Annotated[Session, Depends(get_db)]

QML_KINDS = {ExperimentKind.VQC, ExperimentKind.QNN, ExperimentKind.QSVM}


class ProviderOut(BaseModel):
    provider: str
    display_name: str
    kind: Literal["simulator", "hardware"]
    vendor: str
    library: str
    requires_credentials: bool
    max_qubits: int
    state: Literal["connected", "disconnected", "unavailable"]
    simulator: Literal["verified", "unavailable"]
    hardware: Literal["verified", "unknown"]
    notes: str
    supported_kinds: list[str]


class ProviderHealthOut(BaseModel):
    provider: str
    state: str
    kind: str
    simulator: str
    hardware: str
    authenticated: bool | None
    max_qubits: int
    last_error: str | None
    checked_at: datetime
    detail: dict[str, object]


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    default_simulator: str
    providers: list[ProviderHealthOut]
    hardware_providers_connected: int
    note: str


class VerificationOut(BaseModel):
    provider: Literal["connected", "unavailable"]
    hardware: Literal["verified", "unknown"]
    simulator: Literal["verified", "unavailable"]
    qml_models: Literal["tested", "unverified"]
    optimization: Literal["benchmarked", "unverified"]
    research_results: Literal["validated", "experimental"]
    evidence: dict[str, object]


class ExperimentIn(BaseModel):
    key: str = Field(min_length=3, max_length=64)
    kind: ExperimentKind
    division: str = Field(default="deriv", max_length=16)
    symbol: str = Field(min_length=1, max_length=48)
    seed: int = Field(default=0, ge=0)
    payload: dict[str, object] = Field(default_factory=dict)


class ExperimentOut(BaseModel):
    id: int
    key: str
    kind: str
    division: str
    symbol: str
    seed: int
    spec_hash: str
    status: str
    created_at: datetime
    run_count: int = 0


class RunOut(BaseModel):
    id: int
    experiment_id: int
    provider: str
    provider_kind: str
    is_hardware: bool
    simulator: str
    hardware: str
    status: str
    metrics: dict[str, object]
    duration_ms: float | None
    error: str | None
    created_at: datetime


class RunDetailOut(BaseModel):
    run: RunOut
    artifacts: dict[str, object]


class ValidationOut(BaseModel):
    spec_hash: str
    validated: bool
    metric: str
    first_value: float
    second_value: float
    threshold: str
    held_out: bool
    notes: str


class BenchmarkIn(BaseModel):
    problem: Literal["maxcut", "strategy_selection"]
    seed: int = Field(default=0, ge=0)
    layers: int = Field(default=1, ge=1, le=3)
    shots: int = Field(default=2048, ge=1, le=100_000)
    n_nodes: int | None = Field(default=None, ge=2, le=12)
    edges: list[list[float]] | None = None
    candidates: list[dict[str, object]] | None = None
    risk_penalty: float = Field(default=0.5, gt=0)


class BenchmarkOut(BaseModel):
    id: int
    problem: str
    size: int
    classical_objective: float
    quantum_objective: float
    classical_seconds: float
    quantum_seconds: float
    winner: str
    quantum_matched_optimum: bool
    provider: str
    is_hardware: bool
    created_at: datetime


class PatternIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=48)
    division: str = Field(default="deriv", max_length=16)
    source: str = Field(default="provided", max_length=32)
    prices: list[float] = Field(min_length=32)
    window: int = Field(default=8, ge=4, le=128)
    n_qubits: int = Field(default=4, ge=1, le=6)
    top_k: int = Field(default=3, ge=1, le=10)
    seed: int = Field(default=0, ge=0)


class PatternDiscoveryOut(BaseModel):
    id: int
    symbol: str
    kind: str
    position: int
    score: float
    classical_score: float
    status: str
    created_at: datetime


class PatternReportOut(BaseModel):
    symbol: str
    windows: int
    rank_agreement: float
    provider: str
    is_hardware: bool
    discoveries: list[PatternDiscoveryOut]
    notes: str


class HypothesisIn(BaseModel):
    statement: str = Field(min_length=8, max_length=2000)
    division: str = Field(default="deriv", max_length=16)
    symbol: str = Field(min_length=1, max_length=48)
    experiment_id: int | None = None


class HypothesisOut(BaseModel):
    id: int
    statement: str
    division: str
    symbol: str
    status: str
    experiment_id: int | None
    validation: dict[str, object]
    created_at: datetime
    validated_at: datetime | None


class ResearchCenterOut(BaseModel):
    labs: list[dict[str, object]]
    experiments: int
    runs: int
    validated_hypotheses: int
    open_hypotheses: int
    note: str


def _provider_out(health: BackendHealth, provider: str) -> ProviderOut:
    descriptor = quantum_registry.get(provider).descriptor
    return ProviderOut(
        provider=descriptor.provider,
        display_name=descriptor.display_name,
        kind=descriptor.kind.value,
        vendor=descriptor.vendor,
        library=descriptor.library,
        requires_credentials=descriptor.requires_credentials,
        max_qubits=descriptor.max_qubits,
        state=health.state.value,
        simulator=health.simulator.value,
        hardware=health.hardware.value,
        notes=descriptor.notes,
        supported_kinds=[kind.value for kind in descriptor.supported_kinds],
    )


def _health_out(health: BackendHealth) -> ProviderHealthOut:
    return ProviderHealthOut(
        provider=health.provider,
        state=health.state.value,
        kind=health.kind.value,
        simulator=health.simulator.value,
        hardware=health.hardware.value,
        authenticated=health.authenticated,
        max_qubits=health.max_qubits,
        last_error=health.last_error,
        checked_at=health.checked_at,
        detail=health.detail,
    )


def _as_float(value: object) -> float:
    if isinstance(value, int | float | str):
        return float(value)
    raise QuantumError("candidate fields must be numeric")


def _candidate(item: dict[str, object]) -> optimization.StrategyCandidate:
    raw_conflicts = item.get("conflicts")
    conflicts = (
        tuple(str(other) for other in raw_conflicts) if isinstance(raw_conflicts, list | tuple) else ()
    )
    return optimization.StrategyCandidate(
        key=str(item["key"]),
        expected_value=_as_float(item["expected_value"]),
        risk=_as_float(item["risk"]),
        conflicts=conflicts,
    )


def _spec_from_row(row: QuantumExperiment) -> ExperimentSpec:
    return ExperimentSpec(
        key=row.key,
        kind=ExperimentKind(row.kind),
        division=row.division,
        symbol=row.symbol,
        seed=row.seed,
        payload=dict(row.payload),
    )


def _run_count(db: Session, experiment_id: int) -> int:
    return int(
        db.scalar(select(func.count(QuantumRun.id)).where(QuantumRun.experiment_id == experiment_id)) or 0
    )


def _experiment_out(db: Session, row: QuantumExperiment) -> ExperimentOut:
    return ExperimentOut(
        id=row.id,
        key=row.key,
        kind=row.kind,
        division=row.division,
        symbol=row.symbol,
        seed=row.seed,
        spec_hash=row.spec_hash,
        status=row.status,
        created_at=row.created_at,
        run_count=_run_count(db, row.id),
    )


def _run_out(row: QuantumRun) -> RunOut:
    return RunOut(
        id=row.id,
        experiment_id=row.experiment_id,
        provider=row.provider,
        provider_kind=row.provider_kind,
        is_hardware=row.is_hardware,
        simulator=row.simulator_status,
        hardware=row.hardware_status,
        status=row.status,
        metrics=dict(row.metrics),
        duration_ms=row.duration_ms,
        error=row.error,
        created_at=row.created_at,
    )


@router.get("/providers", response_model=list[ProviderOut])
def list_providers(_: QuantumReader) -> list[ProviderOut]:
    return [
        _provider_out(provider.health(), provider.descriptor.provider)
        for provider in quantum_registry.providers()
    ]


@router.get("/health", response_model=HealthOut)
def quantum_health(_: QuantumReader) -> HealthOut:
    health = quantum_registry.health_all()
    connected_hardware = sum(
        1
        for item in health
        if item.kind is QuantumProviderKind.HARDWARE and item.state is QuantumProviderState.CONNECTED
    )
    simulator_ok = any(
        item.kind is QuantumProviderKind.SIMULATOR and item.state is QuantumProviderState.CONNECTED
        for item in health
    )
    return HealthOut(
        status="ok" if simulator_ok else "degraded",
        default_simulator="deriv4.statevector",
        providers=[_health_out(item) for item in health],
        hardware_providers_connected=connected_hardware,
        note=(
            "Simulator and hardware are reported separately. No hardware provider is connected in "
            "this deployment, so every result is a classical simulation of a quantum circuit."
        ),
    )


@router.post("/providers/{provider}/probe", response_model=ProviderHealthOut)
def probe_provider(
    provider: str,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> ProviderHealthOut:
    try:
        health = quantum_registry.probe(provider)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown quantum provider: {provider}") from exc
    except QuantumProbeUnavailable as exc:
        record_audit(
            action="quantum.provider.probe",
            actor_user_id=user.id,
            resource_type="quantum_provider",
            resource_id=provider,
            outcome=AuditOutcome.FAILURE,
            request=request,
            detail={"reason": str(exc)},
        )
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    record_audit(
        action="quantum.provider.probe",
        actor_user_id=user.id,
        resource_type="quantum_provider",
        resource_id=provider,
        outcome=AuditOutcome.SUCCESS,
        request=request,
        detail={"state": health.state.value},
    )
    return _health_out(health)


@router.get("/verification", response_model=VerificationOut)
def verification(_: QuantumReader, db: DbSession) -> VerificationOut:
    health = quantum_registry.health_all()
    simulator_verified = any(item.simulator is SimulatorStatus.VERIFIED for item in health)
    hardware_verified = any(item.hardware is HardwareStatus.VERIFIED for item in health)
    provider_connected = any(item.state is QuantumProviderState.CONNECTED for item in health)

    qml_runs = int(
        db.scalar(
            select(func.count(QuantumRun.id))
            .join(QuantumExperiment, QuantumExperiment.id == QuantumRun.experiment_id)
            .where(QuantumExperiment.kind.in_([kind.value for kind in QML_KINDS]))
            .where(QuantumRun.status != "failed")
        )
        or 0
    )
    benchmark_count = int(db.scalar(select(func.count(QuantumBenchmark.id))) or 0)
    validated = int(
        db.scalar(select(func.count(ResearchHypothesis.id)).where(ResearchHypothesis.status == "validated"))
        or 0
    )
    return VerificationOut(
        provider="connected" if provider_connected else "unavailable",
        hardware="verified" if hardware_verified else "unknown",
        simulator="verified" if simulator_verified else "unavailable",
        qml_models="tested" if qml_runs else "unverified",
        optimization="benchmarked" if benchmark_count else "unverified",
        research_results="validated" if validated else "experimental",
        evidence={
            "providers": {item.provider: item.state.value for item in health},
            "qml_runs_recorded": qml_runs,
            "benchmarks_recorded": benchmark_count,
            "validated_hypotheses": validated,
            "note": (
                "Statuses are derived from recorded runs, not from configuration. A status becomes "
                "tested, benchmarked or validated only after the corresponding record exists."
            ),
        },
    )


@router.get("/research-center", response_model=ResearchCenterOut)
def research_center(_: QuantumReader, db: DbSession) -> ResearchCenterOut:
    experiments = int(db.scalar(select(func.count(QuantumExperiment.id))) or 0)
    runs = int(db.scalar(select(func.count(QuantumRun.id))) or 0)
    validated = int(
        db.scalar(select(func.count(ResearchHypothesis.id)).where(ResearchHypothesis.status == "validated"))
        or 0
    )
    open_hypotheses = int(
        db.scalar(select(func.count(ResearchHypothesis.id)).where(ResearchHypothesis.status == "proposed"))
        or 0
    )
    return ResearchCenterOut(
        labs=patterns.pattern_lab_catalogue(),
        experiments=experiments,
        runs=runs,
        validated_hypotheses=validated,
        open_hypotheses=open_hypotheses,
        note=(
            "Labs declare research scope, not data availability. A lab run needs a price series "
            "from a verified adapter or supplied by the caller."
        ),
    )


@router.post("/experiments", response_model=ExperimentOut, status_code=201)
def create_experiment(
    body: ExperimentIn,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> ExperimentOut:
    try:
        spec = ExperimentSpec(
            key=body.key,
            kind=body.kind,
            division=body.division,
            symbol=body.symbol,
            seed=body.seed,
            payload=body.payload,
        )
    except QuantumError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    spec_hash = spec.fingerprint()
    existing = db.scalar(
        select(QuantumExperiment).where(
            QuantumExperiment.key == spec.key, QuantumExperiment.spec_hash == spec_hash
        )
    )
    if existing is not None:
        return _experiment_out(db, existing)

    row = QuantumExperiment(
        key=spec.key,
        kind=spec.kind.value,
        division=spec.division,
        symbol=spec.symbol,
        seed=spec.seed,
        spec_hash=spec_hash,
        payload=dict(spec.payload),
        status="registered",
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    record_audit(
        action="quantum.experiment.create",
        actor_user_id=user.id,
        resource_type="quantum_experiment",
        resource_id=row.id,
        request=request,
        detail={"key": row.key, "kind": row.kind, "spec_hash": spec_hash},
    )
    return _experiment_out(db, row)


@router.get("/experiments", response_model=list[ExperimentOut])
def list_experiments(
    _: QuantumReader,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ExperimentOut]:
    rows = db.scalars(select(QuantumExperiment).order_by(QuantumExperiment.id.desc()).limit(limit))
    return [_experiment_out(db, row) for row in rows]


@router.get("/experiments/{experiment_id}", response_model=ExperimentOut)
def get_experiment(experiment_id: int, _: QuantumReader, db: DbSession) -> ExperimentOut:
    row = db.get(QuantumExperiment, experiment_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return _experiment_out(db, row)


@router.post("/experiments/{experiment_id}/run", response_model=RunDetailOut)
def run_registered_experiment(
    experiment_id: int,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> RunDetailOut:
    row = db.get(QuantumExperiment, experiment_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    spec = _spec_from_row(row)

    try:
        result = run_experiment(spec, quantum_registry)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except QuantumError as exc:
        failed = QuantumRun(
            experiment_id=row.id,
            provider=str(spec.payload.get("provider", "deriv4.statevector")),
            provider_kind=QuantumProviderKind.SIMULATOR.value,
            is_hardware=False,
            simulator_status=SimulatorStatus.UNAVAILABLE.value,
            hardware_status=HardwareStatus.UNKNOWN.value,
            status="failed",
            metrics={},
            artifacts={},
            error=str(exc),
        )
        db.add(failed)
        db.commit()
        db.refresh(failed)
        record_audit(
            action="quantum.experiment.run",
            actor_user_id=user.id,
            resource_type="quantum_experiment",
            resource_id=row.id,
            outcome=AuditOutcome.FAILURE,
            request=request,
            detail={"error": str(exc)},
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    outcome = result.outcome
    record = QuantumRun(
        experiment_id=row.id,
        provider=outcome.provenance.provider,
        provider_kind=outcome.provenance.kind.value,
        is_hardware=outcome.provenance.is_hardware,
        simulator_status=outcome.provenance.simulator.value,
        hardware_status=outcome.provenance.hardware.value,
        status=outcome.status.value,
        metrics=dict(outcome.metrics),
        artifacts=dict(outcome.artifacts),
        duration_ms=result.duration_ms,
    )
    db.add(record)
    row.status = "ran"
    db.commit()
    db.refresh(record)
    record_audit(
        action="quantum.experiment.run",
        actor_user_id=user.id,
        resource_type="quantum_experiment",
        resource_id=row.id,
        request=request,
        detail={"provider": record.provider, "is_hardware": record.is_hardware},
    )
    return RunDetailOut(run=_run_out(record), artifacts=dict(record.artifacts))


@router.get("/experiments/{experiment_id}/runs", response_model=list[RunOut])
def list_runs(experiment_id: int, _: QuantumReader, db: DbSession) -> list[RunOut]:
    rows = db.scalars(
        select(QuantumRun)
        .where(QuantumRun.experiment_id == experiment_id)
        .order_by(QuantumRun.id.desc())
        .limit(50)
    )
    return [_run_out(row) for row in rows]


@router.post("/experiments/{experiment_id}/validate", response_model=ValidationOut)
def validate_registered_experiment(
    experiment_id: int,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> ValidationOut:
    row = db.get(QuantumExperiment, experiment_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    try:
        report = validate_experiment(_spec_from_row(row), quantum_registry)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except QuantumError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    record_audit(
        action="quantum.experiment.validate",
        actor_user_id=user.id,
        resource_type="quantum_experiment",
        resource_id=row.id,
        outcome=AuditOutcome.SUCCESS if report.validated else AuditOutcome.FAILURE,
        request=request,
        detail={"validated": report.validated, "metric": report.metric},
    )
    return ValidationOut(**report.as_dict())


@router.post("/benchmarks", response_model=BenchmarkOut, status_code=201)
def create_benchmark(
    body: BenchmarkIn,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> BenchmarkOut:
    provider = quantum_registry.default_simulator()
    try:
        if body.problem == "maxcut":
            if body.n_nodes is None or not body.edges:
                raise QuantumError("maxcut needs n_nodes and edges")
            graph = optimization.Graph(
                body.n_nodes,
                tuple((int(edge[0]), int(edge[1]), float(edge[2])) for edge in body.edges),
            )
            report = optimization.benchmark_maxcut(
                provider, graph, layers=body.layers, shots=body.shots, seed=body.seed
            )
        else:
            if not body.candidates:
                raise QuantumError("strategy_selection needs candidates")
            candidates = tuple(_candidate(item) for item in body.candidates)
            report = optimization.benchmark_strategy_selection(
                provider,
                candidates,
                risk_penalty=body.risk_penalty,
                layers=body.layers,
                shots=body.shots,
                seed=body.seed,
            )
    except QuantumError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    row = QuantumBenchmark(
        problem=report.problem,
        size=report.size,
        classical_objective=report.classical_objective,
        quantum_objective=report.quantum_objective,
        classical_seconds=report.classical_seconds,
        quantum_seconds=report.quantum_seconds,
        winner=report.winner,
        provider=report.provenance.provider,
        is_hardware=report.provenance.is_hardware,
        spec_hash=str(report.provenance.spec_hash),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    record_audit(
        action="quantum.benchmark.run",
        actor_user_id=user.id,
        resource_type="quantum_benchmark",
        resource_id=row.id,
        request=request,
        detail={"problem": row.problem, "winner": row.winner},
    )
    return BenchmarkOut(
        id=row.id,
        problem=row.problem,
        size=row.size,
        classical_objective=row.classical_objective,
        quantum_objective=row.quantum_objective,
        classical_seconds=row.classical_seconds,
        quantum_seconds=row.quantum_seconds,
        winner=row.winner,
        quantum_matched_optimum=report.quantum_matched_optimum,
        provider=row.provider,
        is_hardware=row.is_hardware,
        created_at=row.created_at,
    )


@router.get("/benchmarks", response_model=list[BenchmarkOut])
def list_benchmarks(
    _: QuantumReader,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[BenchmarkOut]:
    rows = db.scalars(select(QuantumBenchmark).order_by(QuantumBenchmark.id.desc()).limit(limit))
    return [
        BenchmarkOut(
            id=row.id,
            problem=row.problem,
            size=row.size,
            classical_objective=row.classical_objective,
            quantum_objective=row.quantum_objective,
            classical_seconds=row.classical_seconds,
            quantum_seconds=row.quantum_seconds,
            winner=row.winner,
            quantum_matched_optimum=abs(row.quantum_objective - row.classical_objective) <= 1e-9,
            provider=row.provider,
            is_hardware=row.is_hardware,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post("/patterns/discover", response_model=PatternReportOut)
def discover_patterns(
    body: PatternIn,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> PatternReportOut:
    provider = quantum_registry.default_simulator()
    try:
        series = patterns.PriceSeries(
            symbol=body.symbol,
            division=body.division,
            source=body.source,
            prices=tuple(body.prices),
        )
        report = patterns.discover_patterns(
            provider,
            series,
            window=body.window,
            n_qubits=body.n_qubits,
            top_k=body.top_k,
            seed=body.seed,
        )
    except QuantumError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    stored: list[PatternDiscovery] = []
    for discovery in report.discoveries:
        row = PatternDiscovery(
            division=report.division,
            symbol=report.symbol,
            source=report.source,
            kind=discovery.kind,
            position=discovery.position,
            score=discovery.score,
            classical_score=discovery.classical_score,
            status=discovery.status.value,
            spec_hash=report.spec_hash,
            detail=dict(discovery.detail),
        )
        db.add(row)
        stored.append(row)
    db.commit()
    for row in stored:
        db.refresh(row)

    record_audit(
        action="quantum.pattern.discover",
        actor_user_id=user.id,
        resource_type="pattern_discovery",
        resource_id=report.spec_hash,
        request=request,
        detail={"symbol": report.symbol, "source": report.source, "discoveries": len(stored)},
    )
    return PatternReportOut(
        symbol=report.symbol,
        windows=report.windows,
        rank_agreement=report.rank_agreement,
        provider=report.provider,
        is_hardware=report.is_hardware,
        discoveries=[
            PatternDiscoveryOut(
                id=row.id,
                symbol=row.symbol,
                kind=row.kind,
                position=row.position,
                score=row.score,
                classical_score=row.classical_score,
                status=row.status,
                created_at=row.created_at,
            )
            for row in stored
        ],
        notes=report.notes,
    )


@router.get("/patterns", response_model=list[PatternDiscoveryOut])
def list_patterns(
    _: QuantumReader,
    db: DbSession,
    symbol: str | None = Query(default=None, max_length=48),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[PatternDiscoveryOut]:
    query = select(PatternDiscovery).order_by(PatternDiscovery.id.desc()).limit(limit)
    if symbol:
        query = query.where(PatternDiscovery.symbol == symbol)
    return [
        PatternDiscoveryOut(
            id=row.id,
            symbol=row.symbol,
            kind=row.kind,
            position=row.position,
            score=row.score,
            classical_score=row.classical_score,
            status=row.status,
            created_at=row.created_at,
        )
        for row in db.scalars(query)
    ]


@router.post("/hypotheses", response_model=HypothesisOut, status_code=201)
def create_hypothesis(
    body: HypothesisIn,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> HypothesisOut:
    if body.experiment_id is not None and db.get(QuantumExperiment, body.experiment_id) is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    row = ResearchHypothesis(
        statement=body.statement,
        division=body.division,
        symbol=body.symbol,
        status="proposed",
        experiment_id=body.experiment_id,
        validation={},
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    record_audit(
        action="quantum.hypothesis.create",
        actor_user_id=user.id,
        resource_type="research_hypothesis",
        resource_id=row.id,
        request=request,
        detail={"symbol": row.symbol},
    )
    return _hypothesis_out(row)


def _hypothesis_out(row: ResearchHypothesis) -> HypothesisOut:
    return HypothesisOut(
        id=row.id,
        statement=row.statement,
        division=row.division,
        symbol=row.symbol,
        status=row.status,
        experiment_id=row.experiment_id,
        validation=dict(row.validation),
        created_at=row.created_at,
        validated_at=row.validated_at,
    )


@router.get("/hypotheses", response_model=list[HypothesisOut])
def list_hypotheses(
    _: QuantumReader,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[HypothesisOut]:
    rows = db.scalars(select(ResearchHypothesis).order_by(ResearchHypothesis.id.desc()).limit(limit))
    return [_hypothesis_out(row) for row in rows]


@router.post("/hypotheses/{hypothesis_id}/validate", response_model=HypothesisOut)
def validate_hypothesis(
    hypothesis_id: int,
    request: Request,
    user: QuantumOperator,
    db: DbSession,
) -> HypothesisOut:
    row = db.get(ResearchHypothesis, hypothesis_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    if row.experiment_id is None:
        raise HTTPException(status_code=409, detail="Hypothesis has no experiment to validate")
    experiment = db.get(QuantumExperiment, row.experiment_id)
    if experiment is None:
        raise HTTPException(status_code=409, detail="Linked experiment no longer exists")

    try:
        report = validate_experiment(_spec_from_row(experiment), quantum_registry)
    except QuantumError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    row.validation = report.as_dict()
    row.status = "validated" if report.validated else "rejected"
    row.validated_at = datetime.now(UTC)
    db.commit()
    db.refresh(row)
    record_audit(
        action="quantum.hypothesis.validate",
        actor_user_id=user.id,
        resource_type="research_hypothesis",
        resource_id=row.id,
        outcome=AuditOutcome.SUCCESS if report.validated else AuditOutcome.FAILURE,
        request=request,
        detail={"validated": report.validated, "metric": report.metric},
    )
    return _hypothesis_out(row)


SUPPORTED_RESULT_STATUSES = (ResultStatus.VALIDATED, ResultStatus.EXPERIMENTAL)
