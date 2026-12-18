"""Evidence classification and claim validation for quantum research.

The quantum package already refuses to report a simulator run as hardware. This
module adds the layer above it: given the records the platform holds, what may be
*claimed*?

A claim is accepted only when the records support it. ``advantage`` needs
repeated, reproducible benchmarks on the same problem and specification, and a
hardware claim needs hardware runs. Everything else is refused with a reason, so
a marketing sentence cannot become a result.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

#: Independent benchmark records required before an advantage claim is accepted.
MIN_ADVANTAGE_REPETITIONS = 3


class EvidenceClass(StrEnum):
    QUANTUM_HARDWARE = "quantum_hardware"
    QUANTUM_SIMULATOR = "quantum_simulator"
    QUANTUM_INSPIRED_CLASSICAL = "quantum_inspired_classical"
    CLASSICAL_BASELINE = "classical_baseline"
    RESEARCH_ONLY = "research_only"
    UNVERIFIED = "unverified"


class ClaimKind(StrEnum):
    HARDWARE_EXECUTION = "hardware_execution"
    ADVANTAGE = "advantage"
    SPEEDUP = "speedup"
    ACCURACY = "accuracy"
    RESEARCH_NOTE = "research_note"


@dataclass(frozen=True)
class RunRecord:
    """The fields of a ``quantum_runs`` row that a claim depends on."""

    provider: str
    provider_kind: str
    is_hardware: bool
    status: str
    simulator_status: str = "unknown"
    hardware_status: str = "unknown"


@dataclass(frozen=True)
class BenchmarkRecord:
    problem: str
    size: int
    classical_objective: float
    quantum_objective: float
    classical_seconds: float
    quantum_seconds: float
    is_hardware: bool
    spec_hash: str


@dataclass(frozen=True)
class ClaimDecision:
    claim: ClaimKind
    accepted: bool
    evidence_class: EvidenceClass
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "claim": self.claim.value,
            "accepted": self.accepted,
            "evidence_class": self.evidence_class.value,
            "reasons": list(self.reasons),
        }


def classify_run(run: RunRecord) -> EvidenceClass:
    if run.status not in {"succeeded", "completed", "ok"}:
        return EvidenceClass.UNVERIFIED
    if run.is_hardware:
        return (
            EvidenceClass.QUANTUM_HARDWARE
            if run.hardware_status in {"available", "online", "ok"}
            else EvidenceClass.UNVERIFIED
        )
    kind = run.provider_kind.lower()
    if kind in {"simulator", "statevector", "aer"}:
        return EvidenceClass.QUANTUM_SIMULATOR
    if kind in {"inspiration", "quantum_inspired", "classical"}:
        return EvidenceClass.QUANTUM_INSPIRED_CLASSICAL
    return EvidenceClass.RESEARCH_ONLY


def classify_benchmarks(benchmarks: Sequence[BenchmarkRecord]) -> EvidenceClass:
    if not benchmarks:
        return EvidenceClass.UNVERIFIED
    if all(item.is_hardware for item in benchmarks):
        return EvidenceClass.QUANTUM_HARDWARE
    return EvidenceClass.QUANTUM_SIMULATOR


def validate_claim(
    *,
    claim: ClaimKind,
    benchmarks: Sequence[BenchmarkRecord] = (),
    runs: Iterable[RunRecord] = (),
) -> ClaimDecision:
    runs = tuple(runs)
    evidence = classify_benchmarks(benchmarks)

    if claim is ClaimKind.RESEARCH_NOTE:
        return ClaimDecision(
            claim,
            True,
            evidence,
            ("A research note claims no performance result and needs no benchmark.",),
        )

    if claim is ClaimKind.HARDWARE_EXECUTION:
        hardware_runs = [run for run in runs if classify_run(run) is EvidenceClass.QUANTUM_HARDWARE]
        if not hardware_runs:
            return ClaimDecision(
                claim,
                False,
                EvidenceClass.UNVERIFIED,
                (
                    "No run in the record was executed on quantum hardware. A simulator run cannot "
                    "support a hardware claim.",
                ),
            )
        providers = sorted({run.provider for run in hardware_runs})
        return ClaimDecision(
            claim,
            True,
            EvidenceClass.QUANTUM_HARDWARE,
            (f"Hardware execution recorded on: {', '.join(providers)}.",),
        )

    if not benchmarks:
        return ClaimDecision(
            claim,
            False,
            EvidenceClass.UNVERIFIED,
            ("No benchmark record exists, so no comparative claim can be made.",),
        )

    reasons: list[str] = []
    accepted = True

    by_spec: dict[str, list[BenchmarkRecord]] = {}
    for item in benchmarks:
        by_spec.setdefault(item.spec_hash, []).append(item)
    if len(by_spec) != 1:
        accepted = False
        reasons.append(
            f"{len(by_spec)} different specifications were compared; a claim needs one problem and one "
            "specification measured repeatedly."
        )

    same_problem = {(item.problem, item.size) for item in benchmarks}
    if len(same_problem) != 1:
        accepted = False
        reasons.append("The benchmarks cover different problems or sizes and are not comparable.")

    repeated = max((len(group) for group in by_spec.values()), default=0)
    if repeated < MIN_ADVANTAGE_REPETITIONS:
        accepted = False
        reasons.append(
            f"{repeated} record(s) for one specification; {MIN_ADVANTAGE_REPETITIONS} independent runs "
            "are required before a comparative claim."
        )

    if claim is ClaimKind.ADVANTAGE:
        if any(item.quantum_objective < item.classical_objective for item in benchmarks):
            accepted = False
            reasons.append(
                "At least one benchmark shows the classical method scoring better; an advantage claim "
                "cannot rest on a mixed record."
            )
        hardware = [item.is_hardware for item in benchmarks]
        if any(hardware) and not all(hardware):
            accepted = False
            reasons.append("Hardware and simulator results are mixed in the same claim.")
    elif claim is ClaimKind.SPEEDUP:
        if any(item.quantum_seconds >= item.classical_seconds for item in benchmarks):
            accepted = False
            reasons.append("At least one benchmark was not faster on the quantum side.")
    elif claim is ClaimKind.ACCURACY and any(
        abs(item.quantum_objective - item.classical_objective) > 1e-9 for item in benchmarks
    ):
        accepted = False
        reasons.append("At least one benchmark did not match the classical objective exactly.")

    if accepted:
        reasons.append(
            f"{len(benchmarks)} record(s) over {len(by_spec)} specification(s) support the claim; "
            f"evidence class {evidence.value}."
        )
    return ClaimDecision(claim, accepted, evidence, tuple(reasons))
