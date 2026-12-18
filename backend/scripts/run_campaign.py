"""Plan and run a backtest campaign over the datasets this deployment holds.

This is a thin command line over ``app.backtesting.campaign``: it does not plan,
evaluate or store anything of its own. It prints the plan first, so a campaign is
seen before it is dispatched, and it re-runs one stored cell to prove the record
reproduces.

    ../.venv/bin/python scripts/run_campaign.py --plan-only
    ../.venv/bin/python scripts/run_campaign.py --limit 6 --seed 0
    ../.venv/bin/python scripts/run_campaign.py --reproduce 1
"""

from __future__ import annotations

import argparse
import json

from sqlalchemy import select

from app.backtesting import campaign
from app.database import SessionLocal
from app.models import BacktestRecord, StrategyDefinition, StrategyVersion


def show_plan(campaign_plan: campaign.CampaignPlan) -> None:
    print(
        json.dumps(
            {
                "runnable_cells": len(campaign_plan.cells),
                "skipped": [item.as_dict() for item in campaign_plan.skipped],
                "cells": [
                    {
                        "division": cell.division,
                        "symbol": cell.symbol,
                        "timeframe": cell.timeframe,
                        "strategy": cell.strategy_key,
                        "bars": cell.bars,
                        "content_hash": cell.content_hash,
                    }
                    for cell in campaign_plan.cells
                ],
            },
            indent=2,
        )
    )


def reproduce(session, record_id: int) -> dict[str, object]:
    """Re-run the stored cell and compare it with what was stored."""

    row = session.get(BacktestRecord, record_id)
    if row is None:
        return {"record_id": record_id, "error": "no such record"}
    strategy = session.execute(
        select(StrategyDefinition)
        .join(StrategyVersion, StrategyVersion.strategy_id == StrategyDefinition.id)
        .where(StrategyVersion.id == row.strategy_version_id)
    ).scalar_one_or_none()
    if strategy is None:
        return {"record_id": record_id, "error": "the strategy behind the record is gone"}
    spec = next((item for item in campaign.catalogue() if item.key == strategy.name), None)
    if spec is None:
        return {"record_id": record_id, "error": "the strategy key is no longer in the catalogue"}
    version = campaign.datasets.latest_version(session, strategy.division, row.symbol, row.timeframe)
    if version is None:
        return {"record_id": record_id, "error": "the dataset version is gone"}
    from app.research.backtest import evaluate

    provenance = row.provenance or {}
    replay = evaluate(
        campaign.datasets.version_series(version),
        spec,
        starting_equity=float(provenance.get("starting_equity") or 10_000.0),
        seed=int(provenance.get("seed") or 0),
    )
    stored = row.metrics or {}
    same_status = str(replay.status) == str(stored.get("status"))
    replay_trades = (replay.out_of_sample or {}).get("total_trades")
    same_trades = replay_trades == stored.get("out_of_sample", {}).get("total_trades")
    return {
        "record_id": record_id,
        "strategy": strategy.name,
        "division": strategy.division,
        "symbol": row.symbol,
        "timeframe": row.timeframe,
        "dataset_content_hash": provenance.get("series_hash") or provenance.get("content_hash"),
        "stored_status": stored.get("status"),
        "replay_status": str(replay.status),
        "stored_trades": stored.get("out_of_sample", {}).get("total_trades"),
        "replay_trades": replay_trades,
        "reproduced": bool(same_status and same_trades),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--divisions", nargs="*", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--reproduce", type=int, default=None, metavar="RECORD_ID")
    args = parser.parse_args()

    with SessionLocal() as session:
        if args.reproduce is not None:
            print(json.dumps(reproduce(session, args.reproduce), indent=2))
            return 0
        planned = campaign.plan(session, divisions=args.divisions)
        show_plan(planned)
        if args.plan_only or not planned.cells:
            return 0
        result = campaign.run(session, planned, seed=args.seed, limit=args.limit)
        print(json.dumps(result.as_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
