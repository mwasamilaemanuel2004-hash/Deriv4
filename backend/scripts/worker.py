"""Job worker process.

Usage::

    python scripts/worker.py --once          # drain the due queue and exit
    python scripts/worker.py --loop          # run forever, one poll per interval
    python scripts/worker.py --once --seed   # also declare the research job set
    python scripts/worker.py --once --seed-validation   # validation jobs only

The worker is the only component that runs a job. The API only enqueues.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.research.scheduler import default_jobs, ensure_jobs  # noqa: E402
from app.workers import runtime  # noqa: E402
from app.workers.handlers import default_registry  # noqa: E402


def seed_validation_jobs() -> list[str]:
    """Declare only the validation and operations jobs (no market data needed)."""

    with SessionLocal() as session:
        rows = [
            runtime.enqueue(
                session,
                name="validation-risk-scenarios",
                kind="validation.risk",
                cadence_minutes=1440,
            ),
            runtime.enqueue(
                session,
                name="validation-security",
                kind="validation.security",
                cadence_minutes=1440,
            ),
            runtime.enqueue(
                session,
                name="research-quantum-scaling",
                kind="research.quantum_scaling",
                payload={"sizes": [4, 6, 8, 10]},
                cadence_minutes=1440,
            ),
            runtime.enqueue(session, name="ops-daily-report", kind="ops.report", cadence_minutes=1440),
            runtime.enqueue(
                session,
                name="intelligence-director",
                kind="intelligence.director",
                cadence_minutes=60,
                priority=5,
            ),
            runtime.enqueue(
                session,
                name="ops-health",
                kind="ops.health",
                cadence_minutes=15,
                priority=5,
            ),
            runtime.enqueue(
                session,
                name="alerts-sweep",
                kind="alerts.sweep",
                cadence_minutes=10,
                priority=5,
            ),
            runtime.enqueue(
                session,
                name="news-retention",
                kind="news.retention",
                payload={"retention_days": 90},
                cadence_minutes=1440,
                priority=50,
            ),
        ]
    return [row.name for row in rows]


def seed_jobs() -> list[str]:
    with SessionLocal() as session:
        names = [row.name for row in ensure_jobs(session, default_jobs())]
    return names + seed_validation_jobs()


async def drain(config: runtime.WorkerConfig) -> int:
    registry = default_registry()
    with SessionLocal() as session:
        runs = await runtime.run_until_idle(session, registry=registry, config=config)
    for run in runs:
        print(f"{run.job_name}: {run.status} (attempt {run.attempt})")
    if not runs:
        print("queue is empty")
    return 0


async def loop(config: runtime.WorkerConfig, interval: float) -> int:
    registry = default_registry()
    print(f"worker {config.worker_id} started, polling every {interval:.0f}s")
    while True:
        with SessionLocal() as session:
            run = await runtime.run_once(session, registry=registry, config=config)
        if run is not None:
            print(f"{datetime.now(UTC).isoformat()} {run.job_name}: {run.status}")
        await asyncio.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(description="Deriv4 job worker")
    parser.add_argument("--once", action="store_true", help="drain the queue and exit")
    parser.add_argument("--loop", action="store_true", help="run continuously")
    parser.add_argument("--interval", type=float, default=30.0, help="poll interval in seconds")
    parser.add_argument("--seed", action="store_true", help="declare the research and validation job set")
    parser.add_argument(
        "--seed-validation",
        action="store_true",
        help="declare only the validation and operations jobs (no market data required)",
    )
    parser.add_argument("--worker-id", default=settings.worker_id)
    args = parser.parse_args()

    if not args.once and not args.loop:
        parser.error("choose --once or --loop")

    run_migrations()
    if args.seed:
        names = seed_jobs()
        print(f"seeded {len(names)} job(s)")
    elif args.seed_validation:
        names = seed_validation_jobs()
        print(f"seeded {len(names)} validation job(s)")

    config = runtime.WorkerConfig(worker_id=args.worker_id)
    if args.once:
        return asyncio.run(drain(config))
    try:
        return asyncio.run(loop(config, args.interval))
    except KeyboardInterrupt:
        print("worker stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
