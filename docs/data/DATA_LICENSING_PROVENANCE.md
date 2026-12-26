# Data licensing and provenance

What we may do with each dataset, in plain terms, and why the answer is enforced
in code rather than remembered by a person.

This is an engineering record, not legal advice. Where the terms are ambiguous the
registry takes the stricter reading.

## Three uses, three answers

| Use | Meaning |
| --- | --- |
| `RESEARCH` | Study, measure, publish a quality report. The data informs a document, never an order |
| `DECISION` | The data may inform a paper or live trading decision, directly or through a model trained on it |
| `REDISTRIBUTION` | We may pass the data or a derived dataset to someone else |

A source that permits `DECISION` necessarily permits `RESEARCH`. A source that
permits only `RESEARCH` cannot reach `DECISION`: `require_usable()` raises
`SourceNotPermitted` before a byte is read, and `load_candles()` calls it first.

## Verdict per source

| Source | Licence | RESEARCH | DECISION | REDISTRIBUTION | Why |
| --- | --- | --- | --- | --- | --- |
| `hf_twelvedata_fwm` | MIT | yes | yes | yes | MIT permits commercial use and redistribution with the notice |
| `hf_yllvar_fx` | CC-BY-4.0 | yes | yes | yes, with attribution | Attribution is the only condition |
| `hf_crypto_3ltrashpanda` | CC-BY-4.0 | yes | yes | yes, with attribution | Same |
| `hf_garyliuwen_syncster` | other | yes | **no** | **no** | Card says "research and education only" and grants no commercial rights |
| `hf_ddzi43_tradelab` | other | yes | **no** | **no** | Card says "academic and educational research only, not for trading" |
| `gh_sepaulresearch` | CC-BY-NC-4.0 | yes | **no** | **no** | NonCommercial |
| `gh_yllvar_fx` | none | yes | **no** | **no** | No licence means no grant; it is a downloader, the data is the CC-BY set |
| `gh_revred_tradesmart` | none | yes | **no** | **no** | No licence and no identifiable upstream provider |
| `deriv_synthetic_history` | API terms | **no** | **no** | **no** | Nothing captured to license |

The practical consequence: **only two sources may back a decision today** — the
Twelve Data equity bars and the Yllvar FX bars — plus the Binance-derived crypto
futures set. Everything else is readable for study and must be labelled as such
wherever it appears.

## Provenance chains

A price is only as trustworthy as the chain from the venue to the file. What the
registry could establish:

| Source | Chain | Confidence |
| --- | --- | --- |
| `hf_yllvar_fx` | HistData → Yllvar parquet → HF | Medium. HistData is a known retail FX archive; the mirror is third-party and unversioned |
| `hf_crypto_3ltrashpanda` | Binance REST → monthly parquet → HF | Medium-high. Binance is the venue; the extraction script is not published |
| `hf_twelvedata_fwm` | Twelve Data → feature build → HF | Medium-high. Commercial vendor, documented splits, but the transformation is opaque |
| `hf_garyliuwen_syncster` | Unknown vendor → Syncster → HF mirror | Low. The card names a social account, not a data vendor |
| `hf_ddzi43_tradelab` | IEX / HF Data Library → parquet; HistData → parquet | Medium. Named upstreams with published terms |
| `gh_sepaulresearch` | Self-described "Raw-Spread ECN/STP OTC Feed" | Low-medium. The claim is unverifiable, but a checksum file is published |
| `gh_revred_tradesmart` | Unknown | None |

Only `gh_sepaulresearch` publishes checksums. For every other source, the content
hash computed at ingestion is the first integrity record that exists — which is
why `content_hash()` covers OHLCV and not just closes.

## Obligations we carry forward

- **Attribution.** CC-BY-4.0 sources require credit wherever results are
  published. The registry records the provider and URL; a published report must
  repeat them.
- **No laundering.** A model trained on a `RESEARCH`-only dataset inherits its
  restriction. Training a parameter set on Syncster data and then "validating" on
  a permissive source does not make the parameters usable for a decision.
- **No mixing.** Split-adjusted and dividend-unadjusted series must not be
  combined in one backtest; neither must spot and perpetual futures.
- **Deletion on request.** A source withdrawn by its provider is removed from the
  registry and its versions are marked `UNAVAILABLE` rather than silently kept.

## What would change a verdict

- A written commercial licence from the provider (Syncster, Sepaul, DDZI43).
- Deriv confirming that historical synthetic ticks may be retained and used for
  research; the API terms are per-account and were not read here.
- A published extraction script and checksum manifest from the crypto mirror.

Until one of those arrives, the strict reading stands and the tests assert it.
