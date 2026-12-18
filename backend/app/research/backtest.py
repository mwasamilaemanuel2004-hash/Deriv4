"""Institutional backtesting and proof centre.

A backtest is an experiment, not a certificate. ``evaluate`` always runs the
full battery (in-sample, out-of-sample, walk-forward stability, Monte Carlo,
cost stress and parameter sensitivity) and derives a status from the evidence.
``validated`` therefore requires several independent results to agree; a single
profitable backtest can only ever reach ``tested``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from random import Random
from statistics import fmean
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BacktestRecord, StrategyDefinition, StrategyVersion
from app.research.funding import FundingError, FundingSeries, FundingStatus
from app.research.metrics import Trade, compute_metrics
from app.research.series import PriceSeries
from app.research.strategies import StrategySpec, positions_for

ProofStatus = Literal["insufficient_data", "rejected", "tested", "validated"]


@dataclass(frozen=True)
class CostModel:
    """Round-trip and carry costs.

    ``funding_bps`` is ``None`` when funding is *not modelled*, which is not the
    same as zero. A perpetual swap charges funding every interval; a backtest that
    leaves it out is optimistic by exactly that amount, so the distinction is
    carried in the model and printed in every report rather than defaulted to 0.0.
    A positive rate is what a long pays per interval; a short receives it.

    ``funding_series`` is observed history and takes precedence in the sense that the
    two cannot both be set: a constant rate is an assumption, a series is evidence,
    and a result has to say which one produced it. ``funding_bps`` is kept as the
    documented approximation so a series can be compared against it.
    """

    fee_bps: float = 0.0
    spread_bps: float = 1.0
    slippage_bps: float = 0.5
    funding_bps: float | None = None
    funding_interval_hours: float = 8.0
    funding_series: FundingSeries | None = None

    def __post_init__(self) -> None:
        if min(self.fee_bps, self.spread_bps, self.slippage_bps) < 0:
            raise ValueError("costs cannot be negative")
        if self.funding_interval_hours <= 0:
            raise ValueError("funding_interval_hours must be positive")
        if self.funding_series is not None and self.funding_bps is not None:
            raise ValueError("set either an observed funding series or a constant rate, not both")

    @property
    def total_bps(self) -> float:
        return self.fee_bps + self.spread_bps + self.slippage_bps

    @property
    def funding_modelled(self) -> bool:
        return self.funding_bps is not None or self.funding_series is not None

    @property
    def funding_source(self) -> FundingStatus | None:
        if self.funding_series is not None:
            return FundingStatus.OBSERVED_FUNDING
        if self.funding_bps is not None:
            return FundingStatus.CONSTANT_RATE_ASSUMPTION
        return None

    def scaled(self, factor: float) -> "CostModel":
        """Scale the modelled costs for stress testing.

        An observed series is not scaled: doubling real settlements would be a
        fabricated series, not a stress test. The report says so rather than
        quietly returning something that looks stressed.
        """
        return CostModel(
            fee_bps=self.fee_bps * factor,
            spread_bps=self.spread_bps * factor,
            slippage_bps=self.slippage_bps * factor,
            funding_bps=None if self.funding_bps is None else self.funding_bps * factor,
            funding_interval_hours=self.funding_interval_hours,
            funding_series=self.funding_series,
        )

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "fee_bps": self.fee_bps,
            "spread_bps": self.spread_bps,
            "slippage_bps": self.slippage_bps,
            "total_bps": self.total_bps,
            "funding_bps": self.funding_bps,
            "funding_interval_hours": self.funding_interval_hours,
            "funding_modelled": self.funding_modelled,
            "funding_source": None if self.funding_source is None else str(self.funding_source),
            "funding_scaled_with_costs": self.funding_series is None,
        }
        if self.funding_series is not None:
            payload["funding"] = self.funding_series.as_dict()
        return payload


@dataclass(frozen=True)
class BacktestResult:
    spec: StrategySpec
    symbol: str
    division: str
    source: str
    starting_equity: float
    costs: CostModel
    equity: tuple[float, ...]
    positions: tuple[int, ...]
    trades: tuple[Trade, ...]
    metrics: dict[str, float | int | None]
    #: Funding actually charged, positive when it cost the account money.
    funding_cash_flow: float = 0.0
    #: Settlement events the run saw inside its window, charged or not.
    funding_events_seen: int = 0
    #: Events skipped because the position was flat when they settled.
    funding_events_flat: int = 0

    @property
    def net_profit(self) -> float:
        return self.equity[-1] - self.starting_equity


def run_backtest(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    costs: CostModel | None = None,
    starting_equity: float = 10_000.0,
    bars_per_year: float = 252.0,
    ruin_runs: int = 200,
    seed: int = 0,
) -> BacktestResult:
    if starting_equity <= 0:
        raise ValueError("starting equity must be positive")
    cost_model = costs or CostModel()
    cost_rate = cost_model.total_bps / 10_000.0
    prices = series.prices
    stamps = series.timestamps
    positions = positions_for(spec, series)
    funding_rate = None if cost_model.funding_bps is None else cost_model.funding_bps / 10_000.0
    funding_interval = cost_model.funding_interval_hours * 3600.0
    funding_series = cost_model.funding_series
    if funding_series is not None and not stamps:
        raise FundingError(
            "an observed funding series needs timestamped bars; without them no settlement "
            "can be placed inside the holding interval"
        )
    funding_cash_flow = 0.0
    funding_events_seen = 0
    funding_events_flat = 0

    equity: list[float] = [starting_equity]
    trades: list[Trade] = []
    previous_position = 0
    open_entry: tuple[int, float, float] | None = None  # index, price, equity before costs

    for index in range(1, len(prices)):
        position = positions[index]
        running = equity[-1]
        if position != previous_position:
            cost = abs(position - previous_position) * cost_rate * running
            if previous_position == 0:
                open_entry = (index, prices[index], running)
                running -= cost
            elif position == 0:
                running -= cost
                if open_entry is not None:
                    trades.append(
                        Trade(
                            entry_index=open_entry[0],
                            exit_index=index,
                            entry_price=open_entry[1],
                            exit_price=prices[index],
                            direction=previous_position,
                            pnl=running - open_entry[2],
                        )
                    )
                open_entry = None
            else:
                half = cost / 2.0
                running -= half
                if open_entry is not None:
                    trades.append(
                        Trade(
                            entry_index=open_entry[0],
                            exit_index=index,
                            entry_price=open_entry[1],
                            exit_price=prices[index],
                            direction=previous_position,
                            pnl=running - open_entry[2],
                        )
                    )
                open_entry = (index, prices[index], running)
                running -= half
        # Funding belongs to the position held *through* the bar, which is the one
        # that was open before this bar's decision executes at its close. Charging the
        # new position would bill an interval it did not hold.
        if funding_rate is not None and previous_position != 0 and stamps:
            elapsed = stamps[index] - stamps[index - 1]
            if elapsed > 0:
                charged = previous_position * funding_rate * (elapsed / funding_interval) * running
                running -= charged
                funding_cash_flow += charged
        if funding_series is not None and stamps:
            for event in funding_series.events_between(stamps[index - 1], stamps[index]):
                funding_events_seen += 1
                if previous_position == 0:
                    funding_events_flat += 1
                    continue
                charged = previous_position * event.rate * running
                running -= charged
                funding_cash_flow += charged
        equity.append(running * (1.0 + position * (prices[index] / prices[index - 1] - 1.0)))
        previous_position = position

    if open_entry is not None and positions[-1] != 0 and len(prices) - 1 > open_entry[0]:
        trades.append(
            Trade(
                entry_index=open_entry[0],
                exit_index=len(prices) - 1,
                entry_price=open_entry[1],
                exit_price=prices[-1],
                direction=positions[-1],
                pnl=equity[-1] - open_entry[2],
            )
        )

    metrics = compute_metrics(
        tuple(trades),
        tuple(equity),
        positions,
        starting_equity=starting_equity,
        bars_per_year=bars_per_year,
        ruin_runs=ruin_runs,
        seed=seed,
    )
    return BacktestResult(
        spec=spec,
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        starting_equity=starting_equity,
        costs=cost_model,
        equity=tuple(equity),
        positions=positions,
        trades=tuple(trades),
        metrics=metrics.as_dict(),
        funding_cash_flow=funding_cash_flow,
        funding_events_seen=funding_events_seen,
        funding_events_flat=funding_events_flat,
    )


@dataclass(frozen=True)
class ValidationPolicy:
    train_fraction: float = 0.6
    walk_forward_windows: int = 4
    monte_carlo_runs: int = 200
    ruin_threshold_pct: float = 50.0
    min_trades: int = 12
    cost_stress_multiplier: float = 2.0
    min_oos_profit_factor: float = 1.05
    min_positive_window_fraction: float = 0.6
    max_ruin_probability: float = 0.1
    min_consistency: float = 0.5

    def __post_init__(self) -> None:
        if not 0.3 <= self.train_fraction <= 0.8:
            raise ValueError("train_fraction must be between 0.3 and 0.8")
        if self.walk_forward_windows < 2:
            raise ValueError("at least two walk-forward windows are required")
        if self.cost_stress_multiplier <= 1.0:
            raise ValueError("cost stress must increase costs")


@dataclass(frozen=True)
class WindowResult:
    index: int
    bars: int
    net_profit: float
    profit_factor: float | None
    max_drawdown_pct: float
    trades: int


@dataclass(frozen=True)
class ProofReport:
    spec: StrategySpec
    symbol: str
    division: str
    source: str
    sample_size: int
    in_sample: dict[str, float | int | None]
    out_of_sample: dict[str, float | int | None]
    walk_forward: tuple[WindowResult, ...]
    monte_carlo: dict[str, float | int | None]
    stress: dict[str, dict[str, float | int | None]]
    sensitivity: dict[str, dict[str, float | int | None]]
    status: ProofStatus
    reasons: tuple[str, ...] = field(default_factory=tuple)
    bars_per_year: float = 252.0
    costs: dict[str, object] = field(default_factory=dict)
    #: What produced the carry charge, and how much of the window it covers.
    funding: dict[str, object] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return self.spec.fingerprint()

    def as_dict(self) -> dict[str, object]:
        return {
            "spec": {
                "key": self.spec.key,
                "family": self.spec.family,
                "params": dict(sorted(self.spec.params.items())),
                "fingerprint": self.fingerprint,
            },
            "symbol": self.symbol,
            "division": self.division,
            "source": self.source,
            "sample_size": self.sample_size,
            "status": self.status,
            "costs": self.costs,
            "funding": self.funding,
            "in_sample": self.in_sample,
            "out_of_sample": self.out_of_sample,
            "walk_forward": [
                {
                    "index": window.index,
                    "bars": window.bars,
                    "net_profit": round(window.net_profit, 6),
                    "profit_factor": window.profit_factor,
                    "max_drawdown_pct": round(window.max_drawdown_pct, 6),
                    "trades": window.trades,
                }
                for window in self.walk_forward
            ],
            "monte_carlo": self.monte_carlo,
            "stress": self.stress,
            "sensitivity": self.sensitivity,
            "reasons": list(self.reasons),
            "bars_per_year": self.bars_per_year,
            "note": (
                "Status is derived from every check below. A single profitable backtest "
                "can reach 'tested', never 'validated'. Monte Carlo resamples the "
                "observed trades, which is an assumption, not a prediction."
            ),
        }


def evaluate(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    costs: CostModel | None = None,
    policy: ValidationPolicy | None = None,
    starting_equity: float = 10_000.0,
    seed: int = 0,
    bars_per_year: float = 252.0,
) -> ProofReport:
    rules = policy or ValidationPolicy()
    cost_model = costs or CostModel()
    try:
        train, test = series.split(rules.train_fraction)
    except ValueError as error:
        return ProofReport(
            spec=spec,
            symbol=series.symbol,
            division=series.division,
            source=series.source,
            sample_size=len(series),
            in_sample={},
            out_of_sample={},
            walk_forward=(),
            monte_carlo={},
            stress={},
            sensitivity={},
            status="insufficient_data",
            reasons=(str(error),),
            bars_per_year=bars_per_year,
            costs=cost_model.as_dict(),
            funding=_funding_report(cost_model, None, None),
        )

    in_sample = run_backtest(
        train,
        spec,
        costs=cost_model,
        starting_equity=starting_equity,
        bars_per_year=bars_per_year,
        seed=seed,
    )
    out_sample = run_backtest(
        test,
        spec,
        costs=cost_model,
        starting_equity=starting_equity,
        bars_per_year=bars_per_year,
        seed=seed,
    )

    windows = _walk_forward(test, spec, cost_model, rules, starting_equity, seed, bars_per_year)
    positive_windows = sum(1 for window in windows if window.net_profit > 0)
    positive_fraction = positive_windows / len(windows) if windows else 0.0

    monte_carlo = _monte_carlo(
        tuple(trade.pnl for trade in out_sample.trades),
        starting_equity=starting_equity,
        policy=rules,
        seed=seed,
    )
    stress = {
        f"costs_x{factor:g}": run_backtest(
            test,
            spec,
            costs=cost_model.scaled(factor),
            starting_equity=starting_equity,
            bars_per_year=bars_per_year,
            seed=seed,
        ).metrics
        for factor in (1.0, rules.cost_stress_multiplier)
    }
    sensitivity = _sensitivity(test, spec, cost_model, starting_equity, seed, bars_per_year)

    reasons: list[str] = []
    oos_trades = int(out_sample.metrics["total_trades"] or 0)
    oos_profit_factor = out_sample.metrics["profit_factor"]
    oos_net = float(out_sample.metrics["net_profit"] or 0.0)
    oos_consistency = out_sample.metrics["consistency"]
    ruin = monte_carlo.get("ruin_probability")

    if oos_trades < rules.min_trades:
        reasons.append(f"out-of-sample trades {oos_trades} < required {rules.min_trades}")
    if oos_net <= 0:
        reasons.append(f"out-of-sample net profit {oos_net:.4f} is not positive")
    if oos_profit_factor is None or oos_profit_factor < rules.min_oos_profit_factor:
        reasons.append(f"out-of-sample profit factor {oos_profit_factor} < {rules.min_oos_profit_factor}")
    if positive_fraction < rules.min_positive_window_fraction:
        reasons.append(f"only {positive_fraction:.0%} of walk-forward windows are positive")
    if ruin is None or ruin > rules.max_ruin_probability:
        reasons.append(f"Monte Carlo ruin probability {ruin} > {rules.max_ruin_probability}")
    stressed_net = float(stress[f"costs_x{rules.cost_stress_multiplier:g}"]["net_profit"] or 0.0)
    if stressed_net <= 0:
        reasons.append(f"strategy loses money at {rules.cost_stress_multiplier:g}x costs")
    if oos_consistency is None or oos_consistency < rules.min_consistency:
        reasons.append(f"out-of-sample consistency {oos_consistency} < {rules.min_consistency}")

    funding = _funding_report(cost_model, series, out_sample)
    if funding["status"] in (FundingStatus.FUNDING_DATA_INCOMPLETE, FundingStatus.FUNDING_DATA_MISSING):
        reasons.append(
            f"funding coverage is {funding['status']}: this is not a fully validated perpetual backtest"
        )

    if oos_trades < rules.min_trades:
        status: ProofStatus = "insufficient_data"
    elif oos_net <= 0 or (ruin is not None and ruin > 2 * rules.max_ruin_probability):
        status = "rejected"
    elif reasons:
        status = "tested"
    else:
        status = "validated"

    return ProofReport(
        spec=spec,
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        sample_size=len(series),
        in_sample=in_sample.metrics,
        out_of_sample=out_sample.metrics,
        walk_forward=windows,
        monte_carlo=monte_carlo,
        stress=stress,
        sensitivity=sensitivity,
        status=status,
        reasons=tuple(reasons),
        bars_per_year=bars_per_year,
        costs=cost_model.as_dict(),
        funding=funding,
    )


def _funding_report(
    cost_model: CostModel,
    series: PriceSeries | None,
    result: BacktestResult | None,
) -> dict[str, object]:
    """Carry evidence for the report, never a guess dressed as one."""
    block: dict[str, object] = {
        "source": None if cost_model.funding_source is None else str(cost_model.funding_source),
        "status": str(FundingStatus.FUNDING_DATA_MISSING),
        "cash_flow": 0.0 if result is None else result.funding_cash_flow,
        "events_seen": 0 if result is None else result.funding_events_seen,
        "events_flat": 0 if result is None else result.funding_events_flat,
        "cash_flow_scope": "out_of_sample",
        "assumptions": [],
    }
    assumptions = block["assumptions"]
    assert isinstance(assumptions, list)

    if cost_model.funding_source is None:
        block["status"] = None
        assumptions.append(
            "funding is not modelled, so this result is optimistic for any perpetual "
            "instrument by exactly the carry it never charged"
        )
        return block

    if cost_model.funding_series is None:
        block["status"] = str(FundingStatus.CONSTANT_RATE_ASSUMPTION)
        assumptions.append(
            f"a constant {cost_model.funding_bps} bps per {cost_model.funding_interval_hours:g}h is "
            "assumed; it is not observed history"
        )
        return block

    observed = cost_model.funding_series
    block.update(observed.as_dict())
    if series is None or not series.timestamps:
        block["status"] = str(FundingStatus.FUNDING_DATA_INCOMPLETE)
        assumptions.append("the window carries no timestamps, so coverage cannot be established")
        return block
    start, end = series.timestamps[0], series.timestamps[-1]
    block["status"] = str(observed.status(start, end))
    block["missing_events"] = observed.missing_events(start, end)
    block["window"] = {"start": start, "end": end}
    if block["status"] != str(FundingStatus.FUNDING_VALIDATED):
        assumptions.append(
            f"{block['missing_events']} settlements implied by the documented schedule are "
            "absent from the window; the charge is therefore a lower bound"
        )
    return block


def compare_funding(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    observed: FundingSeries,
    constant_bps: float,
    interval_hours: float = 8.0,
    starting_equity: float = 10_000.0,
    seed: int = 0,
) -> dict[str, object]:
    """Run the same strategy under observed funding and under the constant assumption."""
    if not series.timestamps:
        raise FundingError("comparison needs timestamped bars")
    observed_run = run_backtest(
        series,
        spec,
        costs=CostModel(funding_series=observed),
        starting_equity=starting_equity,
        seed=seed,
    )
    assumed_run = run_backtest(
        series,
        spec,
        costs=CostModel(funding_bps=constant_bps, funding_interval_hours=interval_hours),
        starting_equity=starting_equity,
        seed=seed,
    )

    def _drawdown(result: BacktestResult) -> float | None:
        value = result.metrics.get("max_drawdown_pct")
        return None if value is None else float(value)

    return {
        "observed": {
            "cash_flow": observed_run.funding_cash_flow,
            "net_profit": observed_run.net_profit,
            "max_drawdown_pct": _drawdown(observed_run),
            "status": str(observed.status(series.timestamps[0], series.timestamps[-1])),
        },
        "constant": {
            "rate_bps": constant_bps,
            "interval_hours": interval_hours,
            "cash_flow": assumed_run.funding_cash_flow,
            "net_profit": assumed_run.net_profit,
            "max_drawdown_pct": _drawdown(assumed_run),
            "status": str(FundingStatus.CONSTANT_RATE_ASSUMPTION),
        },
        "difference": {
            "cash_flow": observed_run.funding_cash_flow - assumed_run.funding_cash_flow,
            "net_profit": observed_run.net_profit - assumed_run.net_profit,
        },
        "dataset_version": observed.dataset_version,
    }


def _walk_forward(
    series: PriceSeries,
    spec: StrategySpec,
    costs: CostModel,
    policy: ValidationPolicy,
    starting_equity: float,
    seed: int,
    bars_per_year: float = 252.0,
) -> tuple[WindowResult, ...]:
    size = len(series) // policy.walk_forward_windows
    if size < 8:
        return ()
    windows = []
    for index in range(policy.walk_forward_windows):
        start = index * size
        stop = len(series) if index == policy.walk_forward_windows - 1 else start + size
        window = series.slice(start, stop)
        result = run_backtest(
            window,
            spec,
            costs=costs,
            starting_equity=starting_equity,
            bars_per_year=bars_per_year,
            seed=seed,
        )
        windows.append(
            WindowResult(
                index=index,
                bars=len(window),
                net_profit=float(result.metrics["net_profit"] or 0.0),
                profit_factor=result.metrics["profit_factor"],
                max_drawdown_pct=float(result.metrics["max_drawdown_pct"] or 0.0),
                trades=int(result.metrics["total_trades"] or 0),
            )
        )
    return tuple(windows)


def _monte_carlo(
    pnls: tuple[float, ...],
    *,
    starting_equity: float,
    policy: ValidationPolicy,
    seed: int,
) -> dict[str, float | int | None]:
    if not pnls:
        return {"runs": 0, "ruin_probability": None, "p05": None, "p50": None, "p95": None}
    rng = Random(seed)
    floor = starting_equity * (1.0 - policy.ruin_threshold_pct / 100.0)
    finals: list[float] = []
    ruined = 0
    for _ in range(policy.monte_carlo_runs):
        equity = starting_equity
        hit = False
        for _ in range(len(pnls)):
            equity += pnls[rng.randrange(len(pnls))]
            if equity <= floor:
                hit = True
                break
        if hit:
            ruined += 1
        finals.append(equity)
    finals.sort()
    return {
        "runs": policy.monte_carlo_runs,
        "ruin_probability": ruined / policy.monte_carlo_runs,
        "p05": round(_percentile(finals, 0.05), 6),
        "p50": round(_percentile(finals, 0.50), 6),
        "p95": round(_percentile(finals, 0.95), 6),
        "mean": round(fmean(finals), 6),
    }


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    position = min(len(sorted_values) - 1, max(0, int(round(fraction * (len(sorted_values) - 1)))))
    return sorted_values[position]


def _sensitivity(
    series: PriceSeries,
    spec: StrategySpec,
    costs: CostModel,
    starting_equity: float,
    seed: int,
    bars_per_year: float = 252.0,
) -> dict[str, dict[str, float | int | None]]:
    results: dict[str, dict[str, float | int | None]] = {}
    for name, value in spec.resolved().items():
        for factor in (0.75, 1.25):
            variant = round(value * factor, 6)
            if name in {"fast", "slow", "lookback", "exit_lookback"}:
                variant = max(1.0, float(int(round(variant))))
            if name == "fast" and variant >= spec.resolved()["slow"]:
                continue
            params = dict(spec.resolved())
            params[name] = variant
            try:
                variant_spec = StrategySpec(
                    key=spec.key,
                    family=spec.family,
                    params=params,
                    allow_short=spec.allow_short,
                )
                result = run_backtest(
                    series,
                    variant_spec,
                    costs=costs,
                    starting_equity=starting_equity,
                    bars_per_year=bars_per_year,
                    seed=seed,
                )
            except ValueError:
                continue
            results[f"{name}@{variant:g}"] = {
                "net_profit": result.metrics["net_profit"],
                "profit_factor": result.metrics["profit_factor"],
            }
    return results


def persist_report(
    session: Session,
    report: ProofReport,
    *,
    created_by: int | None = None,
    timeframe: str = "1h",
    provenance: dict[str, object] | None = None,
    extras: Mapping[str, object] | None = None,
) -> BacktestRecord:
    """Store a report as a record.

    ``provenance`` and ``extras`` are supplied by the caller: this module does not
    know which engine version stamped the report or which additional measurements
    (a benchmark, for example) belong beside it.
    """
    key = f"{report.division}:{report.spec.key}"
    strategy = session.scalar(select(StrategyDefinition).where(StrategyDefinition.key == key))
    if strategy is None:
        strategy = StrategyDefinition(
            key=key,
            division=report.division,
            name=report.spec.key,
            description=f"{report.spec.family} reference strategy",
            status="research",
            created_by=created_by,
        )
        session.add(strategy)
        session.flush()
    version = session.scalar(
        select(StrategyVersion).where(
            StrategyVersion.strategy_id == strategy.id,
            StrategyVersion.version == 1,
        )
    )
    if version is None:
        version = StrategyVersion(
            strategy_id=strategy.id,
            version=1,
            parameters=dict(report.spec.resolved()),
            status="research",
        )
        session.add(version)
        session.flush()
    metrics = report.as_dict()
    if extras:
        metrics.update({key: value for key, value in extras.items() if key not in metrics})
    record = BacktestRecord(
        strategy_version_id=version.id,
        symbol=report.symbol,
        timeframe=timeframe,
        status=report.status,
        metrics=metrics,
        provenance=provenance,
        finished_at=datetime.now(UTC),
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return record
