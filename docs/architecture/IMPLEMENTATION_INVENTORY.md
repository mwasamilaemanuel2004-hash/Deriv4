# Implementation Inventory

Measured on branch `phase4-master-reconciliation`, 2026-12-22. Every number here was
produced by a command against this tree, not by reading a document.

## Size, as measured

| Thing | Count | How |
|---|---|---|
| Backend modules | 241 | `find backend/app -name '*.py'` |
| HTTP routes | 158 | `grep -c '@router\.\(get\|post\|put\|patch\|delete\)'` |
| Test files | 121 | `ls backend/tests/*.py` |
| Test cases | 2110 | `grep -c 'def test_'` |
| Frontend components | 31 | `ls frontend/src/*.tsx` |
| Documentation files | 101 | `find docs -name '*.md'` |
| TODO/FIXME markers | 0 | `grep -rn 'TODO\|FIXME\|XXX'` |

Zero TODO markers is not zero unfinished work: this project records unfinished work in
capability notes, blockers and documents rather than in code comments. The state of every
capability lives in `backend/app/capabilities/registry.py`.

## Capability states, from the registry

The registry is the single machine-readable claim about what works. Of 28 registered
capabilities: **12 VERIFIED**, **15 TESTED**, **1 DATA_REQUIRED**, 0 UNVERIFIED, 0
EXPERIMENTAL.

| State | Meaning in this repository |
|---|---|
| VERIFIED | Unit and integration tests pass, and the behaviour was compared against real venue responses or published contract terms |
| TESTED | Covered by tests, but not yet compared against a live provider or a real account |
| DATA_REQUIRED | The logic exists, and it refuses to answer without data it does not have |

## IMPLEMENTED and VERIFIED

- **Deriv** WebSocket connectivity, tick history, proposals and contract execution, on a
  virtual account.
- Risk Guardian veto path, position sizing, the risk gates in front of every order.
- Mother Brain decision pipeline and its command set.
- Execution gateway, order lifecycle, reconciliation for Deriv.
- Database schema, migrations, account isolation, RBAC, audit trail, MFA.
- Market behaviour profiles, quant indicators, regimes, volatility.
- Backtesting acceptance ladder and walk-forward harness.
- Alerting, incidents, emergency stop, kill switch.
- Venue signing for Binance, OKX, Bybit, Coinbase, OANDA, MEXC, Kraken against local
  servers that recompute the signature.

## IMPLEMENTED, NOT EXTERNALLY VERIFIED

- Every non-Deriv venue client. A signature that a local server accepts is not a venue
  that accepts the account. Binance returns HTTP 451 from this host's location, Bybit
  returns 403; the others have never been called with a real key.
- The LLM router. It works against configured providers; no live trading decision has been
  attributed to it.
- The ML registry and the training harness. Nobody has trained a model on real venue data
  here, so no model is promoted.

## PARTIALLY IMPLEMENTED

| Area | What exists | What is missing |
|---|---|---|
| Connections | catalogue, credential vault, verify, balances, permissions, several accounts per provider via `label` (migration 0022) | per-agent account binding, order placement beyond Deriv/Binance |
| Autonomy | `orchestration/delegation.py` and a preview endpoint | persistence of grants, an interface, revocation list in the database, audit rows per decision |
| Connector reliability | retry, circuit breaker, latency percentiles in `integrations/reliability.py`, wired into venue transport | per-venue latency surfaced in the operations UI, failover between venues |
| Research | evidence surface, edge evidence, knowledge base | scheduled research jobs |
| Frontend | 31 components, 118 tests, design-system contract test | BT terminal, workspace layouts, theming beyond the current palette |

## BLOCKED BY EXTERNAL DEPENDENCIES

| Item | Blocker |
|---|---|
| MT4, MT5 | broker-approved API agreement or a signed EA bridge; MT5 needs a Windows terminal host |
| cTrader | OAuth2 application flow with its own authorisation server |
| Exness | request signing plus gateway resolution; no credential tested against a demo account |
| Weltrade | no public retail API documented |
| IC Markets, Pepperstone | reachable only through cTrader/MT5 |
| DSE | no market-data or order API available to us |
| Interactive Brokers | needs a running TWS/IB Gateway session and a funded account |

Each of these is catalogued with `implemented: false` and a blocker string. None of them
can be connected, and none is presented as if it could.

## NOT IMPLEMENTED

- BT's terminal interface. The BT *backend* now exists (`app/intelligence/bt/`: evidence
  contracts, a brief engine that refuses stale, synthetic or short data, and
  `/api/bt/status` plus `/api/bt/brief`), but there is no BT workspace in the frontend and
  no market feed wired into it yet: a brief is built from candles the caller supplies.
- A pretrained time-series model in production. No TFT/TCN/LSTM is trained, registered or
  evaluated on this repository's data.
- Options analytics beyond the existing greeks calculator: no live chain, no volatility
  surface.
- Windows installer and Android PWA packaging.
- Multi-venue failover and shared market-data fan-out (one subscription serving many
  consumers).
- Strategy discovery from search: strategies are authored, validated and retired, not
  generated.

## Where a claim and the code disagreed

Auditing for this inventory found three places where documentation ran ahead of code:
the connections catalogue listed venues without adapters (now marked
`implemented: false`), the capability notes claimed five venues' signing was tested when
two more were added later (notes updated), and `MT4` appeared as a connectable venue in
tests (replaced with an explicit unavailable case). All three are fixed on this branch.
