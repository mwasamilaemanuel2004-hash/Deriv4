# Quantum Benchmarks

All numbers in this file were measured on the development machine with
`backend/scripts/quantum_benchmark.py`. Re-run the script to reproduce them; the
script prints the same table it produced here.

```
cd backend
../.venv/bin/python scripts/quantum_benchmark.py
```

Every quantum column comes from the local statevector simulator
(`deriv4.statevector`). No quantum hardware was used, so the timings measure a
classical simulation and say nothing about hardware speed.

## Results (measured 2026-12-13, Python 3.13, numpy 2.5.5)

| Problem | Quantum | Classical | Optimum | Winner |
| --- | --- | --- | --- | --- |
| XOR classification (4 samples, 2 qubits) | VQC 1.00 (835 ms), QSVM 1.00 (2 ms) | ridge 0.50 (<1 ms) | 1.00 | quantum |
| MaxCut ring, 4 nodes | QAOA 4 (19 ms) | exhaustive 4 (0.02 ms) | 4 | tie |
| MaxCut ring, 6 nodes | QAOA 6 (30 ms) | exhaustive 6 (0.00 ms) | 6 | tie |
| MaxCut ring, 8 nodes | QAOA 8 (44 ms) | exhaustive 8 (0.00 ms) | 8 | tie |
| Strategy selection, 4 candidates | QAOA 0.48 (29 ms) | exhaustive 0.48 (0.04 ms) | 0.48 | tie |

## How to read this table

- **Objective quality.** QAOA matched the exhaustive optimum on every MaxCut ring
  and on the strategy-selection QUBO. On XOR, both quantum models reached 1.00
  while the classical ridge baseline reached 0.50, which is expected: XOR is not
  linearly separable, and a linear model cannot solve it.
- **Wall-clock time.** Classical exhaustive search is between 500x and several
  thousand times faster on these sizes. This is the honest result: on 4 to 8
  binary variables, exhaustive search is trivial and the simulator pays the cost
  of building and evolving a statevector.
- **What this does not show.** These problems are far too small for any quantum
  advantage claim, and a simulator is a classical computer. The benchmark exists
  to prove that the quantum path works and that it is compared, not to argue that
  it should be used.

## Why benchmark at all

The platform rule is that a quantum method must be measured against a classical
method on the same problem before it can influence anything. A benchmark that
records `winner=classical` is a successful benchmark: it prevents an unjustified
switch to a slower method.

`quantum_benchmarks` stores each run with the provider, the `is_hardware` flag,
both objectives and both timings, so the history is auditable.

## Reproducing a benchmark through the API

```bash
curl -X POST http://127.0.0.1:8080/api/quantum/benchmarks \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "problem": "maxcut",
    "n_nodes": 4,
    "edges": [[0,1,1.0],[1,2,1.0],[2,3,1.0],[3,0,1.0]],
    "shots": 2048,
    "seed": 2
  }'
```

The response contains `winner`, `quantum_matched_optimum` and `is_hardware`.
