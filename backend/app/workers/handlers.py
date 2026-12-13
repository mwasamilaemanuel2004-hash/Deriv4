"""Job handlers.

Each handler is a thin adapter between a stored job payload and an existing
service. Handlers never invent data: when a feed is unavailable they return
``skipped`` with the reason, which the worker records and does not retry.
"""

from __future__ import annotations

import tracemalloc
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data import datasets
from app.markets.readiness import readiness_summary
from app.models import AutomationJob, QuantumBenchmark, ValidationRun
from app.quantum.optimization import Graph, benchmark_maxcut
from app.quantum.providers import quantum_registry
from app.research import strategies
from app.research.datafeed import DataUnavailable, SeriesRequest, source_for
from app.research.scheduler import LabJob, run_lab_cycle
from app.validation import risk_scenarios, security_checks
from app.validation.replay import MAX_REPLAY_BARS, ReplayConfig, ReplaySession, verify_no_lookahead
from app.workers.runtime import HandlerRegistry, HandlerResult, JobHandler, queue_snapshot, worker_health


def _now() -> datetime:
    return datetime.now(UTC)


def _int(value: object, default: int) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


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
        if not division or not symbol:
            return HandlerResult(status="skipped", detail={"reason": "payload needs division and symbol"})
        try:
            source = source_for(division)
            series = await source.fetch(SeriesRequest(division=division, symbol=symbol, count=count))
        except DataUnavailable as error:
            return HandlerResult(status="skipped", detail={"reason": str(error)})
        row, created = datasets.ingest(
            session,
            series,
            description=f"{symbol} backfill",
            request={"division": division, "symbol": symbol, "count": count},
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
        spec = strategies.build_spec(strategy_key)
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


def default_handlers() -> list[JobHandler]:
    return [
        ResearchLabHandler(),
        DataBackfillHandler(),
        DatasetValidationHandler(),
        ReplayHandler(),
        RiskScenarioHandler(),
        SecurityCheckHandler(),
        QuantumScalingHandler(),
        OperationsReportHandler(),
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
