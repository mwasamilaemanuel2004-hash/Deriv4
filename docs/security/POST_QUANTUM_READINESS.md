# Post-Quantum Readiness

**This application is not quantum-safe.** No post-quantum algorithm is deployed.
This document records what is in use, what breaks under a cryptographically
relevant quantum computer, and what a migration would have to change — so that
the statement above stays accurate instead of being quietly upgraded to a claim.

The machine-readable inventory is `backend/app/security/crypto_inventory.py`,
served at `GET /api/security/crypto-inventory` (permission `system.read`).

## What a quantum computer breaks, and what it only weakens

| Primitive | Effect | Applies to |
| --- | --- | --- |
| Shor's algorithm | Breaks the problem outright | RSA, finite-field and elliptic-curve Diffie-Hellman and signatures |
| Grover's algorithm | Halves the effective key length of a symmetric cipher | AES, HMAC, hash preimage resistance |

This application uses no asymmetric cryptography of its own: there is no RSA, no
ECDSA and no ECDH in the codebase. Transport encryption terminates outside the
repository. That means the immediate exposure is concentrated in symmetric key
strength, in token signing, and in the fact that nothing is signed at all.

## Inventory

| Purpose | Algorithm | Quantum status | Risk |
| --- | --- | --- | --- |
| Broker credentials at rest | Fernet: AES-128-CBC + HMAC-SHA256, `v1:` envelope | `pqc_ready` | medium |
| Password storage | Argon2id | `pqc_ready` | low |
| Session tokens | JWT HS256 | `not_supported` | medium |
| API keys | Declared in schema, no issuance path | `not_supported` | low |
| Transport | TLS at the ingress (not in this repo) | `not_supported` | medium |
| Audit integrity | Append-only rows, no signature or hash chain | `not_supported` | medium |
| Database at rest | None in the application | `not_supported` | high |
| Backups | Not implemented | `not_supported` | high |

Status vocabulary:

- `pqc_ready` — not broken by Shor, and replaceable without rewriting stored data;
- `pqc_implemented` / `pqc_verified` — a post-quantum algorithm is in use, and
  then checked against published vectors;
- `hybrid_mode` — classical and post-quantum combined;
- `not_supported` — a hard-coded classical construction with no post-quantum path.

**No entry has `pqc_implemented`, `pqc_verified` or `hybrid_mode`.** The summary
endpoint asserts this, and `tests/test_super_agent_quantum_claims.py` fails if a
status is ever added without the tests to back it.

## The credential envelope is the one piece built for this

`app/security/crypto.py` stores credentials as `v1:<fernet token>` and dispatches
on the prefix. That is the migration mechanism, already tested by the Phase 1
rotation work:

- new records can be written under a `v2:` envelope that wraps a data key with
  ML-KEM (FIPS 203) and encrypts with AES-256-GCM;
- existing `v1:` rows stay readable, and re-encryption happens on next write or
  in a background pass;
- `MultiFernet` already rotates keys without downtime.

Migrating AES-128 to AES-256 is worth doing on its own: Grover halves the margin,
and a 128-bit key becomes a 64-bit target.

## Order of work

1. **AES-256-GCM inside a `v2:` envelope.** No new library, no data loss, removes
   the weakest symmetric margin. Test with the existing rotation tests extended to
   three key generations.
2. **Storage encryption at the platform.** Database and backup volumes. This is a
   deployment change, not a code change, and it is the highest-risk gap today.
3. **Signed audit chain.** A per-row hash chained to its predecessor makes history
   tamper-evident. Signing periodic digests is where a post-quantum signature
   (ML-DSA, FIPS 204, or SLH-DSA, FIPS 205) enters, because a signature is the one
   place where Shor's algorithm applies directly to this system.
4. **Hybrid token signing.** ML-DSA-65 alongside Ed25519, with an algorithm
   identifier in the JWT header and a dual-verify window. HS256 is symmetric, so
   the current exposure is a 2^128 search on short-lived tokens rather than a
   break; this step is about removing a single shared secret, and about being
   ready before the tokens get longer-lived.
5. **Hybrid key establishment at the ingress.** X25519MLKEM768 once the terminator
   supports it. Cannot be fixed inside the application.

Steps 1–3 are inside this repository's control. Steps 4–5 depend on libraries and
infrastructure that are not yet in the dependency set, which is why they are not
implemented here: adding an unreviewed post-quantum library would trade a
documented gap for an undocumented one.

## What is deliberately not claimed

- No "quantum-safe" or "quantum-resistant" label appears in the UI or the API.
  The inventory summary says the opposite, and the Super Agent panel renders that
  sentence.
- The quantum research layer (`app/quantum/`) runs benchmarks on simulators and,
  where configured, hardware. It does not encrypt anything and is not part of the
  security posture. A quantum *algorithm* result is not a quantum *cryptographic*
  capability, and the two are never conflated in the API.
- Hardware execution claims require a hardware run whose backend reported
  `available`; a simulator result cannot support one
  (`app/super_agent/quantum_claims.py`).

## Tests

| Test | Proves |
| --- | --- |
| `test_the_inventory_names_the_real_algorithms` | The inventory is derived from the code, not from a template |
| `test_nothing_is_claimed_post_quantum` | No entry claims `pqc_implemented`, `pqc_verified` or `hybrid_mode` |
| `test_the_summary_says_the_application_is_not_quantum_safe` | The summary cannot drift into optimism |
| `test_api_keys_are_reported_as_absent_rather_than_assumed` | Absence is reported as absence |
| `test_every_entry_carries_a_migration_path` | A gap without a migration note is not acceptable |
| `test_a_hardware_claim_without_a_hardware_run_is_refused` | Quantum algorithm claims are gated the same way |
