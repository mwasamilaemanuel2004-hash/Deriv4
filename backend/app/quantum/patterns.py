"""Quantum pattern discovery.

The engine turns a price series into windowed features and compares windows with
a fidelity quantum kernel. Four things are actually computed from the data:

* similarity between windows (repeating structure),
* novelty of each window against its neighbours (unusual movement),
* similarity between consecutive windows (candidate regime transitions),
* alignment between two series (nonlinear relationship between instruments or
  timeframes).

Every discovery is ``experimental`` until the research pipeline validates it on
a held-out split. Quantum scores are always reported next to classical scores
for the same windows, and the rank agreement between them is measured, so no
result can claim an advantage that was not observed.

Nothing here fetches market data on its own: a caller must supply a series that
it obtained from the Deriv adapter or from another verified source, and the
source is recorded in the provenance.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np

from app.quantum.contracts import ExperimentKind, QuantumError, ResultStatus
from app.quantum.providers import QuantumProvider
from app.quantum.qml import quantum_kernel_matrix

MIN_PRICES = 32
MAX_FEATURES = 6


@dataclass(frozen=True)
class PriceSeries:
    symbol: str
    division: str
    source: str
    prices: tuple[float, ...]
    timestamps: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if len(self.prices) < MIN_PRICES:
            raise QuantumError(f"at least {MIN_PRICES} prices are required")
        if any(price <= 0 for price in self.prices):
            raise QuantumError("prices must be positive")
        if self.timestamps and len(self.timestamps) != len(self.prices):
            raise QuantumError("timestamps must align with prices")

    def log_returns(self) -> np.ndarray:
        prices = np.asarray(self.prices, dtype=float)
        return np.diff(np.log(prices))


@dataclass(frozen=True)
class PatternDiscovery:
    kind: str
    symbol: str
    position: int
    score: float
    classical_score: float
    status: ResultStatus
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "symbol": self.symbol,
            "position": self.position,
            "score": self.score,
            "classical_score": self.classical_score,
            "status": self.status.value,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class PatternReport:
    symbol: str
    division: str
    source: str
    windows: int
    features: int
    provider: str
    is_hardware: bool
    spec_hash: str
    rank_agreement: float
    discoveries: tuple[PatternDiscovery, ...]
    notes: str
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "division": self.division,
            "source": self.source,
            "windows": self.windows,
            "features": self.features,
            "provider": self.provider,
            "is_hardware": self.is_hardware,
            "spec_hash": self.spec_hash,
            "rank_agreement": self.rank_agreement,
            "discoveries": [discovery.as_dict() for discovery in self.discoveries],
            "notes": self.notes,
            "generated_at": self.generated_at.isoformat(),
        }


def window_features(prices: tuple[float, ...], window: int, features: int = 4) -> np.ndarray:
    """Volatility, drift, drawdown and skew per rolling window, scaled to [0, 1]."""

    if window < 4:
        raise QuantumError("window must be at least 4 prices")
    if not 1 <= features <= MAX_FEATURES:
        raise QuantumError(f"features must be between 1 and {MAX_FEATURES}")
    values = np.asarray(prices, dtype=float)
    rows: list[list[float]] = []
    for start in range(0, values.size - window + 1):
        segment = values[start : start + window]
        returns = np.diff(np.log(segment))
        drift = float(np.mean(returns))
        volatility = float(np.std(returns))
        running = np.maximum.accumulate(segment)
        drawdown = float(np.max((running - segment) / running))
        centred = returns - drift
        scale = np.std(returns)
        skew = float(np.mean(centred**3) / scale**3) if scale > 0 else 0.0
        rows.append([drift, volatility, drawdown, skew, float(np.ptp(returns)), float(np.mean(segment))])

    matrix = np.asarray(rows, dtype=float)
    selected = matrix[:, :features]
    minimum = selected.min(axis=0)
    maximum = selected.max(axis=0)
    span = np.where(maximum - minimum > 0, maximum - minimum, 1.0)
    return (selected - minimum) / span


def _rank(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values, kind="stable")
    ranks = np.empty_like(order, dtype=float)
    ranks[order] = np.arange(values.size, dtype=float)
    return ranks


def _rank_agreement(first: np.ndarray, second: np.ndarray) -> float:
    if first.size < 2:
        return 1.0
    left = _rank(first)
    right = _rank(second)
    if left.std() == 0 or right.std() == 0:
        return 0.0
    return float(np.corrcoef(left, right)[0, 1])


def classical_similarity(features: np.ndarray, bandwidth: float = 0.35) -> np.ndarray:
    """RBF kernel over the same windows: the classical reference."""

    differences = features[:, None, :] - features[None, :, :]
    squared = np.sum(differences**2, axis=2)
    return np.exp(-squared / (2 * bandwidth**2))


def novelty_scores(similarity: np.ndarray, neighbours: int = 3) -> np.ndarray:
    """1 - mean similarity to the nearest neighbours (self excluded)."""

    scores = np.zeros(similarity.shape[0])
    for index in range(similarity.shape[0]):
        row = np.delete(similarity[index], index)
        if row.size == 0:
            continue
        nearest = np.sort(row)[-min(neighbours, row.size) :]
        scores[index] = 1.0 - float(np.mean(nearest))
    return scores


def transition_scores(similarity: np.ndarray) -> np.ndarray:
    """1 - similarity between consecutive windows."""

    diagonal = np.diag(similarity, k=1)
    return 1.0 - diagonal


def discover_patterns(
    provider: QuantumProvider,
    series: PriceSeries,
    *,
    window: int = 8,
    n_qubits: int = 4,
    top_k: int = 3,
    seed: int = 0,
) -> PatternReport:
    """Quantum kernel novelty and transition detection on a supplied series."""

    features = window_features(series.prices, window=window, features=n_qubits)
    quantum = quantum_kernel_matrix(provider, features, features, n_qubits=n_qubits)
    classical = classical_similarity(features)

    quantum_novelty = novelty_scores(quantum)
    classical_novelty = novelty_scores(classical)
    quantum_transitions = transition_scores(quantum)
    classical_transitions = transition_scores(classical)

    discoveries: list[PatternDiscovery] = []
    order = np.argsort(-quantum_novelty)[:top_k]
    for index in order:
        discoveries.append(
            PatternDiscovery(
                kind="unusual_window",
                symbol=series.symbol,
                position=int(index),
                score=float(quantum_novelty[index]),
                classical_score=float(classical_novelty[index]),
                status=ResultStatus.EXPERIMENTAL,
                detail={"window": window, "qubits": n_qubits},
            )
        )
    transition_order = np.argsort(-quantum_transitions)[:top_k]
    for index in transition_order:
        discoveries.append(
            PatternDiscovery(
                kind="regime_transition",
                symbol=series.symbol,
                position=int(index) + 1,
                score=float(quantum_transitions[index]),
                classical_score=float(classical_transitions[index]),
                status=ResultStatus.EXPERIMENTAL,
                detail={"window": window, "qubits": n_qubits},
            )
        )

    agreement = _rank_agreement(quantum_novelty, classical_novelty)
    spec_hash = f"pattern:{series.symbol}:{window}:{n_qubits}:{len(series.prices)}:{seed}"
    return PatternReport(
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        windows=int(features.shape[0]),
        features=int(features.shape[1]),
        provider=provider.descriptor.provider,
        is_hardware=provider.descriptor.kind.value == "hardware",
        spec_hash=spec_hash,
        rank_agreement=agreement,
        discoveries=tuple(discoveries),
        notes=(
            "Scores are experimental. Quantum and classical kernels rank the same windows; "
            "agreement is reported so superiority is never assumed. A discovery becomes "
            "validated only after the research pipeline re-runs it on a held-out split."
        ),
    )


@dataclass(frozen=True)
class CrossSeriesReport:
    first: str
    second: str
    quantum_alignment: float
    classical_correlation: float
    windows: int
    status: ResultStatus
    provider: str
    is_hardware: bool
    notes: str

    def as_dict(self) -> dict[str, object]:
        return {
            "first": self.first,
            "second": self.second,
            "quantum_alignment": self.quantum_alignment,
            "classical_correlation": self.classical_correlation,
            "windows": self.windows,
            "status": self.status.value,
            "provider": self.provider,
            "is_hardware": self.is_hardware,
            "notes": self.notes,
        }


def compare_series(
    provider: QuantumProvider,
    first: PriceSeries,
    second: PriceSeries,
    *,
    window: int = 8,
    n_qubits: int = 4,
) -> CrossSeriesReport:
    """Nonlinear relationship between two instruments or two timeframes.

    Quantum alignment is the mean fidelity-kernel similarity between the window
    features of the two series. The classical reference is the Pearson
    correlation of the same features, so the two numbers are comparable in
    meaning but not identical in construction.
    """

    first_features = window_features(first.prices, window=window, features=n_qubits)
    second_features = window_features(second.prices, window=window, features=n_qubits)
    count = min(first_features.shape[0], second_features.shape[0])
    if count < 2:
        raise QuantumError("not enough overlapping windows to compare the series")
    kernel = quantum_kernel_matrix(
        provider, first_features[:count], second_features[:count], n_qubits=n_qubits
    )
    alignment = float(np.mean(np.diag(kernel)))
    classical = float(np.corrcoef(first_features[:count].ravel(), second_features[:count].ravel())[0, 1])
    return CrossSeriesReport(
        first=first.symbol,
        second=second.symbol,
        quantum_alignment=alignment,
        classical_correlation=classical,
        windows=count,
        status=ResultStatus.EXPERIMENTAL,
        provider=provider.descriptor.provider,
        is_hardware=provider.descriptor.kind.value == "hardware",
        notes=(
            "Alignment measures kernel similarity of window features, not predictive power. "
            "It is experimental and is never used as a trading signal on its own."
        ),
    )


DERIV_PATTERN_LAB: dict[str, tuple[str, ...]] = {
    "volatility_indices": ("R_10", "R_25", "R_50", "R_75", "R_100"),
    "boom_crash": ("BOOM500", "BOOM1000", "CRASH500", "CRASH1000"),
    "jump_indices": ("JD10", "JD25", "JD50", "JD75", "JD100"),
    "step_indices": ("STPRNG", "STPRNG2", "STPRNG3"),
    "range_break": ("RB100", "RB200"),
}

RESEARCH_LABS: dict[str, str] = {
    "deriv": "Deriv Pattern Lab",
    "forex": "Forex Research Lab",
    "crypto": "Crypto Research Lab",
    "stocks": "Stock Research Lab",
    "commodities": "Commodities Lab",
    "metals": "Metals Research Lab",
    "indices": "Indices Research Lab",
}


def pattern_lab_catalogue() -> list[dict[str, object]]:
    """Declared research scope. Declared is not the same as data-available."""

    return [
        {
            "division": "deriv",
            "lab": RESEARCH_LABS["deriv"],
            "families": {family: list(symbols) for family, symbols in DERIV_PATTERN_LAB.items()},
            "data_available": False,
            "note": (
                "Symbols are the research scope. A run needs a price series fetched by the "
                "Deriv adapter or supplied by the caller; nothing is fabricated."
            ),
        },
        *[
            {
                "division": division,
                "lab": lab,
                "families": {},
                "data_available": False,
                "note": "No market-data adapter is implemented for this division in Phase 3.",
            }
            for division, lab in RESEARCH_LABS.items()
            if division != "deriv"
        ],
    ]


SUPPORTED_KINDS = (ExperimentKind.PATTERN, ExperimentKind.KERNEL)
