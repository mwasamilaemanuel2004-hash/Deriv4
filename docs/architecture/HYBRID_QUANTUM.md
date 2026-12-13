# Hybrid Quantum-Classical Execution

Phase 4. `app/quantum/hybrid.py` decides *where* a quantum experiment runs, and
`app/quantum/research.py` applies that decision before dispatching. The rule is
simple: complex work goes to hardware when hardware is verified, otherwise to a
classical method, and a classical result is never labelled quantum.

## Routing

`plan(bits)` returns one of three targets:

| Condition | Target | `is_hardware` |
| --- | --- | --- |
| `bits <= simulator_qubits` | `simulator` (exact statevector) | `False` |
| `bits > simulator_qubits`, verified hardware with capacity | `hardware` | `True` |
| `bits > simulator_qubits`, no hardware, fallback allowed and within `classical_bits` | `classical` | `False` |
| otherwise | raise `QuantumError` | — |

Defaults in `HybridLimits`:

- `simulator_qubits = 10` — the institutional research budget for exact
  simulation. Above it the workload is treated as complex.
- `hardware_qubits = 100` — the smallest capacity a hardware provider must
  report before it is considered.
- `classical_bits = 24` — the largest problem the fallback will attempt. Beyond
  it the platform refuses instead of returning an unvalidated answer.

`require_hardware=True` raises `HardwareUnavailable` when no verified provider is
connected. It never silently downgrades.

## What counts as verified hardware

`_verified_hardware()` accepts a provider only when all of these hold:

1. the provider's descriptor says `kind == hardware`;
2. `health().state` is `connected` — which requires credentials to be present;
3. `max_qubits` covers the problem.

Today no hardware provider meets condition 2, so every hardware route is closed
and the honest status everywhere is `unavailable`/`unknown`.

## Application to QAOA

`run_experiment()` inspects the payload of a QAOA spec. If the caller did not
name a provider explicitly, the router is asked first:

- `simulator` → run on `deriv4.statevector`, provenance unchanged;
- `hardware` → run on the named provider;
- `classical` → run the quantum-inspired annealing path and record
  `provider="deriv4.classical_fallback"`, `kind=classical`,
  `is_hardware=false`, `metrics["classical_fallback"] = 1.0`, and a note that
  says the result is not a quantum one.

The classical fallback must be requested (`allow_classical_fallback: true` in
the spec payload). Without it, an oversized problem raises.

`Graph` accepts 2 to 16 nodes, matching `MAX_EXHAUSTIVE_BITS`, so the fallback
range (11–16 nodes) is reachable and tested.

## Measured behaviour

Median of three runs, this container:

| Problem | Backend | Median | Best cut | Optimum |
| --- | --- | --- | --- | --- |
| QAOA, 10 nodes | statevector simulator | 83 ms | 9 | 9 |
| QAOA, 12 nodes | classical fallback | 14 ms | 11 | 11 |
| QAOA, 16 nodes | classical fallback | 109 ms | — | — |

Both backends reached the exact optimum on these sizes. The classical path is
faster here; no quantum advantage is claimed, and none of these numbers involve
quantum hardware.

## Why this is not "quantum for show"

- The fallback is opt-in per experiment, so a caller cannot receive a classical
  answer believing it was quantum.
- Provenance fields (`provider`, `kind`, `is_hardware`) travel with the stored
  `QuantumRun` row, and `metrics["classical_fallback"]` is explicit.
- The API's verification report keeps `hardware: unknown` until a real job
  returns from a connected provider.
- Tests cover the refusal path, the opt-in path, and the ceiling.
