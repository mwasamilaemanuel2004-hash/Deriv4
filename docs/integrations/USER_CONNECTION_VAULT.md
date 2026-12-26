# The user connection vault

Each user connects their own exchange or broker account. The money stays where it is —
at Binance, at OKX, at OANDA — and the platform reads it through the user's own
credential. Nothing here moves funds, and nothing here places an order.

## What exists

| Piece | Where |
|---|---|
| Venue catalogue and signed clients | `app/accounts/venues.py` |
| Store / verify / disconnect / funded capital | `app/accounts/connections.py` |
| HTTP routes | `app/api/connections.py` (`/api/connections`) |
| Table | `broker_connections` (already existed, previously unused) |

The `broker_connections` table was defined in migration `0002` and never read or written
by any code. This release gives it a service and routes instead of adding a second table.

## The state machine

| Status | Meaning | What the user does next |
|---|---|---|
| `unconfigured` | nothing stored | add a credential |
| `configured_unverified` | encrypted credential stored, no successful call | press verify |
| `connected` | a real call succeeded within 24h; balances are the venue's | nothing |
| `stale` | it was connected, but the evidence is older than 24h | verify again |
| `insufficient_permission` | the key works, a required scope does not | enable the scope at the venue |
| `degraded` | the venue could not be reached or answered strangely | retry later |
| `revoked` | the venue rejected the credential | replace the key |
| `disconnected` | the user removed it; ciphertext is gone | add a credential |

A key alone is never `connected`. Only a successful authenticated call is.

## What each venue needs — one value, or a pair, or three

Users ask this directly, so it is declared per venue rather than inferred by the UI. The
catalogue returns `credential_mode`, `credential_field_count` and a human description.

| Venue | Mode | Fields | Signing | Keyless market data |
|---|---|---|---|---|
| Deriv | `single_token` | `token` | websocket `authorize` (existing client) | yes, plus a free virtual account |
| OANDA | `single_token` | `token` | bearer | no — a practice account is required |
| Binance | `key_and_secret` | `api_key`, `api_secret` | HMAC-SHA256 over the query string | yes |
| Bybit | `key_and_secret` | `api_key`, `api_secret` | HMAC-SHA256 of `ts+key+recv+query` | yes |
| OKX | `key_secret_passphrase` | `api_key`, `api_secret`, `passphrase` | base64 HMAC-SHA256 of `timestamp+GET+path` | yes |
| Coinbase Advanced | `key_name_and_private_key` | `api_key_name`, `private_key` (PEM) | ES256 JWT, `uri` claim per request | yes |

A request with the wrong shape is refused with `credential_incomplete`, naming the field
that is missing — a pair sent to a single-token venue is an error, not a silent
misconfiguration. Each field carries `secret: true|false` so a settings form can mask the
right inputs.

Creating a key with withdrawals disabled is the recommended setup for every venue, and
the UI reports `can_withdraw` so a user can see when that advice was not followed.

## Funded capital

`GET /api/connections/funded-capital` returns the balances of connections that are
`connected` and inside the freshness window, grouped per asset:

```json
{
  "verified_connections": 1,
  "unverified_connections": 0,
  "totals": [{"asset": "BTC", "amount": "0.60000000", "venues": ["binance"]}],
  "as_of": "2026-12-21T09:00:00+00:00",
  "note": "Assets are reported separately. Summing them needs an exchange rate with a source and a timestamp, and this report does not invent one."
}
```

A stale balance is a historical fact, not available capital, so it is excluded. Two
assets are never added together: that needs a rate, a source and a timestamp.

## Security properties, and how they are tested

| Property | Test |
|---|---|
| The secret is encrypted at rest and absent from the ciphertext | `test_the_secret_is_encrypted_at_rest` |
| No view, response or audit record contains the secret | `test_the_view_shows_only_a_hint`, `test_no_response_field_contains_the_secret`, `test_connecting_is_audited_without_the_secret` |
| The signature we send is the signature the venue expects | the fake venue recomputes the HMAC and answers 401 otherwise (`test_the_signature_the_client_sends_is_the_one_the_venue_expects`) |
| One user cannot read, verify or delete another user's connection | `IsolationTests`, `test_another_user_does_not_see_it` |
| A rejected key, a missing scope and an outage are different states | `VerifyTests` |
| Disconnect removes the ciphertext, not just the row | `test_disconnect_removes_the_ciphertext` |
| A viewer cannot store a credential | `test_a_viewer_cannot_store_a_key` |
| The credential shape matches the venue | `CredentialModeTests` (6 tests) |

Permissions: `account.read` to list, `account.write` to store, verify or delete. The
credential always belongs to the authenticated user; the route never accepts a user id.

## What this does not do

- It does not place, amend or cancel an order. Execution is a separate authority with
  its own modes, risk gate and per-user grant.
- It does not move funds, and it never asks for a withdrawal-enabled key.
- It does not convert balances into a single currency.
- It does not claim a venue is connected because a key was pasted.

## Next step it enables

The verified balance is the honest source of equity for the risk engine. Wiring
`funded_capital()` into `RiskContext.equity` for a user's live account is the next
increment, and it is what makes "trade with the money that is already at the exchange"
literal rather than aspirational.
