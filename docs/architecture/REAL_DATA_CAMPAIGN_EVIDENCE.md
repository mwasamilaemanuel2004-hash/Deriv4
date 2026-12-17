# First real-data campaign: evidence

This is the record of the first time this deployment ingested genuine licensed
market data and ran the existing engine over it. It exists because two previous
stages reported the same blocker: a registered source, no ingestion, no campaign.

Date: 2026-12-17. Branch `phase4-master-reconciliation`, base `213a8ac`.
Database: SQLite research store at `/tmp/real-fx.db` (schema 0020).

## 1. The data

Source: `hf_yllvar_fx` — Yllvar, HistData-derived, CC-BY-4.0, status `VERIFIED`,
registered in `app/data/sources.py` before this work.

| File | Rows in file | Rows ingested | SHA-256 (ingested file) |
|---|---|---|---|
| EURUSD_D1.parquet | 5,018 | 5,000 | `8c856b9c560f35da26a747af80d7fe86d71fb3b2e1276862d9710cd97ed6b23b` |
| GBPUSD_D1.parquet | 5,017 | 5,000 | `c78a0262f176a653fa18bd83db86b585f63669ae3a1a4e8ff3216598ab66516e` |
| USDJPY_D1.parquet | 5,019 | 5,000 | `8c77e25d8ff849d2…` |

Derivation: the relational research store refuses a version above 5,000 bars
(`MAX_STORED_BARS`), so the most recent 5,000 rows were written to a derived file
beside the raw one. The raw file was not modified, and the derivation
(`derived_from`, `derived_from_sha256`, `rows_in_source`, `rows_kept`, rule) is
stored in the version's `lineage.request`. This is a truncation, not a repair: no
candle was filled, adjusted or dropped from the middle.

Coverage: 2010-06-02 → 2026-05-28 (D1). Every version stored with status
`verified`.

Quality, from the loader (EURUSD D1, 5,000 bars): 0 duplicate timestamps, 0
out-of-order rows, 0 gaps inside a session, weekend and holiday closures declared
and excluded, volume is a **tick count** and is labelled `volume_kind:
tick_count` so it can never be read as traded volume.

## 2. The campaign

Planned by `app/backtesting/campaign.plan` over the stored versions: **12 runnable
cells** (3 symbols × 4 catalogue strategies), **0 skipped**. Dispatched with
`scripts/run_campaign.py --seed 0`.

| Record | Symbol | Strategy | Engine status | vs buy-and-hold |
|---|---|---|---|---|
| 1 | EURUSD | trend.sma_cross | tested | UNDERPERFORMED |
| 2 | EURUSD | momentum.lookback | rejected | UNDERPERFORMED |
| 3 | EURUSD | mean_reversion.zscore | rejected | **OUTPERFORMED** |
| 4 | EURUSD | breakout.channel | rejected | UNDERPERFORMED |
| 5 | GBPUSD | trend.sma_cross | rejected | UNDERPERFORMED |
| 6 | GBPUSD | momentum.lookback | rejected | UNDERPERFORMED |
| 7 | GBPUSD | mean_reversion.zscore | tested | **OUTPERFORMED** |
| 8 | GBPUSD | breakout.channel | rejected | UNDERPERFORMED |
| 9 | USDJPY | trend.sma_cross | tested | UNDERPERFORMED |
| 10 | USDJPY | momentum.lookback | tested | UNDERPERFORMED |
| 11 | USDJPY | mean_reversion.zscore | rejected | UNDERPERFORMED |
| 12 | USDJPY | breakout.channel | tested | UNDERPERFORMED |

12 stored, 0 failed, 0 skipped.

Read the table the way the engine intends: `tested` means the report survived the
validation ladder (in-sample, out-of-sample, walk-forward, Monte Carlo, cost
stress, sensitivity). It does **not** mean profitable, and 11 of 12 strategies
underperformed simply holding the pair. The two that beat buy-and-hold were
rejected on other criteria. No strategy is approved for anything by this campaign.

## 3. Reproducibility

`scripts/run_campaign.py --reproduce <record>` re-evaluates the stored cell from
the stored dataset version with the recorded seed and compares status and
out-of-sample trade count.

| Record | Stored → replay status | Stored → replay trades | Reproduced |
|---|---|---|---|
| 1 | tested → tested | 91 → 91 | yes |
| 5 | rejected → rejected | 90 → 90 | yes |
| 9 | tested → tested | 90 → 90 | yes |
| 12 | tested → tested | 117 → 117 | yes |

## 4. What this proves, and what it does not

**Proven:**

- the deployment can fetch a licensed dataset, validate it, and store an immutable
  version with its content hash and provenance;
- the existing engine processes 5,000-bar genuine series through the full
  validation ladder and stores a record per cell;
- a stored record reproduces exactly from the stored version and seed;
- the coverage matrix moved forex from `DATA_AVAILABLE_UNTESTED` to `TESTED`
  (`TESTED 1, DATA_AVAILABLE_UNTESTED 2, DATA_REQUIRED 4`).

**Not proven, and not claimed:**

- that any strategy is profitable. Most lost money and lost to buy-and-hold.
- that the strategy is validated on other instruments, timeframes or costs. This
  is D1, three pairs, 2.5 bps spread and 1.0 bps slippage;
- that H4/M1 history works end to end. Those files are 25,851 bars and the
  relational store refuses them; a time-series store is the prerequisite, and it
  is recorded as such in the gap register;
- anything about crypto, stocks, commodities, metals, indices or Weltrade. None of
  them has an ingested dataset in this deployment.

## 5. How to repeat it

```bash
cd backend
export DATABASE_URL=... JWT_SECRET=... TOKEN_ENCRYPTION_KEY=...
python -c "from app.migrations import run_migrations; run_migrations()"
curl -sL -o /tmp/fx/EURUSD_D1.parquet \
  https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/EURUSD/EURUSD_D1.parquet
PYTHONPATH=. python scripts/ingest_parquet.py /tmp/fx/EURUSD_D1.parquet \
  --source hf_yllvar_fx --symbol EURUSD --division forex --timeframe D1 \
  --interval 86400 --holidays --tail-bars 5000
PYTHONPATH=. python scripts/run_campaign.py --plan-only
PYTHONPATH=. python scripts/run_campaign.py --seed 0
PYTHONPATH=. python scripts/run_campaign.py --reproduce 1
```

## 6. Defect found and fixed

The first ingestion failed with `Object of type datetime is not JSON
serializable`: the dataset payload stored provider timestamps verbatim, and this
provider's time column is a timezone-aware datetime. `_payload` now renders a
datetime as ISO-8601 instead of dropping it, with a regression test in
`tests/test_parquet_source.py`. Nothing was previously stored with a datetime
payload, so no existing record changes.
