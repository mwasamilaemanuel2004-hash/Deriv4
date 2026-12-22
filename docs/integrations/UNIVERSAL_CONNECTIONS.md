# Universal Trading Connections Centre

`backend/app/accounts/venues.py`, `backend/app/accounts/connections.py`,
`backend/app/api/connections.py`, `frontend/src/ConnectionsPanel.tsx`

One place to connect a venue account, grouped by category. The provider list, the
credential fields and the permission options are all served by the backend catalogue, so a
venue appears in the interface only when the backend can reach it.

## What a connection is

A stored credential is a **claim**. It becomes a **verified connection** only when the
venue itself answers an authenticated call. Four states are kept apart:

| State | Meaning |
|---|---|
| `configured` | encrypted credential stored, never verified |
| `connected` | the venue answered and reported the account |
| `stale` | it answered once, but not recently |
| `revoked` / `degraded` | the venue rejected the key, or the call failed |

A venue without an adapter is `implemented: false` and cannot be connected at all: the API
returns 422 `venue_not_available` with the blocker text, and the interface shows no form.

## Credential shape per provider

| Provider | Category | Fields | Adapter |
|---|---|---|---|
| Deriv | derivative | `token` | implemented, orders |
| Binance | crypto | `api_key`, `api_secret` | implemented, orders |
| OKX | crypto | `api_key`, `api_secret`, `passphrase` | implemented, read |
| Bybit | crypto | `api_key`, `api_secret` | implemented, read |
| Coinbase Advanced | crypto | `api_key_name`, `private_key` (PEM) | implemented, read |
| MEXC | crypto | `api_key`, `api_secret` | implemented, read |
| Kraken | crypto | `api_key`, `api_secret` (base64) | implemented, read |
| OANDA | forex | `token` | implemented, read |
| Exness | forex | — | **not available** |
| Weltrade | forex | — | **not available** |
| IC Markets | forex | — | **not available** |
| Pepperstone | forex | — | **not available** |
| MetaTrader 4 | terminal | — | **not available** |
| MetaTrader 5 | terminal | — | **not available** |
| cTrader | terminal | — | **not available** |

### Why the last seven are not available

* **Exness** — the Trading API needs request signing plus gateway/access-point
  resolution, and no credential has been verified against a demo account.
* **Weltrade** — no public retail API is documented.
* **IC Markets / Pepperstone** — reached through cTrader or MT5, both of which need a
  terminal gateway this deployment does not host.
* **MT4** — no universal retail REST API; needs a broker-approved API agreement or a
  signed EA bridge.
* **MT5** — the official `MetaTrader5` package drives a terminal on a Windows host.
* **cTrader** — needs an OAuth2 application flow with its own authorisation server.

Each of these is listed with `required_method` and `blocker` so the interface can explain
what is missing instead of asking for a key it cannot use.

## Permission modes

`READ_ONLY`, `READ_TRADE`, `FULL_TRADING`. Withdrawal and fund-transfer are **not** in the
list. The mode is stored with the connection as what the user intends; the venue's own
answer during verification is what proves capability, and `can_withdraw` is reported but
never requested.

## Acceptance per provider

| Provider | Form | Verify | Balances | Orders | Cancel/close | Demo verified | Live verified | Blockers |
|---|---|---|---|---|---|---|---|---|
| Deriv | yes | yes | yes | yes | yes | yes (virtual account) | no | — |
| Binance | yes | yes | yes | adapter exists, gated | gated | signature proven locally | no | HTTP 451 from this host's location |
| OKX | yes | yes | yes | no | no | signature proven locally | no | — |
| Bybit | yes | yes | yes | no | no | signature proven locally | no | HTTP 403 (CloudFront) from this host |
| Coinbase | yes | yes | yes | no | no | JWT signing proven locally | no | — |
| MEXC | yes | yes | yes | no | no | signature proven locally | no | — |
| Kraken | yes | yes | yes | no | no | signature proven locally | no | balance endpoint reports no trade permission |
| OANDA | yes | yes | yes | no | no | signature proven locally | no | — |
| Exness, Weltrade, IC Markets, Pepperstone, MT4, MT5, cTrader | no | no | no | no | no | no | no | no adapter; see above |

"Signature proven locally" means the tests run a real HTTP server that recomputes the
signature from the secret and rejects a wrong one. It proves the request shape, not that
the vendor accepts the account.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/connections/catalogue` | providers, categories, credential fields, permission modes, blockers |
| GET | `/api/connections` | this user's connections, never a secret |
| POST | `/api/connections` | store an encrypted credential with a permission mode |
| POST | `/api/connections/{venue}/{environment}/verify` | call the venue and record the answer |
| DELETE | `/api/connections/{venue}/{environment}` | delete the credential |
| GET | `/api/connections/funded-capital` | money at verified venues, per asset |

Reading needs `account.read`; storing, verifying and deleting need `account.write`.
A connection always belongs to the authenticated user.

## Not done yet

* **Several accounts per provider.** The table has a unique
  `(user_id, provider, environment)` constraint, so a second Binance account needs a
  migration adding a label and widening that key. Not started.
* **Per-agent account selection.** An agent cannot yet be pointed at one connection.
* **Order placement for the newly added venues.** MEXC and Kraken are read paths.
* **Live verification.** No live account has been verified from this deployment; the
  table says so per provider.
