"""Measure API latency on this machine and print a JSON report.

Run from ``backend``::

    ../.venv/bin/python scripts/benchmark.py

The numbers include in-process TestClient overhead, so they are useful for
before/after comparisons on the same machine, not as production capacity claims.
"""

import json
import os
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

DB_PATH = Path(tempfile.gettempdir()) / f"deriv4-bench-{os.getpid()}.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"
os.environ["JWT_SECRET"] = "benchmark-secret-" + "x" * 40
os.environ["TOKEN_ENCRYPTION_KEY"] = os.environ.get(
    "TOKEN_ENCRYPTION_KEY", "lZ0y0z3S4bT5Wv0d9nJm2rQx8Kc1Fh6Pa7Ue4Gi5Ok8="
)
os.environ["ENVIRONMENT"] = "test"
os.environ["RATE_LIMIT_AUTH_PER_MINUTE"] = "100000"
os.environ["RATE_LIMIT_DEFAULT_PER_MINUTE"] = "100000"

from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.security import ensure_default_roles  # noqa: E402


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
    return ordered[index]


def summarize(name: str, samples: list[float]) -> dict[str, float | str]:
    return {
        "endpoint": name,
        "requests": len(samples),
        "p50_ms": round(percentile(samples, 0.50), 2),
        "p95_ms": round(percentile(samples, 0.95), 2),
        "p99_ms": round(percentile(samples, 0.99), 2),
        "max_ms": round(max(samples), 2),
        "mean_ms": round(statistics.fmean(samples), 2),
        "requests_per_second": round(len(samples) / (sum(samples) / 1000), 1),
    }


def measure(name: str, count: int, call) -> dict[str, float | str]:
    samples: list[float] = []
    for _ in range(count):
        start = time.perf_counter()
        response = call()
        samples.append((time.perf_counter() - start) * 1000)
        if response.status_code >= 400:
            raise SystemExit(f"{name} failed with {response.status_code}: {response.text[:200]}")
    return summarize(name, samples)


def main() -> None:
    if DB_PATH.exists():
        DB_PATH.unlink()
    run_migrations()
    with SessionLocal() as db:
        ensure_default_roles(db)

    client = TestClient(app)
    email = f"bench-{uuid.uuid4().hex[:8]}@example.com"
    password = "benchmark-password"
    registered = client.post("/api/auth/register", json={"email": email, "password": password})
    registered.raise_for_status()
    headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}

    results = [
        measure("GET /api/healthz", 300, lambda: client.get("/api/healthz")),
        measure("GET /api/system/health", 200, lambda: client.get("/api/system/health")),
        measure(
            "GET /api/system/integrations",
            200,
            lambda: client.get("/api/system/integrations", headers=headers),
        ),
        measure("GET /api/auth/me", 200, lambda: client.get("/api/auth/me", headers=headers)),
        measure("GET /api/trades", 200, lambda: client.get("/api/trades", headers=headers)),
        measure(
            "POST /api/system/mother-brain/evaluate",
            200,
            lambda: client.post(
                "/api/system/mother-brain/evaluate",
                headers=headers,
                json={
                    "symbol": "R_100",
                    "division": "deriv",
                    "data": {"usable": True, "reason": "fresh", "freshness_seconds": 1.0},
                    "intelligence": {"regime": "trending", "confidence": 0.8},
                    "strategy": {"key": "bench", "direction": "long", "size": 1, "confidence": 0.8},
                    "risk": {"equity": 1000, "proposed_size": 1, "market_open": True},
                    "policy": {"environment": "demo"},
                },
            ),
        ),
        measure(
            "POST /api/auth/login",
            100,
            lambda: client.post("/api/auth/login", json={"email": email, "password": password}),
        ),
    ]

    print(json.dumps({"python": sys.version.split()[0], "results": results}, indent=2))
    if DB_PATH.exists():
        DB_PATH.unlink()


if __name__ == "__main__":
    main()
