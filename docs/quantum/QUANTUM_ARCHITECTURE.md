# Quantum Integration Layer

Phase 3 adds a quantum research layer to the existing Deriv4 platform. It is an
extension, not a replacement: every Phase 1 and Phase 2 module keeps its
behaviour, and the only new dependency is `numpy`, used for the statevector
simulator.

The layer exists to answer one question honestly: **can a quantum method add
anything to a specific market-research problem, compared with a classical method
on the same data?** It is not a claim that quantum computing is better.

## Non-goals

- No order submission. Nothing in `app/quantum/` or `app/api/quantum.py` touches
  the execution path.
- No quantum hardware in this deployment. All results come from a classical
  simulation of a quantum circuit.
- No fabricated market data. A research run needs a series supplied by a verified
  adapter or by the caller, and the source is recorded.

## Module map

| Concern | Module | Rule |
| --- | --- | --- |
| Contracts and vocabulary | `app/quantum/contracts.py` | Leaf module; no numpy, no providers |
| Statevector simulation | `app/quantum/simulator.py` | Gate set only; exact amplitudes |
| Provider registry | `app/quantum/providers.py` | Honest health; simulator and hardware separate |
| Quantum machine learning | `app/quantum/qml.py` | VQC, QNN, QSVM plus classical baselines |
| Optimisation | `app/quantum/optimization.py` | QAOA, annealing, exhaustive reference |
| Pattern discovery | `app/quantum/patterns.py` | Kernel novelty, transitions, cross-series |
| Research engine | `app/quantum/research.py` | Reproducible runs and independent validation |
| Research API | `app/api/quantum.py` | RBAC, persistence, audit |

Dependency direction:

```
api/quantum.py -> research.py -> {qml, optimization, patterns} -> providers.py -> simulator.py
                                                                        |
                                                                  contracts.py
```

`contracts.py` depends on nothing in the package. `simulator.py` depends only on
`contracts.py` and numpy. No module imports `app.orchestration`; the Mother Brain
receives research evidence through its own contract, so the dependency stays
one-way.

## Components

### Quantum Machine Learning

| Component | Implementation | Status |
| --- | --- | --- |
| Variational quantum circuit (VQC) | Angle encoding, RY/RZ layers, CX ring, parameter-shift gradients, Adam | Tested |
| Quantum neural network (QNN) | Same ansatz, mean-Z readout over all qubits | Tested |
| Quantum support vector machine (QSVM) | Fidelity kernel `K(x,y)=|<psi(x)|psi(y)>|^2` with kernel-ridge solve | Tested |
| Hybrid quantum-classical model | Classical feature scaling feeds the quantum feature map; classical ridge classifier is the reference | Tested |

Gradients are exact: the parameter-shift rule applies to RY and RZ because their
generators have eigenvalues ±1/2. No finite differences are used.

### Optimisation

| Component | Implementation | Status |
| --- | --- | --- |
| QAOA | Phase-separation unitary `exp(-i gamma C)` on a diagonal cost, X mixer, grid plus coordinate refinement | Benchmarked |
| Quantum annealing integration | Hardware adapter declared (`dwave.annealer`), unavailable without credentials | Unavailable |
| Quantum-inspired optimisation | Simulated annealing, labelled `method="simulated_annealing"`, `is_quantum_hardware=false` | Benchmarked |
| Classical reference | Exhaustive search (<=16 bits) and ridge/grid baselines | Implemented |

The QAOA cost vector is applied directly to the statevector as a diagonal
unitary. This is the same operation a device implements with multi-qubit phase
gadgets; applying it to amplitudes is exact, not an approximation.

### Hybrid orchestration

```
CLASSICAL AI ENGINE                       QUANTUM ENGINE
features, indicators, ML, risk            experiments, optimisation,
                                          pattern classification
        \                                /
         \                              /
          +-------- Mother Brain -------+
          |  DATA -> INTELLIGENCE ->    |
          |  STRATEGY -> RESEARCH ->    |
          |  HARD RISK -> EXECUTION     |
          +-------------+---------------+
                        |
                  Risk Guardian (veto is final)
                        |
                  Execution gateway (unchanged, disabled)
```

Mother Brain accepts optional `ResearchEvidence`. Only `validated` evidence may
move a decision, and the movement is bounded (see
`docs/architecture/MOTHER_BRAIN_CONTRACT.md`). Evidence can never reach the risk
gate: Risk Guardian runs after the research stage and its veto is final.

## Providers and honesty rules

| Provider | Kind | State in this deployment | Hardware status |
| --- | --- | --- | --- |
| `deriv4.statevector` | simulator | Connected | Unknown (a simulator has no hardware) |
| `qiskit.aer` | simulator | Unavailable unless `qiskit` and `qiskit-aer` are installed | Unknown |
| `ibm.quantum` | hardware | Unavailable (no credentials) | Unknown |
| `aws.braket` | hardware | Unavailable (no credentials) | Unknown |
| `dwave.annealer` | hardware | Unavailable (no credentials) | Unknown |

Rules enforced in code:

1. `RunProvenance.is_hardware` is derived from the provider kind, never from a
   caller-supplied flag.
2. A provider that cannot be reached raises; it never returns an optimistic
   default.
3. Probing a hardware provider raises `QuantumProbeUnavailable` and the API
   answers `409` with the reason.
4. `hardware` stays `unknown` until a real backend answers a submitted job. No
   configuration alone can set it to `verified`.

To add a hardware provider, implement `QuantumProvider.simulate` (or a new
submission method), return real counts from the provider, and only report
`hardware=verified` after a successful job. The `_UnconfiguredHardware` base
class is the template for a declared-but-unavailable adapter.

## Experiment lifecycle

```
POST /api/quantum/experiments                 register spec (idempotent on key + spec hash)
POST /api/quantum/experiments/{id}/run        execute, persist provenance and metrics
POST /api/quantum/experiments/{id}/validate   re-run with a new seed (+ held-out split)
POST /api/quantum/hypotheses                  attach a statement to an experiment
POST /api/quantum/hypotheses/{id}/validate    validated or rejected, never "probably true"
```

A spec fingerprint covers key, kind, division, symbol, seed and payload, so the
same fingerprint with the same provider must produce identical metrics. The test
suite asserts this.

## Data model

Migration `0003_quantum_research` adds five tables and touches nothing from
`0001` or `0002`:

| Table | Purpose |
| --- | --- |
| `quantum_experiments` | Registered specs, unique on `(key, spec_hash)` |
| `quantum_runs` | Provider, provider kind, simulator/hardware status, metrics, duration, error |
| `research_hypotheses` | Statements, status (`proposed`/`validated`/`rejected`), validation evidence |
| `quantum_benchmarks` | Classical and quantum objective plus wall-clock time per problem |
| `pattern_discoveries` | Experimental discoveries with the source series label |

`quantum_runs.is_hardware` is written from the provenance object, so a database
row can never claim a hardware run that did not happen.

## API surface

| Method | Path | Permission |
| --- | --- | --- |
| GET | `/api/quantum/providers` | `quantum.read` |
| GET | `/api/quantum/health` | `quantum.read` |
| GET | `/api/quantum/verification` | `quantum.read` |
| GET | `/api/quantum/research-center` | `quantum.read` |
| POST | `/api/quantum/providers/{provider}/probe` | `quantum.operate` |
| POST | `/api/quantum/experiments` | `quantum.operate` |
| GET | `/api/quantum/experiments` | `quantum.read` |
| GET | `/api/quantum/experiments/{id}` | `quantum.read` |
| POST | `/api/quantum/experiments/{id}/run` | `quantum.operate` |
| GET | `/api/quantum/experiments/{id}/runs` | `quantum.read` |
| POST | `/api/quantum/experiments/{id}/validate` | `quantum.operate` |
| POST | `/api/quantum/benchmarks` | `quantum.operate` |
| GET | `/api/quantum/benchmarks` | `quantum.read` |
| POST | `/api/quantum/patterns/discover` | `quantum.operate` |
| GET | `/api/quantum/patterns` | `quantum.read` |
| POST | `/api/quantum/hypotheses` | `quantum.operate` |
| GET | `/api/quantum/hypotheses` | `quantum.read` |
| POST | `/api/quantum/hypotheses/{id}/validate` | `quantum.operate` |

Roles: `admin` holds every permission; the new `researcher` role holds
`quantum.read` and `quantum.operate`; `trader`, `viewer` and `risk_operator` hold
`quantum.read` only. Every mutating call writes an audit event.

## Limits

- 14 qubits maximum for the exact simulator (16 384 amplitudes, about 262 KB).
- QML models are limited to 8 qubits and 6 features per window.
- QAOA benchmarks are limited to 12 nodes; exhaustive search to 16 bits.
- Pattern discovery needs at least 32 prices.
- Parameter-shift training costs `2 x parameters` simulations per gradient step,
  which is why the VQC demonstration takes hundreds of milliseconds rather than
  microseconds.

## Environment

Hardware providers read credentials from the environment and never log them:

| Variable | Provider |
| --- | --- |
| `QISKIT_IBM_TOKEN`, `QISKIT_IBM_CHANNEL` | `ibm.quantum` |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION` | `aws.braket` |
| `DWAVE_API_TOKEN` | `dwave.annealer` |

Absent variables leave the provider `unavailable`. That is the expected state for
this deployment.
