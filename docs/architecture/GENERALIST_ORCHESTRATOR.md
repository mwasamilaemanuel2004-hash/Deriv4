# The generalist layer: composing capabilities, without calling it AGI

OpenAI, Google and Anthropic describe AGI as a system that can do most economically
valuable work at least as well as a person. Nothing in this repository is that, and no
report from this layer says it is.

What the AGI discussion *does* describe usefully is the shape: one interface, a goal in
plain language, a plan over several tools, and an answer that distinguishes what it knows
from what it does not. That shape is implementable today, and it is what
`app/intelligence/generalist.py` is.

## What it does

```
objective → intent → plan → run the read-only steps → findings + what was unavailable
```

1. **Classify.** Whole-word matching over a small keyword set. Whole words, because
   "capital" contains "api" and substring matching would send a question about money to
   connectivity.
2. **Plan.** The intent maps to capability ids that already exist in
   `app/capabilities/registry.py`.
3. **Resolve.** Each id becomes a step, or a refusal with a reason:
   - not in the registry → *not declared*;
   - not on the read-only allowlist → *this layer will not run it*;
   - declared but below `TESTED` → *state is IMPLEMENTED*;
   - tested but no executor wired → *no executor yet*.
4. **Execute.** Only steps that are available and read-only run.
5. **Report.** Findings carry `ok`, `empty`, `unavailable` or `refused`, and the report
   carries `agi_claim: false` with the scope that explains why.

## The capabilities it composes today

| Capability | Answers |
|---|---|
| `platform.capability_inventory` | how many skills exist, by declared state |
| `execution.connection_vault` | which venues a user connected, and the money verified there |
| `execution.connector_coverage` | which divisions have two independent venues |
| `market.edge_evidence` | what the platform is allowed to do with a generator-driven market |
| `risk.temperament` | reported empty until a per-user risk record exists |

## The three refusals that make it trustworthy

**It refuses to act.** The allowlist is explicit. A capability whose name begins with
`execution.` is not automatically safe — `execution.connector_coverage` is read-only and
`execution.submit_order` would not be — so membership decides, not a prefix. Every
registered skill outside the allowlist is refused, and a test walks the whole registry to
prove it.

**It refuses to guess.** A user with no connection gets `empty` with the note "this user
has not connected a venue yet", not a zero balance. A stored but unverified key gets
`empty` with "an unverified connection is not evidence of money". Risk posture is `empty`
rather than a calm zero that was never measured.

**It refuses the AGI label.** `agi_claim` is a constant `False`, asserted in the tests and
present in every JSON response. The scope text names the missing properties: no world
model, no learning from its own output, no action.

## What would have to be true for the label to change

Stated so the gap is measurable rather than rhetorical:

1. It would have to *learn* from outcomes, not just route to fixed functions.
2. It would have to *act* under risk control, not only read.
3. It would have to transfer to tasks nobody wrote a route for.
4. Its competence would have to be *measured* on held-out work, not asserted.

None of those is a small increment, and three of the four are in direct tension with the
guarantees that make this platform safe to run with real money. The honest position is the
one in this document: compose what exists, refuse what does not, and say which is which.

## Where it lives

- `app/intelligence/generalist.py` — the layer.
- `POST /api/intelligence/generalist` — one objective in, one report out; `intelligence.read`.
- `tests/test_generalist.py` — classification, refusal, empty-versus-zero, AGI disclaimer,
  determinism and the HTTP contract.
