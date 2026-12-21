# Real-data study: what two markets said

This is the record of running the platform's study harness over **real, licensed market
data** — not synthetic ticks, not a fixture — and reporting what it found, including
where it found nothing.

Harness: `app/research/study.py` (`run_study` for an archive file, `run_study_on_series`
for a live provider series). Archive fetch: `app/data/archive.py`. Claims:
`app/research/claims.py`. Tests: `tests/test_study.py`, `tests/test_archive.py`,
`tests/test_claims.py`.

Date: 2026-12-21.

## 1. The data

| Study | Source | Licence | Bars | Span |
|---|---|---|---|---|
| FX | `hf_yllvar_fx` — Yllvar, HistData-derived, Hugging Face | CC-BY-4.0 | 100,008 | 2010-05-14 → 2026-05-28 (H1) |
| Crypto | Coinbase Exchange public candles, `BTC-USD`, 1h | public market data, no key | 8,760 | 2025-12-21 → 2026-12-21 |

Both runs recorded provenance in the report: source id, provider, licence, licence URL,
the exact URL fetched, the file's SHA-256 and its size. A study result without that
lineage would not be comparable to anything.

**Not used, and why:**

| Candidate | Status | Reason |
|---|---|---|
| Binance-derived HF parquet (`3ltrashpanda/crypto-market-datasets`) | **UNAVAILABLE** | the file is a Git LFS pointer; the LFS endpoint answered `403 AccessDenied` |
| Deriv synthetic history | **DATA_REQUIRED** | the registry refuses research use until verified history is captured; the live adapter needs a token and an account |
| welltrader.com | **UNAVAILABLE** | DNS resolves (208.91.197.27) but HTTPS did not answer within 20 s, and no API is documented anywhere in the repository |
| TikTok / social video claims | **out of scope** | no lawful ingestion path; claims enter by transcription only (see `TAUGHT_SKILLS.md`) |

## 2. The three questions, and the answers

### 2.1 Do taught strategies have out-of-sample skill?

Costs: FX 0 fee + 1.0 bps spread + 0.5 bps slippage; crypto 5 bps fee + 1.0 bps spread +
2.0 bps slippage. Split: in-sample → out-of-sample → 4 walk-forward windows → Monte
Carlo ruin estimate.

| Market | Strategy | Verdict | OOS net | Profit factor | Sharpe | Trades | WF windows | Risk of ruin |
|---|---|---|---|---|---|---|---|---|
| EURUSD H1 | trend 8/24 | rejected | −5,527.52 | 0.758 | −1.54 | 1,956 | 0/4 | 0.715 |
| EURUSD H1 | momentum 12 | rejected | −8,706.44 | 0.612 | −3.97 | 5,569 | 0/4 | 1.000 |
| EURUSD H1 | mean reversion 20 | rejected | −3,892.90 | 0.818 | −1.18 | 2,491 | 1/4 | 0.250 |
| EURUSD H1 | breakout 20 | rejected | −6,868.87 | 0.623 | −2.97 | 2,543 | 0/4 | 1.000 |
| BTC-USD 1h | trend 8/24 | **tested** | +981.19 | 1.088 | 0.72 | 170 | 2/4 | — |
| BTC-USD 1h | momentum 12 | rejected | −3,517.75 | 0.780 | −1.89 | 516 | 0/4 | — |
| BTC-USD 1h | mean reversion 20 | rejected | −5,285.47 | 0.469 | −4.12 | 201 | 0/4 | — |
| BTC-USD 1h | breakout 20 | rejected | −2,052.12 | 0.823 | −1.24 | 221 | 0/4 | — |

Seven of eight cells were rejected. One cell (`tested`, not `validated`) made +9.8% on
a 10,000 unit stake over one year, with 2 of 4 walk-forward windows positive — which is
exactly the profile of a result that is not yet evidence. The platform says so, and the
taught-claim pipeline refuses to activate it.

**Read this the way the engine means it.** `rejected` is not a bug report; it is the
engine doing its job on rules that are widely taught and do not survive costs. The
previous campaign (`docs/architecture/REAL_DATA_CAMPAIGN_EVIDENCE.md`) reached the same
conclusion on daily bars across three FX pairs.

### 2.2 Does the data track carry information?

A logistic model over the platform's own features, fit on the training split, evaluated
on a chronological test split with an embargo:

| Market | Test accuracy | Base rate | Test log loss | ln 2 | Margin | Informative? |
|---|---|---|---|---|---|---|
| EURUSD H1 | 0.5176 | 0.4975 | 0.6927 | 0.6931 | +0.0004 | yes, barely |
| BTC-USD 1h | 0.5066 | 0.4699 | 0.6936 | 0.6931 | −0.0004 | **no** |

The crypto row is the reason the harness now reports a log-loss margin as well as
accuracy. The model "beat the base rate" by 3.7 points and was still worse than
predicting the base rate, because it was confidently wrong. Accuracy alone would have
called that informative.

### 2.3 How does capital size change the answer?

The study reports a capital curve from the smallest ticket to a million:

| Capital | FX return | Executable at min 1,000 | Crypto return | Executable at min 10 |
|---|---|---|---|---|
| 10 | −87.25% | no | +3.68% | yes |
| 50 | −87.25% | no | +3.68% | yes |
| 100 | −87.25% | no | +3.68% | yes |
| 1,000 | −87.25% | yes | +3.68% | yes |
| 10,000 | −87.25% | yes | +3.68% | yes |
| 100,000 | −87.25% | yes | +3.68% | yes |
| 1,000,000 | −87.25% | yes | +3.68% | yes |

The percentage is identical at every size **by construction**, because the cost model is
proportional. The report says so in its own note rather than implying a size advantage.
The only size-dependent fact it will state is whether the smallest ticket clears the
venue minimum — which is a real constraint on a 10-unit account trading a 1,000-unit
minimum contract.

Market impact at large size is **not modelled**, because these bars carry no traded
volume to size it. That is stated in the report, in the capability registry's
`limitations`, and here.

## 3. Data quality, as measured

EURUSD H1, 100,008 bars:

| Check | Result |
|---|---|
| duplicate timestamps | 0 |
| out-of-order rows | 0 |
| session closures (weekends and holidays) | 852, classified as expected |
| gaps inside a session | **2** |
| zero-volume rows | 0 |
| volume kind | `tick_count` (never presented as traded volume) |
| loader verdict | `passed: false`, because of the 2 intra-session gaps |

Before holiday classification was added, the same file reported **17** gaps. Adding
`fixed_holidays(2010–2026, Jan 1/2, Dec 25/26)` moved 15 of them into the "market was
closed" bucket and left 2 genuine intra-session gaps, which the loader still refuses to
call clean. That is the improvement, and it is measured rather than asserted.

## 4. What it fails at

Named plainly, because a study that only reports successes is marketing:

1. **Taught rules lose on both markets after costs.** 7 of 8 cells rejected; the eighth
   is `tested`, not validated.
2. **The FX model is barely informative and the crypto model is not informative at all**
   by log loss, despite both beating their base rates on accuracy.
3. **Two intra-session gaps remain in the FX file.** They are reported, not filled.
4. **LFS-hosted datasets can be unavailable.** A 403 on the LFS endpoint is a real
   blocker, and the harness reports it instead of substituting another file silently.
5. **Capital growth from the smallest size is not demonstrated.** A 10-unit account
   cannot clear a 1,000-unit minimum on the FX venue modelled here; the curve says
   `not executable` rather than showing a fantasy compounding curve.
6. **No Deriv or broker execution was exercised.** Live trading is off by default, and
   no credential was available to this environment. Nothing in this document claims a
   trade was placed.
7. **One year of crypto is one year.** 8,760 hourly bars covers a single regime; a
   trend rule that looks fine there may be a single drawdown away from rejection on a
   longer sample. The next step is a multi-year pull, not a stronger claim.

## 5. How to reproduce

```bash
cd backend
PYTHONPATH=. ../.venv/bin/python /tmp/run_study.py        # archive study (FX)
PYTHONPATH=. ../.venv/bin/python /tmp/run_crypto.py      # live provider study (crypto)
```

Both write a JSON report with the numbers above, the file hash, and the failure list.
The runs are offline jobs: the FX study takes ~105 s, the crypto study ~8 s.
