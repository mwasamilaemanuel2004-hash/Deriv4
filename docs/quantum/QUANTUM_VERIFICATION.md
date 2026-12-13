# Quantum Verification Status

Every status below is derived from something that exists: a recorded run, a test
that passes, or a provider probe. Nothing is marked working because it was
written.

## Status table

| Component | Required status | Status in this build | Evidence |
| --- | --- | --- | --- |
| Quantum provider | CONNECTED / UNAVAILABLE | `deriv4.statevector` connected; `qiskit.aer` unavailable (package absent); three hardware providers unavailable | `tests/test_quantum_providers.py`, `GET /api/quantum/providers` |
| Quantum hardware | VERIFIED / UNKNOWN | **UNKNOWN**. No hardware provider has ever answered a job from this deployment. | `tests/test_quantum_providers.py::test_hardware_providers_are_unavailable_and_never_verified` |
| Simulator | VERIFIED / UNAVAILABLE | **VERIFIED** for the platform simulator: Bell, GHZ, Toffoli, rotation composition and determinism are asserted against exact amplitudes | `tests/test_quantum_simulator.py` |
| QML models (VQC, QNN, QSVM) | TESTED / UNVERIFIED | **TESTED** on fixed datasets; recorded runs drive the runtime status | `tests/test_quantum_qml.py`, `GET /api/quantum/verification` |
| Optimisation | BENCHMARKED / UNVERIFIED | **BENCHMARKED** on MaxCut rings and strategy selection, always next to an exhaustive reference | `tests/test_quantum_optimization.py`, `docs/quantum/QUANTUM_BENCHMARKS.md` |
| Research results | VALIDATED / EXPERIMENTAL | **EXPERIMENTAL** by default. A result becomes `validated` only after an independent re-run clears the threshold | `tests/test_quantum_research.py` |

## What each status means here

- **CONNECTED** - the provider answered a probe in this process. Only the local
  simulator does.
- **VERIFIED (simulator)** - the simulator's output matches analytically known
  states to 1e-12. It says nothing about quantum hardware.
- **TESTED (models)** - a model reaches the documented accuracy on a fixed
  dataset, reproducibly. It does not mean the model is profitable.
- **BENCHMARKED (optimisation)** - the solver was run against a classical
  reference on the same problem and the result was recorded, win or lose.
- **VALIDATED (research)** - the experiment was re-run with a different seed, and
  with a held-out split when the dataset is large enough, and both runs cleared
  the threshold for that experiment kind.

## Runtime verification endpoint

`GET /api/quantum/verification` derives the status from records:

```json
{
  "provider": "connected",
  "hardware": "unknown",
  "simulator": "verified",
  "qml_models": "unverified",
  "optimization": "unverified",
  "research_results": "experimental",
  "evidence": {
    "providers": {
      "deriv4.statevector": "connected",
      "qiskit.aer": "unavailable",
      "ibm.quantum": "unavailable",
      "aws.braket": "unavailable",
      "dwave.annealer": "unavailable"
    },
    "qml_runs_recorded": 0,
    "benchmarks_recorded": 0,
    "validated_hypotheses": 0
  }
}
```

`qml_models` becomes `tested` only after a QML run is recorded, and
`optimization` becomes `benchmarked` only after a benchmark row exists. A fresh
database therefore reports `unverified`, which is correct.

## How to re-verify

```bash
cd backend
../.venv/bin/python -m unittest discover -s tests -p "test_quantum_*.py"
../.venv/bin/python scripts/quantum_benchmark.py
```

The API-level checks run inside `tests/test_quantum_api.py` and cover RBAC,
idempotent registration, provenance persistence and the guarantee that no
quantum route can submit an order.

## Explicit non-claims

- No quantum advantage is claimed for any market problem.
- No hardware run is claimed.
- No result is described as validated unless `research_hypotheses.status` is
  `validated`.
- Pattern discoveries are `experimental` and are not trading signals.
