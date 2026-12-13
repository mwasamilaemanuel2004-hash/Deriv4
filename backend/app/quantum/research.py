"""Research engine: reproducible experiments, hypotheses and independent validation.

The engine is deliberately small. It dispatches an :class:`ExperimentSpec` to one
of the implemented methods, records the provider provenance, and can re-run a
spec with a different seed to check that a result survives independent
validation. A result is ``validated`` only when both runs clear the threshold for
that experiment kind; everything else stays ``experimental``.
"""

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.quantum import optimization, patterns, qml
from app.quantum.contracts import (
    ExperimentKind,
    ExperimentOutcome,
    ExperimentSpec,
    HardwareStatus,
    QuantumError,
    QuantumProviderKind,
    ResultStatus,
    RunProvenance,
    SimulatorStatus,
)
from app.quantum.hybrid import ExecutionPlan
from app.quantum.hybrid import plan as plan_execution
from app.quantum.providers import QuantumProvider, QuantumProviderRegistry

DEFAULT_PROVIDER = "deriv4.statevector"

ACCURACY_THRESHOLD = 0.75
MIN_HELD_OUT_SAMPLES = 8
AGREEMENT_THRESHOLD = 0.5
OPTIMUM_TOLERANCE = 1e-9


@dataclass(frozen=True)
class ExperimentRun:
    spec: ExperimentSpec
    outcome: ExperimentOutcome
    duration_ms: float

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.spec.key,
            "kind": self.spec.kind.value,
            "division": self.spec.division,
            "symbol": self.spec.symbol,
            "seed": self.spec.seed,
            "spec_hash": self.spec.fingerprint(),
            "duration_ms": self.duration_ms,
            **self.outcome.as_dict(),
        }


@dataclass(frozen=True)
class ValidationReport:
    spec_hash: str
    validated: bool
    metric: str
    first_value: float
    second_value: float
    threshold: str
    held_out: bool
    notes: str

    def as_dict(self) -> dict[str, object]:
        return {
            "spec_hash": self.spec_hash,
            "validated": self.validated,
            "metric": self.metric,
            "first_value": self.first_value,
            "second_value": self.second_value,
            "threshold": self.threshold,
            "held_out": self.held_out,
            "notes": self.notes,
        }


def _payload(spec: ExperimentSpec) -> dict[str, Any]:
    return dict(spec.payload)


def _require(payload: dict[str, Any], key: str) -> Any:
    if key not in payload:
        raise QuantumError(f"payload is missing '{key}' for {payload.get('kind', 'experiment')}")
    return payload[key]


def _arrays(payload: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    samples = np.asarray(_require(payload, "samples"), dtype=float)
    labels = np.asarray(_require(payload, "labels"), dtype=float)
    return samples, labels


def _graph_from(payload: dict[str, Any]) -> optimization.Graph:
    edges = tuple((int(edge[0]), int(edge[1]), float(edge[2])) for edge in _require(payload, "edges"))
    return optimization.Graph(int(_require(payload, "n_nodes")), edges)


def _candidates(payload: dict[str, Any]) -> tuple[optimization.StrategyCandidate, ...]:
    return tuple(
        optimization.StrategyCandidate(
            key=str(item["key"]),
            expected_value=float(item["expected_value"]),
            risk=float(item["risk"]),
            conflicts=tuple(str(other) for other in item.get("conflicts", ())),
        )
        for item in _require(payload, "candidates")
    )


def _series(payload: dict[str, Any], spec: ExperimentSpec) -> patterns.PriceSeries:
    return patterns.PriceSeries(
        symbol=spec.symbol,
        division=spec.division,
        source=str(payload.get("source", "provided")),
        prices=tuple(float(price) for price in _require(payload, "prices")),
    )


def _run_kind(
    spec: ExperimentSpec,
    provider: QuantumProvider,
) -> ExperimentOutcome:
    payload = _payload(spec)
    spec_hash = spec.fingerprint()

    def outcome(
        metrics: dict[str, float], notes: str, artifacts: dict[str, object] | None = None
    ) -> ExperimentOutcome:
        return ExperimentOutcome(
            status=ResultStatus.EXPERIMENTAL,
            metrics=metrics,
            provenance=provider.provenance(
                spec_hash=spec_hash,
                qubits=int(payload.get("n_qubits", payload.get("n_nodes", 0)) or 0),
                shots=int(payload.get("shots", 0) or 0),
                seed=spec.seed,
            ),
            notes=notes,
            artifacts=artifacts or {},
        )

    if spec.kind in {ExperimentKind.VQC, ExperimentKind.QNN}:
        samples, labels = _arrays(payload)
        n_qubits = int(_require(payload, "n_qubits"))
        trained = (
            qml.train_vqc(
                provider,
                samples,
                labels,
                n_qubits=n_qubits,
                layers=int(payload.get("layers", 2)),
                epochs=int(payload.get("epochs", 40)),
                learning_rate=float(payload.get("learning_rate", 0.35)),
                seed=spec.seed,
                test_fraction=float(payload.get("test_fraction", 0.0)),
            )
            if spec.kind is ExperimentKind.VQC
            else qml.train_qnn(
                provider,
                samples,
                labels,
                n_qubits=n_qubits,
                layers=int(payload.get("layers", 3)),
                epochs=int(payload.get("epochs", 40)),
                learning_rate=float(payload.get("learning_rate", 0.3)),
                seed=spec.seed,
            )
        )
        return outcome(
            {
                "train_accuracy": trained.report.train_accuracy,
                "test_accuracy": trained.report.test_accuracy,
                "final_loss": trained.report.final_loss,
            },
            trained.report.notes,
            {"report": trained.report.as_dict()},
        )

    if spec.kind is ExperimentKind.QSVM:
        samples, labels = _arrays(payload)
        trained_qsvm = qml.train_qsvm(
            provider,
            samples,
            labels,
            n_qubits=int(_require(payload, "n_qubits")),
            regularization=float(payload.get("regularization", 0.1)),
        )
        return outcome(
            {
                "train_accuracy": trained_qsvm.report.train_accuracy,
                "test_accuracy": trained_qsvm.report.test_accuracy,
            },
            trained_qsvm.report.notes,
            {"report": trained_qsvm.report.as_dict()},
        )

    if spec.kind is ExperimentKind.KERNEL:
        samples, _ = _arrays(payload)
        n_qubits = int(_require(payload, "n_qubits"))
        matrix = qml.quantum_kernel_matrix(provider, samples, samples, n_qubits=n_qubits)
        off_diagonal = matrix[~np.eye(matrix.shape[0], dtype=bool)]
        return outcome(
            {
                "mean_similarity": float(np.mean(off_diagonal)) if off_diagonal.size else 0.0,
                "max_similarity": float(np.max(off_diagonal)) if off_diagonal.size else 0.0,
                "trace": float(np.trace(matrix)),
            },
            "Fidelity kernel matrix over the supplied samples.",
        )

    if spec.kind is ExperimentKind.QAOA:
        graph = _graph_from(payload)
        cost = optimization.maxcut_cost(graph)
        result = optimization.qaoa_minimise(
            provider,
            cost,
            graph.n_nodes,
            layers=int(payload.get("layers", 1)),
            shots=int(payload.get("shots", 2048)),
            seed=spec.seed,
        )
        optimum = -float(np.min(cost))
        return outcome(
            {
                "best_cut": -result.best_value,
                "optimum_cut": optimum,
                "matched_optimum": 1.0 if abs(-result.best_value - optimum) <= OPTIMUM_TOLERANCE else 0.0,
                "expectation": result.expectation,
            },
            "QAOA on the statevector simulator, one phase-separation and mixer layer per depth.",
            {"qaoa": result.as_dict()},
        )

    if spec.kind is ExperimentKind.ANNEALING:
        graph = _graph_from(payload)
        cost = optimization.maxcut_cost(graph)
        annealing = optimization.simulated_annealing_minimise(
            cost, graph.n_nodes, steps=int(payload.get("steps", 2000)), seed=spec.seed
        )
        optimum = -float(np.min(cost))
        return outcome(
            {"best_cut": -annealing.best_value, "optimum_cut": optimum},
            "Quantum-inspired classical annealing. This is not quantum hardware.",
            {"annealing": annealing.as_dict()},
        )

    if spec.kind is ExperimentKind.STRATEGY_SEARCH:
        candidates = _candidates(payload)
        strategy_report = optimization.benchmark_strategy_selection(
            provider,
            candidates,
            risk_penalty=float(payload.get("risk_penalty", 0.5)),
            layers=int(payload.get("layers", 1)),
            shots=int(payload.get("shots", 2048)),
            seed=spec.seed,
        )
        return outcome(
            {
                "classical_objective": strategy_report.classical_objective,
                "quantum_objective": strategy_report.quantum_objective,
                "quantum_matched_optimum": 1.0 if strategy_report.quantum_matched_optimum else 0.0,
                "quantum_seconds": strategy_report.quantum_seconds,
                "classical_seconds": strategy_report.classical_seconds,
            },
            "Strategy subset selection as a QUBO, solved with QAOA and exhaustive search.",
            {"benchmark": strategy_report.as_dict()},
        )

    if spec.kind is ExperimentKind.PATTERN:
        series = _series(payload, spec)
        pattern_report = patterns.discover_patterns(
            provider,
            series,
            window=int(payload.get("window", 8)),
            n_qubits=int(payload.get("n_qubits", 4)),
            top_k=int(payload.get("top_k", 3)),
            seed=spec.seed,
        )
        return outcome(
            {
                "rank_agreement": pattern_report.rank_agreement,
                "top_score": pattern_report.discoveries[0].score if pattern_report.discoveries else 0.0,
                "windows": float(pattern_report.windows),
            },
            pattern_report.notes,
            {"pattern": pattern_report.as_dict()},
        )

    raise QuantumError(f"Experiment kind {spec.kind.value} is not implemented")


def resolve_provider(spec: ExperimentSpec, registry: QuantumProviderRegistry) -> QuantumProvider:
    name = str(spec.payload.get("provider", DEFAULT_PROVIDER))
    return registry.get(name)


def _problem_bits(spec: ExperimentSpec, payload: dict[str, Any]) -> int:
    if spec.kind in {ExperimentKind.QAOA, ExperimentKind.ANNEALING}:
        return int(payload.get("n_nodes", 0) or 0)
    if spec.kind is ExperimentKind.STRATEGY_SEARCH:
        return len(payload.get("candidates", []) or [])
    return int(payload.get("n_qubits", 0) or 0)


def execution_plan(spec: ExperimentSpec, registry: QuantumProviderRegistry) -> ExecutionPlan | None:
    """Plan a backend when the problem may exceed the exact simulator."""
    payload = _payload(spec)
    bits = _problem_bits(spec, payload)
    if bits < 1:
        return None
    if "provider" in payload and not payload.get("require_hardware"):
        return None
    return plan_execution(
        bits,
        registry=registry,
        require_hardware=bool(payload.get("require_hardware", False)),
        allow_classical_fallback=bool(payload.get("allow_classical_fallback", False)),
    )


def _run_classical_fallback(spec: ExperimentSpec, execution: ExecutionPlan, bits: int) -> ExperimentOutcome:
    if spec.kind not in {ExperimentKind.QAOA, ExperimentKind.ANNEALING}:
        raise QuantumError(
            f"{bits} bits exceed the simulator limit and no classical fallback exists for {spec.kind.value}"
        )
    payload = _payload(spec)
    graph = _graph_from(payload)
    cost = optimization.maxcut_cost(graph)
    annealing = optimization.simulated_annealing_minimise(
        cost, graph.n_nodes, steps=int(payload.get("steps", 4000)), seed=spec.seed
    )
    optimum = -float(np.min(cost))
    matched = 1.0 if abs(-annealing.best_value - optimum) <= OPTIMUM_TOLERANCE else 0.0
    provenance = RunProvenance(
        provider="deriv4.classical_fallback",
        kind=QuantumProviderKind.CLASSICAL,
        library="numpy",
        qubits=graph.n_nodes,
        shots=0,
        seed=spec.seed,
        spec_hash=spec.fingerprint(),
        simulator=SimulatorStatus.UNAVAILABLE,
        hardware=HardwareStatus.UNKNOWN,
    )
    return ExperimentOutcome(
        status=ResultStatus.EXPERIMENTAL,
        metrics={
            "best_cut": -annealing.best_value,
            "optimum_cut": optimum,
            "matched_optimum": matched,
            "classical_fallback": 1.0,
        },
        provenance=provenance,
        notes=(
            f"{bits} bits exceed the exact simulator limit and no hardware provider is "
            "connected, so the classical fallback ran. This is a classical result, not a "
            "quantum one, and it is not hardware."
        ),
        artifacts={"annealing": annealing.as_dict(), "plan": execution.as_dict()},
    )


def run_experiment(
    spec: ExperimentSpec,
    registry: QuantumProviderRegistry,
) -> ExperimentRun:
    execution = execution_plan(spec, registry)
    started = time.perf_counter()
    if execution is not None and execution.target == "classical":
        outcome = _run_classical_fallback(spec, execution, _problem_bits(spec, _payload(spec)))
        duration_ms = (time.perf_counter() - started) * 1000.0
        return ExperimentRun(spec=spec, outcome=outcome, duration_ms=duration_ms)
    if execution is not None and execution.target == "hardware":
        raise QuantumError(
            "hardware execution is not implemented in this build; no hardware job was submitted"
        )
    provider = resolve_provider(spec, registry)
    outcome = _run_kind(spec, provider)
    duration_ms = (time.perf_counter() - started) * 1000.0
    return ExperimentRun(spec=spec, outcome=outcome, duration_ms=duration_ms)


def _primary_metric(spec: ExperimentSpec, outcome: ExperimentOutcome) -> tuple[str, float]:
    metrics = outcome.metrics
    if spec.kind in {ExperimentKind.VQC, ExperimentKind.QNN, ExperimentKind.QSVM}:
        return "test_accuracy", float(metrics.get("test_accuracy", 0.0))
    if spec.kind in {ExperimentKind.QAOA, ExperimentKind.ANNEALING}:
        return "matched_optimum", float(metrics.get("matched_optimum", 0.0))
    if spec.kind is ExperimentKind.STRATEGY_SEARCH:
        return "quantum_matched_optimum", float(metrics.get("quantum_matched_optimum", 0.0))
    if spec.kind is ExperimentKind.PATTERN:
        return "rank_agreement", float(metrics.get("rank_agreement", 0.0))
    if spec.kind is ExperimentKind.KERNEL:
        return "mean_similarity", float(metrics.get("mean_similarity", 0.0))
    raise QuantumError(f"No validation metric for {spec.kind.value}")


def _passes(spec: ExperimentSpec, metric: str, value: float) -> bool:
    if metric in {"test_accuracy", "matched_optimum", "quantum_matched_optimum"}:
        return value >= ACCURACY_THRESHOLD if metric == "test_accuracy" else value >= 1.0
    if metric == "rank_agreement":
        return value >= AGREEMENT_THRESHOLD
    if metric == "mean_similarity":
        return value > 0.0
    return False


def validate_experiment(
    spec: ExperimentSpec,
    registry: QuantumProviderRegistry,
    *,
    validation_seed: int | None = None,
) -> ValidationReport:
    """Independent validation: re-run with a different seed and require the same result."""

    first = run_experiment(spec, registry)
    metric, first_value = _primary_metric(spec, first.outcome)
    seed = validation_seed if validation_seed is not None else spec.seed + 1
    repeat_payload = dict(spec.payload)
    held_out = False
    if spec.kind in {ExperimentKind.VQC, ExperimentKind.QNN}:
        sample_rows = repeat_payload.get("samples") or []
        sample_count = len(sample_rows) if isinstance(sample_rows, list) else 0
        # A held-out split needs enough rows to train and test; below that the
        # validation is seed-level reproducibility only, and says so.
        if sample_count >= MIN_HELD_OUT_SAMPLES:
            existing_fraction = repeat_payload.get("test_fraction")
            current = float(existing_fraction) if isinstance(existing_fraction, int | float) else 0.0
            repeat_payload["test_fraction"] = max(0.5, current)
            held_out = True
    repeat = ExperimentSpec(
        key=spec.key,
        kind=spec.kind,
        division=spec.division,
        symbol=spec.symbol,
        seed=seed,
        payload=repeat_payload,
    )
    second = run_experiment(repeat, registry)
    second_metric, second_value = _primary_metric(repeat, second.outcome)

    validated = _passes(spec, metric, first_value) and _passes(repeat, second_metric, second_value)
    threshold = {
        "test_accuracy": f">= {ACCURACY_THRESHOLD} on both seeds",
        "matched_optimum": "optimum matched on both seeds",
        "quantum_matched_optimum": "optimum matched on both seeds",
        "rank_agreement": f">= {AGREEMENT_THRESHOLD} on both seeds",
        "mean_similarity": "positive similarity on both seeds",
    }[metric]
    return ValidationReport(
        spec_hash=spec.fingerprint(),
        validated=validated,
        metric=metric,
        first_value=first_value,
        second_value=second_value,
        threshold=threshold,
        held_out=held_out,
        notes=(
            "Validated by an independent re-run with a different seed and a held-out split."
            if held_out
            else (
                "Validated by an independent re-run with a different seed. The dataset is too small "
                "for a held-out split, so this is reproducibility, not generalisation."
            )
        ),
    )


def compare_quantum_and_classical(
    provider: QuantumProvider,
    samples: np.ndarray,
    labels: np.ndarray,
    *,
    n_qubits: int,
    seed: int = 0,
) -> dict[str, object]:
    """Side-by-side accuracy for the same dataset. No advantage is assumed."""

    vqc = qml.train_vqc(provider, samples, labels, n_qubits=n_qubits, epochs=40, seed=seed)
    qsvm = qml.train_qsvm(provider, samples, labels, n_qubits=n_qubits)
    ridge = qml.train_ridge_classifier(samples, labels)
    vqc_accuracy = vqc.report.train_accuracy
    qsvm_accuracy = qsvm.report.train_accuracy
    classical_accuracy = ridge.accuracy(samples, labels)
    quantum_best = max(vqc_accuracy, qsvm_accuracy)
    results: dict[str, object] = {
        "vqc_accuracy": vqc_accuracy,
        "qsvm_accuracy": qsvm_accuracy,
        "classical_ridge_accuracy": classical_accuracy,
        "quantum_better": quantum_best > classical_accuracy,
        "provider": provider.descriptor.provider,
        "is_hardware": provider.descriptor.kind.value == "hardware",
    }
    return results


SUPPORTED_KINDS = tuple(ExperimentKind)
