"""Deterministic bar replay.

Replay is the cheapest honest way to test a decision path: the same bars, the
same costs, the same seed, the same decisions. Two properties matter and both are
structural rather than asserted:

* **no look-ahead** — at bar ``i`` the strategy receives ``series.slice(0, i+1)``,
  so future bars are not in the object it is given. ``verify_no_lookahead``
  proves this by perturbing future prices and comparing decisions.
* **reproducibility** — every report carries a digest of the decision sequence
  and the dataset content hash, so two runs can be compared exactly.

A replay session can be stopped and resumed from a checkpoint; the checkpoint is
the last completed bar index.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.research.backtest import CostModel
from app.research.series import MIN_BARS, PriceSeries
from app.research.strategies import StrategySpec, positions_for

# The reference replay re-evaluates the strategy over the window ending at each
# bar, so cost grows quadratically: ~160 ms for 500 bars, ~2.5 s for 2000. That
# is acceptable for a research job and too slow to run unbounded.
MAX_REPLAY_BARS = 2000


@dataclass(frozen=True)
class ReplayConfig:
    start_index: int = 0
    checkpoint_every: int = 100
    starting_equity: float = 10_000.0

    def __post_init__(self) -> None:
        if self.start_index < 0:
            raise ValueError("start_index cannot be negative")
        if self.checkpoint_every < 1:
            raise ValueError("checkpoint_every must be positive")
        if self.starting_equity <= 0:
            raise ValueError("starting_equity must be positive")


@dataclass(frozen=True)
class ReplayStep:
    index: int
    timestamp: float | None
    price: float
    position: int
    equity: float

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "price": self.price,
            "position": self.position,
            "equity": self.equity,
        }


@dataclass(frozen=True)
class ReplayReport:
    symbol: str
    division: str
    source: str
    dataset_hash: str | None
    strategy: str
    steps: tuple[ReplayStep, ...]
    checkpoints: tuple[int, ...]
    decision_digest: str
    starting_equity: float
    ending_equity: float
    costs: dict[str, float | bool | None]
    produced_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    @property
    def net_profit(self) -> float:
        return self.ending_equity - self.starting_equity

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "division": self.division,
            "source": self.source,
            "dataset_hash": self.dataset_hash,
            "strategy": self.strategy,
            "bars": len(self.steps),
            "first_index": self.steps[0].index if self.steps else None,
            "last_index": self.steps[-1].index if self.steps else None,
            "decision_digest": self.decision_digest,
            "starting_equity": self.starting_equity,
            "ending_equity": self.ending_equity,
            "net_profit": self.net_profit,
            "costs": self.costs,
            "checkpoints": list(self.checkpoints),
        }


def decision_digest(decisions: tuple[tuple[int, int], ...]) -> str:
    digest = hashlib.sha256()
    for index, position in decisions:
        digest.update(f"{index}:{position};".encode())
    return digest.hexdigest()


class ReplaySession:
    """Step a series bar by bar. The strategy only ever sees the past."""

    def __init__(
        self,
        series: PriceSeries,
        spec: StrategySpec,
        *,
        config: ReplayConfig | None = None,
        costs: CostModel | None = None,
        dataset_hash: str | None = None,
    ) -> None:
        if len(series) > MAX_REPLAY_BARS:
            raise ValueError(
                f"replay supports up to {MAX_REPLAY_BARS} bars, got {len(series)}; "
                "window the dataset or wait for incremental strategy evaluation"
            )
        self._series = series
        self._spec = spec
        self._config = config or ReplayConfig()
        self._costs = costs or CostModel()
        self._dataset_hash = dataset_hash
        self._cursor = self._config.start_index
        self._equity = self._config.starting_equity
        self._position = 0
        self._steps: list[ReplayStep] = []
        self._decisions: list[tuple[int, int]] = []
        self._checkpoints: list[int] = []

    @property
    def cursor(self) -> int:
        return self._cursor

    @property
    def equity(self) -> float:
        return self._equity

    @property
    def position(self) -> int:
        return self._position

    def _decide(self, index: int) -> int:
        if index + 1 < MIN_BARS:
            # Warm-up: a strategy cannot form a view from fewer bars than the
            # series type itself considers valid.
            return 0
        # The slice ends at `index`: the strategy cannot see the next bar.
        window = self._series.slice(0, index + 1)
        return positions_for(self._spec, window)[-1]

    def step(self) -> ReplayStep:
        if self._cursor >= len(self._series.prices):
            raise StopIteration("replay is finished")
        index = self._cursor
        price = self._series.prices[index]
        target = self._decide(index)
        cost_rate = self._costs.total_bps / 10_000.0
        if target != self._position:
            self._equity -= abs(target - self._position) * cost_rate * self._equity
            self._position = target
        if index:
            previous = self._series.prices[index - 1]
            self._equity += self._position * self._equity * (price / previous - 1.0)
        stamp = self._series.timestamps[index] if self._series.timestamps else None
        step = ReplayStep(
            index=index,
            timestamp=stamp,
            price=price,
            position=self._position,
            equity=round(self._equity, 6),
        )
        self._steps.append(step)
        self._decisions.append((index, self._position))
        if (index + 1) % self._config.checkpoint_every == 0:
            self._checkpoints.append(index)
        self._cursor += 1
        return step

    def run(self, *, max_steps: int | None = None) -> ReplayReport:
        remaining = len(self._series.prices) - self._cursor
        limit = remaining if max_steps is None else min(max_steps, remaining)
        for _ in range(limit):
            self.step()
        return self.report()

    def report(self) -> ReplayReport:
        return ReplayReport(
            symbol=self._series.symbol,
            division=self._series.division,
            source=self._series.source,
            dataset_hash=self._dataset_hash,
            strategy=self._spec.key,
            steps=tuple(self._steps),
            checkpoints=tuple(self._checkpoints),
            decision_digest=decision_digest(tuple(self._decisions)),
            starting_equity=self._config.starting_equity,
            ending_equity=round(self._equity, 6),
            costs=self._costs.as_dict(),
        )


def verify_no_lookahead(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    index: int,
    shock: float = 0.5,
) -> bool:
    """Perturb every bar after ``index`` and confirm the decision does not move."""

    if index < 1 or index >= len(series.prices) - 1:
        raise ValueError("index must leave at least one future bar to perturb")
    shocked_prices = list(series.prices)
    for later in range(index + 1, len(shocked_prices)):
        shocked_prices[later] = shocked_prices[later] * (1.0 + shock)
    shocked = PriceSeries(
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        prices=tuple(shocked_prices),
        timestamps=series.timestamps,
    )
    original = positions_for(spec, series.slice(0, index + 1))[-1]
    perturbed = positions_for(spec, shocked.slice(0, index + 1))[-1]
    return original == perturbed
