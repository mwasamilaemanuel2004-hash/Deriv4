"""Job handlers.

Each handler is a thin adapter between a stored job payload and an existing
service. Handlers never invent data: when a feed is unavailable they return
``skipped`` with the reason, which the worker records and does not retry.
"""

from __future__ import annotations

import tracemalloc
from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import sweep as alert_sweep
from app.backtesting import campaign as backtest_campaign
from app.data import datasets
from app.enums import MarketDivision, ResearchTaskStatus
from app.execution import modes as execution_modes
from app.governance.incidents import (
    emergency_stop_active,
    incident_summary,
    open_incidents,
    raise_incident,
)
from app.integrations import connectivity
from app.integrations.contracts import ProbeNotSupported
from app.integrations.registry import integration_registry
from app.intelligence.champion import evaluate_candidate, promote_if_eligible, record_evaluation
from app.intelligence.director import ResearchDirector
from app.intelligence.drift import evaluate_drift, observe_drift
from app.markets.readiness import readiness_summary
from app.models import (
    AutomationJob,
    DatasetVersion,
    QuantumBenchmark,
    ResearchTask,
    StrategyChampion,
    SystemHealthSnapshot,
    ValidationRun,
)
from app.news import store as news_store
from app.quantum.optimization import Graph, benchmark_maxcut
from app.quantum.providers import quantum_registry
from app.research import strategies as strategies_module
from app.research.datafeed import DataUnavailable, SeriesRequest, source_for
from app.research.scheduler import LabJob, run_lab_cycle
from app.research.series import PriceSeries
from app.security.audit import record_audit
from app.validation import capability_suite, risk_scenarios, security_checks
from app.validation.replay import MAX_REPLAY_BARS, ReplayConfig, ReplaySession, verify_no_lookahead
from app.workers.runtime import HandlerRegistry, HandlerResult, JobHandler, queue_snapshot, worker_health


def _now() -> datetime:
    return datetime.now(UTC)


def _int(value: object, default: int) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


MAX_EVALUATION_BARS = 1500


def _dataset_evidence_error(
    row: DatasetVersion, series: PriceSeries, *, division: str, symbol: str
) -> str | None:
    """Reject evaluations whose persisted market-data lineage is incomplete.

    Historical datasets may be old by design; freshness is reported separately
    from research validity. This gate checks immutable provenance and the
    dataset's quality state rather than applying an arbitrary age cutoff.
    """
    status = str(getattr(row, "status", ""))
    if status != "verified":
        return f"dataset status is {status or 'missing'}, expected verified"
    quality = getattr(row, "quality", None) or {}
    if quality.get("passed") is not True:
        return "dataset quality report is missing or did not pass"
    digest = str(getattr(row, "content_hash", ""))
    if len(digest) != 64:
        return "dataset content hash is missing or malformed"
    try:
        int(digest, 16)
    except ValueError:
        return "dataset content hash is not hexadecimal"
    expected_hash = datasets.content_hash(series, datasets.version_candles(row))
    if digest != expected_hash:
        return "dataset content hash does not match the stored observations"
    lineage = getattr(row, "lineage", None) or {}
    source = str(lineage.get("source", ""))
    if not source or source != str(getattr(series, "source", "")):
        return "dataset source lineage is missing or does not match the stored series"
    if str(getattr(series, "division", "")) != division:
        return "dataset division does not match the requested evaluation"
    if str(getattr(series, "symbol", "")) != symbol:
        return "dataset symbol does not match the requested evaluation"
    if len(getattr(series, "prices", ())) < 2:
        return "dataset has fewer than two usable observations"
    return None


def _complete_task(session: Session, job_name: str, status: str, detail: dict[str, object]) -> None:
    task = session.scalar(select(ResearchTask).where(ResearchTask.key == job_name))
    if task is None:
        return
    task.status = status
    task.updated_at = _now()
    task.payload = {**task.payload, "last_result": detail}
    session.commit()


def _validation_run(
    session: Session,
    *,
    kind: str,
    summary: dict[str, object],
    results: dict[str, object],
    evidence: dict[str, object] | None = None,
    triggered_by: str | None = None,
    started_at: datetime | None = None,
) -> ValidationRun:
    row = ValidationRun(
        kind=kind,
        status=str(summary["status"]),
        total=_int(summary.get("total", 0), 0),
        passed=_int(summary.get("passed", 0), 0),
        failed=_int(summary.get("failed", 0), 0),
        results=results,
        evidence=evidence or {},
        triggered_by=triggered_by,
        started_at=started_at or _now(),
        finished_at=_now(),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class ResearchLabHandler:
    kind = "research.lab"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        lab = LabJob(
            name=job.name,
            division=str(payload.get("division", "deriv")),
            symbol=str(payload.get("symbol", "")),
            cadence_minutes=_int(payload.get("cadence_minutes", 60), 60),
            count=_int(payload.get("count", 500), 500),
        )
        if not lab.symbol:
            return HandlerResult(status="skipped", detail={"reason": "job payload has no symbol"})
        outcome = await run_lab_cycle(session, lab, now=_now())
        if outcome.status != "completed":
            return HandlerResult(
                status="skipped", detail={"reason": outcome.detail.get("reason", "no data"), "lab": lab.name}
            )
        return HandlerResult(status="succeeded", detail=dict(outcome.detail))


class DataBackfillHandler:
    kind = "data.backfill"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        division = str(payload.get("division", ""))
        symbol = str(payload.get("symbol", ""))
        count = _int(payload.get("count", 500), 500)
        default_timeframe = "ticks" if division == MarketDivision.DERIV.value else "1m"
        timeframe = str(payload.get("timeframe") or default_timeframe)
        if not division or not symbol:
            return HandlerResult(status="skipped", detail={"reason": "payload needs division and symbol"})
        candles = None
        try:
            source = source_for(division)
            request = SeriesRequest(division=division, symbol=symbol, count=count, timeframe=timeframe)
            fetch_candles = getattr(source, "fetch_candles", None)
            if callable(fetch_candles):
                candles = await fetch_candles(request)
                series = candles.as_price_series()
            else:
                series = await source.fetch(request)
        except DataUnavailable as error:
            provider = connectivity.provider_for(division)
            if provider is not None:
                # The provider error is preserved verbatim: it is the only record
                # of why the platform has no data for this symbol.
                connectivity.record_unreachable(
                    session,
                    provider,
                    str(error),
                    source="data.backfill",
                    detail={"job": job.name, "division": division, "symbol": symbol},
                    now=_now(),
                )
                _complete_task(session, job.name, "blocked", {"reason": str(error)})
            return HandlerResult(status="skipped", detail={"reason": str(error), "provider": provider})
        row, created = datasets.ingest(
            session,
            series,
            timeframe=timeframe,
            description=f"{symbol} backfill",
            request={"division": division, "symbol": symbol, "count": count, "timeframe": timeframe},
            candles=candles,
            now=_now(),
        )
        return HandlerResult(
            status="succeeded",
            detail={
                "dataset_version": row.version,
                "content_hash": row.content_hash,
                "bars": row.bar_count,
                "created": created,
                "status": row.status,
                "quality": row.quality,
            },
        )


class DatasetValidationHandler:
    kind = "data.validate"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        division = str(payload.get("division", ""))
        symbol = str(payload.get("symbol", ""))
        row = datasets.latest_version(session, division, symbol)
        if row is None:
            return HandlerResult(
                status="skipped", detail={"reason": f"no dataset version for {division}/{symbol}"}
            )
        series = datasets.version_series(row)
        report = datasets.validate_series(series)
        jumps = datasets.detect_price_jumps(series)
        row.quality = {**report.as_dict(), "jumps": jumps}
        session.commit()
        return HandlerResult(
            status="succeeded" if report.passed else "skipped",
            detail={
                "dataset_version": row.version,
                "content_hash": row.content_hash,
                "quality": report.as_dict(),
                "jumps": len(jumps),
            },
        )


class ReplayHandler:
    kind = "validation.replay"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        division = str(payload.get("division", "deriv"))
        symbol = str(payload.get("symbol", "R_100"))
        strategy_key = str(payload.get("strategy", "trend.sma_cross"))
        row = datasets.latest_version(session, division, symbol)
        if row is None:
            return HandlerResult(
                status="skipped",
                detail={"reason": f"no stored dataset version for {division}/{symbol}; ingest data first"},
            )
        series = datasets.version_series(row)
        if len(series) > MAX_REPLAY_BARS:
            return HandlerResult(
                status="skipped",
                detail={
                    "reason": (
                        f"dataset version {row.version} has {len(series)} bars; replay supports up to "
                        f"{MAX_REPLAY_BARS} because it re-evaluates the strategy per bar"
                    )
                },
            )
        spec = strategies_module.build_spec(strategy_key)
        session_replay = ReplaySession(series, spec, config=ReplayConfig(), dataset_hash=row.content_hash)
        report = session_replay.run()
        second = ReplaySession(series, spec, config=ReplayConfig(), dataset_hash=row.content_hash).run()
        deterministic = report.decision_digest == second.decision_digest
        lookahead_free = verify_no_lookahead(series, spec, index=len(series) // 2)
        status = "passed" if deterministic and lookahead_free else "failed"
        summary = {
            "status": status,
            "total": 2,
            "passed": int(deterministic) + int(lookahead_free),
            "failed": int(not deterministic) + int(not lookahead_free),
        }
        run = _validation_run(
            session,
            kind="replay",
            summary=summary,
            results={
                "replay": report.as_dict(),
                "deterministic": deterministic,
                "no_lookahead": lookahead_free,
            },
            evidence={"dataset_hash": row.content_hash, "dataset_version": row.version, "symbol": symbol},
            triggered_by=job.name,
        )
        return HandlerResult(
            status="succeeded",
            detail={
                "validation_run": run.id,
                "status": status,
                "decision_digest": report.decision_digest,
                "net_profit": report.net_profit,
            },
        )


class RiskScenarioHandler:
    kind = "validation.risk"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        results = risk_scenarios.run_risk_scenarios()
        summary = risk_scenarios.summarise(results)
        run = _validation_run(
            session,
            kind="risk_scenarios",
            summary=summary,
            results={"scenarios": [result.as_dict() for result in results]},
            evidence={"blockers": summary["blockers"]},
            triggered_by=job.name,
        )
        return HandlerResult(
            status="succeeded",
            detail={
                "validation_run": run.id,
                "status": summary["status"],
                "passed": summary["passed"],
                "blocked": summary["blocked"],
                "failed": summary["failed"],
            },
        )


class SecurityCheckHandler:
    kind = "validation.security"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        checks = security_checks.run_security_checks()
        summary = security_checks.summarise(checks)
        run = _validation_run(
            session,
            kind="security",
            summary=summary,
            results={"checks": summary["results"]},
            evidence={
                "findings": summary["findings"],
                "unverified": summary["unverified_checks"],
            },
            triggered_by=job.name,
        )
        return HandlerResult(
            status="succeeded",
            detail={
                "validation_run": run.id,
                "status": summary["status"],
                "failed": summary["failed"],
                "unverified": summary["unverified"],
            },
        )


class CapabilitySuiteHandler:
    kind = "validation.capability"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        scores = capability_suite.run_capability_suite()
        summary = capability_suite.summarise(scores)
        run = _validation_run(
            session,
            kind="capability",
            summary=summary,
            results={"capabilities": summary["results"]},
            evidence={
                "ground_truth": "synthetic_labelled",
                "note": (
                    "No dataset is ingested, so every score is measured on synthetic "
                    "ground truth. A harness_only verdict proves the harness "
                    "discriminates; it does not prove the capability works on markets."
                ),
            },
            triggered_by=job.name,
        )
        return HandlerResult(
            status="succeeded",
            detail={
                "validation_run": run.id,
                "status": summary["status"],
                "verified": summary["verified"],
                "harness_only": summary["harness_only"],
                "failed": summary["failed"],
            },
        )


class QuantumScalingHandler:
    kind = "research.quantum_scaling"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        sizes = payload.get("sizes") or [4, 6, 8, 10]
        layers = _int(payload.get("layers", 1), 1)
        shots = _int(payload.get("shots", 512), 512)
        provider = quantum_registry.default_simulator()
        rows: list[dict[str, object]] = []
        for size in list(sizes) if isinstance(sizes, (list, tuple)) else [4, 6, 8, 10]:
            nodes = _int(size, 0)
            if nodes < 2:
                continue
            graph = Graph(n_nodes=nodes, edges=tuple((index, index + 1, 1.0) for index in range(nodes - 1)))
            tracemalloc.start()
            report = benchmark_maxcut(provider, graph, layers=layers, shots=shots, seed=1)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            session.add(
                QuantumBenchmark(
                    problem="maxcut",
                    size=nodes,
                    classical_objective=report.classical_objective,
                    quantum_objective=report.quantum_objective,
                    classical_seconds=report.classical_seconds,
                    quantum_seconds=report.quantum_seconds,
                    winner=report.winner,
                    provider=report.provenance.provider,
                    is_hardware=report.provenance.is_hardware,
                    spec_hash=report.provenance.spec_hash,
                )
            )
            rows.append(
                {
                    "size": nodes,
                    "classical_objective": report.classical_objective,
                    "quantum_objective": report.quantum_objective,
                    "optimum": report.optimum,
                    "classical_ms": round(report.classical_seconds * 1000, 3),
                    "quantum_ms": round(report.quantum_seconds * 1000, 3),
                    "memory_peak_kb": round(peak / 1024, 1),
                    "winner": report.winner,
                    "provider": report.provenance.provider,
                    "is_hardware": report.provenance.is_hardware,
                }
            )
        session.commit()
        matched = sum(1 for row in rows if row["quantum_objective"] == row["optimum"])
        summary: dict[str, object] = {
            "status": "passed" if matched == len(rows) else "partial",
            "total": len(rows),
            "passed": matched,
            "failed": len(rows) - matched,
        }
        run = _validation_run(
            session,
            kind="quantum_scaling",
            summary=summary,
            results={"benchmarks": rows},
            evidence={
                "provider": rows[0]["provider"] if rows else None,
                "is_hardware": False,
                "hardware_available": False,
                "note": "simulator only; no quantum advantage is claimed",
            },
            triggered_by=job.name,
        )
        return HandlerResult(
            status="succeeded",
            detail={"validation_run": run.id, "sizes": [row["size"] for row in rows], "matched": matched},
        )


class OperationsReportHandler:
    kind = "ops.report"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        from app.workers.runtime import WorkerConfig

        config = WorkerConfig(worker_id=str(payload.get("worker_id", "worker-1")))
        now = _now()
        latest = {}
        for kind in ("risk_scenarios", "security", "replay", "quantum_scaling"):
            row = session.scalar(
                select(ValidationRun)
                .where(ValidationRun.kind == kind)
                .order_by(ValidationRun.id.desc())
                .limit(1)
            )
            latest[kind] = (
                {"id": row.id, "status": row.status, "started_at": row.started_at.isoformat()}
                if row
                else None
            )
        evidence = {
            "worker": worker_health(session, config, now),
            "queue": queue_snapshot(session, now),
            "datasets": datasets.dataset_rows(session),
            "divisions": readiness_summary(session, now=now)["by_status"],
            "validation": latest,
        }
        run = _validation_run(
            session,
            kind="ops.report",
            summary={"status": "passed", "total": 1, "passed": 1, "failed": 0},
            results=evidence,
            triggered_by=job.name,
        )
        return HandlerResult(status="succeeded", detail={"validation_run": run.id})


class DirectorHandler:
    """Ask the research director what the platform is missing, then queue it."""

    kind = "intelligence.director"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        director = ResearchDirector()
        tasks = director.dispatch(session, _now())
        return HandlerResult(
            status="succeeded",
            detail={
                "tasks": len(tasks),
                "kinds": {task.kind: sum(1 for other in tasks if other.kind == task.kind) for task in tasks},
                "keys": [task.key for task in tasks][:20],
            },
        )


class ChampionHandler:
    """Evaluate one strategy on the latest dataset and promote it only on evidence."""

    kind = "intelligence.champion"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        division = str(payload.get("division", ""))
        symbol = str(payload.get("symbol", ""))
        strategy_key = str(payload.get("strategy", ""))
        if not division or not symbol or not strategy_key:
            return HandlerResult(
                status="skipped", detail={"reason": "payload needs division, symbol and strategy"}
            )
        row = datasets.latest_version(session, division, symbol)
        if row is None:
            _complete_task(session, job.name, "skipped", {"reason": "no dataset"})
            return HandlerResult(
                status="skipped", detail={"reason": f"no dataset version for {division}/{symbol}"}
            )
        series = datasets.version_series(row)
        evidence_error = _dataset_evidence_error(row, series, division=division, symbol=symbol)
        if evidence_error:
            detail = {
                "reason": evidence_error,
                "dataset_version": row.version,
                "dataset_hash": row.content_hash,
            }
            _complete_task(session, job.name, ResearchTaskStatus.BLOCKED.value, detail)
            return HandlerResult(status="skipped", detail=detail)
        if len(series) > MAX_EVALUATION_BARS:
            series = series.slice(len(series) - MAX_EVALUATION_BARS)
        spec = strategies_module.build_spec(strategy_key)
        evaluation = evaluate_candidate(
            series, spec, dataset_hash=row.content_hash, dataset_version=row.version
        )
        stored = record_evaluation(
            session,
            evaluation,
            division=division,
            symbol=symbol,
            dataset_version=row.version,
            dataset_hash=row.content_hash,
            evidence={
                "source": series.source,
                "bars_used": len(series),
                "dataset_status": row.status,
                "dataset_retrieved_at": row.retrieved_at.isoformat(),
                "dataset_lineage": row.lineage,
                "dataset_quality": row.quality,
                "first_timestamp": row.first_timestamp,
                "last_timestamp": row.last_timestamp,
            },
        )
        promotion = promote_if_eligible(session, stored)
        detail = {
            "evaluation_id": stored.id,
            "status": evaluation.status,
            "failed_gates": evaluation.failed_gates(),
            "out_of_sample_return": evaluation.out_of_sample_return,
            "promotion": promotion,
        }
        _complete_task(session, job.name, "done" if evaluation.passed else "done", detail)
        return HandlerResult(status="succeeded", detail=detail)


class DriftHandler:
    """Compare the champion's recent behaviour with the evidence that promoted it."""

    kind = "intelligence.drift"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        division = str(payload.get("division", ""))
        symbol = str(payload.get("symbol", ""))
        strategy_key = str(payload.get("strategy", ""))
        champion = session.scalar(
            select(StrategyChampion).where(
                StrategyChampion.division == division,
                StrategyChampion.symbol == symbol,
                StrategyChampion.superseded_at.is_(None),
            )
        )
        if champion is None:
            return HandlerResult(status="skipped", detail={"reason": "no champion to monitor"})
        row = datasets.latest_version(session, division, symbol)
        if row is None:
            return HandlerResult(status="skipped", detail={"reason": "no dataset version"})
        series = datasets.version_series(row)
        evidence_error = _dataset_evidence_error(row, series, division=division, symbol=symbol)
        if evidence_error:
            return HandlerResult(
                status="skipped",
                detail={
                    "reason": evidence_error,
                    "dataset_version": row.version,
                    "dataset_hash": row.content_hash,
                },
            )
        spec = strategies_module.build_spec(strategy_key or champion.strategy_key)
        result = evaluate_drift(series, spec, baseline=champion.out_of_sample_return)
        observation = observe_drift(
            session,
            division=division,
            symbol=symbol,
            strategy_key=champion.strategy_key,
            result=result,
            now=_now(),
        )
        detail = {"observation_id": observation.id, **result.as_dict()}
        _complete_task(session, job.name, "done", detail)
        return HandlerResult(status="succeeded", detail=detail)


class ProviderCheckHandler:
    """Verify a provider before any backfill is retried against it.

    The probe is a real request. A success records connectivity and closes the
    open unreachable incident; a failure keeps the incident open with the newest
    error. Nothing is collected until this passes.
    """

    kind = "ops.provider_check"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        provider = str(payload.get("provider", ""))
        if not provider:
            return HandlerResult(status="skipped", detail={"reason": "payload needs a provider"})
        try:
            health = await integration_registry.probe(provider)
        except KeyError:
            return HandlerResult(status="skipped", detail={"reason": f"unknown provider {provider}"})
        except ProbeNotSupported as error:
            return HandlerResult(status="skipped", detail={"reason": str(error)})

        state = health.state.value
        correlation_id = uuid4().hex
        evidence: dict[str, object] = {
            "checked_at": health.checked_at.isoformat(),
            "source": "ops.provider_check",
            "correlation_id": correlation_id,
            "endpoint": health.detail.get("endpoint"),
            "latency_ms": health.detail.get("latency_ms"),
            "probe_version": health.detail.get("probe_version"),
            "authenticated": health.authenticated,
            "job": job.name,
        }
        connectivity.record(
            session,
            provider,
            state,
            error=health.last_error,
            detail=evidence,
            now=_now(),
        )
        if connectivity.is_blocked(state):
            connectivity.open_unreachable_incident(
                session,
                provider,
                health.last_error or f"probe reported {state}",
                source="ops.provider_check",
            )
            _complete_task(session, job.name, ResearchTaskStatus.BLOCKED.value, {"reason": health.last_error})
            return HandlerResult(
                status="succeeded",
                detail={
                    "provider": provider,
                    "state": state,
                    "error": health.last_error,
                    "retry_allowed": False,
                    "correlation_id": correlation_id,
                },
            )

        resolved = connectivity.resolve_unreachable(
            session, provider, note=f"probe reported {state}", now=_now()
        )
        _complete_task(
            session, job.name, ResearchTaskStatus.DONE.value, {"provider": provider, "state": state}
        )
        return HandlerResult(
            status="succeeded",
            detail={
                "provider": provider,
                "state": state,
                "resolved_incident": resolved.id if resolved else None,
                "retry_allowed": True,
                "correlation_id": correlation_id,
            },
        )


class OpsHealthHandler:
    """Record an operations snapshot and open incidents from real observations."""

    kind = "ops.health"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        from app.workers.runtime import WorkerConfig

        config = WorkerConfig(worker_id=str(payload.get("worker_id", "worker-1")))
        now = _now()
        health = worker_health(session, config, now)
        queue = queue_snapshot(session, now)
        incidents = incident_summary(session)
        mode = execution_modes.current_mode(session)
        divisions = readiness_summary(session, now=now)["by_status"]
        status = "ok"
        if health["state"] in ("stale", "absent"):
            status = "degraded"
            raise_incident(
                session,
                key="worker:heartbeat",
                source="ops.health",
                severity="critical",
                title="Worker heartbeat is stale or absent",
                detail={"worker": health},
                now=now,
            )
        elif int(cast(dict[str, int], incidents["open_by_severity"]).get("critical", 0)) > 0:
            status = "degraded"

        detail = {
            "worker": health,
            "queue": queue,
            "incidents": incidents,
            "execution_mode": mode.value,
            "emergency_stop": emergency_stop_active(session),
            "divisions": divisions,
            "open_incidents": len(open_incidents(session)),
        }
        session.add(
            SystemHealthSnapshot(component="operations", status=status, detail=detail, created_at=now)
        )
        session.commit()
        _complete_task(session, job.name, "done", {"status": status})
        return HandlerResult(
            status="succeeded", detail={"status": status, "open_incidents": detail["open_incidents"]}
        )


class AlertSweepHandler:
    """Collect what is wrong and deliver it, recording every attempt.

    The sweep reads the health contract, open incidents, recent audit events and
    material market events. It delivers through the configured channels and
    escalates a critical alert that no channel accepted into an incident.
    """

    kind = "alerts.sweep"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        outcome = alert_sweep.run(session, now=_now())
        _complete_task(session, job.name, "done", outcome.as_dict())
        return HandlerResult(status="succeeded", detail=outcome.as_dict())


class NewsRetentionHandler:
    """Delete events past the retention window and audit the deletion.

    Retention is a policy, not a cleanup: the cutoff is computed from the
    configured days and the number removed is written to the audit trail.
    """

    kind = "news.retention"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        days = _int(payload.get("retention_days", 90), 90)
        now = _now()
        cutoff = news_store.retention_cutoff(now, days=days)
        removed = news_store.purge_before(session, cutoff=cutoff)
        record_audit(
            action="news.retention.purge",
            resource_type="market_events",
            detail={"removed": removed, "cutoff": cutoff.isoformat(), "retention_days": days},
            db=session,
        )
        _complete_task(session, job.name, "done", {"removed": removed})
        return HandlerResult(
            status="succeeded",
            detail={"removed": removed, "retention_days": days, "cutoff": cutoff.isoformat()},
        )


class BacktestCampaignHandler:
    """Run the backtests an ingested dataset makes possible.

    The plan is computed first, so a division with no dataset is reported as
    skipped rather than producing an empty result that looks like a pass.
    """

    kind = "backtest.campaign"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        raw_divisions = payload.get("divisions")
        divisions = [str(value) for value in raw_divisions] if isinstance(raw_divisions, list) else None
        raw_strategies = payload.get("strategies")
        strategies = None
        if isinstance(raw_strategies, list):
            strategies = [strategies_module.build_spec(str(value)) for value in raw_strategies]
        plan = backtest_campaign.plan(session, strategies=strategies, divisions=divisions)
        if not plan.cells:
            skipped_detail: dict[str, object] = {
                "status": "skipped",
                "reason": "no dataset with enough bars is stored, so no cell can be run",
                "skipped": [item.as_dict() for item in plan.skipped],
            }
            _complete_task(session, job.name, "skipped", skipped_detail)
            return HandlerResult(status="skipped", detail=skipped_detail)
        result = backtest_campaign.run(session, plan, limit=_int(payload.get("limit", 0), 0) or None)
        detail = result.as_dict()
        _complete_task(session, job.name, "done", detail)
        return HandlerResult(status="succeeded", detail=detail)


def default_handlers() -> list[JobHandler]:
    return [
        ResearchLabHandler(),
        DataBackfillHandler(),
        DatasetValidationHandler(),
        ReplayHandler(),
        RiskScenarioHandler(),
        SecurityCheckHandler(),
        CapabilitySuiteHandler(),
        QuantumScalingHandler(),
        OperationsReportHandler(),
        DirectorHandler(),
        ChampionHandler(),
        DriftHandler(),
        ReconciliationSweepHandler(),
        ProviderCheckHandler(),
        OpsHealthHandler(),
        AlertSweepHandler(),
        NewsRetentionHandler(),
        BacktestCampaignHandler(),
    ]


def default_registry() -> HandlerRegistry:
    return HandlerRegistry(default_handlers())


def latest_validation(session: Session, kind: str) -> dict[str, object] | None:
    row = session.scalar(
        select(ValidationRun).where(ValidationRun.kind == kind).order_by(ValidationRun.id.desc()).limit(1)
    )
    if row is None:
        return None
    return {
        "id": row.id,
        "kind": row.kind,
        "status": row.status,
        "total": row.total,
        "passed": row.passed,
        "failed": row.failed,
        "started_at": row.started_at.isoformat(),
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "results": row.results,
        "evidence": row.evidence,
    }


class ReconciliationSweepHandler:
    """Run the one reconciliation path for an account named in the job payload.

    The payload carries identifiers only - user, venue, environment and label - so the worker resolves the account and
    its credential through the same per-account store the gateway uses. A revoked or missing credential is reported as
    skipped, not as a clean reconciliation.
    """

    kind = "execution.reconciliation"

    async def run(self, session: Session, job: AutomationJob, payload: dict[str, object]) -> HandlerResult:
        from app.execution.context import resolve_account_context
        from app.execution.reconciliation import reconcile_account

        user_id = _int(payload.get("user_id"), 0)
        venue = str(payload.get("venue", ""))
        environment = str(payload.get("environment", "live"))
        label = payload.get("label")
        if not user_id or not venue:
            return HandlerResult(status="skipped", detail={"reason": "payload needs user_id and venue"})
        try:
            scoped = resolve_account_context(
                session,
                user_id=user_id,
                venue=venue,
                environment=environment,
                strategy_key="reconciliation",
                label=str(label) if label else None,
            )
        except Exception as error:  # noqa: BLE001 - a refused account is a skipped job, never a match
            return HandlerResult(status="skipped", detail={"reason": f"{type(error).__name__}: {error}"})
        outcome = reconcile_account(session, scoped=scoped)
        return HandlerResult(
            status="succeeded" if outcome.status != "failed" else "failed",
            detail=outcome.as_dict(),
        )
