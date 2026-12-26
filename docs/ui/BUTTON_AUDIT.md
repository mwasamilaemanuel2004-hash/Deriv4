# Frontend button audit

Every button in `frontend/src` was enumerated with a brace-matching parser, so the
count is of real `<button>` elements, not of a grep that stops at the first `}` inside
an arrow function. The question was simple: does each button do something, and does
something test that it does?

Date: 2026-12-21. Frontend suite: **16 files, 97 tests, all passing**.

## 1. The count

| Measure | Count |
|---|---|
| `<button>` elements in production code | 37 |
| With an explicit `onClick` | 30 |
| Form submit buttons (no `onClick`, inside `<form onSubmit>`) | 7 |
| Dead buttons (no handler and no form) | **0** |
| With a `disabled` guard | 24 |

The seven submit buttons were each traced to their enclosing form, because a button
without `onClick` and without a form is a button that does nothing:

| File:line | Button | Enclosing form |
|---|---|---|
| `App.tsx:104` | Verify (second factor) | `<form onSubmit={verify}>` |
| `App.tsx:129` | Sign in / Create account | `<form onSubmit={submit}>` |
| `AgentsPanel.tsx:174` | Run task | `<form onSubmit={...}>` |
| `CapitalPanel.tsx:230` | Evaluate | `<form onSubmit>` with `type="submit"` |
| `Dashboard.tsx:320` | Connect account | `<form className="connect-form" onSubmit={connectAccount}>` |
| `Dashboard.tsx:339` | Save agent limits | `<form className="agent-settings" onSubmit={saveAgentSettings}>` |
| `Dashboard.tsx:405` | Place demo trade / Review & place live trade | `<form ... onSubmit={placeTrade}>` |

## 2. The guards

The 24 `disabled` conditions are not decoration. They encode rules the backend also
enforces, at the point where a user would otherwise send a request that would be
refused:

- **Nothing fires on empty input.** Connect account requires a token; Evaluate requires
  an amount; Run task requires a rationale; the MFA buttons require a six-digit code;
  Confirm turn off requires the password and a code.
- **Nothing fires twice.** `busy` disables the panel's buttons while a request is in
  flight, and the label changes to a present-tense verb ("Connecting…", "Saving…",
  "Queueing…").
- **Demo automation is off unless allowed.** Run demo agent cycle is disabled until
  the "Allow demo agent entries" switch is saved.
- **A factor that is not enrolled cannot be reset.** AdminPanel's "Reset factor" is
  disabled until the user has a verified factor.

## 3. What a button is allowed to do

- **No button places a live trade without a second confirmation.** The trade button
  reads "Place demo trade" on a demo account and "Review & place live trade" on a live
  account; `placeTrade` calls `window.confirm` with the stake and the loss warning
  before the request is sent. The backend also requires `acknowledge_live_risk`, and
  live trading is off by default in configuration, so the button is never the only
  guard.
- **No button claims a result the API did not return.** Success text is set from the
  response (`Demo account CR123 connected.`, `Trade submitted to Deriv.`), and failures
  render the API's message in a dismissible banner.
- **No button is a fabricated indicator.** There is no "LIVE" badge that is not driven
  by connection state; the top-bar pill reads `No account connected` until an account
  is returned.

## 4. Test coverage, panel by panel

Before this audit, `Dashboard.tsx` — ten buttons, including connect, disconnect, the
agent scan, the demo cycle and the trade submit — had **no test file of its own**.
`App.test.tsx` exercises the auth screen, not the workspace. That gap is closed by
`src/Dashboard.test.tsx` (7 tests; `fetch` is stubbed at the network boundary, no
module mocks):

| Test | What it proves |
|---|---|
| connect disabled → enabled → POST | the guard lifts only with a token, and the token is sent as `{token, account_type}` |
| disconnect after confirmation | `confirm()` is consulted and `DELETE /account` is sent |
| disconnect declined | no request is sent when the operator says no |
| demo cycle disabled | the switch is required before the button works |
| demo trade | the payload carries `acknowledge_live_risk` and the success notice is shown |
| save agent limits | `PUT /agents/settings` is called and the "goals, not guarantees" wording is shown |
| dismissible error | the error banner appears from a failed call and can be dismissed |

Per-panel coverage after the change:

| Panel | Buttons | Test file |
|---|---|---|
| App (auth) | 4 | `App.test.tsx` |
| Dashboard | 10 | `Dashboard.test.tsx` (new) |
| AdminPanel | 2 | `AdminPanel.test.tsx` |
| AgentsPanel | 1 | `AgentsPanel.test.tsx` |
| AppearancePanel | 2 | `AppearancePanel.test.tsx` |
| CapitalPanel | 1 | `CapitalPanel.test.tsx` |
| ExecutionPanel | 1 | `ExecutionPanel.test.tsx` |
| IntelligencePanel | 3 | `IntelligencePanel.test.tsx` |
| OperationsPanel | 2 | `OperationsPanel.test.tsx` |
| SecurityPanel | 8 | `SecurityPanel.test.tsx` |
| SuperAgentPanel | 3 | `SuperAgentPanel.test.tsx` |
| SystemPanel | 0 | `SystemPanel.test.tsx` (read-only by design) |
| Research / Validation | 0 | own tests (read-only by design) |

## 5. What is still missing

- **No accessibility audit beyond roles.** Buttons carry text or a `title`; the icon-only
  refresh and close buttons use `title`/`×` rather than `aria-label`. A screen-reader
  pass has not been done, and this document does not claim one.
- **Touch targets are not measured.** The stylesheet sets sizes, but no test asserts a
  44px minimum on a 375px viewport.
- **No visual regression test.** Behaviour is tested; layout is not.
