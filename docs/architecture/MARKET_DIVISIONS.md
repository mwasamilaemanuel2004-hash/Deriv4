# Market Divisions

Seven divisions are declared in `app/markets/registry.py`. Only Deriv has
adapters in Phase 1; the rest are visible and explicitly `UNAVAILABLE`.

| Division | State | Providers | Execution |
| --- | --- | --- | --- |
| Deriv Intelligence | IMPLEMENTED, TESTED | `deriv` | Available (manual + demo agent path) |
| Forex Intelligence | UNAVAILABLE | none | Not available |
| Crypto Intelligence | UNAVAILABLE | none | Not available |
| Stocks Intelligence | UNAVAILABLE | none | Not available |
| Commodities Intelligence | UNAVAILABLE | none | Not available |
| Indices Intelligence | UNAVAILABLE | none | Not available |
| Metals Intelligence | UNAVAILABLE | none | Not available |

`GET /api/system/architecture` returns this table from the registry, and
`GET /api/system/integrations` returns the provider capability matrix.

## Division boundary rules

1. **One bundle per division.** `DivisionRegistry.register()` rejects a second
   bundle for the same division.
2. **No cross-division components.** `DivisionBundle.validate()` raises
   `DivisionContractError` when a market data adapter, strategy engine or
   execution adapter declares a division other than the bundle's.
3. **Divisions do not import each other.** Only `registry.py` knows the full set.
4. **A Deriv-listed symbol is a Deriv instrument.** `DerivMarketDataAdapter`
   attributes every symbol to the `deriv` division, even when the underlying
   market is forex or crypto. Listing it under `forex` would imply a native forex
   venue integration that does not exist.
5. **Unavailable means unavailable.** A division without a registered bundle
   reports `registered: false` and `execution_available: false`.

## Contracts

`app/markets/contracts.py`:

| Type | Purpose |
| --- | --- |
| `CapabilityState` (`app/enums.py`) | implemented / tested / verified / experimental / unverified / stale / disconnected / unavailable |
| `DataQuality` | `usable`, `reason`, `freshness_seconds`, `completeness`, `gaps` |
| `Tick`, `MarketDataFrame` | Immutable market data snapshot with source and retrieval time |
| `InstrumentDescriptor` | Symbol, display name, division, market, submarket, exchange open flag |
| `MarketIntelligence` | Regime, confidence, volatility, personality traits, evidence |
| `StrategyIntent` | Strategy key, division, symbol, direction, size, rationale, confidence |
| `MarketDataAdapter` | `health()`, `discover()`, `fetch_ticks()` |
| `StrategyEngine` | `evaluate(intelligence) -> StrategyIntent` |
| `ExecutionAdapter` | `divisions`, `state`, `health()` |
| `DivisionSpec`, `DivisionBundle` | Declared scope plus wired components |

`MarketDataFrame.empty()` exists so an adapter can return a frame that says
"nothing usable" instead of raising or fabricating ticks.

## What each division must eventually provide

Market data adapter, validation, MBPI profile, regime detection, pattern
intelligence, market memory, strategy registry, bot registry, risk evaluation,
portfolio exposure, execution adapter, reconciliation, performance analytics,
model monitoring, and tests.

The database already has the shared tables for these concerns
(`market_behaviour_profiles`, `pattern_records`, `strategy_definitions`,
`strategy_versions`, `bots`, `signals`, `orders`, `executions`, `positions`,
`portfolio_snapshots`, `risk_assessments`, `backtest_records`,
`model_versions`). No division-specific engine exists yet.

## Adding a division (Phase 2+ checklist)

1. Add the provider adapter under `app/integrations/<provider>.py` with honest
   `AdapterDescriptor` capabilities and a working `health()`.
2. Implement `MarketDataAdapter` (and `ExecutionAdapter` only when order
   submission is genuinely supported) under `app/markets/<division>_division.py`.
3. Register one `DivisionBundle` in `build_default_registry()`.
4. Change the `DivisionSpec.state` only when the bundle is tested.
5. Add tests for cross-division rejection, capability reporting and health
   failure paths.
6. Never mark the division `VERIFIED` without exercising the real provider.
