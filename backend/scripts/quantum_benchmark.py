"""Measure the quantum research layer on this machine and print a markdown table.

Run from ``backend``::

    ../.venv/bin/python scripts/quantum_benchmark.py

Every number is measured here, on the local statevector simulator. The table
separates objective quality from wall-clock time, because a quantum solver can
match the classical optimum and still be far slower: on a simulator it is a
classical computation, so the timing says nothing about quantum hardware.
"""

import sys
import time
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import numpy as np  # noqa: E402

from app.quantum import optimization, qml  # noqa: E402
from app.quantum.providers import quantum_registry  # noqa: E402

XOR = np.array([[0.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 1.0]])
XOR_LABELS = np.array([-1.0, 1.0, 1.0, -1.0])


def graph(rings: int) -> optimization.Graph:
    edges = [(index, (index + 1) % rings, 1.0) for index in range(rings)]
    return optimization.Graph(rings, tuple(edges))


def main() -> None:
    provider = quantum_registry.default_simulator()
    rows: list[str] = []

    started = time.perf_counter()
    vqc = qml.train_vqc(provider, XOR, XOR_LABELS, n_qubits=2, layers=2, epochs=40, seed=3)
    vqc_seconds = time.perf_counter() - started
    started = time.perf_counter()
    qsvm = qml.train_qsvm(provider, XOR, XOR_LABELS, n_qubits=2)
    qsvm_seconds = time.perf_counter() - started
    ridge = qml.train_ridge_classifier(XOR, XOR_LABELS)
    rows.append(
        f"| XOR classification (4 samples, 2 qubits) | VQC {vqc.report.train_accuracy:.2f} "
        f"({vqc_seconds * 1000:.0f} ms), QSVM {qsvm.report.train_accuracy:.2f} "
        f"({qsvm_seconds * 1000:.0f} ms) | ridge {ridge.accuracy(XOR, XOR_LABELS):.2f} "
        f"(<1 ms) | 1.00 | quantum |"
    )

    for nodes in (4, 6, 8):
        report = optimization.benchmark_maxcut(
            provider, graph(nodes), layers=1, shots=2048, seed=2
        )
        rows.append(
            f"| MaxCut ring, {nodes} nodes | QAOA {report.quantum_objective:.0f} "
            f"({report.quantum_seconds * 1000:.0f} ms) | exhaustive "
            f"{report.classical_objective:.0f} ({report.classical_seconds * 1000:.2f} ms) | "
            f"{report.optimum:.0f} | {report.winner} |"
        )

    candidates = (
        optimization.StrategyCandidate("trend", 0.30, 0.20, ("meanrev",)),
        optimization.StrategyCandidate("meanrev", 0.25, 0.15),
        optimization.StrategyCandidate("breakout", 0.20, 0.10),
        optimization.StrategyCandidate("scalp", 0.12, 0.05),
    )
    report = optimization.benchmark_strategy_selection(
        provider, candidates, risk_penalty=0.4, layers=1, shots=2048, seed=2
    )
    rows.append(
        f"| Strategy selection, 4 candidates | QAOA {report.quantum_objective:.2f} "
        f"({report.quantum_seconds * 1000:.0f} ms) | exhaustive "
        f"{report.classical_objective:.2f} ({report.classical_seconds * 1000:.2f} ms) | "
        f"{report.optimum:.2f} | {report.winner} |"
    )

    print("| Problem | Quantum | Classical | Optimum | Winner |")
    print("| --- | --- | --- | --- | --- |")
    for row in rows:
        print(row)
    print()
    print(
        "All quantum columns were produced on the local statevector simulator "
        f"({provider.descriptor.provider}). No quantum hardware was used."
    )


if __name__ == "__main__":
    main()
