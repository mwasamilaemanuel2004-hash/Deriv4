# Weltrade API investigation

Question: can MWASA reach Weltrade through a documented, authorised interface, and
which one?

Answer as of 2026-12-17: **no public trading API is documented**. The only
supported path is the MetaTrader 5 terminal (or MT4), which requires an authorised
account and a Windows-capable host. Nothing is implemented, because no account
exists and no interface could be verified.

This file records what was actually observed, so a later stage does not have to
re-derive it or, worse, guess.

## What was checked

Direct HTTP probes of the broker's public domain:

| URL | Result |
|---|---|
| `https://weltrade.com` | 200 |
| `https://weltrade.com/api` | 401 — a private root, not a documented API |
| `https://weltrade.com/en/api` | 410 Gone |
| `https://developers.weltrade.com` | no DNS record |

Links published on the public site (all terminal downloads, no API):

| Link | What it is |
|---|---|
| `https://download.terminal.free/cdn/web/weltrade.ltd/mt5/weltrade5setup.exe` | MT5 desktop installer |
| `https://download.terminal.free/cdn/web/weltrade.ltd/mt4/weltrade4setup.exe` | MT4 desktop installer |
| `https://mt5.demo.weltrade.org/terminal` | MT5 **demo** web terminal |
| MT5 mobile links | carry `server=Weltrade-Real,Weltrade-Demo` |
| MT4 mobile links | carry `server=Weltrade-Live,Weltrade-Demo` |

The server names are the one concrete fact gained here: a terminal connects to
`Weltrade-Real` (or `Weltrade-Live` on MT4) for a funded account and
`Weltrade-Demo` for a demo account. They are quoted from the broker's own
download links, not inferred.

## Capability matrix

Nothing below is marked available, because none of it was verified against an
account.

| Capability | State | Why |
|---|---|---|
| Public market-data API | UNAVAILABLE | none documented |
| Private account API | UNAVAILABLE | `/api` answers 401 to an unauthenticated request; no documentation, schema or key issuance published |
| Historical price API | UNAVAILABLE | none documented; history is served through the terminal |
| Order placement API | UNAVAILABLE | no documented interface |
| Position management API | UNAVAILABLE | no documented interface |
| Trade history API | UNAVAILABLE | no documented interface |
| Balance and equity API | UNAVAILABLE | no documented interface |
| Demo environment | DISCONNECTED | a demo web terminal exists at `mt5.demo.weltrade.org`; no account was created, so nothing is connected |
| Streaming / WebSocket | UNAVAILABLE | none documented |

## The supported path: MetaTrader 5

MetaQuotes publishes an official Python package, `MetaTrader5`, which talks to a
running MT5 terminal over a local IPC channel. It is the only vendor-supported
programmatic route to a MetaTrader broker, and it carries real constraints:

- **Windows only.** The package ships Windows binaries. Running it here would need
  a Windows host or Wine, and neither is provisioned.
- **A terminal must be running and logged in.** The Python process attaches to it;
  it does not replace it.
- **The account's own permissions decide everything.** Whether history is
  available, whether `order_send` is permitted, and which symbols exist are
  account facts, not API facts.
- **It is not a REST API.** There is no endpoint to call from this Linux
  deployment, so an adapter would be a bridge: an EA or a Windows-side service
  exposing a narrow, authenticated interface to the backend.

An EA bridge is the alternative: an Expert Advisor on the terminal that polls a
command queue and reports fills. It has the same account dependency and adds a
second place where execution logic can drift from Hard Risk, so it is the less
attractive option.

## What would have to be true before an adapter is written

1. An authorised Weltrade account, demo first, with credentials held in the
   encrypted credential store — never in a config file.
2. A Windows-capable host with the terminal installed and logged in.
3. `MetaTrader5` reachable from that host, with `terminal_info()`,
   `account_info()` and `symbol_info()` returning real values.
4. A symbol inventory read from the account, not from marketing pages.
5. Contract specifications (contract size, tick size, tick value, minimum volume,
   volume step, margin, stop level) read per symbol.
6. Broker history captured per symbol, with its own provenance — a Weltrade CFD
   series is not another broker's series and not the underlying index.
7. Reconciliation proven against the terminal's own deal history.
8. A kill switch tested while a position is open.

Until items 1 and 2 exist, every capability stays `UNAVAILABLE` or
`DISCONNECTED`. `app/platforms/weltrade.py` already reports
`CONFIGURATION_REQUIRED` with zero asserted symbols, which is the correct state and
does not change because of this investigation.

## What this investigation did not do

- It did not test credentials, because none exist.
- It did not attempt to use undocumented endpoints, including the private `/api`
  root that answered 401. Probing a broker's private API without authorisation is
  out of scope regardless of what it might return.
- It did not download or install a terminal.
- It did not create a demo account.

## Sources

- Broker public site, observed 2026-12-17: `https://weltrade.com`, including the
  terminal download links and MT4/MT5 server names quoted above.
- MetaQuotes, `MetaTrader5` Python package documentation (vendor-published, Windows
  only) — referenced as the mechanism, not yet exercised.
